"""Exercise HTTPS CLI loading against a synthetic local origin."""

from __future__ import annotations

import os
import shlex
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "fixtures" / "initial.json"


class Origin(BaseHTTPRequestHandler):
    agents: list[str] = []
    insecure_url = ""
    insecure_hits = 0
    loop_hits = 0
    chain_hits = 0

    def do_GET(self) -> None:
        type(self).agents.append(self.headers.get("User-Agent", ""))
        if self.path == "/requires-agent" and self.agents[-1] != "Refresh Agent":
            self.send_error(406)
            return
        if self.path == "/downgraded":
            type(self).insecure_hits += 1
        if self.path == "/missing":
            self.send_error(404)
            return
        if self.path == "/loop":
            type(self).loop_hits += 1
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
            return
        if self.path.startswith("/chain/"):
            type(self).chain_hits += 1
            index = int(self.path.removeprefix("/chain/"))
            self.send_response(302)
            self.send_header("Location", f"/chain/{index + 1}")
            self.end_headers()
            return
        if self.path == "/insecure":
            self.send_response(302)
            self.send_header("Location", type(self).insecure_url)
            self.end_headers()
            return
        if self.path == "/slow-redirect":
            self.send_response(301)
            self.send_header("Location", "/good")
            self.end_headers()
            time.sleep(4)
            return
        if self.path.startswith("/redirect-"):
            self.send_response(int(self.path.removeprefix("/redirect-")))
            self.send_header("Location", "/good")
            self.end_headers()
            return
        status = int(self.path[1:]) if self.path[1:].isdigit() else 200
        body = (
            b" " * (10 * 1024 * 1024 + 1)
            if self.path in ("/large", "/404")
            else CORPUS.read_bytes()
        )
        self.send_response(status, "Café" if self.path == "/latin" else None)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError, ssl.SSLError):
            self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class CliHttpsTests(unittest.TestCase):
    def test_https_user_agent_size_and_errors(self) -> None:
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
            insecure = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
            Origin.insecure_url = f"http://127.0.0.1:{insecure.server_port}/downgraded"
            Origin.insecure_hits = 0
            Origin.loop_hits = 0
            Origin.chain_hits = 0
            threading.Thread(target=insecure.serve_forever, daemon=True).start()
            self.addCleanup(insecure.server_close)
            self.addCleanup(insecure.shutdown)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            candidate = shlex.split(os.environ.get("LIBERTY_CLI", ""))
            command = candidate or [
                sys.executable,
                "-m",
                "liberty_converter.cli",
            ]
            env = os.environ.copy()
            env.update(PYTHONPATH=str(ROOT / "src"), SSL_CERT_FILE=str(cert))
            output = directory / "output"
            url = f"https://localhost:{server.server_port}"
            result = subprocess.run(
                command
                + [
                    "--url",
                    url + "/good",
                    "--output",
                    str(output),
                    "--user-agent",
                    "Contract Agent",
                ],
                env=env,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_bytes(), (CORPUS.parent / "initial.plain").read_bytes())
            self.assertEqual(Origin.agents[-1], "Contract Agent")
            if candidate:
                secret = directory / "upstream-url"
                secret.write_text(url + "/requires-agent")
                worker = command + ["__refresh-fetch", str(secret)]
                worker_env = env.copy()
                worker_env.pop("UPSTREAM_USER_AGENT", None)
                default = subprocess.run(worker, env=worker_env, capture_output=True)
                self.assertEqual(default.returncode, 1)
                self.assertEqual(Origin.agents[-1], "Happ/1.0")
                worker_env["UPSTREAM_USER_AGENT"] = "Refresh Agent"
                custom = subprocess.run(worker, env=worker_env, capture_output=True)
                self.assertEqual(custom.returncode, 0)
                self.assertEqual(custom.stdout, CORPUS.read_bytes())
            previous = output.read_bytes()
            if candidate:
                result = subprocess.run(
                    command + ["--url", url + "/slow-redirect", "--output", str(output)],
                    env=env,
                    capture_output=True,
                    timeout=3,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_bytes(), previous)
            for path in (
                "/redirect-301",
                "/redirect-302",
                "/redirect-303",
                "/redirect-307",
                "/redirect-308",
                "/latin",
            ):
                result = subprocess.run(
                    command + ["--url", url + path, "--output", str(output)],
                    env=env,
                    capture_output=True,
                    timeout=10,
                )
                if path == "/redirect-308" and not (
                    candidate or hasattr(HTTPRedirectHandler, "http_error_308")
                ):
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(b"HTTP 308", result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_bytes(), previous)
            for path, message in (
                ("/missing", b"HTTP 404"),
                ("/large", b"exceeds 10 MiB"),
                ("/300", b"HTTP 300"),
                ("/302", b"HTTP 302"),
                ("/304", b"HTTP 304"),
                ("/404", b"HTTP 404"),
                ("/redirect-300", b"HTTP 300"),
                ("/redirect-304", b"HTTP 304"),
                ("/redirect-305", b"HTTP 305"),
            ):
                result = subprocess.run(
                    command + ["--url", url + path, "--output", str(output)],
                    env=env,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertEqual(output.read_bytes(), previous)
            result = subprocess.run(
                command + ["--url", url + "/loop", "--output", str(output)],
                env=env,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(output.read_bytes(), previous)
            self.assertEqual(Origin.loop_hits, 5)
            result = subprocess.run(
                command + ["--url", url + "/chain/0", "--output", str(output)],
                env=env,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(output.read_bytes(), previous)
            self.assertEqual(Origin.chain_hits, 11)
            result = subprocess.run(
                command + ["--url", url + "/insecure", "--output", str(output)],
                env=env,
                capture_output=True,
                timeout=10,
            )
            if os.environ.get("LIBERTY_CLI"):
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"Only HTTPS", result.stderr)
                self.assertEqual(Origin.insecure_hits, 0)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(Origin.insecure_hits, 1)
            self.assertEqual(output.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
