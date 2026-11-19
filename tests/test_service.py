"""Exercise refresh, publication, and credential handling together."""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from threading import Event
from unittest.mock import patch

from liberty_converter.convert import ConversionError
from liberty_converter.fetch import HttpsRedirectHandler
from liberty_converter.refresh import Settings, fetch_with_retries, refresh_once
from liberty_converter.service_state import lock, read_state, write_state
from liberty_converter.serving import create_app
from liberty_converter.tokens import TOKEN_PATTERN, update_tokens

FIXTURE = Path(__file__).with_name("fixtures") / "sample-xray.json"


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.snapshot = directory / "snapshot.json"
        self.status = directory / "refresh.json"
        self.tokens = directory / "clients.json"
        self.app = create_app(self.snapshot, self.status, self.tokens)

    def request(
        self, path: str, authorization: str = "", method: str = "GET"
    ) -> tuple[str, dict[str, str], bytes]:
        result: list[tuple[str, dict[str, str]]] = []

        def start_response(status: str, headers: list[tuple[str, str]]) -> None:
            result.append((status, dict(headers)))

        body = b"".join(
            self.app(
                {
                    "PATH_INFO": path,
                    "REQUEST_METHOD": method,
                    "HTTP_AUTHORIZATION": authorization,
                },
                start_response,
            )
        )
        return (*result[0], body)

    def issue(
        self, name: str, fmt: str = "plain", auth: str = "path", expires_in: int | None = None
    ) -> str:
        issued = update_tokens(
            argparse.Namespace(
                command="issue", client=name, format=fmt, auth=auth, expires_in=expires_in
            ),
            self.tokens,
        )
        assert issued is not None
        return issued[0]

    def refresh(self, configs: list[object] | None, settings: Settings | None = None) -> str:
        output = io.StringIO()
        with (
            patch("liberty_converter.refresh.fetch_with_retries", return_value=configs),
            contextlib.redirect_stdout(output),
        ):
            refresh_once(settings or Settings(), Event(), self.snapshot, self.status)
        return output.getvalue()

    def test_lifecycle_keeps_last_good_and_rotates_one_client(self) -> None:
        plain = self.issue("iphone")
        encoded = self.issue("throne", "base64")
        self.assertRegex(plain, TOKEN_PATTERN)
        self.assertNotIn(plain, self.tokens.read_text())
        plain_path = f"/sub/{plain}"
        self.assertEqual(self.request(plain_path)[0], "503 Service Unavailable")
        self.assertEqual(self.request(f"/sub/{'A' * 43}")[0], "404 Not Found")

        profiles = json.loads(FIXTURE.read_text())
        self.assertIn("refresh_published", self.refresh(profiles))
        status, headers, original = self.request(plain_path)
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(base64.b64decode(self.request(f"/sub/{encoded}")[2]), original)
        self.assertEqual(self.snapshot.stat().st_mode & 0o777, 0o600)

        changed = json.loads(json.dumps(profiles).replace("example.com", "updated.test"))
        self.assertIn("refresh_published", self.refresh(changed))
        updated = self.request(plain_path)[2]
        self.assertNotEqual(updated, original)
        for candidate in (None, [], [None, {"outbounds": [None]}]):
            self.refresh(candidate)
            self.assertEqual(self.request(plain_path)[2], updated)
        self.app = create_app(self.snapshot, self.status, self.tokens)
        self.assertEqual(self.request(plain_path)[2], updated)
        self.assertIn(
            b"liberty_subscription_last_attempt_conversion_errors 2", self.request("/metrics")[2]
        )

        rotated = update_tokens(
            argparse.Namespace(command="rotate", client="iphone", expires_in=None), self.tokens
        )
        assert rotated is not None
        self.assertEqual(self.request(plain_path)[0], "404 Not Found")
        self.assertEqual(self.request(f"/sub/{rotated[0]}")[2], updated)
        self.assertEqual(base64.b64decode(self.request(f"/sub/{encoded}")[2]), updated)
        update_tokens(argparse.Namespace(command="revoke", client="throne"), self.tokens)
        self.assertEqual(self.request(f"/sub/{encoded}")[0], "404 Not Found")

    def test_bearer_requires_the_correct_route_and_honors_expiry(self) -> None:
        token = self.issue("header-client", auth="bearer", expires_in=30)
        self.assertEqual(self.request(f"/sub/{token}")[0], "404 Not Found")
        self.assertEqual(self.request("/sub", f"Bearer {token}")[0], "503 Service Unavailable")
        self.assertEqual(self.request("/sub", f"Bearer {token}", "POST")[0], "404 Not Found")
        with patch("liberty_converter.serving.time.time", return_value=time.time() + 31):
            self.assertEqual(self.request("/sub", f"Bearer {token}")[0], "404 Not Found")

    def test_validation_keeps_order_and_retains_snapshot_on_sharp_drop(self) -> None:
        profiles = json.loads(FIXTURE.read_text())
        self.assertIn("refresh_published", self.refresh(profiles))
        previous = read_state(self.snapshot)
        self.assertEqual(
            [link.split(":", 1)[0] for link in previous["links"]], ["vless", "ss", "hysteria2"]
        )
        self.assertIn("refresh_candidate_rejected", self.refresh(profiles[:1]))
        self.assertEqual(read_state(self.snapshot), previous)
        required = Settings(max_drop_percent=100, required_schemes=frozenset({"hysteria2"}))
        self.assertIn("refresh_candidate_rejected", self.refresh(profiles[:3], required))
        self.assertEqual(read_state(self.snapshot), previous)

    def test_single_flight_and_stale_state(self) -> None:
        write_state(self.snapshot, {"links": [], "published_at": int(time.time()) - 10})
        with lock(self.snapshot):
            self.assertIn("refresh_already_running", self.refresh(None))
        self.assertIn("subscription_stale", self.refresh(None, Settings(stale_after=1)))
        self.assertFalse(read_state(self.status)["successful"])

    def test_previous_snapshot_survives_interruption_before_rename(self) -> None:
        write_state(self.snapshot, {"first": True})
        with (
            patch.object(Path, "replace", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            write_state(self.snapshot, {"second": True})
        self.assertEqual(read_state(self.snapshot), {"first": True})

    def test_timeout_and_transient_error_retry_with_bounded_backoff(self) -> None:
        outcomes = [
            subprocess.TimeoutExpired("hidden", 30),
            subprocess.CompletedProcess([], 2),
            subprocess.CompletedProcess([], 0, stdout=b"[]"),
        ]
        stop = Event()
        with (
            patch.object(stop, "wait", return_value=False) as wait,
            patch("liberty_converter.refresh.subprocess.run", side_effect=outcomes) as run,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(fetch_with_retries(stop), [])
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0, 5, 15])
        self.assertEqual(run.call_count, 3)
        self.assertTrue(all(call.kwargs["timeout"] == 30 for call in run.call_args_list))

    def test_permanent_error_does_not_retry(self) -> None:
        with patch(
            "liberty_converter.refresh.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1),
        ) as run:
            self.assertIsNone(fetch_with_retries(Event()))
        run.assert_called_once()

    def test_rejects_insecure_redirect(self) -> None:
        req = urllib.request.Request("https://example.test/start")
        with self.assertRaises(ConversionError):
            HttpsRedirectHandler().redirect_request(
                req, None, 302, "Moved", {}, "http://example.test"
            )


if __name__ == "__main__":
    unittest.main()
