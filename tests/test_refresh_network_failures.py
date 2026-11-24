"""Compare Python and Rust classification of real TLS connection failures."""

from __future__ import annotations

import os
import shlex
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("LIBERTY_REFRESH"), "Rust refresh adapter is not built")
class RefreshNetworkFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.cert = self.directory / "cert.pem"
        key = self.directory / "key.pem"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                str(key),
                "-out",
                str(self.cert),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(self.cert, key)

    def run_case(self, mode: str, trusted: bool, command: list[str], native: bool = False) -> int:
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(10)
        port = listener.getsockname()[1]
        (self.directory / "liberty_url").write_text(f"https://localhost:{port}/feed")
        errors: list[BaseException] = []

        def serve() -> None:
            try:
                with listener:
                    connection, _ = listener.accept()
                    with connection:
                        if mode == "reset":
                            connection.recv(1)
                            connection.setsockopt(
                                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                            )
                            return
                        try:
                            with self.context.wrap_socket(connection, server_side=True) as tls:
                                tls.settimeout(5)
                                tls.recv(16384)
                        except (ssl.SSLError, ConnectionResetError):
                            if trusted:
                                raise
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        env = os.environ.copy()
        env.update(PYTHONPATH=str(ROOT / "src"), NO_PROXY="localhost")
        if trusted:
            env["SSL_CERT_FILE"] = str(self.cert)
        else:
            env.pop("SSL_CERT_FILE", None)
        args = (
            [str(self.directory / "liberty_url")]
            if native
            else [str(self.directory), "--fetch-child"]
        )
        result = subprocess.run(command + args, env=env, capture_output=True, timeout=10)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors, errors)
        return result.returncode

    def test_empty_response_reset_and_certificate_failure(self) -> None:
        reference = [sys.executable, str(ROOT / "tests" / "contract_refresh.py")]
        native = shlex.split(os.environ["LIBERTY_REFRESH"])
        # The native adapter's private child command takes the URL-file path directly.
        wrapper = [*native, "__refresh-fetch"]
        for mode, trusted, expected in (
            ("empty", True, 2),
            ("reset", True, 2),
            ("empty", False, 1),
        ):
            with self.subTest(mode=mode, trusted=trusted):
                self.assertEqual(self.run_case(mode, trusted, reference), expected)
                self.assertEqual(self.run_case(mode, trusted, wrapper, native=True), expected)


if __name__ == "__main__":
    unittest.main()
