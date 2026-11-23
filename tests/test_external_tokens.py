"""Exercise token administration through its process boundary."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ExternalTokenTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def run_admin(self, *args: str) -> subprocess.CompletedProcess[str]:
        command = shlex.split(os.environ.get("LIBERTY_TOKEN_ADMIN", ""))
        if not command:
            command = [sys.executable, str(ROOT / "tests" / "contract_token_admin.py")]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        env["SUBSCRIPTION_DOMAIN"] = "example.test"
        return subprocess.run(
            command + [str(self.directory), *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_issue_rotate_and_revoke_preserve_other_client(self) -> None:
        first = self.run_admin("issue", "first", "--format", "base64", "--auth", "bearer")
        second = self.run_admin("issue", "second", "--format", "plain")
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        original = first.stdout.split("Bearer ", 1)[1].strip()
        path = self.directory / "clients.json"
        before = json.loads(path.read_text())
        self.assertNotIn(original, path.read_text())
        self.assertEqual(before["first"]["digest"], hashlib.sha256(original.encode()).hexdigest())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        rotated = self.run_admin("rotate", "first")
        self.assertEqual(rotated.returncode, 0)
        replacement = rotated.stdout.split("Bearer ", 1)[1].strip()
        after = json.loads(path.read_text())
        self.assertNotEqual(original, replacement)
        self.assertEqual(after["first"]["format"], "base64")
        self.assertEqual(after["first"]["auth"], "bearer")
        self.assertEqual(after["second"], before["second"])
        self.assertEqual(self.run_admin("revoke", "first").returncode, 0)
        self.assertEqual(json.loads(path.read_text()), {"second": before["second"]})

    def test_duplicate_and_unknown_client_fail_without_changing_state(self) -> None:
        self.assertEqual(self.run_admin("issue", "first", "--format", "plain").returncode, 0)
        path = self.directory / "clients.json"
        previous = path.read_bytes()
        self.assertEqual(self.run_admin("issue", "first", "--format", "plain").returncode, 1)
        self.assertEqual(self.run_admin("rotate", "missing").returncode, 1)
        self.assertEqual(path.read_bytes(), previous)

    def test_concurrent_issues_do_not_lose_updates(self) -> None:
        command = shlex.split(os.environ.get("LIBERTY_TOKEN_ADMIN", ""))
        if not command:
            command = [sys.executable, str(ROOT / "tests" / "contract_token_admin.py")]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        env["SUBSCRIPTION_DOMAIN"] = "example.test"
        processes = [
            subprocess.Popen(
                command + [str(self.directory), "issue", f"client-{index}", "--format", "plain"],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for index in range(8)
        ]
        for process in processes:
            _, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stderr)
        clients = json.loads((self.directory / "clients.json").read_text())
        self.assertEqual(set(clients), {f"client-{index}" for index in range(8)})


if __name__ == "__main__":
    unittest.main()
