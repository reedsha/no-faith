"""Ambarella JSON-RPC camera control client (TCP port 7878)."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any


class AmbarellaError(RuntimeError):
    """A camera-control failure with a stable code and an optional user hint."""

    def __init__(
        self,
        message: str,
        code: str = "camera_error",
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint


_CONNECTION_HINT = (
    "Check that the drone and remote are powered, that the V3s go.sh/bridge "
    "is running, and that the laptop has a route to the camera. This does "
    "not identify which part failed."
)
_RESPONSE_TIMEOUT_HINT = (
    "The TCP connection was accepted, but no timely JSON reply arrived. "
    "Retry the command; if it persists, check the camera service and the "
    "V3s go.sh/bridge relay."
)
_DISCONNECTED_HINT = (
    "The camera control connection dropped. Check drone/remote power and "
    "the V3s go.sh/bridge, then retry; the command may not have completed."
)
_PROTOCOL_HINT = (
    "The camera control endpoint returned invalid or unexpected JSON. Retry "
    "once; if it persists, check the camera service and relay configuration."
)
_SESSION_HINT = (
    "Retry the camera connection; if it persists, check the camera service "
    "and the V3s go.sh/bridge relay."
)
_COMMAND_REJECTED_HINT = (
    "Check that the command and its parameters are supported in the camera's "
    "current state before retrying."
)


class AmbarellaClient:
    """Thread-safe TCP JSON client for Ambarella port 7878 (no trailing newlines)."""

    def __init__(
        self,
        host: str = "172.50.10.1",
        port: int = 7878,
        timeout: float = 4.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.token: int | None = None
        self._sock: socket.socket | None = None
        self._buf = ""
        self._lock = threading.Lock()

    def __enter__(self) -> AmbarellaClient:
        self.start_session()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop_session()

    def connect(self) -> None:
        """Open the TCP connection to the Ambarella control daemon."""
        with self._lock:
            self._connect_locked()

    def close(self) -> None:
        """Close the socket and clear local session state."""
        with self._lock:
            self._close_locked()

    def _connect_locked(self) -> None:
        self._close_locked()
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            sock.settimeout(self.timeout)
        except ConnectionRefusedError as exc:
            raise AmbarellaError(
                f"Camera control at {self.host}:{self.port} refused the connection: {exc}",
                code="camera_control_refused",
                hint=_CONNECTION_HINT,
            ) from exc
        except OSError as exc:
            raise AmbarellaError(
                f"Camera control at {self.host}:{self.port} is unreachable: {exc}",
                code="camera_unreachable",
                hint=_CONNECTION_HINT,
            ) from exc
        self._sock = sock
        self._buf = ""

    def _close_locked(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._buf = ""
        self.token = None

    def _send_json_locked(self, payload: dict[str, Any]) -> None:
        if self._sock is None:
            raise AmbarellaError(
                "Camera control is not connected.",
                code="camera_disconnected",
                hint=_DISCONNECTED_HINT,
            )
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        try:
            self._sock.sendall(encoded)
        except OSError as exc:
            self._close_locked()
            raise AmbarellaError(
                "Camera control connection was lost while sending "
                f"msg_id={payload.get('msg_id')}: {exc}",
                code="camera_disconnected",
                hint=_DISCONNECTED_HINT,
            ) from exc

    def _recv_json_locked(self) -> dict[str, Any]:
        if self._sock is None:
            raise AmbarellaError(
                "Camera control is not connected.",
                code="camera_disconnected",
                hint=_DISCONNECTED_HINT,
            )
        decoder = json.JSONDecoder()
        while True:
            stripped = self._buf.lstrip(" \t\r\n\x00")
            if stripped:
                if not stripped.startswith("{"):
                    raise AmbarellaError(
                        f"Malformed JSON from camera control: {stripped[:120]!r}",
                        code="camera_protocol_error",
                        hint=_PROTOCOL_HINT,
                    )
                try:
                    obj, end_idx = decoder.raw_decode(stripped)
                except json.JSONDecodeError:
                    # A recv is allowed to split a valid JSON object; wait for the rest.
                    pass
                else:
                    self._buf = stripped[end_idx:]
                    if not isinstance(obj, dict):
                        raise AmbarellaError(
                            "Expected a JSON object from camera control, got "
                            f"{type(obj).__name__}.",
                            code="camera_protocol_error",
                            hint=_PROTOCOL_HINT,
                        )
                    return obj

            try:
                chunk = self._sock.recv(4096)
            except socket.timeout as exc:
                self._close_locked()
                raise AmbarellaError(
                    "Timed out waiting for a JSON reply from camera control at "
                    f"{self.host}:{self.port}.",
                    code="camera_response_timeout",
                    hint=_RESPONSE_TIMEOUT_HINT,
                ) from exc
            except OSError as exc:
                self._close_locked()
                raise AmbarellaError(
                    f"Camera control connection was lost while receiving: {exc}",
                    code="camera_disconnected",
                    hint=_DISCONNECTED_HINT,
                ) from exc
            if not chunk:
                self._close_locked()
                raise AmbarellaError(
                    "Camera control closed the connection before a JSON reply arrived.",
                    code="camera_disconnected",
                    hint=_DISCONNECTED_HINT,
                )
            self._buf += chunk.decode("utf-8", errors="replace")

    def _recv_matching_locked(self, expected_msg_id: int) -> dict[str, Any]:
        """Receive JSON replies, skipping unsolicited async notifications."""
        deadline = time.monotonic() + max(0.5, float(self.timeout))
        for _ in range(16):
            if time.monotonic() > deadline:
                break
            resp = self._recv_json_locked()
            msg = resp.get("msg_id")
            if msg == expected_msg_id:
                return resp
            if (
                expected_msg_id == 769
                and msg == 7
                and resp.get("type") == "take_photo"
            ):
                return {"rval": 0, "msg_id": 769, "notification": resp}
        raise AmbarellaError(
            f"Camera control did not return a timely JSON reply for msg_id={expected_msg_id}.",
            code="camera_response_timeout",
            hint=_RESPONSE_TIMEOUT_HINT,
        )

    def _start_session_locked(self) -> int:
        if self._sock is None:
            self._connect_locked()
        self._send_json_locked({"msg_id": 257, "token": 0})
        resp = self._recv_matching_locked(257)
        rval = resp.get("rval")
        if rval != 0 or "param" not in resp:
            self._close_locked()
            raise AmbarellaError(
                f"Camera control rejected the start-session request: {resp}",
                code="camera_session_failed",
                hint=_SESSION_HINT,
            )
        try:
            self.token = int(resp["param"])
        except (TypeError, ValueError) as exc:
            self._close_locked()
            raise AmbarellaError(
                f"Camera control returned an invalid session token: {resp}",
                code="camera_session_failed",
                hint=_SESSION_HINT,
            ) from exc
        return self.token

    def start_session(self) -> int:
        """Open connection if needed and request a new Ambarella session token (msg_id=257)."""
        with self._lock:
            return self._start_session_locked()

    def ensure_session(self) -> int:
        """Return the active token, starting a session if none is active."""
        with self._lock:
            if self._sock is None or self.token is None:
                return self._start_session_locked()
            return self.token

    def stop_session(self) -> None:
        """Send msg_id=258 if connected, then close the socket."""
        with self._lock:
            if self._sock is not None and self.token is not None:
                try:
                    self._send_json_locked({"msg_id": 258, "token": self.token})
                    self._recv_json_locked()
                except AmbarellaError:
                    pass
            self._close_locked()

    def _call_once_locked(
        self,
        msg_id: int,
        extra: dict[str, Any] | None = None,
        check_rval: bool = True,
    ) -> dict[str, Any]:
        if self._sock is None or self.token is None:
            self._start_session_locked()
        payload: dict[str, Any] = {"msg_id": msg_id, "token": self.token}
        if extra:
            payload.update(extra)
        self._send_json_locked(payload)

        # Skip unsolicited camera notifications (e.g. msg_id 7 or 2049) while waiting for reply.
        resp = self._recv_matching_locked(msg_id)
        if check_rval and "rval" in resp and resp["rval"] != 0:
            raise AmbarellaError(
                f"Camera rejected msg_id={msg_id} with rval={resp['rval']}: {resp}",
                code="camera_command_rejected",
                hint=_COMMAND_REJECTED_HINT,
            )
        return resp

    def call(
        self,
        msg_id: int,
        extra: dict[str, Any] | None = None,
        check_rval: bool = True,
    ) -> dict[str, Any]:
        """Send a JSON command using the active session token (reconnecting once if stale)."""
        with self._lock:
            had_session = self._sock is not None and self.token is not None
            try:
                return self._call_once_locked(msg_id, extra=extra, check_rval=check_rval)
            except AmbarellaError as exc:
                if (
                    not had_session
                    or exc.code != "camera_disconnected"
                    or self._sock is not None
                ):
                    raise
                self._close_locked()
                return self._call_once_locked(msg_id, extra=extra, check_rval=check_rval)

    def get_device_info(self) -> dict[str, Any]:
        """Query camera hardware and firmware metadata (msg_id=11)."""
        return self.call(11)

    def get_all_settings(self) -> dict[str, Any]:
        """Query all current camera settings (msg_id=3)."""
        return self.call(3)

    def get_setting(self, setting_type: str) -> dict[str, Any]:
        """Query a single camera setting by name (msg_id=1)."""
        return self.call(1, {"type": setting_type})

    def set_setting(self, setting_type: str, param: str) -> dict[str, Any]:
        """Update a camera setting value (msg_id=2)."""
        return self.call(2, {"type": setting_type, "param": param})

    def get_space(self, space_type: str = "free") -> dict[str, Any]:
        """Query SD card free or total storage in KB (msg_id=5)."""
        return self.call(5, {"type": space_type})

    def get_battery(self) -> dict[str, Any]:
        """Query camera battery level (msg_id=13)."""
        return self.call(13)

    def start_recording(self) -> dict[str, Any]:
        """Start video recording on the drone SD card (msg_id=513)."""
        return self.call(513)

    def stop_recording(self) -> dict[str, Any]:
        """Stop video recording on the drone SD card (msg_id=514)."""
        return self.call(514)

    def take_photo(self) -> dict[str, Any]:
        """Capture a still photograph to the drone SD card (msg_id=769)."""
        return self.call(769)

    def reset_vf(self) -> dict[str, Any]:
        """Start or reset the live RTSP viewfinder stream (msg_id=259)."""
        return self.call(259)

    def stop_vf(self) -> dict[str, Any]:
        """Stop the live RTSP viewfinder stream (msg_id=260)."""
        return self.call(260)


class MockAmbarellaClient:
    """In-memory mock of AmbarellaClient for offline UI demos and testing."""

    def __init__(
        self,
        host: str = "172.50.10.1",
        port: int = 7878,
        timeout: float = 4.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.token: int | None = None
        self.recording = False
        self.photo_count = 0
        self._settings: dict[str, str] = {
            "app_status": "idle",
            "video_resolution": "1920x1080 60P 16:9",
            "video_quality": "sfine",
            "photo_size": "12M (4000x3000 4:3)",
            "camera_clock": "2026-12-02 19:55:00",
            "stream_out_type": "rtsp",
        }
        self._lock = threading.Lock()

    def __enter__(self) -> MockAmbarellaClient:
        self.start_session()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop_session()

    def connect(self) -> None:
        """No-op connect matching AmbarellaClient."""

    def close(self) -> None:
        """Clear mock session token."""
        with self._lock:
            self.token = None

    def start_session(self) -> int:
        """Issue mock session token 1."""
        with self._lock:
            self.token = 1
            return self.token

    def ensure_session(self) -> int:
        """Ensure a mock session token is active."""
        with self._lock:
            if self.token is None:
                self.token = 1
            return self.token

    def stop_session(self) -> None:
        """Clear mock session token."""
        self.close()

    def call(
        self,
        msg_id: int,
        extra: dict[str, Any] | None = None,
        check_rval: bool = True,
    ) -> dict[str, Any]:
        """Dispatch common Ambarella commands against mock camera state."""
        del check_rval
        with self._lock:
            if self.token is None:
                self.token = 1
            extra = extra or {}
            if msg_id == 11:
                return {
                    "rval": 0,
                    "msg_id": 11,
                    "brand": "C-Fly",
                    "model": "Faith Mini (Demo)",
                    "chip": "Ambarella A12",
                    "fw_ver": "demo-221205",
                }
            if msg_id == 3:
                return {
                    "rval": 0,
                    "msg_id": 3,
                    "param": [{k: v} for k, v in self._settings.items()],
                }
            if msg_id == 1:
                key = str(extra.get("type", ""))
                return {
                    "rval": 0,
                    "msg_id": 1,
                    "type": key,
                    "param": self._settings.get(key, "unknown"),
                }
            if msg_id == 2:
                key = str(extra.get("type", ""))
                val = str(extra.get("param", ""))
                if key:
                    self._settings[key] = val
                return {"rval": 0, "msg_id": 2, "type": key}
            if msg_id == 5:
                space_type = str(extra.get("type", "free"))
                kb = 12450816 if space_type == "free" else 30146560
                return {"rval": 0, "msg_id": 5, "param": kb}
            if msg_id == 13:
                return {"rval": 0, "msg_id": 13, "type": "battery", "param": 87}
            if msg_id == 513:
                self.recording = True
                self._settings["app_status"] = "record"
                return {"rval": 0, "msg_id": 513}
            if msg_id == 514:
                self.recording = False
                self._settings["app_status"] = "idle"
                return {"rval": 0, "msg_id": 514, "param": "/tmp/SD0/DCIM/100MEDIA/DEMO0001.MP4"}
            if msg_id == 769:
                self.photo_count += 1
                return {
                    "rval": 0,
                    "msg_id": 769,
                    "param": f"/tmp/SD0/DCIM/100MEDIA/DEMO{self.photo_count:04d}.JPG",
                }
            if msg_id in (259, 260):
                return {"rval": 0, "msg_id": msg_id}
            return {"rval": 0, "msg_id": msg_id}

    def get_device_info(self) -> dict[str, Any]:
        return self.call(11)

    def get_all_settings(self) -> dict[str, Any]:
        return self.call(3)

    def get_setting(self, setting_type: str) -> dict[str, Any]:
        return self.call(1, {"type": setting_type})

    def set_setting(self, setting_type: str, param: str) -> dict[str, Any]:
        return self.call(2, {"type": setting_type, "param": param})

    def get_space(self, space_type: str = "free") -> dict[str, Any]:
        return self.call(5, {"type": space_type})

    def get_battery(self) -> dict[str, Any]:
        return self.call(13)

    def start_recording(self) -> dict[str, Any]:
        return self.call(513)

    def stop_recording(self) -> dict[str, Any]:
        return self.call(514)

    def take_photo(self) -> dict[str, Any]:
        return self.call(769)

    def reset_vf(self) -> dict[str, Any]:
        return self.call(259)

    def stop_vf(self) -> dict[str, Any]:
        return self.call(260)
