"""Read-only MAVLink v1 telemetry from the Faith Mini UART bridge.

``tty_bridge`` tees drone traffic to UDP 14550 and physical-remote traffic to
UDP 14551.  This module only binds and receives on those ports: it never sends
UDP datagrams, flight commands, or traffic to the bridge's injection port.

MAVLink v1 checksums are retained in parsed frames but deliberately are not
validated.  Consequently the stream parser cannot reject every corrupted frame
(or every false 0xfe marker in noise).  Message handlers therefore also check
the expected payload sizes and, for remote channels, the observed system and
component IDs.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import socket
import struct
import threading
import time
from typing import Any


_MAVLINK_V1_STX = 0xFE
_FLIGHT_FRESH_SECONDS = 3.0
_REMOTE_FRESH_SECONDS = 2.0
_MAX_MESSAGES = 8

_SEVERITY_NAMES = {
    0: "EMERGENCY",
    1: "ALERT",
    2: "CRITICAL",
    3: "ERROR",
    4: "WARNING",
    5: "NOTICE",
    6: "INFO",
    7: "DEBUG",
}
_VEHICLE_TYPES = {2: "Quadrotor"}
_AUTOPILOTS = {3: "ArduPilot"}


@dataclass(frozen=True)
class MAVLinkV1Frame:
    """One MAVLink v1 frame; ``checksum`` is unvalidated wire data."""

    payload_length: int
    sequence: int
    sysid: int
    compid: int
    msgid: int
    payload: bytes
    checksum: bytes


class MAVLinkV1Parser:
    """Incrementally parse MAVLink v1 frames, including across UDP datagrams.

    Bytes before each 0xfe marker are discarded.  Incomplete frames stay in the
    parser buffer until a later :meth:`feed` call.  Checksums are not verified;
    callers must validate any message they act upon.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes | bytearray | memoryview) -> list[MAVLinkV1Frame]:
        """Consume stream bytes and return every complete frame now available."""
        self._buffer.extend(data)
        frames: list[MAVLinkV1Frame] = []

        while self._buffer:
            start = self._buffer.find(bytes((_MAVLINK_V1_STX,)))
            if start < 0:
                self._buffer.clear()
                break
            if start:
                del self._buffer[:start]
            if len(self._buffer) < 6:
                break

            payload_length = self._buffer[1]
            # STX + five header bytes + payload + two checksum bytes.
            frame_length = payload_length + 8
            if len(self._buffer) < frame_length:
                break

            raw = bytes(self._buffer[:frame_length])
            del self._buffer[:frame_length]
            payload_end = 6 + payload_length
            frames.append(
                MAVLinkV1Frame(
                    payload_length=payload_length,
                    sequence=raw[2],
                    sysid=raw[3],
                    compid=raw[4],
                    msgid=raw[5],
                    payload=raw[6:payload_end],
                    checksum=raw[payload_end:frame_length],
                )
            )

        return frames


class TelemetryListener:
    """Threaded, strictly receive-only listener for the two telemetry tees.

    ``start()`` returns after binding sockets and launching daemon threads; it
    does not wait for traffic.  Bind/receive failures are exposed through
    ``snapshot()['errors']`` rather than raised into the web application.
    ``close()`` is idempotent.  A listener is intended for one start/close
    lifecycle; create a new instance if it needs to be restarted.
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        flight_port: int = 14550,
        remote_port: int = 14551,
    ) -> None:
        self.host = host
        self.flight_port = flight_port
        self.remote_port = remote_port

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._started = False
        self._sockets: dict[str, socket.socket] = {}
        self._threads: list[threading.Thread] = []
        self._parsers = {
            "flight": MAVLinkV1Parser(),
            "remote": MAVLinkV1Parser(),
        }

        self._flight: dict[str, Any] = {}
        self._flight_seen: float | None = None
        self._remote: dict[str, Any] = {}
        self._remote_seen: float | None = None
        self._messages: OrderedDict[tuple[int, str], dict[str, Any]] = OrderedDict()
        self._errors: list[str] = []

    def start(self) -> None:
        """Bind both UDP ports and start daemon receive threads without blocking."""
        with self._lock:
            if self._started:
                return
            self._started = True

        for kind, port in (
            ("flight", self.flight_port),
            ("remote", self.remote_port),
        ):
            sock: socket.socket | None = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(0.25)
                sock.bind((self.host, port))
            except OSError as exc:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                self._add_error(
                    f"{kind} UDP bind {self.host}:{port} failed: {exc}"
                )
                continue

            thread = threading.Thread(
                target=self._receive_loop,
                args=(kind, sock),
                name=f"faith-telemetry-{kind}",
                daemon=True,
            )
            with self._lock:
                self._sockets[kind] = sock
                self._threads.append(thread)
            thread.start()

    def close(self) -> None:
        """Stop receive threads and close sockets; safe to call more than once."""
        self._stop.set()
        with self._lock:
            sockets = list(self._sockets.values())
            threads = list(self._threads)
            self._sockets.clear()

        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass

        current = threading.current_thread()
        for thread in threads:
            if thread is not current:
                thread.join(timeout=1.0)
        with self._lock:
            self._threads = [thread for thread in self._threads if thread.is_alive()]

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable copy with monotonic connection freshness."""
        now = time.monotonic()
        with self._lock:
            flight = dict(self._flight)
            flight_age = self._age(self._flight_seen, now)
            flight.update(
                connected=(
                    flight_age is not None
                    and flight_age <= _FLIGHT_FRESH_SECONDS
                ),
                age_seconds=flight_age,
            )

            remote = dict(self._remote)
            if "channels" in remote:
                remote["channels"] = dict(remote["channels"])
            if "raw_values" in remote:
                remote["raw_values"] = list(remote["raw_values"])
            remote_age = self._age(self._remote_seen, now)
            remote.update(
                connected=(
                    remote_age is not None
                    and remote_age <= _REMOTE_FRESH_SECONDS
                ),
                age_seconds=remote_age,
                channels=dict(remote.get("channels", {})),
            )

            messages = []
            # OrderedDict is least-recently updated first; show newest first.
            for record in reversed(self._messages.values()):
                messages.append(
                    {
                        "severity": record["severity"],
                        "severity_name": record["severity_name"],
                        "text": record["text"],
                        "count": record["count"],
                        "age_seconds": self._age(record["last_seen"], now),
                    }
                )

            return {
                "flight": flight,
                "remote": remote,
                "messages": messages,
                "errors": list(self._errors),
            }

    @staticmethod
    def _age(last_seen: float | None, now: float) -> float | None:
        if last_seen is None:
            return None
        return max(0.0, now - last_seen)

    def _add_error(self, message: str) -> None:
        with self._lock:
            self._errors.append(message)

    def _receive_loop(self, kind: str, sock: socket.socket) -> None:
        parser = self._parsers[kind]
        while not self._stop.is_set():
            try:
                data, _source = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop.is_set():
                    self._add_error(f"{kind} UDP receive failed: {exc}")
                break

            for frame in parser.feed(data):
                if kind == "flight":
                    self._handle_flight(frame)
                else:
                    self._handle_remote(frame)

    def _handle_flight(self, frame: MAVLinkV1Frame) -> None:
        now = time.monotonic()
        if frame.msgid == 0 and frame.payload_length == 9:
            (
                custom_mode,
                vehicle_type,
                autopilot,
                base_mode,
                system_status,
                mavlink_version,
            ) = struct.unpack("<IBBBBB", frame.payload)
            heartbeat: dict[str, Any] = {
                "sysid": frame.sysid,
                "compid": frame.compid,
                "sequence": frame.sequence,
                "custom_mode": custom_mode,
                "type": vehicle_type,
                "autopilot": autopilot,
                "base_mode": base_mode,
                "system_status": system_status,
                "mavlink_version": mavlink_version,
                "armed": bool(base_mode & 0x80),
            }
            if vehicle_type in _VEHICLE_TYPES:
                heartbeat["vehicle_type"] = _VEHICLE_TYPES[vehicle_type]
            if autopilot in _AUTOPILOTS:
                heartbeat["autopilot_name"] = _AUTOPILOTS[autopilot]
            with self._lock:
                self._flight = heartbeat
                self._flight_seen = now
            return

        # Standard STATUSTEXT is 51 bytes.  Shorter payloads (down to just the
        # severity byte) are accepted so truncated sender implementations are safe.
        if frame.msgid == 253 and 1 <= frame.payload_length <= 51:
            severity = frame.payload[0]
            raw_text = frame.payload[1:].split(b"\x00", 1)[0]
            text = raw_text.decode("utf-8", errors="replace")
            self._record_message(severity, text, now)

    def _handle_remote(self, frame: MAVLinkV1Frame) -> None:
        # Observed custom channel frames are exactly 0xfe 16 seq ff 01 45 ... .
        # Values are not range-limited: 1100..1900 is observational, not a safe
        # validation boundary for every possible stick/wheel position.
        if not (
            frame.msgid == 69
            and frame.payload_length == 22
            and frame.sysid == 255
            and frame.compid == 1
        ):
            return

        values = struct.unpack("<11H", frame.payload)
        channels = {f"ch{index}": values[index] for index in range(10)}
        with self._lock:
            self._remote = {
                "sysid": frame.sysid,
                "compid": frame.compid,
                "sequence": frame.sequence,
                "channels": channels,
                "raw_values": list(values),
            }
            self._remote_seen = time.monotonic()

    def _record_message(self, severity: int, text: str, now: float) -> None:
        key = (severity, text)
        with self._lock:
            record = self._messages.get(key)
            if record is None:
                record = {
                    "severity": severity,
                    "severity_name": _SEVERITY_NAMES.get(severity, "UNKNOWN"),
                    "text": text,
                    "count": 0,
                }
                self._messages[key] = record
            record["count"] += 1
            record["last_seen"] = now
            self._messages.move_to_end(key)
            while len(self._messages) > _MAX_MESSAGES:
                self._messages.popitem(last=False)
