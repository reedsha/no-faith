"""Parser and real UDP loopback tests for read-only MAVLink telemetry."""

from __future__ import annotations

import json
import socket
import struct
import time
import unittest
from unittest import mock

from faith.telemetry import MAVLinkV1Parser, TelemetryListener


def _frame(
    msgid: int,
    payload: bytes,
    *,
    sequence: int = 1,
    sysid: int = 7,
    compid: int = 1,
) -> bytes:
    """Build MAVLink v1 wire data; telemetry intentionally ignores the checksum."""
    return (
        bytes((0xFE, len(payload), sequence, sysid, compid, msgid))
        + payload
        + b"\xA5\x5A"
    )


def _heartbeat(*, sequence: int = 1, base_mode: int = 0x81) -> bytes:
    payload = struct.pack(
        "<IBBBBB",
        0x12345678,  # custom_mode
        2,  # Quadrotor
        3,  # ArduPilot
        base_mode,
        4,  # system_status
        3,  # MAVLink v1 heartbeat wire version field observed on ArduPilot
    )
    return _frame(0, payload, sequence=sequence)


def _statustext(
    text: str,
    *,
    severity: int = 2,
    sequence: int = 1,
    padded: bool = True,
) -> bytes:
    encoded = text.encode("utf-8")
    if padded:
        encoded = encoded.ljust(50, b"\x00")
    return _frame(253, bytes((severity,)) + encoded, sequence=sequence)


def _channels(
    values: list[int],
    *,
    sequence: int = 1,
    sysid: int = 255,
    compid: int = 1,
) -> bytes:
    return _frame(
        69,
        struct.pack("<11H", *values),
        sequence=sequence,
        sysid=sysid,
        compid=compid,
    )


def _unused_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for(test: unittest.TestCase, condition, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    test.fail("Timed out waiting for telemetry snapshot condition")


class MAVLinkV1ParserTests(unittest.TestCase):
    def test_noise_fragmentation_and_concatenated_frames(self) -> None:
        heartbeat = _heartbeat(sequence=17)
        status = _statustext("Barometer not healthy", sequence=18)
        values = [1100 + index * 50 for index in range(10)] + [0x01FF]
        channels = _channels(values, sequence=19)
        parser = MAVLinkV1Parser()

        # Plain noise is discarded, while a partial header remains buffered.
        self.assertEqual(parser.feed(b"serial noise\x00" + heartbeat[:4]), [])
        frames = parser.feed(heartbeat[4:] + status + channels)

        self.assertEqual([frame.msgid for frame in frames], [0, 253, 69])
        self.assertEqual(frames[0].sequence, 17)
        self.assertEqual(frames[0].sysid, 7)
        self.assertEqual(frames[0].compid, 1)
        self.assertEqual(frames[0].payload_length, 9)
        self.assertEqual(frames[0].checksum, b"\xA5\x5A")
        self.assertEqual(frames[1].payload[0], 2)
        self.assertEqual(
            frames[1].payload[1:].rstrip(b"\x00"), b"Barometer not healthy"
        )
        self.assertEqual(struct.unpack("<11H", frames[2].payload), tuple(values))

    def test_one_byte_at_a_time_and_plain_noise_resync(self) -> None:
        parser = MAVLinkV1Parser()
        wire = _heartbeat(sequence=23)
        frames = []
        for byte in wire:
            frames.extend(parser.feed(bytes((byte,))))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].sequence, 23)
        self.assertEqual(parser.feed(b"no frame marker here"), [])
        self.assertEqual(len(parser.feed(_heartbeat(sequence=24))), 1)


class TelemetryListenerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flight_port = _unused_udp_port()
        self.remote_port = _unused_udp_port()
        self.listener = TelemetryListener(
            host="127.0.0.1",
            flight_port=self.flight_port,
            remote_port=self.remote_port,
        )
        self.sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.listener.start()
        self.addCleanup(self.listener.close)
        self.addCleanup(self.sender.close)

    def _send_flight(self, data: bytes) -> None:
        self.sender.sendto(data, ("127.0.0.1", self.flight_port))

    def _send_remote(self, data: bytes) -> None:
        self.sender.sendto(data, ("127.0.0.1", self.remote_port))

    def test_heartbeat_statustext_dedup_and_short_payload(self) -> None:
        heartbeat = _heartbeat(sequence=31)
        repeated = _statustext("Barometer not healthy", sequence=32)
        short = _statustext(
            "Short", severity=6, sequence=33, padded=False
        )

        # Deliberately fragment the heartbeat, then concatenate all other frames.
        self._send_flight(heartbeat[:5])
        self._send_flight(heartbeat[5:] + repeated + repeated + short)

        def received() -> bool:
            snap = self.listener.snapshot()
            return (
                snap["flight"]["connected"]
                and len(snap["messages"]) == 2
                and any(
                    message["text"] == "Barometer not healthy"
                    and message["count"] == 2
                    for message in snap["messages"]
                )
            )

        _wait_for(self, received)
        snap = self.listener.snapshot()
        flight = snap["flight"]
        self.assertEqual(flight["custom_mode"], 0x12345678)
        self.assertEqual(flight["type"], 2)
        self.assertEqual(flight["vehicle_type"], "Quadrotor")
        self.assertEqual(flight["autopilot"], 3)
        self.assertEqual(flight["autopilot_name"], "ArduPilot")
        self.assertEqual(flight["base_mode"], 0x81)
        self.assertTrue(flight["armed"])
        self.assertEqual(flight["system_status"], 4)
        self.assertEqual(flight["mavlink_version"], 3)
        self.assertEqual(flight["sequence"], 31)
        self.assertIsInstance(flight["age_seconds"], float)

        messages = {message["text"]: message for message in snap["messages"]}
        self.assertEqual(messages["Barometer not healthy"]["severity"], 2)
        self.assertEqual(
            messages["Barometer not healthy"]["severity_name"], "CRITICAL"
        )
        self.assertEqual(messages["Barometer not healthy"]["count"], 2)
        self.assertEqual(messages["Short"]["severity_name"], "INFO")
        self.assertEqual(messages["Short"]["count"], 1)
        self.assertEqual(snap["errors"], [])
        json.dumps(snap)

    def test_disarmed_and_unknown_labels_are_not_guessed(self) -> None:
        payload = struct.pack("<IBBBBB", 0, 1, 12, 0x51, 4, 3)
        self._send_flight(_frame(0, payload, sequence=34))
        _wait_for(self, lambda: self.listener.snapshot()["flight"]["connected"])
        flight = self.listener.snapshot()["flight"]
        self.assertFalse(flight["armed"])
        self.assertEqual(flight["type"], 1)
        self.assertEqual(flight["autopilot"], 12)
        self.assertNotIn("vehicle_type", flight)
        self.assertNotIn("autopilot_name", flight)

    def test_remote_channels_and_plausibility_validation(self) -> None:
        values = [1100, 1201, 1302, 1403, 1504, 1605, 1706, 1807, 1900, 1350]
        valid = _channels(values + [0x01FF], sequence=41)
        wrong_system = _channels(
            [1800] * 10 + [0x01FF], sequence=42, sysid=7
        )
        wrong_component = _channels(
            [1800] * 10 + [0x01FF], sequence=43, compid=2
        )
        wrong_length = _frame(
            69,
            struct.pack("<10H", *([1800] * 10)),
            sequence=44,
            sysid=255,
            compid=1,
        )
        self._send_remote(
            b"custom-bus noise" + valid + wrong_system + wrong_component + wrong_length
        )

        _wait_for(self, lambda: self.listener.snapshot()["remote"]["connected"])
        snap = self.listener.snapshot()
        remote = snap["remote"]
        self.assertEqual(remote["sequence"], 41)
        self.assertEqual(remote["sysid"], 255)
        self.assertEqual(remote["compid"], 1)
        self.assertEqual(
            remote["channels"],
            {f"ch{index}": value for index, value in enumerate(values)},
        )
        self.assertEqual(remote["raw_values"][-1], 0x01FF)
        self.assertFalse(snap["flight"]["connected"])
        json.dumps(snap)

    def test_independent_flight_and_remote_freshness(self) -> None:
        self._send_flight(_heartbeat())
        self._send_remote(_channels([1500] * 10 + [0x01FF]))
        _wait_for(
            self,
            lambda: self.listener.snapshot()["flight"]["connected"]
            and self.listener.snapshot()["remote"]["connected"],
        )

        base = time.monotonic()
        with mock.patch(
            "faith.telemetry.time.monotonic", return_value=base + 2.25
        ):
            snap = self.listener.snapshot()
        self.assertTrue(snap["flight"]["connected"])
        self.assertFalse(snap["remote"]["connected"])
        self.assertIsNotNone(snap["flight"]["age_seconds"])
        self.assertIsNotNone(snap["remote"]["age_seconds"])

        with mock.patch(
            "faith.telemetry.time.monotonic", return_value=base + 3.25
        ):
            snap = self.listener.snapshot()
        self.assertFalse(snap["flight"]["connected"])
        self.assertFalse(snap["remote"]["connected"])

    def test_statustext_history_is_capped_at_eight(self) -> None:
        wire = b"".join(
            _statustext(f"message-{index}", sequence=index + 1)
            for index in range(9)
        )
        self._send_flight(wire)
        _wait_for(self, lambda: len(self.listener.snapshot()["messages"]) == 8)
        messages = self.listener.snapshot()["messages"]
        self.assertEqual(messages[0]["text"], "message-8")
        self.assertEqual(
            {message["text"] for message in messages},
            {f"message-{index}" for index in range(1, 9)},
        )


class TelemetryLifecycleTests(unittest.TestCase):
    def test_never_started_snapshot_is_empty_and_json_serializable(self) -> None:
        listener = TelemetryListener()
        snap = listener.snapshot()
        self.assertEqual(
            snap,
            {
                "flight": {"connected": False, "age_seconds": None},
                "remote": {
                    "connected": False,
                    "age_seconds": None,
                    "channels": {},
                },
                "messages": [],
                "errors": [],
            },
        )
        json.dumps(snap)
        listener.close()

    def test_bind_failure_is_reported_without_raising(self) -> None:
        blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(blocker.close)
        blocker.bind(("127.0.0.1", 0))
        occupied_port = blocker.getsockname()[1]
        listener = TelemetryListener(
            host="127.0.0.1",
            flight_port=occupied_port,
            remote_port=_unused_udp_port(),
        )
        self.addCleanup(listener.close)

        listener.start()  # Must not raise into a web request/startup path.
        snap = listener.snapshot()
        self.assertEqual(len(snap["errors"]), 1)
        self.assertIn("flight UDP bind", snap["errors"][0])
        self.assertIn(str(occupied_port), snap["errors"][0])
        self.assertFalse(snap["flight"]["connected"])
        self.assertFalse(snap["remote"]["connected"])
        json.dumps(snap)
        listener.close()
        listener.close()


if __name__ == "__main__":
    unittest.main()
