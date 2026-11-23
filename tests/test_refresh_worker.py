"""Exercise the Rust worker with synthetic HTTPS and Python-format state."""

from __future__ import annotations

import json
import os
import shlex
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from liberty_converter.service_state import lock, read_state, write_state

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "benchmarks" / "fixtures" / "initial.json"
PLAIN = ROOT / "benchmarks" / "fixtures" / "initial.plain"


class Origin(BaseHTTPRequestHandler):
    body = CORPUS.read_bytes()
    codes: list[int] = []
    requests: list[float] = []
    stall = False
    arrived = threading.Event()
    release = threading.Event()
    redirect = ""

    def do_GET(self) -> None:
        cls = type(self)
        cls.requests.append(time.monotonic())
        code = cls.codes.pop(0) if cls.codes else 200
        self.send_response(code)
        if cls.redirect:
            self.send_header("Location", cls.redirect)
        self.send_header("Content-Length", str(len(cls.body)))
        self.end_headers()
        if cls.stall:
            cls.arrived.set()
            cls.release.wait(40)
        with suppress(BrokenPipeError, ConnectionResetError, ssl.SSLError):
            self.wfile.write(cls.body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@unittest.skipUnless(os.environ.get("LIBERTY_REFRESH"), "Rust refresh adapter is not built")
class RefreshWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        cert, key = self.directory / "cert.pem", self.directory / "key.pem"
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
        Origin.body = CORPUS.read_bytes()
        Origin.codes = []
        Origin.requests = []
        Origin.stall = False
        Origin.arrived.clear()
        Origin.release.clear()
        Origin.redirect = ""
        server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(Origin.release.set)
        (self.directory / "liberty_url").write_text(f"https://localhost:{server.server_port}/feed")
        self.snapshot = self.directory / "snapshot.json"
        self.status = self.directory / "refresh.json"
        self.old = {
            "links": PLAIN.read_text().splitlines(),
            "counts": {"vless": 40},
            "published_at": 1,
        }
        write_state(self.snapshot, self.old)
        write_state(self.status, {"started_at": 1, "last_attempt": 1, "successful": 1})
        self.env = os.environ.copy()
        self.env.update(
            SSL_CERT_FILE=str(cert), REFRESH_INTERVAL_SECONDS="3600", NO_PROXY="localhost"
        )
        self.command = shlex.split(os.environ["LIBERTY_REFRESH"]) + [str(self.directory)]

    def start(self, **settings: str) -> tuple[subprocess.Popen[bytes], Path]:
        log = self.directory / "worker.log"
        stream = log.open("wb")
        process = subprocess.Popen(
            self.command, cwd=ROOT, env={**self.env, **settings}, stdout=stream, stderr=stream
        )
        stream.close()
        self.addCleanup(self.stop, process)
        return process, log

    @staticmethod
    def stop(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)

    def wait_for(self, predicate: Callable[[], bool], timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("Timed out waiting for worker")

    def test_quality_thresholds_preserve_last_good(self) -> None:
        profiles = json.loads(CORPUS.read_text())
        for candidate, settings in (
            (profiles[:1], {}),
            (profiles[:1], {"MAX_NODE_DROP_PERCENT": "100", "REQUIRED_PROTOCOLS": "hysteria2"}),
            (profiles + [None], {"MAX_NODE_DROP_PERCENT": "100"}),
        ):
            with self.subTest(settings=settings):
                Origin.body = json.dumps(candidate).encode()
                write_state(self.status, {"started_at": 1, "last_attempt": 1, "successful": 1})
                process, log = self.start(**settings)
                self.wait_for(lambda path=log: "refresh_candidate_rejected" in path.read_text())
                self.assertEqual(read_state(self.snapshot), self.old)
                status = read_state(self.status)
                self.assertEqual(status["successful"], 0)
                self.assertEqual(status["conversion_errors"], int(candidate[-1] is None))
                self.stop(process)

    def test_intentional_skips_are_reported_on_publication(self) -> None:
        Origin.body = (ROOT / "tests" / "fixtures" / "sample-xray.json").read_bytes()
        process, log = self.start(
            MAX_NODE_DROP_PERCENT="100", REQUIRED_PROTOCOLS="vless,shadowsocks,hysteria2"
        )
        self.wait_for(lambda: "refresh_published" in log.read_text())
        status, snapshot = read_state(self.status), read_state(self.snapshot)
        self.assertEqual(status["successful"], 1)
        self.assertEqual(status["intentional_skips"], 2)
        self.assertEqual(status["conversion_errors"], 0)
        self.assertEqual(snapshot["counts"], {"vless": 1, "ss": 1, "hysteria2": 1})
        self.stop(process)

    def test_invalid_uri_cannot_replace_last_good(self) -> None:
        for address in ("node／name", "2001:db8::1%"):
            with self.subTest(address=address):
                profile = json.loads(CORPUS.read_text())[0]
                profile["outbounds"][0]["settings"]["vnext"][0]["address"] = address
                Origin.body = json.dumps([profile]).encode()
                write_state(self.snapshot, {"links": ["vless://valid:443"], "published_at": 1})
                previous = self.snapshot.read_bytes()
                write_state(self.status, {"started_at": 1})
                process, log = self.start()
                self.wait_for(lambda path=log: "refresh_candidate_rejected" in path.read_text())
                self.assertEqual(self.snapshot.read_bytes(), previous)
                status = read_state(self.status)
                self.assertEqual(
                    (
                        status["successful"],
                        status["intentional_skips"],
                        status["conversion_errors"],
                    ),
                    (0, 0, 0),
                )
                self.stop(process)

    def test_retry_then_success_and_permanent_failure(self) -> None:
        Origin.codes = [503, 200]
        process, log = self.start()
        self.wait_for(lambda: "refresh_published" in log.read_text(), timeout=10)
        self.assertEqual(len(Origin.requests), 2)
        self.assertGreaterEqual(Origin.requests[1] - Origin.requests[0], 4.5)
        self.assertEqual(read_state(self.status)["successful"], 1)
        self.stop(process)
        write_state(self.snapshot, self.old)
        Origin.requests = []
        Origin.codes = [400]
        process, log = self.start()
        self.wait_for(lambda: "refresh_download_failed" in log.read_text())
        self.assertEqual(len(Origin.requests), 1)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.stop(process)

    def test_sigterm_during_download_and_backoff(self) -> None:
        Origin.stall = True
        process, _ = self.start()
        self.assertTrue(Origin.arrived.wait(5))
        self.stop(process)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.assertEqual(read_state(self.status)["last_attempt"], 1)
        Origin.stall = False
        Origin.release.set()
        Origin.codes = [429]
        process, log = self.start()
        self.wait_for(lambda: "refresh_download_retryable_failure" in log.read_text())
        self.stop(process)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.assertEqual(read_state(self.status)["last_attempt"], 1)

    def test_invalid_settings_and_untrusted_tls_fail_safely(self) -> None:
        process, log = self.start(MAX_NODE_DROP_PERCENT="101")
        self.assertEqual(process.wait(timeout=5), 1)
        self.assertIn("invalid_refresh_settings", log.read_text())
        self.assertEqual(read_state(self.snapshot), self.old)
        process, log = self.start(SSL_CERT_FILE=str(self.directory / "missing-ca.pem"))
        self.wait_for(lambda: "refresh_download_failed" in log.read_text())
        self.assertEqual(read_state(self.snapshot), self.old)
        self.assertEqual(read_state(self.status)["successful"], 0)
        self.stop(process)

    def test_second_retry_waits_fifteen_seconds(self) -> None:
        Origin.codes = [503, 503, 200]
        process, log = self.start()
        self.wait_for(lambda: "refresh_published" in log.read_text(), timeout=27)
        self.assertEqual(len(Origin.requests), 3)
        self.assertGreaterEqual(Origin.requests[1] - Origin.requests[0], 4.5)
        self.assertGreaterEqual(Origin.requests[2] - Origin.requests[1], 14.5)
        self.assertEqual(read_state(self.status)["successful"], 1)
        self.stop(process)

    def test_download_timeout_is_retryable_and_preserves_snapshot(self) -> None:
        Origin.stall = True
        process, log = self.start()
        self.assertTrue(Origin.arrived.wait(5))
        self.wait_for(lambda: "refresh_download_timeout" in log.read_text(), timeout=35)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.assertEqual(read_state(self.status)["last_attempt"], 1)
        self.stop(process)

    def test_lock_and_rejected_redirect_and_oversize(self) -> None:
        with lock(self.snapshot):
            process, log = self.start()
            self.wait_for(lambda: "refresh_already_running" in log.read_text())
            self.assertEqual(Origin.requests, [])
            self.stop(process)
        Origin.codes = [302]
        Origin.redirect = "http://127.0.0.1:1/forbidden"
        process, log = self.start()
        self.wait_for(lambda: "refresh_download_failed" in log.read_text())
        self.assertEqual(len(Origin.requests), 1)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.stop(process)
        Origin.requests = []
        Origin.redirect = ""
        Origin.body = b" " * (10 * 1024 * 1024 + 1)
        process, log = self.start()
        self.wait_for(lambda: "refresh_download_failed" in log.read_text())
        self.assertEqual(len(Origin.requests), 1)
        self.assertEqual(read_state(self.snapshot), self.old)
        self.stop(process)
