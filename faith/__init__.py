"""Offline, login-free toolkit for the C-Fly Faith Mini camera and media link."""

from dataclasses import dataclass

from .ambarella import AmbarellaClient, AmbarellaError, MockAmbarellaClient
from .media import (
    CherokeeMediaClient,
    MediaEntry,
    MockMediaClient,
    sanitize_remote_path,
)
from .recording import LocalRecordingError, LocalStreamRecorder
from .stream import RTSPStreamer, UdpRtspSession
from .telemetry import TelemetryListener
from .web import FaithWebServer, create_web_server


@dataclass(slots=True)
class DroneConfig:
    """Network endpoints for the C-Fly Faith Mini drone behind the V3s bridge."""

    host: str = "172.50.10.1"
    control_port: int = 7878
    http_port: int = 80
    rtsp_port: int = 554
    rtsp_path: str = "/live"
    timeout: float = 4.0
    telemetry_enabled: bool = True
    telemetry_host: str = "0.0.0.0"
    flight_telemetry_port: int = 14550
    remote_telemetry_port: int = 14551
    # Flip these only after a successful live test, and update APP_CAPABILITIES.md.
    sd_capture_verified: bool = False
    settings_write_verified: bool = False

    @property
    def rtsp_url(self) -> str:
        """Build the RTSP live stream URL."""
        path = self.rtsp_path if self.rtsp_path.startswith("/") else f"/{self.rtsp_path}"
        return f"rtsp://{self.host}:{self.rtsp_port}{path}"


__all__ = [
    "AmbarellaClient",
    "AmbarellaError",
    "CherokeeMediaClient",
    "DroneConfig",
    "FaithWebServer",
    "LocalRecordingError",
    "LocalStreamRecorder",
    "MediaEntry",
    "MockAmbarellaClient",
    "MockMediaClient",
    "RTSPStreamer",
    "TelemetryListener",
    "UdpRtspSession",
    "create_web_server",
    "sanitize_remote_path",
]
