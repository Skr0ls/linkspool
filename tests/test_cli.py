"""Tests for the command line interface and output handling."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from liberty_converter.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "sample-xray.json"


def run_cli(*args: str) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(list(args))
    return code, stdout.getvalue(), stderr.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)

    def test_plain_output(self) -> None:
        output = self.directory / "liberty.txt"

        code, stdout, stderr = run_cli("--input", str(FIXTURE), "--output", str(output))

        self.assertEqual(code, 0)
        lines = output.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("vless://"))
        self.assertIn("[SKIP]", stderr)
        self.assertIn("Exported 3 nodes; skipped 2 profiles", stdout)

    def test_base64_output(self) -> None:
        output = self.directory / "liberty.b64"

        code, _, _ = run_cli("--input", str(FIXTURE), "--output", str(output), "--format", "base64")

        self.assertEqual(code, 0)
        decoded = base64.b64decode(output.read_text(encoding="utf-8")).decode("utf-8")
        self.assertTrue(decoded.startswith("vless://"))
        self.assertTrue(decoded.endswith("\n"))

    def test_strict_mode_fails_when_profiles_are_skipped(self) -> None:
        output = self.directory / "liberty.txt"

        code, _, stderr = run_cli("--input", str(FIXTURE), "--output", str(output), "--strict")

        self.assertEqual(code, 1)
        self.assertIn("Strict mode: 2 profiles were skipped", stderr)
        self.assertFalse(output.exists())

    def test_strict_mode_passes_without_skips(self) -> None:
        source = self.directory / "clean.json"
        source.write_text(
            json.dumps(json.loads(FIXTURE.read_text(encoding="utf-8"))[1:2]),
            encoding="utf-8",
        )
        output = self.directory / "liberty.txt"

        code, _, _ = run_cli("--input", str(source), "--output", str(output), "--strict")

        self.assertEqual(code, 0)
        self.assertTrue(output.exists())

    def test_no_compatible_nodes_fails(self) -> None:
        source = self.directory / "empty.json"
        source.write_text("[]", encoding="utf-8")

        code, _, stderr = run_cli("--input", str(source))

        self.assertEqual(code, 1)
        self.assertIn("No compatible nodes found", stderr)

    def test_missing_input_file_fails(self) -> None:
        code, _, stderr = run_cli("--input", str(self.directory / "missing.json"))

        self.assertEqual(code, 1)
        self.assertIn("ERROR:", stderr)

    def test_atomic_write_leaves_no_temporary_files(self) -> None:
        output = self.directory / "nested" / "liberty.txt"

        code, _, _ = run_cli("--input", str(FIXTURE), "--output", str(output))

        self.assertEqual(code, 0)
        self.assertEqual(sorted(path.name for path in output.parent.iterdir()), ["liberty.txt"])

    def test_existing_output_survives_failed_run(self) -> None:
        output = self.directory / "liberty.txt"
        output.write_text("previous\n", encoding="utf-8")
        source = self.directory / "empty.json"
        source.write_text("[]", encoding="utf-8")

        code, _, _ = run_cli("--input", str(source), "--output", str(output))

        self.assertEqual(code, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), "previous\n")


class ParserTests(unittest.TestCase):
    def test_source_is_required(self) -> None:
        with self.assertRaises(SystemExit):
            run_cli()

    def test_url_and_input_are_mutually_exclusive(self) -> None:
        with self.assertRaises(SystemExit):
            run_cli("--url", "https://example.com", "--input", str(FIXTURE))

    def test_version_flag(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as raised:
            main(["--version"])

        self.assertEqual(raised.exception.code, 0)
        self.assertIn("liberty-converter", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
