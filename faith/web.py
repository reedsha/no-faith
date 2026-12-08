"""Offline web dashboard and JSON/MJPEG relay for the Faith Mini."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import posixpath
import shutil
import socket
import threading
import time
from typing import TYPE_CHECKING, Any
import urllib.error
import urllib.parse

from .ambarella import AmbarellaClient, AmbarellaError, MockAmbarellaClient
from .media import (
    CherokeeMediaClient,
    MockMediaClient,
    sanitize_remote_path,
)
from .recording import LocalRecordingError, LocalStreamRecorder
from .stream import RTSPStreamer
from .telemetry import TelemetryListener

if TYPE_CHECKING:
    from . import DroneConfig


_STATIC_ROOT = Path(__file__).resolve().parent / "static"
_INDEX_HTML = (_STATIC_ROOT / "index.html").read_bytes()
_STATIC_ASSETS = {
    "/assets/dashboard.css": (
        (_STATIC_ROOT / "dashboard.css").read_bytes(),
        "text/css; charset=utf-8",
    ),
    "/assets/dashboard.js": (
        (_STATIC_ROOT / "dashboard.js").read_bytes(),
        "text/javascript; charset=utf-8",
    ),
    "/assets/manifest.webmanifest": (
        (_STATIC_ROOT / "manifest.webmanifest").read_bytes(),
        "application/manifest+json; charset=utf-8",
    ),
}
_DEFAULT_RECORDING_DIR = Path(__file__).resolve().parent.parent / "downloads" / "recordings"


class FaithWebServer(ThreadingHTTPServer):
    """Threaded offline HTTP dashboard for camera, media, and live telemetry."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        drone_config: DroneConfig,
        ambarella: AmbarellaClient | MockAmbarellaClient,
        media: CherokeeMediaClient | MockMediaClient,
        telemetry: TelemetryListener,
        recorder: LocalStreamRecorder,
        mock: bool = False,
        verbose: bool = False,
    ) -> None:
        self.drone_config = drone_config
        self.ambarella = ambarella
        self.media = media
        self.telemetry = telemetry
        self.recorder = recorder
        self.mock = mock
        self.verbose = verbose
        self.stop_event = threading.Event()
        self._streams_lock = threading.Lock()
        self._active_streams: list[tuple[threading.Event, threading.Event]] = []
        self.sd_recording = False
        super().__init__(server_address, _FaithRequestHandler)

    def register_stream(self) -> tuple[threading.Event, threading.Event]:
        """Register an active MJPEG preview so recording can stop it cleanly."""
        pair = (threading.Event(), threading.Event())
        with self._streams_lock:
            self._active_streams.append(pair)
        return pair

    def unregister_stream(self, pair: tuple[threading.Event, threading.Event]) -> None:
        """Mark an active MJPEG preview as cleaned up and remove it."""
        _, done = pair
        done.set()
        with self._streams_lock:
            if pair in self._active_streams:
                self._active_streams.remove(pair)

    def stop_active_streams(self, timeout: float = 3.0) -> None:
        """Signal active MJPEG previews to stop and wait for UDP port release."""
        with self._streams_lock:
            streams = list(self._active_streams)
        for stop, _ in streams:
            stop.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for _, done in streams:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done.wait(timeout=remaining)

    @property
    def capabilities(self) -> dict[str, bool]:
        """Features intentionally exposed by this build, not guessed by the browser."""
        capture = self.mock or self.drone_config.sd_capture_verified
        return {
            "live_video": True,
            "media": True,
            "telemetry": self.drone_config.telemetry_enabled,
            "local_recording": not self.mock,
            "sd_photo": capture,
            "sd_recording": capture,
            "settings_write": self.mock or self.drone_config.settings_write_verified,
        }

    def shutdown(self) -> None:
        """Signal streaming handlers to stop before shutting down server loop."""
        self.stop_event.set()
        self.stop_active_streams(timeout=1.0)
        super().shutdown()

    def server_close(self) -> None:
        """Close device sessions, listeners, and active local recordings."""
        self.stop_event.set()
        self.stop_active_streams(timeout=1.0)
        self.recorder.close()
        self.telemetry.close()
        try:
            self.ambarella.close()
        except Exception:
            pass
        super().server_close()


class _FaithRequestHandler(BaseHTTPRequestHandler):
    """HTTP request dispatcher for FaithWebServer."""

    server: FaithWebServer

    def log_message(self, format: str, *args: Any) -> None:
        if self.server.verbose:
            super().log_message(format, *args)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        body: bytes,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", raw)

    def _send_error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        hint: str | None = None,
        stage: str | None = None,
        detail: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Return a consistent, human-first error without overstating the cause."""
        payload: dict[str, Any] = {"ok": False, "error": message, "error_code": code}
        if hint:
            payload["hint"] = hint
        if stage:
            payload["stage"] = stage
        if detail:
            payload["detail"] = detail
        if extra:
            payload.update(extra)
        self._send_json(status, payload)

    def _send_ambarella_error(
        self,
        exc: AmbarellaError,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self._send_error(
            502,
            getattr(exc, "code", "camera_error"),
            str(exc),
            hint=getattr(exc, "hint", None),
            stage="camera_control",
            extra=extra,
        )

    def _send_media_error(self, exc: Exception) -> None:
        """Translate HTTP/filesystem failures into media-specific explanations."""
        if isinstance(exc, ValueError):
            self._send_error(
                400,
                "invalid_media_path",
                str(exc),
                hint="Choose a file or folder from the media browser. Parent-directory traversal and external URLs are blocked for safety.",
                stage="media",
            )
            return
        if isinstance(exc, FileNotFoundError):
            self._send_error(
                404,
                "media_not_found",
                "The requested file or folder is not available on the drone.",
                hint="Reload the parent folder and try again. For /SD/, check that a microSD card is inserted; this response alone does not prove why the path is missing.",
                stage="media",
            )
            return
        if isinstance(exc, urllib.error.HTTPError):
            if exc.code == 404:
                self._send_media_error(FileNotFoundError(str(exc)))
                return
            self._send_error(
                502,
                "media_http_error",
                f"The drone media server returned HTTP {exc.code} ({exc.reason}).",
                hint="Retry the folder or download. If this continues, check the remote media relay and drone web service.",
                stage="media",
            )
            return

        reason = getattr(exc, "reason", exc)
        reason_text = str(reason).lower()
        if isinstance(reason, ConnectionRefusedError) or "connection refused" in reason_text:
            code = "media_connection_refused"
            message = "The media connection was refused before any files could be read."
        elif isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in reason_text:
            code = "media_response_timeout"
            message = "The drone media server did not respond in time."
        else:
            code = "media_unreachable"
            message = "The drone media server could not be reached."
        self._send_error(
            502,
            code,
            message,
            hint="Check the drone/remote link and the TCP port 80 relay in go.sh. This is separate from the app web server and does not identify which bridge component is offline.",
            stage="media",
            detail=str(exc),
        )

    def _try_optional(
        self,
        func: Any,
        warnings: list[dict[str, Any]],
        stage: str,
    ) -> Any:
        try:
            return func()
        except AmbarellaError as exc:
            warning: dict[str, Any] = {
                "stage": stage,
                "error": str(exc),
                "error_code": getattr(exc, "code", "camera_error"),
            }
            hint = getattr(exc, "hint", None)
            if hint:
                warning["hint"] = hint
            warnings.append(warning)
            return None

    @staticmethod
    def _space_value(response: dict[str, Any] | None, key: str) -> int | None:
        if not isinstance(response, dict):
            return None
        value = response.get(key, response.get("param") if key in ("free", "total") else None)
        if isinstance(value, bool):
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return max(0, number)

    def _handle_status(self) -> None:
        cfg = self.server.drone_config
        try:
            self.server.ambarella.ensure_session()
        except AmbarellaError as exc:
            self._send_ambarella_error(
                exc,
                extra={
                    "mock": self.server.mock,
                    "drone_ip": cfg.host,
                    "rtsp_url": cfg.rtsp_url,
                    "capabilities": self.server.capabilities,
                },
            )
            return

        # Only these requests are verified on the live Faith Mini. Do not probe
        # msg_id 3/11/13: this firmware times out and drops the control session.
        warnings: list[dict[str, Any]] = []
        free_response = self._try_optional(
            lambda: self.server.ambarella.get_space("free"), warnings, "microsd_free_space"
        )
        total_response = self._try_optional(
            lambda: self.server.ambarella.get_space("total"), warnings, "microsd_total_space"
        )
        resolution_response = self._try_optional(
            lambda: self.server.ambarella.get_setting("video_resolution"),
            warnings,
            "video_resolution",
        )
        free_kb = self._space_value(free_response, "free")
        total_kb = self._space_value(total_response, "total")
        if total_kb is None and isinstance(free_response, dict):
            total_kb = self._space_value(free_response, "total")
        if free_kb is None and isinstance(total_response, dict):
            free_kb = self._space_value(total_response, "free")
        resolution = (
            resolution_response.get("param")
            if isinstance(resolution_response, dict)
            and isinstance(resolution_response.get("param"), str)
            else None
        )
        card_type = None
        card_speed = None
        source = free_response or total_response
        if isinstance(source, dict):
            card_type = source.get("type") if isinstance(source.get("type"), str) else None
            card_speed = source.get("speed") if isinstance(source.get("speed"), str) else None

        self._send_json(
            200,
            {
                "ok": True,
                "mock": self.server.mock,
                "drone_ip": cfg.host,
                "rtsp_url": cfg.rtsp_url,
                "token": self.server.ambarella.token,
                "camera": {"video_resolution": resolution},
                "storage": {
                    "present": total_kb is not None and total_kb > 0,
                    "free_kb": free_kb,
                    "total_kb": total_kb,
                    "type": card_type,
                    "speed": card_speed,
                },
                "capabilities": self.server.capabilities,
                "warnings": warnings,
            },
        )

    def _handle_telemetry(self) -> None:
        payload = self.server.telemetry.snapshot()
        enabled = self.server.capabilities["telemetry"]
        flight = payload.get("flight", {})
        remote = payload.get("remote", {})
        errors = payload.get("errors", [])
        flight_live = bool(flight.get("connected"))
        remote_live = bool(remote.get("connected"))
        if not enabled:
            status = "disabled"
            message = "Read-only flight telemetry is disabled."
            hint = None
        elif self.server.mock:
            status = "demo"
            message = "Demo mode does not simulate flight or remote telemetry."
            hint = "Start without --mock to listen for real UDP packets."
        elif errors:
            status = "listener_error"
            message = "At least one telemetry UDP listener could not start or continue."
            hint = "Check whether another program is already using UDP 14550 or 14551 on this computer. Camera and media functions are independent; the listener detail is shown below."
        elif flight_live and remote_live:
            status = "live"
            message = "Both drone and physical remote packets are arriving."
            hint = None
        elif flight_live or remote_live:
            status = "partial"
            if flight_live:
                message = "Drone packets are arriving, but no recent physical remote channels are seen."
                hint = "Check the remote mainboard /dev/ttyS2 path and tty_bridge's UDP 14551 tee. The drone heartbeat itself is live."
            else:
                message = "Physical remote channels are arriving, but no recent drone heartbeat is seen."
                hint = "Check drone power and the drone-to-remote/UDP 14550 return path. The physical remote channels themselves are live."
        elif flight.get("age_seconds") is not None or remote.get("age_seconds") is not None:
            status = "stale"
            message = "Telemetry was received earlier, but packets have stopped arriving recently."
            hint = "Check tty_bridge and the drone/remote power or radio link. Ages below show the last actual packets; no replacement values are generated."
        else:
            status = "waiting"
            message = "No flight or physical remote packets have been received since this app started."
            hint = "Check that tty_bridge is running on the remote and teeing data to this computer on UDP 14550 and 14551. This does not prove that the camera link has failed."
        payload.update(
            {
                "ok": True,
                "enabled": enabled,
                "mock": self.server.mock,
                "telemetry_status": status,
                "message": message,
                "hint": hint,
            }
        )
        self._send_json(200, payload)

    def _handle_stream_health(self) -> None:
        if self.server.mock:
            self._send_json(200, {"ok": True, "available": True, "mock": True})
            return
        if not shutil.which("ffmpeg"):
            self._send_json(
                200,
                {
                    "ok": True,
                    "available": False,
                    "error": "Video preview needs ffmpeg, but ffmpeg is not installed on this computer.",
                    "error_code": "ffmpeg_missing",
                    "hint": "Install ffmpeg on the computer running Faith App. This is a host requirement, not a drone or microSD failure.",
                    "stage": "video",
                },
            )
            return
        cfg = self.server.drone_config
        try:
            with socket.create_connection((cfg.host, cfg.rtsp_port), timeout=1.5):
                pass
        except OSError as exc:
            refused = isinstance(exc, ConnectionRefusedError)
            payload = {
                "ok": True,
                "available": False,
                "error": (
                    "The RTSP video connection was refused before streaming could start."
                    if refused
                    else "The drone video service could not be reached through the remote bridge."
                ),
                "error_code": "video_connection_refused" if refused else "video_unreachable",
                "hint": "Check the drone/remote link, the TCP 554 relay in go.sh, and then the UDP 50000 video relay. This check does not claim which component is offline.",
                "stage": "video",
                "detail": str(exc),
            }
            self._send_json(200, payload)
            return
        self._send_json(
            200,
            {
                "ok": True,
                "available": True,
                "transport": "RTSP with UDP RTP",
                "note": "The RTSP port accepted a connection. UDP frame delivery is confirmed only when preview frames arrive.",
            },
        )

    def _handle_media_list(self, query: dict[str, list[str]]) -> None:
        raw_path = query.get("path", ["/SD/"])[0]
        try:
            clean = sanitize_remote_path(raw_path)
            if not clean.endswith("/"):
                clean += "/"
            entries = self.server.media.list_dir(clean)
        except (ValueError, FileNotFoundError, urllib.error.URLError, OSError) as exc:
            self._send_media_error(exc)
            return

        self._send_json(
            200,
            {"ok": True, "path": clean, "entries": [entry.to_dict() for entry in entries]},
        )

    @staticmethod
    def _safe_download_name(path: str) -> str:
        name = posixpath.basename(path).replace('"', "").replace("\r", "").replace("\n", "")
        return name.encode("ascii", "replace").decode("ascii") or "faith-media"

    def _handle_media_file(self, query: dict[str, list[str]], inline: bool) -> None:
        raw_path = query.get("path", [""])[0]
        if not raw_path:
            self._send_error(
                400,
                "missing_media_path",
                "No drone file path was provided.",
                hint="Choose a file from the media browser rather than opening the download API directly.",
                stage="media",
            )
            return
        try:
            clean = sanitize_remote_path(raw_path)
            if clean.endswith("/"):
                raise ValueError(f"Cannot download directory path: {raw_path!r}")
        except ValueError as exc:
            self._send_media_error(exc)
            return

        disposition = "inline" if inline else "attachment"
        filename = self._safe_download_name(clean)
        headers = {"Content-Disposition": f'{disposition}; filename="{filename}"'}
        try:
            if isinstance(self.server.media, MockMediaClient):
                data, content_type = self.server.media.fetch_file(clean)
                self._send_bytes(200, content_type, data, extra_headers=headers)
                return

            response = self.server.media.open_file(
                clean, range_header=self.headers.get("Range") if inline else None
            )
        except (ValueError, FileNotFoundError, urllib.error.URLError, OSError) as exc:
            self._send_media_error(exc)
            return

        with response:
            content_type = response.headers.get("Content-Type") or (
                mimetypes.guess_type(clean)[0] or "application/octet-stream"
            )
            content_type = content_type.replace("\r", "").replace("\n", "")
            self.send_response(getattr(response, "status", 200))
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in headers.items():
                self.send_header(key, value)
            for key in ("Content-Length", "Content-Range", "Accept-Ranges"):
                value = response.headers.get(key)
                if value:
                    self.send_header(key, value)
            self.end_headers()
            try:
                shutil.copyfileobj(response, self.wfile, length=65536)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _handle_mjpeg_stream(self) -> None:
        if not self.server.mock and not shutil.which("ffmpeg"):
            self._send_error(
                503,
                "ffmpeg_missing",
                "Video preview needs ffmpeg, but ffmpeg is not installed on this computer.",
                hint="Install ffmpeg on the computer running Faith App. No drone command was sent.",
                stage="video",
            )
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.end_headers()

        stream_pair = self.server.register_stream()
        stream_stop, _ = stream_pair
        try:
            if self.server.mock:
                frame_num = 0
                while not self.server.stop_event.is_set() and not stream_stop.is_set():
                    jpeg = RTSPStreamer.generate_demo_jpeg(frame_num)
                    self._write_mjpeg_part(jpeg)
                    frame_num += 1
                    if self.server.stop_event.wait(0.2) or stream_stop.is_set():
                        break
            else:
                for jpeg in RTSPStreamer.iter_mjpeg_frames(
                    self.server.drone_config.rtsp_url,
                    stop_event=stream_stop,
                ):
                    if self.server.stop_event.is_set() or stream_stop.is_set():
                        break
                    self._write_mjpeg_part(jpeg)
        except (BrokenPipeError, ConnectionResetError, OSError, RuntimeError):
            pass
        finally:
            self.server.unregister_stream(stream_pair)

    def _write_mjpeg_part(self, jpeg: bytes) -> None:
        header = (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
        )
        self.wfile.write(header + jpeg + b"\r\n")
        self.wfile.flush()

    def _handle_local_record_download(self) -> None:
        try:
            path = self.server.recorder.download_path()
        except LocalRecordingError as exc:
            self._send_error(
                409,
                getattr(exc, "code", "recording_error"),
                str(exc),
                hint=getattr(exc, "hint", None),
                stage="host_recording",
            )
            return
        handle = None
        try:
            handle = path.open("rb")
            size = path.stat().st_size
        except OSError as exc:
            if handle is not None:
                handle.close()
            self._send_error(
                409,
                "recording_read_failed",
                "The completed recording could not be read from the host computer.",
                hint="Check that downloads/recordings is accessible and try the download again.",
                stage="host_recording",
                detail=str(exc),
            )
            return
        with handle:
            self.send_response(200)
            self.send_header("Content-Type", "video/x-matroska")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Disposition", f'attachment; filename="{self._safe_download_name(path.name)}"'
            )
            self.end_headers()
            try:
                shutil.copyfileobj(handle, self.wfile, length=65536)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _read_json_body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length <= 0 or length > 16384:
            raise ValueError("Expected a small JSON request body")
        try:
            payload = json.loads(self.rfile.read(length))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid JSON request body") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        return payload

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/":
            self._send_bytes(200, "text/html; charset=utf-8", _INDEX_HTML)
        elif parsed.path in _STATIC_ASSETS:
            body, content_type = _STATIC_ASSETS[parsed.path]
            self._send_bytes(200, content_type, body)
        elif parsed.path == "/api/status":
            self._handle_status()
        elif parsed.path == "/api/telemetry":
            self._handle_telemetry()
        elif parsed.path == "/api/stream/health":
            self._handle_stream_health()
        elif parsed.path == "/api/settings":
            try:
                settings = self.server.ambarella.get_setting("video_resolution")
            except AmbarellaError as exc:
                self._send_ambarella_error(exc, extra={"stage": "video_resolution"})
                return
            self._send_json(200, {"ok": True, "settings": {"video_resolution": settings.get("param")}})
        elif parsed.path == "/api/media":
            self._handle_media_list(query)
        elif parsed.path == "/api/media/download":
            self._handle_media_file(query, inline=False)
        elif parsed.path == "/api/media/content":
            self._handle_media_file(query, inline=True)
        elif parsed.path == "/api/local-record/status":
            self._send_json(200, {"ok": True, "recording": self.server.recorder.snapshot()})
        elif parsed.path == "/api/local-record/download":
            self._handle_local_record_download()
        elif parsed.path == "/stream.mjpeg":
            self._handle_mjpeg_stream()
        else:
            self._send_error(
                404,
                "api_not_found",
                "This Faith App API function does not exist.",
                hint="Use the app interface or the documented API routes; no drone command was sent.",
                stage="app_server",
            )

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        capabilities = self.server.capabilities

        if parsed.path in ("/api/local-record/start", "/api/local-record/stop"):
            if not capabilities["local_recording"]:
                self._send_error(
                    409,
                    "recording_disabled_demo",
                    "Host recording is disabled in demo mode so no pretend video file is created.",
                    hint="Restart Faith App without --mock to record the real drone stream on this computer.",
                    stage="host_recording",
                )
                return
            try:
                if parsed.path.endswith("/start"):
                    self.server.stop_active_streams(timeout=3.0)
                    result = self.server.recorder.start()
                else:
                    result = self.server.recorder.stop()
            except LocalRecordingError as exc:
                self._send_error(
                    409,
                    getattr(exc, "code", "recording_error"),
                    str(exc),
                    hint=getattr(exc, "hint", None),
                    stage="host_recording",
                )
                return
            self._send_json(200, {"ok": True, "recording": result})
            return

        if parsed.path == "/api/settings":
            if not capabilities["settings_write"]:
                self._send_error(
                    403,
                    "settings_write_unverified",
                    "Camera setting changes are disabled because they have not been verified on this drone.",
                    hint="Read the current video resolution instead. Follow docs/APP_CAPABILITIES.md after a successful live setting test before enabling writes.",
                    stage="camera_settings",
                )
                return
            try:
                body = self._read_json_body()
                key = body.get("key")
                value = body.get("value")
                if key not in ("video_resolution", "video_quality", "photo_size"):
                    raise ValueError("Unsupported camera setting")
                if not isinstance(value, str) or not value or len(value) > 64:
                    raise ValueError("Setting value must be a non-empty string of at most 64 characters")
                result = self.server.ambarella.set_setting(key, value)
            except ValueError as exc:
                self._send_error(
                    400,
                    "invalid_settings_request",
                    str(exc),
                    hint="Send one supported setting key and a non-empty value of at most 64 characters. No unsupported key is forwarded to the drone.",
                    stage="camera_settings",
                )
                return
            except AmbarellaError as exc:
                self._send_ambarella_error(exc, extra={"stage": "camera_settings"})
                return
            self._send_json(200, {"ok": True, "result": result})
            return

        action_map = {
            "/api/photo": (self.server.ambarella.take_photo, "sd_photo"),
            "/api/record/start": (self.server.ambarella.start_recording, "sd_recording"),
            "/api/record/stop": (self.server.ambarella.stop_recording, "sd_recording"),
        }
        action_entry = action_map.get(parsed.path)
        if action_entry is None:
            self._send_error(
                404,
                "api_not_found",
                "This Faith App action does not exist.",
                hint="Use the controls shown in the app; no drone command was sent.",
                stage="app_server",
            )
            return
        action, capability = action_entry
        if not capabilities[capability]:
            self._send_error(
                403,
                "sd_capture_unverified",
                "MicroSD photo/video capture is disabled until it is verified on this drone.",
                hint="Insert a microSD card for the coordinated live test. No capture command was sent; see docs/APP_CAPABILITIES.md for the enablement procedure.",
                stage="microsd_capture",
            )
            return

        try:
            result = action()
        except AmbarellaError as exc:
            self._send_ambarella_error(exc, extra={"stage": "microsd_capture"})
            return

        if parsed.path == "/api/record/start":
            self.server.sd_recording = True
        elif parsed.path == "/api/record/stop":
            self.server.sd_recording = False
        if (
            parsed.path == "/api/photo"
            and isinstance(self.server.media, MockMediaClient)
            and isinstance(result, dict)
            and isinstance(result.get("param"), str)
        ):
            self.server.media.add_demo_photo(posixpath.basename(result["param"]))

        self._send_json(200, {"ok": True, "result": result, "recording": self.server.sd_recording})


def create_web_server(
    config: DroneConfig,
    bind_host: str = "127.0.0.1",
    bind_port: int = 8090,
    mock: bool = False,
    verbose: bool = False,
    recording_dir: Path | None = None,
) -> FaithWebServer:
    """Create a configured FaithWebServer wired to live or explicitly demo clients."""
    if mock:
        ambarella: AmbarellaClient | MockAmbarellaClient = MockAmbarellaClient(
            host=config.host, port=config.control_port, timeout=config.timeout
        )
        media: CherokeeMediaClient | MockMediaClient = MockMediaClient(
            host=config.host, port=config.http_port, timeout=config.timeout
        )
    else:
        ambarella = AmbarellaClient(
            host=config.host, port=config.control_port, timeout=config.timeout
        )
        media = CherokeeMediaClient(
            host=config.host, port=config.http_port, timeout=config.timeout
        )

    telemetry = TelemetryListener(
        host=config.telemetry_host,
        flight_port=config.flight_telemetry_port,
        remote_port=config.remote_telemetry_port,
    )
    if not mock and config.telemetry_enabled:
        telemetry.start()
    recorder = LocalStreamRecorder(config.rtsp_url, recording_dir or _DEFAULT_RECORDING_DIR)
    return FaithWebServer(
        (bind_host, bind_port),
        drone_config=config,
        ambarella=ambarella,
        media=media,
        telemetry=telemetry,
        recorder=recorder,
        mock=mock,
        verbose=verbose,
    )
