"""Compare process output for edge cases with the pinned Python reference."""

from __future__ import annotations

import copy
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / "tests" / "fixtures" / "sample-xray.json").read_text())


class CliParityTests(unittest.TestCase):
    def test_argument_errors_and_information(self) -> None:
        command = shlex.split(os.environ.get("LIBERTY_CLI", "")) or [
            sys.executable,
            "-m",
            "liberty_converter.cli",
        ]
        reference = [sys.executable, "-m", "liberty_converter.cli"]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        for args in (
            [],
            ["--help"],
            ["--version"],
            ["--input"],
            ["--input", "--strict"],
            ["--input", "x", "--url", "https://example.test"],
            ["--url", "https://example.test", "--input", "x"],
            ["--input", "x", "--format", "wrong"],
            ["--input", "x", "--unknown"],
            ["--input", "/this-path-does-not-exist/liberty.json"],
            ["--input", "-"],
            ["--help=unexpected"],
            ["--version=unexpected"],
            ["--strict=unexpected", "--input", "x"],
        ):
            with self.subTest(args=args):
                expected = subprocess.run(reference + args, env=env, capture_output=True)
                actual = subprocess.run(command + args, env=env, capture_output=True)
                expected_stdout, expected_stderr = expected.stdout, expected.stderr
                if os.environ.get("LIBERTY_CLI"):
                    # The Rust release has its own command name and format-focused help.
                    old = b"liberty-converter"
                    expected_stdout = (
                        expected_stdout.replace(old, b"linkspool")
                        .replace(b"\n                         [", b"\n                 [")
                        .replace(
                            b"Convert Liberty Xray JSON to Shadowrocket-compatible URI lists",
                            b"Convert Xray outbound JSON to VLESS, Shadowsocks, and Hysteria 2 "
                            b"URI lists in plain text or Base64",
                        )
                    )
                    expected_stderr = expected_stderr.replace(old, b"linkspool").replace(
                        b"\n                         [", b"\n                 ["
                    )
                if os.environ.get("LIBERTY_CLI") and sys.version_info < (3, 13):
                    expected_stdout = expected_stdout.replace(
                        b"  --output OUTPUT, -o OUTPUT\n                        Output file",
                        b"  --output, -o OUTPUT   Output file",
                    )
                self.assertEqual(
                    (actual.returncode, actual.stdout, actual.stderr),
                    (expected.returncode, expected_stdout, expected_stderr),
                )

    def test_profile_variants(self) -> None:
        base = SAMPLE[1]
        variants = []
        for mutation in (
            lambda p: p["outbounds"][0]["streamSettings"].update(network="ws"),
            lambda p: p["outbounds"][0]["streamSettings"].update(security="tls"),
            lambda p: p["outbounds"][0]["streamSettings"]["realitySettings"].update(extra=True),
            lambda p: p["outbounds"][0]["settings"]["vnext"][0].update(port=True),
            lambda p: p["outbounds"].append({"protocol": "freedom"}),
            lambda p: p.update(remarks="⬇️ Section"),
            lambda p: p.update(remarks=123),
            lambda p: p["outbounds"].append(None),
            lambda p: p["outbounds"][0]["streamSettings"]["realitySettings"].update(alpn="h3"),
            lambda p: p["outbounds"][0]["streamSettings"]["realitySettings"].update(
                alpn={"z": 1, "a": 2}
            ),
            lambda p: p["outbounds"][0]["settings"]["vnext"][0].update(users=[None]),
        ):
            profile = copy.deepcopy(base)
            mutation(profile)
            variants.append(profile)
        cases = [[base, item] for item in variants] + [[None, base], [base, {"outbounds": []}]]
        for mutation in (
            lambda p: p["outbounds"][0].pop("settings"),
            lambda p: p["outbounds"][0]["settings"].pop("vnext"),
            lambda p: p["outbounds"][0]["settings"].update(vnext=None),
            lambda p: p["outbounds"][0]["settings"]["vnext"][0].pop("address"),
            lambda p: p["outbounds"][0]["settings"]["vnext"][0].pop("port"),
            lambda p: p["outbounds"][0]["settings"]["vnext"][0]["users"][0].pop("id"),
            lambda p: p["outbounds"][0]["streamSettings"]["realitySettings"].pop("publicKey"),
            lambda p: p.update(routing=None),
        ):
            profile = copy.deepcopy(base)
            mutation(profile)
            cases.append([base, profile])
        for source_index, mutations in (
            (
                2,
                (
                    lambda p: p["outbounds"][0]["settings"]["servers"][0].update(plugin="x"),
                    lambda p: p["outbounds"][0]["settings"]["servers"][0].update(
                        address="2001:db8::1"
                    ),
                    lambda p: p["outbounds"][0]["settings"]["servers"][0].update(port=0),
                ),
            ),
            (
                3,
                (
                    lambda p: p["outbounds"][0]["settings"].update(version=1),
                    lambda p: p["outbounds"][0]["streamSettings"].update(network="tcp"),
                    lambda p: p["outbounds"][0]["streamSettings"]["tlsSettings"].update(
                        alpn=["h2"]
                    ),
                    lambda p: p["outbounds"][0]["streamSettings"]["hysteriaSettings"].update(
                        auth="a@b:c:d"
                    ),
                    lambda p: p["outbounds"][0]["settings"].update(extra=True),
                ),
            ),
        ):
            for mutation in mutations:
                profile = copy.deepcopy(SAMPLE[source_index])
                mutation(profile)
                cases.append([base, profile])
        command = shlex.split(os.environ.get("LIBERTY_CLI", ""))
        if not command:
            command = [sys.executable, "-m", "liberty_converter.cli"]
        reference = [sys.executable, "-m", "liberty_converter.cli"]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        with tempfile.TemporaryDirectory() as temporary:
            source, output = Path(temporary) / "input.json", Path(temporary) / "output"
            for case in cases:
                with self.subTest(case=case):
                    source.write_text(json.dumps(case), encoding="utf-8")
                    args = ["--input", str(source), "--output", str(output)]
                    expected = subprocess.run(reference + args, env=env, capture_output=True)
                    expected_output = output.read_bytes()
                    actual = subprocess.run(command + args, env=env, capture_output=True)
                    self.assertEqual(
                        (actual.returncode, actual.stdout, actual.stderr),
                        (expected.returncode, expected.stdout, expected.stderr),
                    )
                    self.assertEqual(output.read_bytes(), expected_output)

    def test_json_encodings_and_compact_output_flag(self) -> None:
        command = shlex.split(os.environ.get("LIBERTY_CLI", "")) or [
            sys.executable,
            "-m",
            "liberty_converter.cli",
        ]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        document = json.dumps([SAMPLE[1]], ensure_ascii=False)
        with tempfile.TemporaryDirectory() as temporary:
            source, output = Path(temporary) / "input.json", Path(temporary) / "output"
            expected = None
            for encoding in (
                "utf-8",
                "utf-8-sig",
                "utf-16",
                "utf-16-le",
                "utf-16-be",
                "utf-32",
                "utf-32-le",
                "utf-32-be",
            ):
                with self.subTest(encoding=encoding):
                    source.write_bytes(document.encode(encoding))
                    args = ["--input", str(source), f"-o{output}"]
                    reference = subprocess.run(
                        [sys.executable, "-m", "liberty_converter.cli", *args],
                        env=env,
                        capture_output=True,
                    )
                    self.assertEqual(reference.returncode, 0, reference.stderr)
                    expected = output.read_bytes()
                    actual = subprocess.run(command + args, env=env, capture_output=True)
                    self.assertEqual(
                        (actual.returncode, actual.stdout, actual.stderr),
                        (reference.returncode, reference.stdout, reference.stderr),
                    )
                    self.assertEqual(output.read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
