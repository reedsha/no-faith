"""End-to-end automated tests for the V3s C gateway (faith_httpd) and mobile UI."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REMOTE_DIR = REPO_ROOT / "remote"
HTTPD_HOST_BIN = REMOTE_DIR / "build" / "faith_httpd_host"
INDEX_HTML = REMOTE_DIR / "www" / "index.html"


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _read_ws_frame(sock: socket.socket) -> tuple[int, bytes]:
    hdr = sock.recv(2)
    if len(hdr) < 2:
        raise EOFError("WebSocket closed")
    opcode = hdr[0] & 0x0F
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", sock.recv(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", sock.recv(8))[0]
    payload = bytearray()
    while len(payload) < length:
        chunk = sock.recv(length - len(payload))
        if not chunk:
            raise EOFError("Truncated WebSocket frame")
        payload.extend(chunk)
    return opcode, bytes(payload)


class _MockAmbarellaServer:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = int(self.sock.getsockname()[1])
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                buf = ""
                while not self._stop:
                    try:
                        chunk = conn.recv(4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="replace")
                    while "}" in buf:
                        end = buf.find("}") + 1
                        raw_obj = buf[:end]
                        buf = buf[end:]
                        req = json.loads(raw_obj)
                        mid = req["msg_id"]
                        if mid == 257:
                            # Test unsolicited msg_id=7 concatenated before reply
                            conn.sendall(
                                b'{"msg_id":7,"type":"vf_start"}'
                                b'{"rval":0,"msg_id":257,"param":7}'
                            )
                        elif mid == 5:
                            if req.get("type") == "free":
                                conn.sendall(b'{"rval":0,"msg_id":5,"free":123456}')
                            else:
                                conn.sendall(b'{"rval":0,"msg_id":5,"total":512000}')
                        elif mid == 1:
                            conn.sendall(
                                b'{"rval":0,"msg_id":1,"type":"video_resolution","param":"2716x1524 25P 16:9"}'
                            )

    def close(self) -> None:
        self._stop = True
        self.sock.close()


class _MockCherokeeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/SD/":
            body = (
                '<table><tbody>'
                '<tr><td><a class="link" href="../">Parent Directory</a></td>'
                '<td class="size"><span class="size">-</span><span class="unit"></span></td></tr>'
                '<tr><td><a class="link" href="DCIM/">DCIM/</a></td>'
                '<td class="size"><span class="size">-</span><span class="unit"></span></td></tr>'
                '<tr><td><a class="link" href="CLIP01.MP4">CLIP01.MP4</a></td>'
                '<td class="size"><span class="size">10</span><span class="unit">B</span></td></tr>'
                '</tbody></table>'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/SD/CLIP01.MP4":
            data = b"0123456789"
            rng = self.headers.get("Range")
            if rng == "bytes=2-5":
                part = data[2:6]
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Range", "bytes 2-5/10")
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                self.wfile.write(part)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()


class _MockRtspServer:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = int(self.sock.getsockname()[1])
        self.teardown_seen = threading.Event()
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        client_port = None
        sps_b64 = base64.b64encode(b"\x67\x4d\xe0\x28").decode()
        pps_b64 = base64.b64encode(b"\x68\xee\x38\x80").decode()
        with conn, udp_sock:
            conn.settimeout(2.0)
            while not self._stop:
                try:
                    raw = conn.recv(4096)
                except OSError:
                    break
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace")
                cseq = re.search(r"CSeq:\s*(\d+)", text)
                cs = cseq.group(1) if cseq else "1"
                if text.startswith("DESCRIBE"):
                    sdp = (
                        "v=0\r\nm=video 0 RTP/AVP 96\r\n"
                        f"a=fmtp:96 profile-level-id=4DE028;sprop-parameter-sets={sps_b64},{pps_b64}\r\n"
                    )
                    resp = (
                        f"RTSP/1.0 200 OK\r\nCSeq: {cs}\r\n"
                        f"Content-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}"
                    )
                    conn.sendall(resp.encode())
                elif text.startswith("SETUP"):
                    m = re.search(r"client_port=(\d+)-", text)
                    client_port = int(m.group(1)) if m else 50002
                    conn.sendall(
                        f"RTSP/1.0 200 OK\r\nCSeq: {cs}\r\nSession: TEST123\r\n\r\n".encode()
                    )
                elif text.startswith("PLAY"):
                    conn.sendall(
                        f"RTSP/1.0 200 OK\r\nCSeq: {cs}\r\nSession: TEST123\r\n\r\n".encode()
                    )
                    assert client_port is not None
                    # 1) Single-NAL IDR (type 5)
                    rtp1 = struct.pack("!BBHII", 0x80, 96, 1, 90000, 1) + b"\x65\xaa\xbb\xcc"
                    udp_sock.sendto(rtp1, ("127.0.0.1", client_port))
                    # 2) FU-A fragmented P-slice (type 1, FU indicator 0x5c, start 0x81, end 0x41)
                    rtp2 = struct.pack("!BBHII", 0x80, 96, 2, 94500, 1) + b"\x5c\x81\x11\x22"
                    rtp3 = struct.pack("!BBHII", 0x80, 96, 3, 94500, 1) + b"\x5c\x41\x33\x44"
                    udp_sock.sendto(rtp2, ("127.0.0.1", client_port))
                    udp_sock.sendto(rtp3, ("127.0.0.1", client_port))
                elif text.startswith("TEARDOWN"):
                    conn.sendall(f"RTSP/1.0 200 OK\r\nCSeq: {cs}\r\n\r\n".encode())
                    self.teardown_seen.set()
                    break

    def close(self) -> None:
        self._stop = True
        self.sock.close()


class RemoteHttpdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        subprocess.run(
            ["make", "-C", str(REMOTE_DIR), "host"],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_end_to_end_gateway_and_android_iphone_mse_support(self) -> None:
        amba = _MockAmbarellaServer()
        media = HTTPServer(("127.0.0.1", 0), _MockCherokeeHandler)
        media_thread = threading.Thread(target=media.serve_forever, daemon=True)
        media_thread.start()
        rtsp = _MockRtspServer()

        http_port = _free_tcp_port()
        rtp_port = _free_udp_port()
        f_port = _free_udp_port()
        r_port = _free_udp_port()

        proc = subprocess.Popen(
            [
                str(HTTPD_HOST_BIN),
                "--drone-ip", "127.0.0.1",
                "--port", str(http_port),
                "--bind-80-ip", "-",
                "--www", str(INDEX_HTML),
                "--rtp-port", str(rtp_port),
                "--telem-bind", "127.0.0.1",
                "--amba-port", str(amba.port),
                "--media-port", str(media.server_address[1]),
                "--rtsp-port", str(rtsp.port),
                "--telem-port-flight", str(f_port),
                "--telem-port-remote", str(r_port),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{http_port}"
        try:
            for _ in range(30):
                try:
                    with urllib.request.urlopen(base + "/", timeout=1.0) as r:
                        html = r.read().decode()
                        self.assertEqual(r.status, 200)
                        # Verify Android Chrome (MSE), iPhone Safari (ManagedMediaSource), and Secure WebCodecs support
                        self.assertIn("MediaSource", html)
                        self.assertIn("ManagedMediaSource", html)
                        self.assertIn("VideoDecoder", html)
                        self.assertIn("buildFmp4Fragment", html)
                        self.assertIn("buildFmp4FragmentForRec", html)
                        self.assertIn("FaithUsbTunnel", html)
                        self.assertIn("setFlightMode", html)
                        self.assertIn("flightHud", html)
                        break
                except Exception:
                    time.sleep(0.1)
            else:
                self.fail("faith_httpd_host did not start")

            # 1) Ambarella camera status (concatenated msg_id=7 + 257, space, resolution)
            with urllib.request.urlopen(base + "/api/status", timeout=2.0) as r:
                st = json.loads(r.read().decode())
                self.assertTrue(st["ok"])
                self.assertEqual(st["token"], 7)
                self.assertEqual(st["camera"]["video_resolution"], "2716x1524 25P 16:9")
                self.assertTrue(st["storage"]["present"])
                self.assertEqual(st["storage"]["free_kb"], 123456)
                self.assertEqual(st["storage"]["total_kb"], 512000)

            # 2) Cherokee media listing + Range inline streaming
            with urllib.request.urlopen(base + "/api/media?path=/SD/", timeout=2.0) as r:
                listing = json.loads(r.read().decode())
                names = [e["name"] for e in listing["entries"]]
                self.assertEqual(names, ["DCIM", "CLIP01.MP4"])
            req = urllib.request.Request(
                base + "/api/media/content?path=/SD/CLIP01.MP4",
                headers={"Range": "bytes=2-5"},
            )
            with urllib.request.urlopen(req, timeout=2.0) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(r.read(), b"2345")

            # 3) Telemetry via custom ephemeral ports
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                hb = bytes([0xFE, 9, 5, 7, 1, 0]) + struct.pack("<IBBBBB", 0, 2, 3, 0x51, 4, 3) + b"\x00\x00"
                u.sendto(hb, ("127.0.0.1", f_port))
                rc_payload = struct.pack("<11H", 1500, 1500, 1100, 1500, 1400, 1200, 1200, 1100, 1100, 1498, 0x01FF)
                rc = bytes([0xFE, 22, 6, 255, 1, 69]) + rc_payload + b"\x00\x00"
                u.sendto(rc, ("127.0.0.1", r_port))
            time.sleep(0.15)
            with urllib.request.urlopen(base + "/api/telemetry", timeout=2.0) as r:
                telem = json.loads(r.read().decode())
                self.assertEqual(telem["telemetry_status"], "live")
                self.assertEqual(telem["remote"]["channels"]["ch9"], 1498)
                self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), "*")

            # 3b) CORS preflight OPTIONS support
            opt_req = urllib.request.Request(base + "/api/status", method="OPTIONS")
            with urllib.request.urlopen(opt_req, timeout=2.0) as r:
                self.assertEqual(r.status, 204)
                self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), "*")
                self.assertIn("OPTIONS", r.headers.get("Access-Control-Allow-Methods", ""))

            # 4) WebSocket /ws/video RTP Single-NAL + FU-A depacketization
            ws = socket.create_connection(("127.0.0.1", http_port), timeout=3.0)
            try:
                key = base64.b64encode(b"faith-ws-test-16").decode()
                ws.sendall(
                    f"GET /ws/video HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
                    f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
                )
                hs = ws.recv(1024).decode()
                expected = base64.b64encode(
                    hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
                ).decode()
                self.assertIn("101 Switching Protocols", hs)
                self.assertIn(expected, hs)

                frames = []
                for _ in range(4):
                    op, payload = _read_ws_frame(ws)
                    self.assertEqual(op, 2)
                    frames.append(payload)
                self.assertEqual(frames[0], b"\x00\x00\x00\x01\x67\x4d\xe0\x28")  # SPS
                self.assertEqual(frames[1], b"\x00\x00\x00\x01\x68\xee\x38\x80")  # PPS
                self.assertEqual(frames[2], b"\x00\x00\x00\x01\x65\xaa\xbb\xcc")  # Single-NAL IDR
                self.assertEqual(frames[3], b"\x00\x00\x00\x01\x41\x11\x22\x33\x44")  # FU-A P-slice
            finally:
                ws.close()

            self.assertTrue(rtsp.teardown_seen.wait(timeout=3.0))
        finally:
            proc.terminate()
            proc.wait(timeout=3)
            amba.close()
            media.shutdown()
            media.server_close()
            rtsp.close()


if __name__ == "__main__":
    unittest.main()
