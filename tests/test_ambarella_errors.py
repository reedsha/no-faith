"""Focused tests for structured Ambarella camera-control errors."""

from __future__ import annotations

import json
import socket
import threading
import unittest
from unittest.mock import patch

from faith.ambarella import AmbarellaClient, AmbarellaError


class _LoopbackCamera:
    """Small loopback server that starts sessions and scripts one command reply."""

    def __init__(self, command_reply: bytes | None) -> None:
        self.command_reply = command_reply
        self.commands_seen: list[int] = []
        self.connection_count = 0
        self._stop = threading.Event()
        self._connections: list[socket.socket] = []
        self._handlers: list[threading.Thread] = []
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(4)
        self._listener.settimeout(0.05)
        self.port = self._listener.getsockname()[1]
        self._acceptor = threading.Thread(target=self._accept, daemon=True)
        self._acceptor.start()

    def __enter__(self) -> _LoopbackCamera:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        self._stop.set()
        self._listener.close()
        self._acceptor.join(timeout=1.0)
        for conn in self._connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        for handler in self._handlers:
            handler.join(timeout=1.0)

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connection_count += 1
            self._connections.append(conn)
            handler = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            self._handlers.append(handler)
            handler.start()

    def _handle(self, conn: socket.socket) -> None:
        decoder = json.JSONDecoder()
        buffer = ""
        conn.settimeout(0.05)
        with conn:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk.decode("utf-8", errors="replace")
                while buffer:
                    try:
                        request, end = decoder.raw_decode(buffer)
                    except json.JSONDecodeError:
                        break
                    buffer = buffer[end:]
                    msg_id = int(request.get("msg_id", 0))
                    self.commands_seen.append(msg_id)
                    if msg_id == 257:
                        reply = b'{"rval":0,"msg_id":257,"param":1}'
                    elif self.command_reply is None:
                        continue
                    else:
                        reply = self.command_reply
                    try:
                        conn.sendall(reply)
                    except OSError:
                        break


class AmbarellaErrorTests(unittest.TestCase):
    def test_error_interface_is_backward_compatible(self) -> None:
        plain = AmbarellaError("plain message")
        self.assertIsInstance(plain, RuntimeError)
        self.assertEqual(str(plain), "plain message")
        self.assertEqual(plain.code, "camera_error")
        self.assertIsNone(plain.hint)

        detailed = AmbarellaError("details", code="example_code", hint="Try again")
        self.assertEqual(str(detailed), "details")
        self.assertEqual(detailed.code, "example_code")
        self.assertEqual(detailed.hint, "Try again")

    def test_connection_timeout_is_unreachable_with_cautious_hint(self) -> None:
        client = AmbarellaClient("127.0.0.1", port=7878, timeout=0.1)
        with patch(
            "faith.ambarella.socket.create_connection",
            side_effect=socket.timeout("timed out"),
        ) as create_connection:
            with self.assertRaises(AmbarellaError) as raised:
                client.connect()

        error = raised.exception
        create_connection.assert_called_once()
        self.assertEqual(error.code, "camera_unreachable")
        self.assertIn("unreachable", str(error).lower())
        self.assertIsNotNone(error.hint)
        assert error.hint is not None
        for text in ("drone", "remote", "power", "V3s", "go.sh/bridge", "laptop", "route"):
            self.assertIn(text, error.hint)
        self.assertIn("does not identify which part failed", error.hint)

    def test_loopback_refused_connection_has_specific_code(self) -> None:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()

        client = AmbarellaClient("127.0.0.1", port=port, timeout=0.5)
        with self.assertRaises(AmbarellaError) as raised:
            client.connect()

        error = raised.exception
        self.assertEqual(error.code, "camera_control_refused")
        self.assertIn("refused", str(error).lower())
        self.assertIsNotNone(error.hint)

    def test_accepted_socket_without_reply_times_out_without_reconnect(self) -> None:
        with _LoopbackCamera(command_reply=None) as server:
            client = AmbarellaClient("127.0.0.1", port=server.port, timeout=0.2)
            try:
                client.start_session()
                with self.assertRaises(AmbarellaError) as raised:
                    client.call(11)

                error = raised.exception
                self.assertEqual(error.code, "camera_response_timeout")
                self.assertIn("JSON reply", str(error))
                self.assertIsNotNone(error.hint)
                assert error.hint is not None
                self.assertIn("TCP connection was accepted", error.hint)
                self.assertIn("no timely JSON reply", error.hint)
                self.assertIn("Retry", error.hint)
                self.assertIn("camera service", error.hint)
                self.assertIn("relay", error.hint)
                self.assertEqual(server.commands_seen, [257, 11])
                self.assertEqual(server.connection_count, 1)
            finally:
                client.close()

    def test_nonzero_rval_is_command_rejected(self) -> None:
        reply = b'{"rval":-9,"msg_id":11}'
        with _LoopbackCamera(command_reply=reply) as server:
            client = AmbarellaClient("127.0.0.1", port=server.port, timeout=0.5)
            try:
                client.start_session()
                with self.assertRaises(AmbarellaError) as raised:
                    client.call(11)

                error = raised.exception
                self.assertEqual(error.code, "camera_command_rejected")
                self.assertIn("rval=-9", str(error))
                self.assertIn("msg_id=11", str(error))
                self.assertIsNotNone(error.hint)
                assert error.hint is not None
                self.assertIn("supported", error.hint)
                self.assertEqual(server.commands_seen, [257, 11])
            finally:
                client.close()

    def test_malformed_reply_is_protocol_error_without_reconnect(self) -> None:
        with _LoopbackCamera(command_reply=b"not-json") as server:
            client = AmbarellaClient("127.0.0.1", port=server.port, timeout=0.5)
            try:
                client.start_session()
                with self.assertRaises(AmbarellaError) as raised:
                    client.call(11)

                error = raised.exception
                self.assertEqual(error.code, "camera_protocol_error")
                self.assertIn("Malformed JSON", str(error))
                self.assertIsNotNone(error.hint)
                assert error.hint is not None
                self.assertIn("invalid or unexpected JSON", error.hint)
                self.assertEqual(server.commands_seen, [257, 11])
                self.assertEqual(server.connection_count, 1)
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
