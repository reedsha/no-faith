"""HTTP media browser and downloader for the drone's Cherokee server (port 80)."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import mimetypes
from pathlib import Path
import posixpath
import threading
import urllib.parse
import urllib.request

from .stream import RTSPStreamer


@dataclass(slots=True)
class MediaEntry:
    """Single file or folder item listed by Cherokee autoindex."""

    name: str
    path: str
    is_dir: bool
    size: str = "-"

    def to_dict(self) -> dict[str, object]:
        """Serialize entry cleanly for JSON API responses."""
        return {
            "name": self.name,
            "path": self.path,
            "is_dir": self.is_dir,
            "size": self.size,
        }


def sanitize_remote_path(path: str) -> str:
    """Validate and normalize a remote HTTP path without allowing traversal."""
    raw = (path or "/").strip()
    if "\x00" in raw or "://" in raw or "\\" in raw:
        raise ValueError(f"Invalid remote path: {path!r}")

    trailing_slash = raw.endswith("/")
    raw_no_query = raw.split("?", 1)[0].split("#", 1)[0]
    parts = [part for part in raw_no_query.split("/") if part]
    if any(part == ".." for part in parts):
        raise ValueError(f"Path traversal not allowed: {path!r}")

    normalized = posixpath.normpath("/" + "/".join(parts))
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    if trailing_slash and normalized != "/":
        normalized += "/"
    return normalized


def _resolve_download_target(
    remote_path: str,
    dest_dir: Path,
    overwrite: bool = False,
) -> tuple[str, Path]:
    """Validate remote file path and return (clean_remote_path, local_target_path)."""
    clean = sanitize_remote_path(remote_path)
    if clean.endswith("/"):
        raise ValueError(f"Cannot download directory path: {remote_path!r}")
    filename = posixpath.basename(clean)
    if not filename or filename in (".", "..") or "/" in filename:
        raise ValueError(f"Invalid filename in path: {remote_path!r}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = dest_dir.resolve()
    target = (resolved_dir / filename).resolve()
    if target.parent != resolved_dir:
        raise ValueError(f"Unsafe destination filename: {filename!r}")
    if target.exists() and not overwrite:
        raise FileExistsError(f"Destination already exists: {target}")
    return clean, target


class _CherokeeListingParser(HTMLParser):
    """Parse Cherokee autoindex directory tables observed on 172.50.10.1:80."""

    def __init__(self, base_dir: str) -> None:
        super().__init__()
        self._base_dir = base_dir if base_dir.endswith("/") else f"{base_dir}/"
        self.entries: list[MediaEntry] = []
        self._in_row = False
        self._in_link = False
        self._span_mode: str | None = None
        self._link_href: str | None = None
        self._link_text: list[str] = []
        self._is_dir_icon = False
        self._size_parts: list[str] = []
        self._unit_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "tr":
            self._in_row = True
            self._in_link = False
            self._span_mode = None
            self._link_href = None
            self._link_text = []
            self._is_dir_icon = False
            self._size_parts = []
            self._unit_parts = []
            return
        if not self._in_row:
            return
        if tag == "img" and attr_map.get("alt") == "[DIR]":
            self._is_dir_icon = True
        elif tag == "a":
            href = attr_map.get("href", "")
            if href and not href.startswith("?") and href not in ("../", ".."):
                self._link_href = href
                self._in_link = True
        elif tag == "span":
            classes = attr_map.get("class", "").split()
            if "size" in classes:
                self._span_mode = "size"
            elif "unit" in classes:
                self._span_mode = "unit"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_link = False
        elif tag == "span":
            self._span_mode = None
        elif tag == "tr" and self._in_row:
            self._finalize_row()
            self._in_row = False

    def handle_data(self, data: str) -> None:
        if not self._in_row:
            return
        if self._in_link:
            self._link_text.append(data)
        elif self._span_mode == "size":
            self._size_parts.append(data)
        elif self._span_mode == "unit":
            self._unit_parts.append(data)

    def _finalize_row(self) -> None:
        if not self._link_href:
            return
        name = "".join(self._link_text).strip()
        if name in ("", "Parent Directory", ".."):
            return
        decoded_href = urllib.parse.unquote(self._link_href)
        if "://" in decoded_href or ".." in decoded_href.split("/"):
            return

        is_dir = self._is_dir_icon or decoded_href.endswith("/")
        joined = posixpath.normpath(
            decoded_href if decoded_href.startswith("/") else posixpath.join(self._base_dir, decoded_href)
        )
        if not joined.startswith("/"):
            joined = "/" + joined
        if is_dir and joined != "/":
            joined += "/"

        size_val = "".join(self._size_parts).strip()
        unit_val = "".join(self._unit_parts).strip()
        size_text = f"{size_val} {unit_val}".strip() if size_val else "-"
        self.entries.append(
            MediaEntry(
                name=name.rstrip("/"),
                path=joined,
                is_dir=is_dir,
                size=size_text,
            )
        )


class CherokeeMediaClient:
    """Browse directories and download files from the drone's Cherokee HTTP server."""

    def __init__(
        self,
        host: str = "172.50.10.1",
        port: int = 80,
        timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

    @property
    def base_url(self) -> str:
        """Base HTTP URL for the drone web server."""
        return f"http://{self.host}:{self.port}"

    def _remote_url(self, clean_path: str) -> str:
        quoted = urllib.parse.quote(clean_path, safe="/")
        return f"{self.base_url}{quoted}"

    def list_dir(self, path: str = "/SD/") -> list[MediaEntry]:
        """List files and subdirectories at remote path."""
        clean = sanitize_remote_path(path)
        if not clean.endswith("/"):
            clean += "/"
        req = urllib.request.Request(self._remote_url(clean), method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            html_bytes = resp.read()
        parser = _CherokeeListingParser(clean)
        parser.feed(html_bytes.decode("utf-8", errors="replace"))
        parser.close()
        return parser.entries

    def open_file(self, remote_path: str, range_header: str | None = None):
        """Open a remote file for streaming, optionally forwarding a byte range."""
        clean = sanitize_remote_path(remote_path)
        if clean.endswith("/"):
            raise ValueError(f"Cannot download directory path: {remote_path!r}")
        headers = {"Range": range_header} if range_header else {}
        req = urllib.request.Request(
            self._remote_url(clean), headers=headers, method="GET"
        )
        return urllib.request.urlopen(req, timeout=self.timeout)

    def fetch_file(self, remote_path: str) -> tuple[bytes, str]:
        """Download a remote file into memory along with its Content-Type."""
        clean = sanitize_remote_path(remote_path)
        with self.open_file(clean) as resp:
            content_type = resp.headers.get("Content-Type") or (
                mimetypes.guess_type(clean)[0] or "application/octet-stream"
            )
            return resp.read(), content_type

    def download_file(
        self,
        remote_path: str,
        dest_dir: Path,
        overwrite: bool = False,
    ) -> Path:
        """Stream a remote file in 64 KB chunks into dest_dir."""
        clean, target = _resolve_download_target(
            remote_path, dest_dir, overwrite=overwrite
        )
        req = urllib.request.Request(self._remote_url(clean), method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp, target.open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        return target


class MockMediaClient:
    """In-memory mock of CherokeeMediaClient for offline Web UI demos."""

    def __init__(
        self,
        host: str = "172.50.10.1",
        port: int = 80,
        timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._lock = threading.Lock()
        self._files: dict[str, tuple[bytes, str, str]] = {
            "/SD/DCIM/100MEDIA/DEMO0001.JPG": (
                RTSPStreamer.generate_demo_jpeg(0),
                "image/jpeg",
                "18.4 KB",
            ),
            "/SD/DCIM/100MEDIA/FLIGHT_NOTES.TXT": (
                b"C-Fly Faith Mini demo log\nStream: rtsp://172.50.10.1:554/live\n",
                "text/plain; charset=utf-8",
                "64 B",
            ),
        }

    def add_demo_photo(self, name: str) -> None:
        """Record a newly snapped demo photo into the mock SD card listing."""
        with self._lock:
            jpg = RTSPStreamer.generate_demo_jpeg(len(self._files))
            self._files[f"/SD/DCIM/100MEDIA/{name}"] = (
                jpg,
                "image/jpeg",
                f"{max(1, len(jpg) // 1024)} KB",
            )

    def list_dir(self, path: str = "/SD/") -> list[MediaEntry]:
        clean = sanitize_remote_path(path)
        if not clean.endswith("/"):
            clean += "/"
        with self._lock:
            if clean == "/":
                return [
                    MediaEntry("FL", "/FL/", True, "link"),
                    MediaEntry("SD", "/SD/", True, "-"),
                ]
            if clean in ("/SD/", "/FL/"):
                return [MediaEntry("DCIM", "/SD/DCIM/", True, "-")]
            if clean == "/SD/DCIM/":
                return [MediaEntry("100MEDIA", "/SD/DCIM/100MEDIA/", True, "-")]
            if clean == "/SD/DCIM/100MEDIA/":
                return [
                    MediaEntry(posixpath.basename(fpath), fpath, False, size_str)
                    for fpath, (_, _, size_str) in sorted(self._files.items())
                ]
            raise FileNotFoundError(f"Mock directory not found: {clean}")

    def fetch_file(self, remote_path: str) -> tuple[bytes, str]:
        clean = sanitize_remote_path(remote_path)
        if clean.endswith("/"):
            raise ValueError(f"Cannot download directory path: {remote_path!r}")
        with self._lock:
            if clean not in self._files:
                raise FileNotFoundError(f"Mock file not found: {clean}")
            data, ctype, _ = self._files[clean]
            return data, ctype

    def download_file(
        self,
        remote_path: str,
        dest_dir: Path,
        overwrite: bool = False,
    ) -> Path:
        clean, target = _resolve_download_target(
            remote_path, dest_dir, overwrite=overwrite
        )
        data, _ = self.fetch_file(clean)
        target.write_bytes(data)
        return target
