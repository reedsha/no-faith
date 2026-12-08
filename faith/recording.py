"""Host-side RTSP recording with explicit process and file state."""

from __future__ import annotations

from datetime import datetime, timezone
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

from .stream import RTSPStreamer, UdpRtspSession


class LocalRecordingError(RuntimeError):
    """A host-recording failure with a stable API code and cautious next step."""

    def __init__(
        self,
        message: str,
        code: str = "recording_error",
        hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint


class LocalStreamRecorder:
    """Manage one real ffmpeg stream-copy recording at a time."""

    def __init__(self, rtsp_url: str, output_dir: Path) -> None:
        self.rtsp_url = rtsp_url
        self.output_dir = Path(output_dir)
        self._lock = threading.RLock()
        self._process: subprocess.Popen[bytes] | None = None
        self._rtsp_session: UdpRtspSession | None = None
        self._monitor: threading.Thread | None = None
        self._state = "idle"
        self._path: Path | None = None
        self._started_at: float | None = None
        self._ended_at: float | None = None
        self._error: str | None = None
        self._error_code: str | None = None
        self._error_hint: str | None = None
        self._error_detail: str | None = None
        self._stop_requested = False

    def _new_path_locked(self) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        candidate = self.output_dir / f"faith-{stamp}.mkv"
        suffix = 1
        while candidate.exists():
            candidate = self.output_dir / f"faith-{stamp}-{suffix}.mkv"
            suffix += 1
        return candidate

    def start(self) -> dict[str, object]:
        """Start copying the live stream to a new Matroska file."""
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise LocalRecordingError(
                    "A host recording is already running.",
                    "recording_active",
                    "Stop and finalize the current recording before starting another one.",
                )
            if not shutil.which("ffmpeg"):
                raise LocalRecordingError(
                    "Host recording needs ffmpeg, but ffmpeg is not installed on this computer.",
                    "ffmpeg_missing",
                    "Install ffmpeg on the computer running Faith App, then retry. The drone and microSD card are not the cause of this error.",
                )

            try:
                self.output_dir.mkdir(parents=True, exist_ok=True)
                path = self._new_path_locked()
            except OSError as exc:
                raise LocalRecordingError(
                    "The host recording folder cannot be used.",
                    "recording_storage_unavailable",
                    "Check permissions and free space for downloads/recordings on the computer running Faith App. No drone command is involved.",
                ) from exc
            session = UdpRtspSession(self.rtsp_url)
            try:
                sdp_path = session.start()
            except ConnectionRefusedError as exc:
                raise LocalRecordingError(
                    "The drone video port refused the recording connection.",
                    "recording_rtsp_refused",
                    "Check that the drone is on and the V3s TCP 554 relay in go.sh is running.",
                ) from exc
            except (socket.timeout, TimeoutError) as exc:
                raise LocalRecordingError(
                    "The drone video service did not respond in time to start recording.",
                    "recording_rtsp_timeout",
                    "Check the drone/remote Wi-Fi link and retry. Stopping live preview first may also help.",
                ) from exc
            except OSError as exc:
                raise LocalRecordingError(
                    "Could not reach the drone RTSP video service for recording.",
                    "recording_rtsp_unreachable",
                    "Check the drone/remote connection and the V3s TCP 554 relay.",
                ) from exc
            except (RuntimeError, ValueError) as exc:
                raise LocalRecordingError(
                    f"The drone video stream rejected the recording setup: {exc}",
                    "recording_rtsp_protocol_error",
                    "Retry after live preview is stopped so the UDP 50000 stream is free.",
                ) from exc

            cmd = RTSPStreamer.build_sdp_record_ffmpeg_cmd(sdp_path, path)
            # No terminal interaction: the web server stops ffmpeg with SIGINT.
            cmd[1:1] = ["-nostdin", "-y"]
            try:
                process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
            except OSError as exc:
                session.close()
                raise LocalRecordingError(
                    "The host recording could not start because ffmpeg would not launch.",
                    "recording_start_failed",
                    "Check that ffmpeg runs on this computer and that the downloads/recordings folder is writable.",
                ) from exc

            self._process = process
            self._rtsp_session = session
            self._path = path
            self._started_at = time.time()
            self._ended_at = None
            self._error = None
            self._error_code = None
            self._error_hint = None
            self._error_detail = None
            self._stop_requested = False
            self._state = "recording"
            self._monitor = threading.Thread(
                target=self._watch_process,
                args=(process, session),
                name="faith-local-recording",
                daemon=True,
            )
            self._monitor.start()
            return self.snapshot()

    def _watch_process(
        self, process: subprocess.Popen[bytes], session: UdpRtspSession
    ) -> None:
        """Collect ffmpeg's result without allowing its stderr pipe to fill."""
        try:
            _, stderr = process.communicate()
            error_text = stderr.decode("utf-8", errors="replace").strip()
        except OSError as exc:
            error_text = f"Could not collect ffmpeg's result: {exc}"
        finally:
            session.close()
        with self._lock:
            if self._rtsp_session is session:
                self._rtsp_session = None
            if process is not self._process:
                return
            self._ended_at = time.time()
            if process.returncode == 0 or (self._stop_requested and process.returncode in (0, 255)):
                self._state = "ready"
                self._error = None
                self._error_code = None
                self._error_hint = None
                self._error_detail = None
            else:
                self._state = "error"
                self._error = "ffmpeg could not record the drone video stream."
                self._error_code = "recording_ffmpeg_failed"
                self._error_hint = "Check the drone video route, V3s UDP relay, and free host storage, then try again. This is a host/video error, not a microSD command error."
                self._error_detail = error_text[-2000:] or f"ffmpeg exited with code {process.returncode}"
            output_error = None
            try:
                output_missing = self._path is not None and (
                    not self._path.exists() or self._path.stat().st_size == 0
                )
            except OSError as exc:
                output_missing = True
                output_error = f"Could not inspect the recording output: {exc}"
            if output_missing:
                self._state = "error"
                self._error = "Recording finished without producing a usable video file."
                self._error_code = "recording_no_video"
                self._error_hint = "Check that live video works, the UDP 50000 relay is free, and the host recording folder is writable, then retry. No successful recording is being reported."
                self._error_detail = output_error or self._error_detail or "ffmpeg did not create a non-empty output file"

    def stop(self) -> dict[str, object]:
        """Stop ffmpeg cleanly so the Matroska file is finalized."""
        with self._lock:
            process = self._process
            monitor = self._monitor
            if process is None or process.poll() is not None:
                return self.snapshot()
            self._state = "stopping"
            self._stop_requested = True
            try:
                process.send_signal(signal.SIGINT)
            except OSError as exc:
                raise LocalRecordingError(
                    "The host recording process did not accept the stop request.",
                    "recording_stop_failed",
                    "Wait a moment and check the recording status. The output may be incomplete if ffmpeg had already stopped unexpectedly.",
                ) from exc

        if monitor is not None:
            monitor.join(timeout=8.0)
        with self._lock:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2.0)
                self._state = "error"
                self._error = "ffmpeg did not stop cleanly, so the recording may be incomplete."
                self._error_code = "recording_stop_timeout"
                self._error_hint = "Check the host recording process and try a new recording. This file is not offered as a completed download."
                self._error_detail = "ffmpeg required forced termination after the stop timeout"
                self._ended_at = time.time()
            return self.snapshot()

    def close(self) -> None:
        """Stop any active recording during web-server shutdown."""
        try:
            self.stop()
        except LocalRecordingError:
            pass

    def download_path(self) -> Path:
        """Return the completed recording, rejecting active or missing files."""
        with self._lock:
            if self._state != "ready" or self._path is None:
                raise LocalRecordingError(
                    "There is no completed host recording to download.",
                    "recording_not_ready",
                    "Start a host recording, allow video to arrive, then choose Stop & finalize.",
                )
            path = self._path
            try:
                missing = not path.is_file() or path.stat().st_size == 0
            except OSError as exc:
                raise LocalRecordingError(
                    "The completed recording cannot be inspected on the host computer.",
                    "recording_read_failed",
                    "Check host filesystem permissions for downloads/recordings, then retry the download.",
                ) from exc
            if missing:
                raise LocalRecordingError(
                    "The completed recording is missing or empty on the host computer.",
                    "recording_missing",
                    "Check whether downloads/recordings was moved or deleted, then make a new recording.",
                )
            try:
                resolved_dir = self.output_dir.resolve()
                resolved_path = path.resolve()
            except OSError as exc:
                raise LocalRecordingError(
                    "The recording location could not be verified on the host computer.",
                    "recording_read_failed",
                    "Check that downloads/recordings still exists and is accessible.",
                ) from exc
            if resolved_path.parent != resolved_dir:
                raise LocalRecordingError(
                    "The recording path failed the safety check.",
                    "recording_unsafe_path",
                    "Use a new host recording; no file was served.",
                )
            return resolved_path

    def snapshot(self) -> dict[str, object]:
        """Return current process and output-file facts for JSON responses."""
        with self._lock:
            now = time.time()
            started_at = self._started_at
            ended = self._ended_at if self._ended_at is not None else now
            elapsed = max(0.0, ended - started_at) if started_at is not None else 0.0
            size = 0
            filename = None
            if self._path is not None:
                filename = self._path.name
                try:
                    size = self._path.stat().st_size
                except OSError:
                    pass
            active = self._state in ("recording", "stopping")
            return {
                "state": self._state,
                "active": active,
                "filename": filename,
                "size_bytes": size,
                "elapsed_seconds": round(elapsed, 1),
                "started_at": started_at,
                "error": self._error,
                "error_code": self._error_code,
                "hint": self._error_hint,
                "detail": self._error_detail,
                "download_url": "/api/local-record/download" if self._state == "ready" else None,
            }
