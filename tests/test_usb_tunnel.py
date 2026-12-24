"""Automated integration tests for remote/usb_tunnel.c (FMUX v1 & usbmuxd)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.test_remote_httpd import (
    HTTPD_HOST_BIN,
    INDEX_HTML,
    _MockAmbarellaServer,
    _MockCherokeeHandler,
    _MockRtspServer,
    _free_tcp_port,
    _free_udp_port,
)
from http.server import HTTPServer

REPO_ROOT = Path(__file__).resolve().parent.parent
TUNNEL_HOST_BIN = REPO_ROOT / "remote" / "build" / "usb_tunnel_host"

FMUX_MAGIC = b"FM"
FMUX_HDR = struct.Struct("!2sBBHH")
FMUX_OPEN = 1
FMUX_DATA = 2
FMUX_CLOSE = 3
FMUX_PING = 4
FMUX_PONG = 5


def _send_fmux(sock: socket.socket, ftype: int, sid: int, payload: bytes = b"") -> None:
    hdr = FMUX_HDR.pack(FMUX_MAGIC, ftype, 0, sid, len(payload))
    sock.sendall(hdr + payload)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Socket closed while reading FMUX frame")
        buf.extend(chunk)
    return bytes(buf)


def _recv_fmux(sock: socket.socket) -> tuple[int, int, bytes]:
    hdr = _recv_exact(sock, FMUX_HDR.size)
    magic, ftype, _flags, sid, length = FMUX_HDR.unpack(hdr)
    if magic != FMUX_MAGIC:
        raise ValueError(f"Bad FMUX magic: {magic!r}")
    payload = _recv_exact(sock, length) if length else b""
    return ftype, sid, payload


def _read_ws_from_stream(data: bytes) -> tuple[int, bytes, bytes]:
    if len(data) < 2:
        raise ValueError("Truncated WS frame")
    opcode = data[0] & 0x0F
    length = data[1] & 0x7F
    off = 2
    if length == 126:
        length = struct.unpack("!H", data[off:off + 2])[0]
        off += 2
    elif length == 127:
        length = struct.unpack("!Q", data[off:off + 8])[0]
        off += 8
    return opcode, data[off:off + length], data[off + length:]


class TestUsbTunnel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not HTTPD_HOST_BIN.exists() or not TUNNEL_HOST_BIN.exists():
            raise unittest.SkipTest("Host binaries not built (run: make -C remote host)")

    def _start_stack(self) -> dict[str, object]:
        amba = _MockAmbarellaServer()
        media = HTTPServer(("127.0.0.1", 0), _MockCherokeeHandler)
        media_port = media.server_address[1]
        threading.Thread(target=media.serve_forever, daemon=True).start()
        rtp_port = _free_udp_port()
        rtsp = _MockRtspServer()
        http_port = _free_tcp_port()
        f_port = _free_udp_port()
        r_port = _free_udp_port()

        httpd = subprocess.Popen(
            [
                str(HTTPD_HOST_BIN),
                "--drone-ip", "127.0.0.1",
                "--port", str(http_port),
                "--bind-80-ip", "-",
                "--www", str(INDEX_HTML),
                "--rtp-port", str(rtp_port),
                "--telem-bind", "127.0.0.1",
                "--amba-port", str(amba.port),
                "--media-port", str(media_port),
                "--rtsp-port", str(rtsp.port),
                "--telem-port-flight", str(f_port),
                "--telem-port-remote", str(r_port),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        time.sleep(0.25)
        return {
            "amba": amba,
            "media": media,
            "rtsp": rtsp,
            "httpd": httpd,
            "http_port": http_port,
            "f_port": f_port,
            "r_port": r_port,
        }

    def _stop_stack(self, st: dict[str, object]) -> None:
        httpd: subprocess.Popen = st["httpd"]  # type: ignore[assignment]
        httpd.terminate()
        httpd.wait(timeout=3)
        st["amba"].close()  # type: ignore[attr-defined]
        st["media"].shutdown()  # type: ignore[attr-defined]
        st["media"].server_close()  # type: ignore[attr-defined]
        st["rtsp"].close()  # type: ignore[attr-defined]

    def test_fmux_multiplex_http_ws_and_ping(self) -> None:
        st = self._start_stack()
        peer_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        peer_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        peer_srv.bind(("127.0.0.1", 0))
        peer_srv.listen(4)
        peer_port = peer_srv.getsockname()[1]

        tunnel = subprocess.Popen(
            [
                str(TUNNEL_HOST_BIN),
                "--target", f"127.0.0.1:{st['http_port']}",
                "--usb-port", "none",
                "--usbmux-sock", "none",
                "--tcp-peer", f"127.0.0.1:{peer_port}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            conn, _ = peer_srv.accept()
            conn.settimeout(3.0)
            with conn:
                # 1) PING/PONG
                _send_fmux(conn, FMUX_PING, 0, b"hi")
                ft, sid, pl = _recv_fmux(conn)
                self.assertEqual((ft, sid, pl), (FMUX_PONG, 0, b"hi"))

                # 2) Open 3 simultaneous streams: /api/status (1), /api/telemetry (2), /ws/video (3)
                _send_fmux(conn, FMUX_OPEN, 1)
                _send_fmux(conn, FMUX_DATA, 1, b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")

                _send_fmux(conn, FMUX_OPEN, 2)
                _send_fmux(conn, FMUX_DATA, 2, b"GET /api/telemetry HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")

                key = base64.b64encode(b"faith-mux-ws-016").decode()
                _send_fmux(conn, FMUX_OPEN, 3)
                _send_fmux(
                    conn,
                    FMUX_DATA,
                    3,
                    (
                        f"GET /ws/video HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
                    ).encode(),
                )

                bufs: dict[int, bytearray] = {1: bytearray(), 2: bytearray(), 3: bytearray()}
                closed: set[int] = set()
                expected_ws = base64.b64encode(
                    hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
                ).decode()

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if 1 in closed and 2 in closed and b"\x00\x00\x00\x01\x67\x4d\xe0\x28" in bufs[3]:
                        break
                    ft, sid, pl = _recv_fmux(conn)
                    if ft == FMUX_DATA and sid in bufs:
                        bufs[sid].extend(pl)
                    elif ft == FMUX_CLOSE:
                        closed.add(sid)

                self.assertIn(b"200 OK", bufs[1])
                body1 = bufs[1].split(b"\r\n\r\n", 1)[1]
                self.assertEqual(json.loads(body1)["token"], 7)

                self.assertIn(b"200 OK", bufs[2])
                body2 = bufs[2].split(b"\r\n\r\n", 1)[1]
                self.assertIn("telemetry_status", json.loads(body2))

                ws_hdr, ws_body = bytes(bufs[3]).split(b"\r\n\r\n", 1)
                self.assertIn(b"101 Switching Protocols", ws_hdr)
                self.assertIn(expected_ws.encode(), ws_hdr)
                op, nal0, _ = _read_ws_from_stream(ws_body)
                self.assertEqual(op, 2)
                self.assertEqual(nal0, b"\x00\x00\x00\x01\x67\x4d\xe0\x28")

                _send_fmux(conn, FMUX_CLOSE, 3)

            # 3) Reconnect recovery test: accept a second session after closing first
            conn2, _ = peer_srv.accept()
            conn2.settimeout(3.0)
            with conn2:
                _send_fmux(conn2, FMUX_OPEN, 10)
                _send_fmux(conn2, FMUX_DATA, 10, b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                resp = bytearray()
                while True:
                    ft, sid, pl = _recv_fmux(conn2)
                    if sid == 10 and ft == FMUX_DATA:
                        resp.extend(pl)
                    elif sid == 10 and ft == FMUX_CLOSE:
                        break
                self.assertIn(b"200 OK", resp)
        finally:
            tunnel.terminate()
            tunnel.wait(timeout=3)
            peer_srv.close()
            self._stop_stack(st)

    def test_usbmuxd_ios_handshake_and_http_proxy(self) -> None:
        st = self._start_stack()
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "usbmuxd")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(4)

            seen_port_number: list[int] = []
            upgraded_ok = threading.Event()
            stop_srv = threading.Event()

            def _send_plist(c: socket.socket, xml: str, tag: int) -> None:
                body = xml.encode("utf-8")
                hdr = struct.pack("<IIII", 16 + len(body), 1, 8, tag)
                c.sendall(hdr + body)

            def _mock_usbmuxd() -> None:
                srv.settimeout(0.2)
                while not stop_srv.is_set():
                    try:
                        c, _ = srv.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    try:
                        hdr = _recv_exact(c, 16)
                        total, _ver, _msg, tag = struct.unpack("<IIII", hdr)
                        xml = _recv_exact(c, total - 16).decode("utf-8")
                        if "ListDevices" in xml:
                            _send_plist(
                                c,
                                "<plist><dict><key>DeviceList</key><array>"
                                "<dict><key>DeviceID</key><integer>42</integer></dict>"
                                "</array></dict></plist>",
                                tag,
                            )
                            c.close()
                        elif "Connect" in xml:
                            m = re.search(r"<key>PortNumber</key>\s*<integer>(\d+)</integer>", xml)
                            if m:
                                seen_port_number.append(int(m.group(1)))
                            _send_plist(
                                c,
                                "<plist><dict><key>MessageType</key><string>Result</string>"
                                "<key>Number</key><integer>0</integer></dict></plist>",
                                tag,
                            )
                            c.settimeout(3.0)
                            _send_fmux(c, FMUX_OPEN, 7)
                            _send_fmux(c, FMUX_DATA, 7, b"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                            data = bytearray()
                            while True:
                                ft, sid, pl = _recv_fmux(c)
                                if sid == 7 and ft == FMUX_DATA:
                                    data.extend(pl)
                                elif sid == 7 and ft == FMUX_CLOSE:
                                    break
                            if b"200 OK" in data and b'"token":7' in data:
                                upgraded_ok.set()
                            c.close()
                    except Exception:
                        c.close()

            t = threading.Thread(target=_mock_usbmuxd, daemon=True)
            t.start()

            tunnel = subprocess.Popen(
                [
                    str(TUNNEL_HOST_BIN),
                    "--target", f"127.0.0.1:{st['http_port']}",
                    "--usb-port", "none",
                    "--usbmux-sock", sock_path,
                    "--ios-port", "23456",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                self.assertTrue(upgraded_ok.wait(timeout=5.0), "usbmuxd tunnel did not proxy /api/status")
                # usbmuxd requires network byte order htons(23456) == 41051
                self.assertEqual(seen_port_number[0], socket.htons(23456))
            finally:
                stop_srv.set()
                tunnel.terminate()
                tunnel.wait(timeout=3)
                srv.close()
                t.join(timeout=2)
                self._stop_stack(st)


if __name__ == "__main__":
    unittest.main()
