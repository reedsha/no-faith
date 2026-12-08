"""RTSP live video relay and recording helpers (via host ffmpeg/ffplay)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import urllib.parse


# Minimal valid 1x1 baseline JPEG used when ffmpeg is absent or unavailable in tests.
_MINIMAL_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010101004800480000"
    "ffdb004300030202030202030303030403030405"
    "0805050404050a070706080c0a0c0c0b0a0b0b0d"
    "0e12100d0e110e0b0b1016101113141515150c0f"
    "171816141812141514ffc0000b08000100010101"
    "1100ffc400140001000000000000000000000000"
    "00000009ffc40014100100000000000000000000"
    "000000000000ffda0008010100003f00d2cf20ffd9"
)
_DEMO_FRAME_CACHE: list[bytes] = []


def _rtsp_transport_args(tcp: bool) -> list[str]:
    return ["-rtsp_transport", "tcp"] if tcp else []


def _recv_rtsp_response(sock: socket.socket) -> str:
    """Read a complete RTSP header block and any declared body."""
    buf = bytearray()
    header_end = -1
    content_length = 0
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
        if header_end == -1:
            idx = buf.find(b"\r\n\r\n")
            if idx != -1:
                header_end = idx + 4
                headers = buf[:idx].decode("utf-8", errors="replace")
                match = re.search(
                    r"(?im)^Content-Length:\s*(\d+)\s*$", headers
                )
                if match:
                    content_length = int(match.group(1))
        if header_end != -1 and len(buf) >= header_end + content_length:
            break
    return bytes(buf).decode("utf-8", errors="replace")


class UdpRtspSession:
    """Manage a pinned-port UDP RTSP session (DESCRIBE/SETUP/PLAY/TEARDOWN) and temp SDP."""

    def __init__(
        self,
        rtsp_url: str,
        client_port: int = 50000,
        timeout: float = 4.0,
    ) -> None:
        self.rtsp_url = rtsp_url
        self.client_port = client_port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._base_url = ""
        self._session_id = ""
        self._cseq = 0
        self.sdp_path: Path | None = None

    def _next_cseq(self) -> int:
        self._cseq += 1
        return self._cseq

    def start(self) -> Path:
        """Open RTSP over TCP, negotiate UDP client_port, start PLAY, and return SDP path."""
        if self.sdp_path is not None:
            return self.sdp_path

        parsed = urllib.parse.urlparse(self.rtsp_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 554
        path = parsed.path or "/live"
        self._base_url = f"rtsp://{host}:{port}{path}"

        sock = socket.create_connection((host, port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self._sock = sock
        try:
            cseq = self._next_cseq()
            sock.sendall(
                f"DESCRIBE {self._base_url} RTSP/1.0\r\n"
                f"CSeq: {cseq}\r\nAccept: application/sdp\r\n\r\n".encode("ascii")
            )
            desc = _recv_rtsp_response(sock)
            if "\r\n\r\n" not in desc:
                raise RuntimeError("RTSP DESCRIBE returned an incomplete response")
            head, sdp_body = desc.split("\r\n\r\n", 1)
            if " 200 " not in head.splitlines()[0] or not sdp_body.strip():
                raise RuntimeError(f"RTSP DESCRIBE failed: {head.splitlines()[0]}")

            sdp_lines = ["v=0", "c=IN IP4 0.0.0.0"]
            for ln in sdp_body.splitlines():
                if ln.startswith(("v=", "c=")):
                    continue
                if ln.startswith("m=video "):
                    ln = re.sub(r"^m=video\s+\d+", f"m=video {self.client_port}", ln)
                sdp_lines.append(ln)

            fd, tmp_name = tempfile.mkstemp(prefix="faith_rtsp_", suffix=".sdp")
            sdp_path = Path(tmp_name)
            self.sdp_path = sdp_path
            with open(fd, "w", encoding="utf-8") as handle:
                handle.write("\r\n".join(sdp_lines) + "\r\n")

            cseq = self._next_cseq()
            sock.sendall(
                f"SETUP {self._base_url}/track1 RTSP/1.0\r\nCSeq: {cseq}\r\n"
                f"Transport: RTP/AVP;unicast;client_port={self.client_port}-{self.client_port + 1}\r\n\r\n".encode(
                    "ascii"
                )
            )
            setup = _recv_rtsp_response(sock)
            match = re.search(r"Session:\s*([^\r\n;]+)", setup)
            if not match:
                raise RuntimeError("RTSP SETUP did not return a session ID")
            self._session_id = match.group(1).strip()

            cseq = self._next_cseq()
            sock.sendall(
                f"PLAY {self._base_url} RTSP/1.0\r\nCSeq: {cseq}\r\n"
                f"Session: {self._session_id}\r\n\r\n".encode("ascii")
            )
            play = _recv_rtsp_response(sock)
            first_line = play.splitlines()[0] if play else ""
            if " 200 " not in first_line:
                raise RuntimeError(f"RTSP PLAY failed: {first_line or 'empty reply'}")
            return sdp_path
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        """Send TEARDOWN if active, close TCP control socket, and remove temp SDP."""
        sock = self._sock
        session_id = self._session_id
        self._sock = None
        self._session_id = ""
        if sock is not None:
            if session_id:
                try:
                    cseq = self._next_cseq()
                    sock.sendall(
                        f"TEARDOWN {self._base_url} RTSP/1.0\r\nCSeq: {cseq}\r\n"
                        f"Session: {session_id}\r\n\r\n".encode("ascii")
                    )
                except OSError:
                    pass
            try:
                sock.close()
            except OSError:
                pass
        sdp_path = self.sdp_path
        self.sdp_path = None
        if sdp_path is not None:
            try:
                sdp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def __enter__(self) -> Path:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.close()


class RTSPStreamer:
    """Build ffmpeg/ffplay commands and extract MJPEG frames from rtsp://.../live."""

    @staticmethod
    def build_ffplay_cmd(rtsp_url: str, tcp: bool = True) -> list[str]:
        """Build a low-latency ffplay viewer command for direct desktop playback."""
        return [
            "ffplay",
            *_rtsp_transport_args(tcp),
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-framedrop",
            "-i",
            rtsp_url,
        ]

    @staticmethod
    def build_mjpeg_ffmpeg_cmd(
        rtsp_url: str,
        fps: int = 12,
        quality: int = 6,
        tcp: bool = True,
    ) -> list[str]:
        """Build an ffmpeg command that transcodes RTSP H.264 to piped MJPEG frames."""
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            *_rtsp_transport_args(tcp),
            "-i",
            rtsp_url,
            "-vf",
            f"fps={max(1, int(fps))}",
            "-q:v",
            str(max(2, min(31, int(quality)))),
            "-f",
            "mjpeg",
            "pipe:1",
        ]

    @staticmethod
    def build_sdp_ffplay_cmd(sdp_path: Path) -> list[str]:
        """Build a low-latency ffplay viewer command reading an active SDP file."""
        return [
            "ffplay",
            "-protocol_whitelist",
            "file,udp,rtp",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-framedrop",
            "-i",
            str(sdp_path),
        ]

    @staticmethod
    def build_sdp_mjpeg_ffmpeg_cmd(
        sdp_path: Path,
        fps: int = 12,
        quality: int = 6,
    ) -> list[str]:
        """Build an ffmpeg MJPEG command reading an active UDP RTP SDP file."""
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file,udp,rtp",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-i",
            str(sdp_path),
            "-vf",
            f"fps={max(1, int(fps))}",
            "-q:v",
            str(max(2, min(31, int(quality)))),
            "-f",
            "mjpeg",
            "pipe:1",
        ]

    @staticmethod
    def build_record_ffmpeg_cmd(
        rtsp_url: str,
        output_path: Path,
        tcp: bool = True,
    ) -> list[str]:
        """Build a lossless stream-copy ffmpeg recording command."""
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            *_rtsp_transport_args(tcp),
            "-i",
            rtsp_url,
            "-c:v",
            "copy",
            str(output_path),
        ]

    @staticmethod
    def build_sdp_record_ffmpeg_cmd(sdp_path: Path, output_path: Path) -> list[str]:
        """Build a lossless stream-copy ffmpeg recording command from an SDP file."""
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-protocol_whitelist",
            "file,udp,rtp",
            "-fflags",
            "+genpts",
            "-i",
            str(sdp_path),
            "-c:v",
            "copy",
            str(output_path),
        ]

    @classmethod
    def _iter_ffmpeg_mjpeg(
        cls,
        cmd: list[str],
        stop_event: threading.Event | None = None,
    ) -> Iterator[bytes]:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        done_event = threading.Event()
        if stop_event is not None:
            def _watch_stop() -> None:
                while not done_event.is_set():
                    if stop_event.wait(0.05):
                        if proc.poll() is None:
                            proc.terminate()
                        break

            threading.Thread(
                target=_watch_stop,
                name="faith-mjpeg-stop",
                daemon=True,
            ).start()
        buf = bytearray()
        try:
            assert proc.stdout is not None
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                chunk = proc.stdout.read(16384)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi == -1:
                        if len(buf) > 2:
                            del buf[:-2]
                        break
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(b"\xff\xd9", 2)
                    if eoi == -1:
                        break
                    frame = bytes(buf[: eoi + 2])
                    del buf[: eoi + 2]
                    yield frame
        finally:
            done_event.set()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            if proc.stdout is not None:
                proc.stdout.close()

    @classmethod
    def _iter_udp_rtsp_mjpeg(
        cls,
        rtsp_url: str,
        fps: int = 12,
        quality: int = 6,
        client_port: int = 50000,
        stop_event: threading.Event | None = None,
    ) -> Iterator[bytes]:
        """Fallback for UDP-only RTSP servers (e.g. Ambarella via V3s socat)."""
        try:
            with UdpRtspSession(rtsp_url, client_port=client_port) as sdp_path:
                cmd = cls.build_sdp_mjpeg_ffmpeg_cmd(sdp_path, fps=fps, quality=quality)
                yield from cls._iter_ffmpeg_mjpeg(cmd, stop_event=stop_event)
        except (OSError, RuntimeError):
            return

    @classmethod
    def iter_mjpeg_frames(
        cls,
        rtsp_url: str,
        fps: int = 12,
        quality: int = 6,
        tcp: bool = True,
        stop_event: threading.Event | None = None,
    ) -> Iterator[bytes]:
        """Yield individual JPEG frames from an RTSP stream via ffmpeg pipe output."""
        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg is not installed on this host")

        cmd = cls.build_mjpeg_ffmpeg_cmd(
            rtsp_url, fps=fps, quality=quality, tcp=tcp
        )
        yielded = False
        for frame in cls._iter_ffmpeg_mjpeg(cmd, stop_event=stop_event):
            yielded = True
            yield frame
        if not yielded and tcp and not (stop_event is not None and stop_event.is_set()):
            yield from cls._iter_udp_rtsp_mjpeg(
                rtsp_url,
                fps=fps,
                quality=quality,
                stop_event=stop_event,
            )

    @staticmethod
    def generate_demo_jpeg(frame_num: int = 0) -> bytes:
        """Return a valid JPEG frame for offline demo streaming and testing."""
        global _DEMO_FRAME_CACHE
        if _DEMO_FRAME_CACHE:
            return _DEMO_FRAME_CACHE[frame_num % len(_DEMO_FRAME_CACHE)]

        if shutil.which("ffmpeg"):
            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=320x180:rate=4:duration=1",
                "-q:v",
                "6",
                "-f",
                "mjpeg",
                "pipe:1",
            ]
            try:
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=3.0,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                res = None
            if res is not None and res.returncode == 0 and res.stdout:
                data = res.stdout
                pos = 0
                frames: list[bytes] = []
                while True:
                    soi = data.find(b"\xff\xd8", pos)
                    if soi == -1:
                        break
                    eoi = data.find(b"\xff\xd9", soi + 2)
                    if eoi == -1:
                        break
                    frames.append(data[soi : eoi + 2])
                    pos = eoi + 2
                if frames:
                    _DEMO_FRAME_CACHE = frames
                    return _DEMO_FRAME_CACHE[frame_num % len(_DEMO_FRAME_CACHE)]

        return _MINIMAL_JPEG
