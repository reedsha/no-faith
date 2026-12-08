"""Automated tests for the offline Faith Mini controller, media client, and Web UI."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from faith import (
    AmbarellaClient,
    AmbarellaError,
    CherokeeMediaClient,
    DroneConfig,
    RTSPStreamer,
    create_web_server,
    sanitize_remote_path,
)


_SAMPLE_JPEG = b"\xff\xd8\xff\xe0TEST_CHEROKEE_JPEG\xff\xd9"


class _MockAmbarellaServer:
    """Ephemeral TCP server emulating Ambarella port 7878 (no trailing newlines)."""

    def __init__(self, total_kb: int = 2097152, free_kb: int = 1048576) -> None:
        self.total_kb = total_kb
        self.free_kb = free_kb
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self.commands_seen: list[int] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                break
            threading.Thread(
                target=self._handle_conn, args=(conn,), daemon=True
            ).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        decoder = json.JSONDecoder()
        buf = ""
        settings = {"app_status": "idle", "video_resolution": "1920x1080 60P"}
        with conn:
            conn.settimeout(2.0)
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="replace")
                while buf.lstrip():
                    stripped = buf.lstrip()
                    try:
                        req, end_idx = decoder.raw_decode(stripped)
                    except json.JSONDecodeError:
                        break
                    buf = stripped[end_idx:]
                    msg_id = int(req.get("msg_id", 0))
                    self.commands_seen.append(msg_id)
                    if msg_id == 257:
                        resp = {"rval": 0, "msg_id": 257, "param": 1}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 11:
                        # Test unsolicited msg_id=7 notification concatenated before real reply.
                        notif = json.dumps({"msg_id": 7, "type": "vf_start"}, separators=(",", ":"))
                        reply = json.dumps(
                            {
                                "rval": 0,
                                "msg_id": 11,
                                "brand": "C-Fly",
                                "model": "Faith Mini",
                                "chip": "A12",
                                "fw_ver": "221205",
                            },
                            separators=(",", ":"),
                        )
                        conn.sendall((notif + reply).encode("utf-8"))
                    elif msg_id == 3:
                        resp = {
                            "rval": 0,
                            "msg_id": 3,
                            "param": [{k: v} for k, v in settings.items()],
                        }
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 1:
                        key = str(req.get("type", ""))
                        resp = {
                            "rval": 0,
                            "msg_id": 1,
                            "type": key,
                            "param": settings.get(key, ""),
                        }
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 2:
                        key = str(req.get("type", ""))
                        if key == "bad_key":
                            resp = {"rval": -9, "msg_id": 2}
                        else:
                            settings[key] = str(req.get("param", ""))
                            resp = {"rval": 0, "msg_id": 2, "type": key}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 5:
                        resp = {
                            "rval": 0,
                            "msg_id": 5,
                            "free": self.free_kb,
                            "total": self.total_kb,
                            "speed": "high",
                            "type": "C",
                        }
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 13:
                        resp = {"rval": 0, "msg_id": 13, "type": "battery", "param": 88}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 513:
                        resp = {"rval": 0, "msg_id": 513}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 514:
                        resp = {"rval": 0, "msg_id": 514, "param": "/SD/CLIP0001.MP4"}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 769:
                        resp = {"rval": 0, "msg_id": 769, "param": "/SD/TEST_01.JPG"}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id in (259, 260):
                        resp = {"rval": 0, "msg_id": msg_id}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                    elif msg_id == 258:
                        resp = {"rval": 0, "msg_id": 258}
                        conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8"))
                        return


def _cherokee_html(rows_html: str) -> bytes:
    return (
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" '
        '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd">'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        '<div id="main"><img src="/icons/amba_logo.png" class="logo" />'
        '<div id="dirlist"><table>'
        '<thead class="headings"><tr><td>&nbsp;</td>'
        '<td><a href="?order=N">Name</a></td>'
        '<td><a href="?order=s">Size</a></td></tr></thead>'
        "<tbody>"
        '<tr><td><img class="icon" src="/cherokee_icons/arrow_turn_left.png" alt="[DIR]" /></td>'
        '<td><a class="link" href="../">Parent Directory</a></td>'
        '<td class="size"><span class="size">-</span><span class="unit"></span></td></tr>'
        f"{rows_html}"
        "</tbody></table></div></div></body></html>"
    ).encode("utf-8")


class _MockCherokeeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/":
            body = _cherokee_html(
                '<tr><td><img class="icon" src="/cherokee_icons/folder.png" alt="[DIR]" /></td>'
                '<td><a class="link" href="FL/">FL</a></td>'
                '<td class="size"><span class="size">link</span><span class="unit"></span></td></tr>'
                '<tr><td><img class="icon" src="/cherokee_icons/folder.png" alt="[DIR]" /></td>'
                '<td><a class="link" href="SD/">SD</a></td>'
                '<td class="size"><span class="size">-</span><span class="unit"></span></td></tr>'
            )
            self._reply(200, "text/html; charset=utf-8", body)
        elif self.path == "/SD/":
            body = _cherokee_html(
                '<tr><td><img class="icon" src="/cherokee_icons/folder.png" alt="[DIR]" /></td>'
                '<td><a class="link" href="DCIM/">DCIM</a></td>'
                '<td class="size"><span class="size">-</span><span class="unit"></span></td></tr>'
                '<tr><td><img class="icon" src="/cherokee_icons/image.png" alt="[IMG]" /></td>'
                '<td><a class="link" href="TEST_01.JPG">TEST_01.JPG</a></td>'
                '<td class="size"><span class="size">12.4</span><span class="unit">KB</span></td></tr>'
            )
            self._reply(200, "text/html; charset=utf-8", body)
        elif self.path == "/SD/TEST_01.JPG":
            self._reply(200, "image/jpeg", _SAMPLE_JPEG)
        else:
            self._reply(404, "text/plain", b"Not found")

    def _reply(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Server", "Cherokee/1.2.103b221205_ (UNIX)")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _http_request(url: str, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class AmbarellaTests(unittest.TestCase):
    """Tests for AmbarellaClient TCP JSON-RPC behavior."""

    def test_ambarella_client_full_lifecycle(self) -> None:
        mock_srv = _MockAmbarellaServer()
        try:
            with AmbarellaClient("127.0.0.1", port=mock_srv.port, timeout=2.0) as client:
                self.assertEqual(client.token, 1)
                info = client.get_device_info()
                self.assertEqual(info["model"], "Faith Mini")
                settings = client.get_all_settings()
                self.assertEqual(settings["msg_id"], 3)
                self.assertEqual(client.get_setting("app_status")["param"], "idle")
                client.set_setting("video_quality", "sfine")
                self.assertEqual(client.get_battery()["param"], 88)
                self.assertEqual(client.get_space("free")["free"], 1048576)
                self.assertEqual(client.take_photo()["param"], "/SD/TEST_01.JPG")
                self.assertEqual(client.start_recording()["rval"], 0)
                self.assertEqual(client.stop_recording()["param"], "/SD/CLIP0001.MP4")
                self.assertEqual(client.reset_vf()["rval"], 0)
                self.assertEqual(client.stop_vf()["rval"], 0)
                with self.assertRaises(AmbarellaError):
                    client.set_setting("bad_key", "x")
            self.assertIn(258, mock_srv.commands_seen)
            self.assertIsNone(client.token)
        finally:
            mock_srv.close()


class MediaTests(unittest.TestCase):
    """Tests for CherokeeMediaClient HTML parsing and download path safety."""

    def test_sanitize_remote_path_rejects_traversal(self) -> None:
        self.assertEqual(sanitize_remote_path("/SD/"), "/SD/")
        self.assertEqual(sanitize_remote_path("SD/TEST.JPG"), "/SD/TEST.JPG")
        for bad in ("/../etc/passwd", "/SD/../../secret", "http://evil/x", "C:\\win\\a"):
            with self.assertRaises(ValueError):
                sanitize_remote_path(bad)

    def test_cherokee_listing_and_download(self) -> None:
        srv = HTTPServer(("127.0.0.1", 0), _MockCherokeeHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            client = CherokeeMediaClient("127.0.0.1", port=srv.server_port, timeout=2.0)
            root_entries = client.list_dir("/")
            self.assertEqual([e.name for e in root_entries], ["FL", "SD"])
            self.assertTrue(all(e.is_dir for e in root_entries))
            self.assertEqual(root_entries[0].size, "link")

            sd_entries = client.list_dir("/SD/")
            self.assertEqual([e.name for e in sd_entries], ["DCIM", "TEST_01.JPG"])
            self.assertTrue(sd_entries[0].is_dir)
            self.assertFalse(sd_entries[1].is_dir)
            self.assertEqual(sd_entries[1].size, "12.4 KB")

            with tempfile.TemporaryDirectory() as tmpdir:
                dest = Path(tmpdir)
                out_file = client.download_file("/SD/TEST_01.JPG", dest)
                self.assertEqual(out_file.read_bytes(), _SAMPLE_JPEG)
                with self.assertRaises(FileExistsError):
                    client.download_file("/SD/TEST_01.JPG", dest, overwrite=False)
                out_file2 = client.download_file("/SD/TEST_01.JPG", dest, overwrite=True)
                self.assertEqual(out_file2, out_file)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2.0)


class StreamTests(unittest.TestCase):
    """Tests for RTSPStreamer command builders and demo JPEG generation."""

    def test_command_builders_and_demo_jpeg(self) -> None:
        url = "rtsp://172.50.10.1:554/live"
        ffplay_cmd = RTSPStreamer.build_ffplay_cmd(url, tcp=True)
        self.assertEqual(ffplay_cmd[0], "ffplay")
        self.assertIn("-rtsp_transport", ffplay_cmd)
        self.assertEqual(ffplay_cmd[-1], url)

        mjpeg_cmd = RTSPStreamer.build_mjpeg_ffmpeg_cmd(url, fps=10, quality=5, tcp=False)
        self.assertEqual(mjpeg_cmd[0], "ffmpeg")
        self.assertNotIn("-rtsp_transport", mjpeg_cmd)
        self.assertIn("fps=10", mjpeg_cmd)

        rec_cmd = RTSPStreamer.build_record_ffmpeg_cmd(url, Path("/tmp/flight.mkv"))
        self.assertIn("copy", rec_cmd)
        self.assertEqual(rec_cmd[-1], "/tmp/flight.mkv")

        jpg = RTSPStreamer.generate_demo_jpeg(0)
        self.assertTrue(jpg.startswith(b"\xff\xd8"))
        self.assertTrue(jpg.endswith(b"\xff\xd9"))


class WebServerTests(unittest.TestCase):
    """End-to-end HTTP tests for FaithWebServer in mock and live-wired modes."""

    def test_web_server_mock_mode(self) -> None:
        server = create_web_server(
            DroneConfig(), bind_host="127.0.0.1", bind_port=0, mock=True
        )
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            code, _, html = _http_request(f"{base}/")
            self.assertEqual(code, 200)
            self.assertIn(b"Faith Mini Local Console", html)
            self.assertIn(b'id="videoStream"', html)
            self.assertIn(b'id="mediaRows"', html)
            self.assertIn(b'id="mediaDialog"', html)
            self.assertIn(b'id="flight"', html)
            self.assertIn(b'id="localRecorder"', html)

            code, headers, css = _http_request(f"{base}/assets/dashboard.css")
            self.assertEqual(code, 200)
            self.assertTrue(headers["Content-Type"].startswith("text/css"))
            self.assertIn(b"preset b2BVEwuKO", css)

            code, headers, script = _http_request(f"{base}/assets/dashboard.js")
            self.assertEqual(code, 200)
            self.assertTrue(headers["Content-Type"].startswith("text/javascript"))
            self.assertIn(b"function refreshStatus", script)
            self.assertIn(b"function refreshTelemetry", script)
            self.assertIn(b"function openMediaPreview", script)
            self.assertIn(b"function loadMedia", script)

            code, _, raw = _http_request(f"{base}/api/status")
            self.assertEqual(code, 200)
            status_json = json.loads(raw)
            self.assertTrue(status_json["ok"])
            self.assertTrue(status_json["mock"])
            self.assertNotIn("battery", status_json)
            self.assertNotIn("device_info", status_json)
            self.assertTrue(status_json["storage"]["present"])
            self.assertEqual(status_json["storage"]["total_kb"], 30146560)
            self.assertEqual(
                status_json["camera"]["video_resolution"], "1920x1080 60P 16:9"
            )
            self.assertTrue(status_json["capabilities"]["sd_photo"])
            self.assertFalse(status_json["capabilities"]["local_recording"])

            code, _, raw = _http_request(f"{base}/api/settings")
            self.assertEqual(code, 200)
            settings = json.loads(raw)
            self.assertTrue(settings["ok"])
            self.assertIn("video_resolution", settings["settings"])

            code, _, raw = _http_request(f"{base}/api/telemetry")
            self.assertEqual(code, 200)
            telemetry = json.loads(raw)
            self.assertFalse(telemetry["flight"]["connected"])
            self.assertFalse(telemetry["remote"]["connected"])

            code, _, raw = _http_request(f"{base}/api/local-record/start", method="POST")
            self.assertEqual(code, 409)

            code, _, raw = _http_request(f"{base}/api/photo", method="POST")
            self.assertEqual(code, 200)
            photo_resp = json.loads(raw)
            self.assertTrue(photo_resp["ok"])
            self.assertIn("DEMO0001.JPG", photo_resp["result"]["param"])

            code, _, raw = _http_request(f"{base}/api/record/start", method="POST")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["ok"])

            code, _, raw = _http_request(f"{base}/api/record/stop", method="POST")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["ok"])

            code, _, raw = _http_request(f"{base}/api/media?path=/SD/DCIM/100MEDIA/")
            self.assertEqual(code, 200)
            entries = json.loads(raw)["entries"]
            names = [e["name"] for e in entries]
            self.assertIn("DEMO0001.JPG", names)

            code, headers, dl = _http_request(
                f"{base}/api/media/download?path=/SD/DCIM/100MEDIA/DEMO0001.JPG"
            )
            self.assertEqual(code, 200)
            self.assertIn("DEMO0001.JPG", headers.get("Content-Disposition", ""))
            self.assertTrue(dl.startswith(b"\xff\xd8") and dl.endswith(b"\xff\xd9"))

            code, headers, preview = _http_request(
                f"{base}/api/media/content?path=/SD/DCIM/100MEDIA/DEMO0001.JPG"
            )
            self.assertEqual(code, 200)
            self.assertIn("inline", headers.get("Content-Disposition", ""))
            self.assertEqual(preview, dl)

            code, _, _ = _http_request(f"{base}/api/media?path=/../etc/passwd")
            self.assertEqual(code, 400)
            code, _, _ = _http_request(f"{base}/api/media/download?path=/../etc/passwd")
            self.assertEqual(code, 400)

            with urllib.request.urlopen(f"{base}/stream.mjpeg", timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                first_chunk = resp.read(512)
                self.assertIn(b"--frame", first_chunk)
                self.assertIn(b"image/jpeg", first_chunk)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

    def test_web_server_wired_to_tcp_http_mocks(self) -> None:
        amb_srv = _MockAmbarellaServer()
        http_srv = HTTPServer(("127.0.0.1", 0), _MockCherokeeHandler)
        http_thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
        http_thread.start()
        web_srv = create_web_server(
            DroneConfig(
                host="127.0.0.1",
                control_port=amb_srv.port,
                http_port=http_srv.server_port,
                timeout=2.0,
                telemetry_enabled=False,
            ),
            bind_host="127.0.0.1",
            bind_port=0,
            mock=False,
        )
        web_thread = threading.Thread(target=web_srv.serve_forever, daemon=True)
        web_thread.start()
        base = f"http://127.0.0.1:{web_srv.server_port}"
        try:
            code, _, raw = _http_request(f"{base}/api/status")
            self.assertEqual(code, 200)
            status = json.loads(raw)
            self.assertFalse(status["mock"])
            self.assertEqual(status["camera"]["video_resolution"], "1920x1080 60P")
            self.assertEqual(status["storage"]["free_kb"], 1048576)
            self.assertEqual(status["storage"]["total_kb"], 2097152)
            self.assertTrue(status["storage"]["present"])
            self.assertFalse(status["capabilities"]["sd_photo"])
            self.assertFalse(status["capabilities"]["settings_write"])
            self.assertNotIn("battery", status)
            self.assertNotIn("device_info", status)

            code, _, _ = _http_request(f"{base}/api/photo", method="POST")
            self.assertEqual(code, 403)
            code, _, _ = _http_request(f"{base}/api/settings", method="POST")
            self.assertEqual(code, 403)
            self.assertNotIn(3, amb_srv.commands_seen)
            self.assertNotIn(11, amb_srv.commands_seen)
            self.assertNotIn(13, amb_srv.commands_seen)
            self.assertNotIn(769, amb_srv.commands_seen)

            code, _, raw = _http_request(f"{base}/api/media?path=/SD/")
            self.assertEqual(code, 200)
            names = [e["name"] for e in json.loads(raw)["entries"]]
            self.assertEqual(names, ["DCIM", "TEST_01.JPG"])

            code, _, dl = _http_request(f"{base}/api/media/download?path=/SD/TEST_01.JPG")
            self.assertEqual(code, 200)
            self.assertEqual(dl, _SAMPLE_JPEG)
            code, headers, preview = _http_request(
                f"{base}/api/media/content?path=/SD/TEST_01.JPG"
            )
            self.assertEqual(code, 200)
            self.assertIn("inline", headers.get("Content-Disposition", ""))
            self.assertEqual(preview, _SAMPLE_JPEG)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            web_thread.join(timeout=2.0)
            http_srv.shutdown()
            http_srv.server_close()
            http_thread.join(timeout=2.0)
            amb_srv.close()

    def test_web_server_reports_no_microsd_without_probing_unsupported_ids(self) -> None:
        amb_srv = _MockAmbarellaServer(total_kb=0, free_kb=0)
        web_srv = create_web_server(
            DroneConfig(
                host="127.0.0.1",
                control_port=amb_srv.port,
                timeout=2.0,
                telemetry_enabled=False,
            ),
            bind_host="127.0.0.1",
            bind_port=0,
            mock=False,
        )
        web_thread = threading.Thread(target=web_srv.serve_forever, daemon=True)
        web_thread.start()
        base = f"http://127.0.0.1:{web_srv.server_port}"
        try:
            code, _, raw = _http_request(f"{base}/api/status")
            self.assertEqual(code, 200)
            status = json.loads(raw)
            self.assertFalse(status["storage"]["present"])
            self.assertEqual(status["storage"]["total_kb"], 0)
            self.assertEqual(status["storage"]["free_kb"], 0)
            self.assertFalse(status["capabilities"]["sd_recording"])
            code, _, _ = _http_request(f"{base}/api/record/start", method="POST")
            self.assertEqual(code, 403)
            self.assertNotIn(513, amb_srv.commands_seen)
            self.assertTrue(set(amb_srv.commands_seen).issubset({1, 5, 257, 258}))
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            web_thread.join(timeout=2.0)
            amb_srv.close()


if __name__ == "__main__":
    unittest.main()
