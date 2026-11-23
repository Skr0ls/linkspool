"""Run the same process-level CLI contract against either implementation.

Set LIBERTY_CLI to a shell-style executable and argument list to test another
implementation; by default the pinned Python implementation is exercised.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "benchmarks" / "fixtures"


class ExternalCliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        command = shlex.split(os.environ.get("LIBERTY_CLI", ""))
        if not command:
            command = [sys.executable, "-m", "liberty_converter.cli"]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        return subprocess.run(command + list(args), cwd=ROOT, env=env, capture_output=True)

    def test_public_corpus_bytes_and_private_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for fmt in ("plain", "base64"):
                with self.subTest(format=fmt):
                    output = Path(directory) / fmt
                    result = self.run_cli(
                        "--input",
                        str(FIXTURES / "initial.json"),
                        "--output",
                        str(output),
                        "--format",
                        fmt,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        output.read_bytes(), (FIXTURES / f"initial.{fmt}").read_bytes()
                    )
                    self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_strict_skip_keeps_previous_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            output.write_bytes(b"previous\n")
            result = self.run_cli(
                "--input",
                str(ROOT / "tests" / "fixtures" / "sample-xray.json"),
                "--output",
                str(output),
                "--strict",
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"Strict mode: 2 profiles were skipped", result.stderr)
            self.assertIn(b"[SKIP] Auto (balancer): Balancer profile", result.stderr)
            self.assertEqual(output.read_bytes(), b"previous\n")

    def test_malformed_input_preserves_previous_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.json"
            output = Path(directory) / "output"
            source.write_text("{invalid", encoding="utf-8")
            output.write_bytes(b"previous\n")
            result = self.run_cli("--input", str(source), "--output", str(output))
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"ERROR:", result.stderr)
            self.assertEqual(output.read_bytes(), b"previous\n")


if __name__ == "__main__":
    unittest.main()
