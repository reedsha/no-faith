"""Focused API tests for clear, staged error responses and partial status."""

from __future__ import annotations

import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from faith import AmbarellaError, DroneConfig, create_web_server


def _closed_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _request(base: str, path: str, method: str = "GET") -> tuple[int, dict]:
    request = urllib.request.Request(base + path, method=method)
    try:
        with urllib.request.urlopen(request, timeout=3.0) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


class _WebFixture:
    def __init__(self, config: DroneConfig, mock_mode: bool = False) -> None:
        self.server = create_web_server(
            config,
            bind_host="127.0.0.1",
            bind_port=0,
            mock=mock_mode,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)


def _config(**overrides: object) -> DroneConfig:
    values: dict[str, object] = {
        "host": "127.0.0.1",
        "control_port": _closed_tcp_port(),
        "http_port": _closed_tcp_port(),
        "rtsp_port": _closed_tcp_port(),
        "timeout": 0.25,
        "telemetry_enabled": False,
    }
    values.update(overrides)
    return DroneConfig(**values)  # type: ignore[arg-type]


class _TelemetryStub:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def snapshot(self) -> dict:
        return json.loads(json.dumps(self.payload))

    def close(self) -> None:
        return


class _PartialCameraStub:
    token = 1

    def ensure_session(self) -> int:
        return 1

    def get_space(self, kind: str) -> dict:
        if kind == "free":
            raise AmbarellaError(
                "Camera accepted the free-space request but did not answer it.",
                code="camera_response_timeout",
                hint="The other camera values may still be usable.",
            )
        return {"rval": 0, "msg_id": 5, "total": 2048, "free": 1024}

    def get_setting(self, key: str) -> dict:
        return {"rval": 0, "msg_id": 1, "type": key, "param": "2716x1524 25P 16:9"}

    def close(self) -> None:
        return


class WebErrorTests(unittest.TestCase):
    def test_camera_refusal_has_stage_code_and_cautious_bridge_hint(self) -> None:
        fixture = _WebFixture(_config())
        self.addCleanup(fixture.close)
        status, data = _request(fixture.base, "/api/status")
        self.assertEqual(status, 502)
        self.assertEqual(data["error_code"], "camera_control_refused")
        self.assertEqual(data["stage"], "camera_control")
        self.assertIn("refused", data["error"].lower())
        self.assertIn("go.sh/bridge", data["hint"])
        self.assertIn("does not identify which part failed", data["hint"])
        self.assertIn("capabilities", data)

    def test_media_and_video_refusal_are_not_camera_timeouts(self) -> None:
        fixture = _WebFixture(_config())
        self.addCleanup(fixture.close)
        for path in ("/api/media?path=/SD/", "/api/media/content?path=/SD/TEST.JPG"):
            with self.subTest(path=path):
                status, data = _request(fixture.base, path)
                self.assertEqual(status, 502)
                self.assertEqual(data["error_code"], "media_connection_refused")
                self.assertEqual(data["stage"], "media")
                self.assertIn("TCP port 80", data["hint"])
        with mock.patch("faith.web.shutil.which", return_value="/usr/bin/ffmpeg"):
            status, data = _request(fixture.base, "/api/stream/health")
        self.assertEqual(status, 200)
        self.assertFalse(data["available"])
        self.assertEqual(data["error_code"], "video_connection_refused")
        self.assertEqual(data["stage"], "video")
        self.assertIn("UDP 50000", data["hint"])

    def test_missing_ffmpeg_is_a_host_requirement_error(self) -> None:
        fixture = _WebFixture(_config())
        self.addCleanup(fixture.close)
        with mock.patch("faith.web.shutil.which", return_value=None):
            status, health = _request(fixture.base, "/api/stream/health")
            self.assertEqual(status, 200)
            self.assertEqual(health["error_code"], "ffmpeg_missing")
            self.assertIn("host requirement", health["hint"])
            status, stream = _request(fixture.base, "/stream.mjpeg")
            self.assertEqual(status, 503)
            self.assertEqual(stream["error_code"], "ffmpeg_missing")
        with mock.patch("faith.recording.shutil.which", return_value=None):
            status, recording = _request(fixture.base, "/api/local-record/start", "POST")
        self.assertEqual(status, 409)
        self.assertEqual(recording["error_code"], "ffmpeg_missing")
        self.assertEqual(recording["stage"], "host_recording")

    def test_mock_and_missing_resources_explain_the_actual_boundary(self) -> None:
        fixture = _WebFixture(_config(), mock_mode=True)
        self.addCleanup(fixture.close)
        status, missing = _request(fixture.base, "/api/media?path=/SD/MISSING/")
        self.assertEqual(status, 404)
        self.assertEqual(missing["error_code"], "media_not_found")
        self.assertIn("microSD", missing["hint"])

        status, demo = _request(fixture.base, "/api/local-record/start", "POST")
        self.assertEqual(status, 409)
        self.assertEqual(demo["error_code"], "recording_disabled_demo")
        self.assertIn("without --mock", demo["hint"])

        status, not_found = _request(fixture.base, "/api/not-a-real-function")
        self.assertEqual(status, 404)
        self.assertEqual(not_found["error_code"], "api_not_found")
        self.assertEqual(not_found["stage"], "app_server")

    def test_no_completed_recording_and_invalid_path_have_distinct_codes(self) -> None:
        fixture = _WebFixture(_config())
        self.addCleanup(fixture.close)
        status, recording = _request(fixture.base, "/api/local-record/download")
        self.assertEqual(status, 409)
        self.assertEqual(recording["error_code"], "recording_not_ready")
        self.assertIn("Stop & finalize", recording["hint"])

        status, invalid = _request(fixture.base, "/api/media?path=/../etc/passwd")
        self.assertEqual(status, 400)
        self.assertEqual(invalid["error_code"], "invalid_media_path")
        self.assertIn("blocked for safety", invalid["hint"])

    def test_partial_camera_data_is_success_with_structured_warnings(self) -> None:
        fixture = _WebFixture(_config())
        self.addCleanup(fixture.close)
        fixture.server.ambarella.close()
        fixture.server.ambarella = _PartialCameraStub()  # type: ignore[assignment]
        status, data = _request(fixture.base, "/api/status")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["storage"]["present"])
        self.assertEqual(data["storage"]["total_kb"], 2048)
        self.assertEqual(len(data["warnings"]), 1)
        warning = data["warnings"][0]
        self.assertEqual(warning["stage"], "microsd_free_space")
        self.assertEqual(warning["error_code"], "camera_response_timeout")
        self.assertIn("other camera values", warning["hint"])

    def test_telemetry_waiting_partial_stale_and_listener_error(self) -> None:
        fixture = _WebFixture(
            _config(
                telemetry_enabled=True,
                flight_telemetry_port=0,
                remote_telemetry_port=0,
            )
        )
        self.addCleanup(fixture.close)
        fixture.server.telemetry.close()
        empty = {
            "flight": {"connected": False, "age_seconds": None},
            "remote": {"connected": False, "age_seconds": None, "channels": {}},
            "messages": [],
            "errors": [],
        }
        stub = _TelemetryStub(empty)
        fixture.server.telemetry = stub  # type: ignore[assignment]

        cases = [
            ("waiting", empty, "tty_bridge"),
            (
                "partial",
                {
                    **empty,
                    "flight": {"connected": True, "age_seconds": 0.2, "sysid": 7},
                },
                "14551",
            ),
            (
                "stale",
                {**empty, "flight": {"connected": False, "age_seconds": 5.0}},
                "last actual packets",
            ),
            (
                "listener_error",
                {**empty, "errors": ["flight UDP bind failed: address in use"]},
                "another program",
            ),
        ]
        for expected, payload, hint_text in cases:
            with self.subTest(expected=expected):
                stub.payload = payload
                status, data = _request(fixture.base, "/api/telemetry")
                self.assertEqual(status, 200)
                self.assertEqual(data["telemetry_status"], expected)
                self.assertIn(hint_text, data["hint"])


if __name__ == "__main__":
    unittest.main()
