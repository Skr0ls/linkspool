"""Wire-level contract; LIBERTY_SERVER accepts state directory and port."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "A" * 43
BEARER = "B" * 43


@unittest.skipIf(sys.version_info < (3, 10), "Gunicorn 27 requires Python 3.10 or newer")
class ExternalHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.write_tokens(
            {"path": (TOKEN, "plain", "path"), "bearer": (BEARER, "base64", "bearer")}
        )
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        command = shlex.split(os.environ.get("LIBERTY_SERVER", ""))
        if not command:
            command = [sys.executable, str(ROOT / "tests" / "contract_server.py")]
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, (str(ROOT / "src"), env.get("PYTHONPATH")))
        )
        env["STALE_AFTER_SECONDS"] = "7200"
        self.process = subprocess.Popen(
            command + [str(self.directory), str(self.port)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop_server)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.1):
                    return
            except OSError:
                if self.process.poll() is not None:
                    self.fail("Contract server exited during startup")
                time.sleep(0.02)
        self.fail("Contract server did not start")

    def stop_server(self) -> None:
        self.process.terminate()
        self.process.wait(timeout=5)

    def write_tokens(self, tokens: dict[str, tuple[str, str, str]]) -> None:
        records = {
            client: {
                "digest": hashlib.sha256(token.encode()).hexdigest(),
                "format": fmt,
                "auth": auth,
                "expires_at": None,
            }
            for client, (token, fmt, auth) in tokens.items()
        }
        candidate = self.directory / "clients.tmp"
        candidate.write_text(json.dumps(records), encoding="utf-8")
        candidate.replace(self.directory / "clients.json")

    def request(
        self, method: str, path: str, authorization: str = ""
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, headers={"Authorization": authorization})
            response = connection.getresponse()
            return (
                response.status,
                {key.lower(): value for key, value in response.getheaders()},
                response.read(),
            )
        finally:
            connection.close()

    def test_wire_contract_and_rotation(self) -> None:
        status, headers, body = self.request("GET", f"/sub/{TOKEN}")
        self.assertEqual((status, body), (503, b"Subscription unavailable\n"))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["content-length"], str(len(body)))
        self.assertEqual(headers["content-type"], "text/plain; charset=utf-8")
        (self.directory / "snapshot.json").write_text(
            json.dumps(
                {
                    "links": ["vless://example"],
                    "published_at": 101,
                    "counts": {"vless": 1, "ss": 2, "hysteria2": 3},
                }
            )
        )
        (self.directory / "refresh.json").write_text(
            json.dumps(
                {
                    "started_at": 102,
                    "last_attempt": 103,
                    "successful": 1,
                    "intentional_skips": 4,
                    "conversion_errors": 5,
                }
            )
        )
        for path, authorization, expected in (
            (f"/sub/{TOKEN}", "", b"vless://example\n"),
            ("/sub", f"Bearer {BEARER}", base64.b64encode(b"vless://example\n") + b"\n"),
        ):
            status, headers, body = self.request("GET", path, authorization)
            self.assertEqual((status, body), (200, expected))
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(headers["content-length"], str(len(expected)))
            self.assertEqual(headers["content-type"], "text/plain; charset=utf-8")
        for method, path in (("POST", "/metrics"), ("GET", "/unknown")):
            status, headers, body = self.request(method, path)
            self.assertEqual(status, 404)
            self.assertEqual(headers["content-length"], "10")
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(body, b"Not found\n")
        status, headers, metrics = self.request("GET", "/metrics")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "text/plain; version=0.0.4; charset=utf-8")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["content-length"], str(len(metrics)))
        self.assertEqual(
            metrics,
            (
                b"liberty_subscription_last_success_timestamp_seconds 101\n"
                b"liberty_subscription_worker_first_attempt_timestamp_seconds 102\n"
                b"liberty_subscription_last_attempt_timestamp_seconds 103\n"
                b"liberty_subscription_last_attempt_successful 1\n"
                b"liberty_subscription_last_attempt_intentional_skips 4\n"
                b"liberty_subscription_last_attempt_conversion_errors 5\n"
                b"liberty_subscription_stale_after_seconds 7200\n"
                b'liberty_subscription_nodes{protocol="vless"} 1\n'
                b'liberty_subscription_nodes{protocol="ss"} 2\n'
                b'liberty_subscription_nodes{protocol="hysteria2"} 3\n'
            ),
        )
        command = shlex.split(os.environ.get("LIBERTY_TOKEN_ADMIN", ""))
        if not command:
            command = [sys.executable, str(ROOT / "tests" / "contract_token_admin.py")]
        env = os.environ.copy()
        env.update(PYTHONPATH=str(ROOT / "src"), SUBSCRIPTION_DOMAIN="example.test")
        rotation = subprocess.run(
            command + [str(self.directory), "rotate", "path"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(rotation.returncode, 0, rotation.stderr)
        replacement = rotation.stdout.strip().rsplit("/", 1)[-1]
        self.assertNotEqual(replacement, TOKEN)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 404)
        self.assertEqual(self.request("GET", f"/sub/{replacement}")[2], b"vless://example\n")
        self.assertEqual(self.request("GET", "/sub", f"Bearer {BEARER}")[0], 200)

    def test_head_wire_response(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
            connection.sendall(
                (
                    f"HEAD /sub/{TOKEN} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
                ).encode()
            )
            chunks = []
            while chunk := connection.recv(4096):
                chunks.append(chunk)
        headers, body = b"".join(chunks).split(b"\r\n\r\n", 1)
        self.assertTrue(headers.startswith(b"HTTP/1.1 404 "))
        self.assertIn(b"content-length: 10\r\n", headers.lower() + b"\r\n")
        self.assertIn(b"cache-control: no-store\r\n", headers.lower() + b"\r\n")
        self.assertEqual(body, b"")

    def test_cached_credential_expires_without_file_change(self) -> None:
        candidate = self.directory / "clients.tmp"
        records = json.loads((self.directory / "clients.json").read_text())
        records["path"]["expires_at"] = time.time() + 0.3
        candidate.write_text(json.dumps(records), encoding="utf-8")
        candidate.replace(self.directory / "clients.json")
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 503)
        time.sleep(0.35)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 404)


if __name__ == "__main__":
    unittest.main()
