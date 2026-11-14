"""Tests for loading profiles from files and HTTPS subscriptions."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from liberty_converter import fetch
from liberty_converter.convert import ConversionError
from liberty_converter.fetch import load_configs


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self, size: int = -1) -> bytes:
        return self.payload[:size] if size >= 0 else self.payload

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


class FileSourceTests(unittest.TestCase):
    def test_loads_profiles_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "sub.json")
            path.write_text(json.dumps([{"remarks": "Node"}]), encoding="utf-8")

            self.assertEqual(load_configs(input_path=str(path)), [{"remarks": "Node"}])

    def test_rejects_non_array_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "sub.json")
            path.write_text(json.dumps({"outbounds": []}), encoding="utf-8")

            with self.assertRaisesRegex(ConversionError, "Expected a JSON array"):
                load_configs(input_path=str(path))

    def test_requires_a_source(self) -> None:
        with self.assertRaisesRegex(ConversionError, "Missing subscription source"):
            load_configs()


class UrlSourceTests(unittest.TestCase):
    def test_rejects_plain_http(self) -> None:
        with self.assertRaisesRegex(ConversionError, "Only HTTPS"):
            load_configs(source_url="http://example.com/sub.json")

    def test_downloads_profiles_over_https(self) -> None:
        with mock.patch.object(
            fetch.urllib.request,
            "urlopen",
            return_value=FakeResponse(json.dumps([{"remarks": "Node"}]).encode()),
        ):
            self.assertEqual(
                load_configs(source_url="https://example.com/sub.json"),
                [{"remarks": "Node"}],
            )

    def test_rejects_oversized_subscription(self) -> None:
        oversized = b" " * (fetch.MAX_SUBSCRIPTION_BYTES + 1)
        with (
            mock.patch.object(
                fetch.urllib.request, "urlopen", return_value=FakeResponse(oversized)
            ),
            self.assertRaisesRegex(ConversionError, "exceeds 10 MiB"),
        ):
            load_configs(source_url="https://example.com/sub.json")


if __name__ == "__main__":
    unittest.main()
