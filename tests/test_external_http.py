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
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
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
        for method, path in (
            ("POST", "/metrics"),
            ("POST", f"/sub/{TOKEN}"),
            ("HEAD", "/metrics"),
            ("GET", "/unknown"),
        ):
            status, headers, body = self.request(method, path)
            self.assertEqual(status, 404)
            self.assertEqual(headers["content-length"], "10")
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(body, b"" if method == "HEAD" else b"Not found\n")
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
        self.assertEqual(self.request("GET", "/%6detrics")[2], metrics)
        self.assertEqual(self.request("GET", "/sub/" + "%41" * 43)[2], b"vless://example\n")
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
        for path in (f"/sub/{TOKEN}", "/metrics"):
            with self.subTest(path=path):
                with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
                    connection.sendall(
                        (
                            f"HEAD {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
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

    def test_duplicate_authorization_headers_are_not_accepted_as_bearer(self) -> None:
        (self.directory / "snapshot.json").write_text(json.dumps({"links": ["vless://example"]}))
        for path, expected in (("/sub", 404), (f"/sub/{TOKEN}", 200)):
            with self.subTest(path=path):
                with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
                    request = (
                        f"GET {path} HTTP/1.1\r\nHost: localhost\r\n"
                        f"Authorization: Bearer {BEARER}\r\n"
                        "Authorization: invalid\r\nConnection: close\r\n\r\n"
                    )
                    connection.sendall(request.encode())
                    chunks = []
                    while chunk := connection.recv(4096):
                        chunks.append(chunk)
                headers, body = b"".join(chunks).split(b"\r\n\r\n", 1)
                self.assertTrue(headers.startswith(f"HTTP/1.1 {expected} ".encode()))
                self.assertIn(b"cache-control: no-store\r\n", headers.lower() + b"\r\n")
                self.assertEqual(body, b"Not found\n" if expected == 404 else b"vless://example\n")

    def test_cached_credential_expires_without_file_change(self) -> None:
        candidate = self.directory / "clients.tmp"
        records = json.loads((self.directory / "clients.json").read_text())
        records["path"]["expires_at"] = time.time() + 0.3
        candidate.write_text(json.dumps(records), encoding="utf-8")
        candidate.replace(self.directory / "clients.json")
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 503)
        time.sleep(0.35)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 404)

    def test_concurrent_atomic_publication_and_rotation(self) -> None:
        old, new = b"vless://old.example:443\n", b"vless://new.example:443\n"
        snapshot = self.directory / "snapshot.json"

        def publish(content: bytes) -> None:
            candidate = self.directory / "snapshot.tmp"
            candidate.write_text(json.dumps({"links": [content.decode().strip()]}))
            candidate.replace(snapshot)

        publish(old)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[2], old)

        start = threading.Barrier(7)

        def reader(index: int) -> None:
            start.wait(timeout=5)
            for _ in range(30):
                path, authorization = (
                    (f"/sub/{TOKEN}", "") if index % 2 == 0 else ("/sub", f"Bearer {BEARER}")
                )
                status, _, body = self.request("GET", path, authorization)
                if index % 2 == 0 and status == 404:
                    self.assertEqual(body, b"Not found\n")
                    continue
                self.assertEqual(status, 200)
                if index % 2:
                    body = base64.b64decode(body)
                self.assertIn(body, (old, new))

        with ThreadPoolExecutor(max_workers=7) as pool:
            readers = [pool.submit(reader, index) for index in range(6)]
            start.wait(timeout=5)
            for index in range(80):
                publish(new if index % 2 else old)
                if index == 40:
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
            for future in readers:
                future.result(timeout=15)
        publish(new)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 404)
        self.assertEqual(self.request("GET", f"/sub/{replacement}")[2], new)
        self.assertEqual(base64.b64decode(self.request("GET", "/sub", f"Bearer {BEARER}")[2]), new)

    def test_atomic_replacement_with_unchanged_mtime_is_visible(self) -> None:
        snapshot = self.directory / "snapshot.json"
        snapshot.write_text(json.dumps({"links": ["vless://old:443"]}))
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[2], b"vless://old:443\n")
        stamp = snapshot.stat().st_mtime_ns
        replacement = self.directory / "snapshot.tmp"
        replacement.write_text(json.dumps({"links": ["vless://new:443"]}))
        os.utime(replacement, ns=(stamp, stamp))
        replacement.replace(snapshot)
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[2], b"vless://new:443\n")

    def test_invalid_state_returns_reference_errors_and_recovers(self) -> None:
        def replace(path: Path, content: str) -> None:
            candidate = path.with_suffix(".tmp")
            candidate.write_text(content)
            candidate.replace(path)

        snapshot = self.directory / "snapshot.json"
        tokens = self.directory / "clients.json"
        replace(snapshot, "{invalid")
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 503)
        self.assertEqual(self.request("GET", "/metrics")[0], 503)
        replace(snapshot, json.dumps({"links": "abc"}))
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[2], b"a\nb\nc\n")
        replace(tokens, "{invalid")
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 503)
        self.assertEqual(self.request("GET", "/sub/invalid")[0], 404)
        replace(tokens, json.dumps({"bad": {"digest": 1}}))
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[0], 404)
        self.write_tokens({"path": (TOKEN, "plain", "path")})
        self.assertEqual(self.request("GET", f"/sub/{TOKEN}")[2], b"a\nb\nc\n")

    def test_sigterm_drains_active_subscription_response(self) -> None:
        link = "vless://" + "x" * (8 * 1024 * 1024)
        (self.directory / "snapshot.json").write_text(json.dumps({"links": [link]}))
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request("GET", f"/sub/{TOKEN}")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.process.terminate()
            self.assertEqual(response.read(), (link + "\n").encode())
            self.assertEqual(self.process.wait(timeout=10), 0)
        finally:
            connection.close()

    @unittest.skipUnless(os.environ.get("LIBERTY_SERVER"), "Rust server adapter is not built")
    def test_sigterm_bounds_drain_for_stalled_reader(self) -> None:
        link = "vless://" + "x" * (8 * 1024 * 1024)
        (self.directory / "snapshot.json").write_text(json.dumps({"links": [link]}))
        with socket.socket() as connection:
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            connection.settimeout(10)
            connection.connect(("127.0.0.1", self.port))
            connection.sendall((f"GET /sub/{TOKEN} HTTP/1.1\r\nHost: localhost\r\n\r\n").encode())
            self.assertTrue(connection.recv(512).startswith(b"HTTP/1.1 200 "))
            started = time.monotonic()
            self.process.terminate()
            time.sleep(0.2)
            self.assertIsNone(self.process.poll())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                        time.sleep(0.02)
                except OSError:
                    break
            else:
                self.fail("Server continued accepting connections after shutdown")
            self.assertEqual(self.process.wait(timeout=9.8), 0)
            self.assertLess(time.monotonic() - started, 10)


if __name__ == "__main__":
    unittest.main()
