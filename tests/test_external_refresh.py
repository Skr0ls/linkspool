"""Exercise refresh publication over a local HTTPS origin."""

from __future__ import annotations

import json
import os
import shlex
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "fixtures" / "initial.json"


class Origin(BaseHTTPRequestHandler):
    body = CORPUS.read_bytes()

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(type(self).body)))
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class ExternalRefreshTests(unittest.TestCase):
    def test_rejected_refresh_preserves_last_good(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            cert, key = directory / "cert.pem", directory / "key.pem"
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
                    str(cert),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            (directory / "liberty_url").write_text(f"https://localhost:{server.server_port}/feed")
            command = shlex.split(os.environ.get("LIBERTY_REFRESH", ""))
            if not command:
                command = [sys.executable, str(ROOT / "tests" / "contract_refresh.py")]
            env = os.environ.copy()
            env.update(
                PYTHONPATH=str(ROOT / "src"), SSL_CERT_FILE=str(cert), REFRESH_INTERVAL_SECONDS="1"
            )
            process = subprocess.Popen(
                command + [str(directory)],
                cwd=ROOT,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                status = directory / "refresh.json"
                snapshot = directory / "snapshot.json"
                self.wait_for(
                    lambda: (
                        snapshot.exists()
                        and status.exists()
                        and json.loads(status.read_text()).get("successful") == 1
                    )
                )
                original = snapshot.read_bytes()
                Origin.body = b"[null]"
                self.wait_for(lambda: json.loads(status.read_text()).get("successful") == 0)
                self.assertEqual(snapshot.read_bytes(), original)
                self.assertEqual(json.loads(status.read_text())["conversion_errors"], 1)
            finally:
                Origin.body = CORPUS.read_bytes()
                process.terminate()
                process.wait(timeout=10)

    def wait_for(self, condition: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("Timed out waiting for refresh state")


if __name__ == "__main__":
    unittest.main()
