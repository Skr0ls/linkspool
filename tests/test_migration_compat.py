"""Verify rehearsal cleanup does not act on forged resource names."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks" / "migration_compat.py"
spec = importlib.util.spec_from_file_location("migration_compat", SCRIPT)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class MigrationCleanupTests(unittest.TestCase):
    def test_forged_volume_is_rejected_before_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            project = "libertymigration1234abcd"
            volumes = module.generated_volumes(project)
            volumes["rust_sub"] = "unrelated_volume"
            (directory / "state.json").write_text(
                json.dumps({"project": project, "volumes": volumes})
            )
            with patch.object(module.subprocess, "run") as run:
                with self.assertRaises(ValueError):
                    module.finish(directory)
                run.assert_not_called()

    def test_cleanup_keeps_unrelated_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "rehearsal"
            directory.mkdir()
            (directory / "tls").mkdir()
            (directory / "tls" / "key.pem").write_text("synthetic")
            (directory / "tls" / "unrelated").write_text("keep")
            (directory / "unrelated").write_text("keep")
            module.cleanup_files(directory)
            self.assertFalse((directory / "tls" / "key.pem").exists())
            self.assertEqual((directory / "tls" / "unrelated").read_text(), "keep")
            self.assertEqual((directory / "unrelated").read_text(), "keep")
