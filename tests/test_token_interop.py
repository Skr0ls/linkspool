"""Verify both implementations can safely share Python-format state."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from liberty_converter.service_state import lock, read_state, write_state
from liberty_converter.serving import authorized_format

ROOT = Path(__file__).resolve().parents[1]
PYTHON_ADMIN = [sys.executable, str(ROOT / "tests" / "contract_token_admin.py")]


class TokenInteropTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.tokens = self.directory / "clients.json"
        self.native = shlex.split(os.environ.get("LIBERTY_TOKEN_ADMIN", "")) or PYTHON_ADMIN
        self.env = os.environ.copy()
        self.env.update(PYTHONPATH=str(ROOT / "src"), SUBSCRIPTION_DOMAIN="example.test")

    def run_admin(self, command: list[str], *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command + [str(self.directory), *args],
            env=self.env,
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def test_cross_runtime_rotation_expiration_and_revoke(self) -> None:
        issued = self.run_admin(
            PYTHON_ADMIN, "issue", "first", "--format", "base64", "--auth", "bearer"
        )
        self.assertEqual(issued.returncode, 0, issued.stderr)
        old = issued.stdout.split("Bearer ", 1)[1].strip()
        other = self.run_admin(self.native, "issue", "second", "--format", "plain")
        self.assertEqual(other.returncode, 0, other.stderr)
        survivor = other.stdout.strip().rsplit("/", 1)[-1]
        self.assertEqual(authorized_format("/sub", f"Bearer {old}", self.tokens), "base64")
        self.assertEqual(authorized_format(f"/sub/{survivor}", "", self.tokens), "plain")
        rotated = self.run_admin(self.native, "rotate", "first")
        self.assertEqual(rotated.returncode, 0, rotated.stderr)
        replacement = rotated.stdout.split("Bearer ", 1)[1].strip()
        self.assertIsNone(authorized_format("/sub", f"Bearer {old}", self.tokens))
        self.assertEqual(authorized_format("/sub", f"Bearer {replacement}", self.tokens), "base64")
        python_rotation = self.run_admin(PYTHON_ADMIN, "rotate", "second")
        self.assertEqual(python_rotation.returncode, 0, python_rotation.stderr)
        survivor = python_rotation.stdout.strip().rsplit("/", 1)[-1]
        self.assertEqual(authorized_format(f"/sub/{survivor}", "", self.tokens), "plain")
        state = read_state(self.tokens)
        state["first"]["expires_at"] = int(time.time()) - 1
        write_state(self.tokens, state)
        expired = self.run_admin(self.native, "rotate", "first")
        self.assertEqual(expired.returncode, 1)
        self.assertIn("Credential has expired", expired.stderr)
        renewed = self.run_admin(self.native, "rotate", "first", "--expires-in", "60")
        self.assertEqual(renewed.returncode, 0, renewed.stderr)
        renewed_token = renewed.stdout.split("Bearer ", 1)[1].strip()
        self.assertGreater(read_state(self.tokens)["first"]["expires_at"], time.time())
        self.assertEqual(
            authorized_format("/sub", f"Bearer {renewed_token}", self.tokens), "base64"
        )
        self.assertEqual(self.run_admin(PYTHON_ADMIN, "revoke", "first").returncode, 0)
        self.assertIsNone(authorized_format("/sub", f"Bearer {renewed_token}", self.tokens))
        self.assertEqual(authorized_format(f"/sub/{survivor}", "", self.tokens), "plain")

    def test_mixed_concurrent_issues_preserve_every_update(self) -> None:
        processes = [
            subprocess.Popen(
                (PYTHON_ADMIN if index % 2 == 0 else self.native)
                + [str(self.directory), "issue", f"client-{index}", "--format", "plain"],
                env=self.env,
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for index in range(12)
        ]
        for process in processes:
            _, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stderr)
        self.assertEqual(set(read_state(self.tokens)), {f"client-{index}" for index in range(12)})

    def test_admin_waits_for_python_lock(self) -> None:
        with lock(self.tokens):
            process = subprocess.Popen(
                self.native + [str(self.directory), "issue", "waiter", "--format", "plain"],
                env=self.env,
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            time.sleep(0.2)
            self.assertIsNone(process.poll())
        _, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0, stderr)
        self.assertIn("waiter", read_state(self.tokens))

    def test_invalid_state_and_arguments_do_not_replace_state(self) -> None:
        for value in (b"{invalid", b"[]", b'{"client":null}'):
            with self.subTest(value=value):
                self.tokens.write_bytes(value)
                result = self.run_admin(self.native, "rotate", "client")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(self.tokens.read_bytes(), value)
        self.tokens.write_bytes(b"{}")
        for args in (
            ("issue", "bad/name", "--format", "plain"),
            ("issue", "good", "--format", "plain", "--expires-in", "0"),
            ("issue", "good", "--format", "invalid"),
        ):
            result = self.run_admin(self.native, *args)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(self.tokens.read_bytes(), b"{}")

    @unittest.skipUnless(os.environ.get("LIBERTY_STATE_ADAPTER"), "Rust state adapter is not built")
    def test_snapshot_status_roundtrip_and_lock_contention(self) -> None:
        adapter = shlex.split(os.environ["LIBERTY_STATE_ADAPTER"])
        for filename, value in (
            (
                "snapshot.json",
                {"links": ["vless://example:443"], "counts": {"vless": 1}, "published_at": 123},
            ),
            (
                "refresh.json",
                {
                    "started_at": 100,
                    "last_attempt": 123,
                    "successful": 1,
                    "intentional_skips": 2,
                    "conversion_errors": 0,
                },
            ),
        ):
            source, target = self.directory / filename, self.directory / f"copy-{filename}"
            write_state(source, value)
            result = subprocess.run(
                adapter + ["copy", str(source), str(target)], capture_output=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(read_state(target), value)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with lock(self.tokens):
            result = subprocess.run(adapter + ["try-lock", str(self.tokens)], capture_output=True)
            self.assertEqual(result.returncode, 1)
        self.assertEqual(subprocess.run(adapter + ["try-lock", str(self.tokens)]).returncode, 0)
        process = subprocess.Popen(
            adapter + ["hold-lock", str(self.tokens)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertIsNotNone(process.stdout)
            self.assertEqual(process.stdout.readline().strip(), "locked")
            with self.assertRaises(BlockingIOError), lock(self.tokens, wait=False):
                self.fail("Rust lock did not block Python")
        finally:
            process.communicate("\n", timeout=5)
        self.assertEqual(process.returncode, 0)


if __name__ == "__main__":
    unittest.main()
