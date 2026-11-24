"""Check reporting of historical and single-runtime benchmark results."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks" / "report.py"


class BenchmarkReportTests(unittest.TestCase):
    def test_historical_report_retains_comparisons(self) -> None:
        result = subprocess.run(
            [sys.executable, str(REPORT), str(ROOT / "benchmarks" / "results.json")],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("python minus rust, combined idle: 48.11 MiB", result.stdout)
        self.assertIn("tiny_http", result.stdout)

    def test_single_runtime_report_and_incomplete_rejection(self) -> None:
        result = subprocess.run(
            [sys.executable, str(REPORT), str(ROOT / "benchmarks" / "migration-results.json")],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("| rust-production |", result.stdout)
        self.assertNotIn("python minus", result.stdout)
        data = json.loads((ROOT / "benchmarks" / "migration-results.json").read_text())
        data["runs"] = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "incomplete.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            failure = subprocess.run(
                [sys.executable, str(REPORT), str(path)], capture_output=True, text=True
            )
        self.assertNotEqual(failure.returncode, 0)
        self.assertEqual(failure.stdout, "")
        self.assertIn("Incomplete rust-production trials", failure.stderr)


if __name__ == "__main__":
    unittest.main()
