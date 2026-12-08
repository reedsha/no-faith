"""Host-side recording state tests with a controlled fake ffmpeg process."""

from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from faith.recording import LocalRecordingError, LocalStreamRecorder


class _FakeFfmpegProcess:
    """Fake process that creates real output only when asked to stop."""

    def __init__(self, cmd: list[str], **kwargs: object) -> None:
        self.cmd = cmd
        self.kwargs = kwargs
        self.returncode: int | None = None
        self._done = threading.Event()
        self._output = Path(cmd[-1])

    def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
        self._done.wait(timeout)
        return b"", b""

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, sig: int) -> None:
        self._output.write_bytes(b"real-fake-matroska-test-data")
        self.returncode = 255  # ffmpeg's normal SIGINT exit on this route
        self._done.set()

    def terminate(self) -> None:
        self.returncode = -15
        self._done.set()

    def kill(self) -> None:
        self.returncode = -9
        self._done.set()

    def wait(self, timeout: float | None = None) -> int:
        self._done.wait(timeout)
        assert self.returncode is not None
        return self.returncode


class _FakeUdpRtspSession:
    """Fake UDP RTSP session returning a temporary SDP file and tracking close."""

    def __init__(self, rtsp_url: str, client_port: int = 50000, timeout: float = 4.0) -> None:
        self.rtsp_url = rtsp_url
        self.client_port = client_port
        self.timeout = timeout
        self.closed = False
        self.sdp_path = Path(tempfile.gettempdir()) / "fake_faith_test.sdp"

    def start(self) -> Path:
        self.sdp_path.write_text("v=0\nc=IN IP4 0.0.0.0\nm=video 50000 RTP/AVP 96\n", encoding="utf-8")
        return self.sdp_path

    def close(self) -> None:
        self.closed = True
        self.sdp_path.unlink(missing_ok=True)


class LocalStreamRecorderTests(unittest.TestCase):
    def test_real_file_lifecycle_and_udp_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder = LocalStreamRecorder(
                "rtsp://172.50.10.1:554/live", Path(tmpdir)
            )
            fake_session = _FakeUdpRtspSession("rtsp://172.50.10.1:554/live")
            with (
                mock.patch("faith.recording.shutil.which", return_value="/usr/bin/ffmpeg"),
                mock.patch("faith.recording.UdpRtspSession", return_value=fake_session),
                mock.patch("faith.recording.subprocess.Popen", side_effect=_FakeFfmpegProcess) as popen,
            ):
                started = recorder.start()
                self.assertTrue(started["active"])
                self.assertEqual(started["state"], "recording")
                with self.assertRaises(LocalRecordingError):
                    recorder.start()

                command = popen.call_args.args[0]
                self.assertEqual(command[0], "ffmpeg")
                self.assertIn("-nostdin", command)
                self.assertIn("-y", command)
                self.assertIn("file,udp,rtp", command)
                self.assertIn(str(fake_session.sdp_path), command)
                self.assertIn("copy", command)
                self.assertNotIn("tcp", command)
                self.assertEqual(command[-1], str(Path(tmpdir) / started["filename"]))

                stopped = recorder.stop()
                self.assertEqual(stopped["state"], "ready")
                self.assertFalse(stopped["active"])
                self.assertTrue(fake_session.closed)
                self.assertFalse(fake_session.sdp_path.exists())
                self.assertGreater(stopped["size_bytes"], 0)
                self.assertEqual(
                    recorder.download_path().read_bytes(),
                    b"real-fake-matroska-test-data",
                )
            recorder.close()

    def test_rtsp_connection_refused_has_staged_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder = LocalStreamRecorder("rtsp://127.0.0.1:554/live", Path(tmpdir))
            failing_session = mock.Mock()
            failing_session.start.side_effect = ConnectionRefusedError("refused")
            with (
                mock.patch("faith.recording.shutil.which", return_value="/usr/bin/ffmpeg"),
                mock.patch("faith.recording.UdpRtspSession", return_value=failing_session),
            ):
                with self.assertRaises(LocalRecordingError) as raised:
                    recorder.start()
            self.assertEqual(raised.exception.code, "recording_rtsp_refused")
            self.assertIn("554", raised.exception.hint or "")

    def test_missing_ffmpeg_is_an_honest_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder = LocalStreamRecorder("rtsp://127.0.0.1/live", Path(tmpdir))
            with mock.patch("faith.recording.shutil.which", return_value=None):
                with self.assertRaisesRegex(LocalRecordingError, "ffmpeg is not installed"):
                    recorder.start()
            self.assertEqual(recorder.snapshot()["state"], "idle")
            self.assertIsNone(recorder.snapshot()["error"])
            with self.assertRaises(LocalRecordingError):
                recorder.download_path()

    def test_unwritable_host_folder_has_storage_specific_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder = LocalStreamRecorder("rtsp://127.0.0.1/live", Path(tmpdir))
            with (
                mock.patch("faith.recording.shutil.which", return_value="/usr/bin/ffmpeg"),
                mock.patch("faith.recording.Path.mkdir", side_effect=PermissionError("denied")),
            ):
                with self.assertRaises(LocalRecordingError) as raised:
                    recorder.start()
            self.assertEqual(raised.exception.code, "recording_storage_unavailable")
            self.assertIn("permissions", raised.exception.hint)
            self.assertIn("No drone command", raised.exception.hint)


if __name__ == "__main__":
    unittest.main()
