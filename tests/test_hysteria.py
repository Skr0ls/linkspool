"""Tests for Hysteria 2 profile conversion."""

from __future__ import annotations

import unittest
from urllib.parse import unquote, urlsplit

from liberty_converter.convert import ConversionError, hysteria_uri


def hysteria_outbound() -> dict:
    return {
        "protocol": "hysteria",
        "tag": "proxy",
        "settings": {"version": 2, "address": "hy.example.com", "port": 443},
        "streamSettings": {
            "network": "hysteria",
            "security": "tls",
            "hysteriaSettings": {"version": 2, "auth": "user:pass"},
            "tlsSettings": {
                "serverName": "hy.example.com",
                "fingerprint": "firefox",
                "alpn": ["h3"],
            },
            "finalmask": {"quicParams": {"congestion": "bbr", "debug": False}},
        },
    }


class HysteriaTests(unittest.TestCase):
    def test_builds_hysteria2_uri(self) -> None:
        uri = hysteria_uri(hysteria_outbound(), "🇷🇺 Россия")
        parsed = urlsplit(uri)

        self.assertEqual(parsed.scheme, "hysteria2")
        self.assertEqual(parsed.hostname, "hy.example.com")
        self.assertEqual(parsed.port, 443)
        self.assertEqual(parsed.username, "user")
        self.assertEqual(parsed.password, "pass")
        self.assertEqual(parsed.query, "sni=hy.example.com")
        self.assertEqual(unquote(parsed.fragment), "🇷🇺 Россия")

    def test_omits_sni_query_when_tls_settings_are_absent(self) -> None:
        outbound = hysteria_outbound()
        del outbound["streamSettings"]["tlsSettings"]

        uri = hysteria_uri(outbound, "No TLS settings")

        self.assertFalse(urlsplit(uri).query)

    def test_requires_version_two(self) -> None:
        outbound = hysteria_outbound()
        outbound["settings"]["version"] = 1

        with self.assertRaisesRegex(ConversionError, "Expected Hysteria version 2"):
            hysteria_uri(outbound, "v1 profile")

    def test_requires_hysteria_transport(self) -> None:
        outbound = hysteria_outbound()
        outbound["streamSettings"]["network"] = "tcp"

        with self.assertRaisesRegex(ConversionError, "hysteria transport with TLS"):
            hysteria_uri(outbound, "Wrong transport")

    def test_rejects_unmapped_fields(self) -> None:
        outbound = hysteria_outbound()
        outbound["settings"]["obfs"] = "salamander"

        with self.assertRaisesRegex(ConversionError, "Unmapped fields in Hysteria settings"):
            hysteria_uri(outbound, "Unmapped settings")

    def test_rejects_unexpected_alpn(self) -> None:
        outbound = hysteria_outbound()
        outbound["streamSettings"]["tlsSettings"]["alpn"] = ["h2"]

        with self.assertRaisesRegex(ConversionError, "Unsupported Hysteria ALPN"):
            hysteria_uri(outbound, "Wrong ALPN")

    def test_rejects_missing_authentication(self) -> None:
        outbound = hysteria_outbound()
        del outbound["streamSettings"]["hysteriaSettings"]["auth"]

        with self.assertRaisesRegex(ConversionError, "Missing Hysteria authentication"):
            hysteria_uri(outbound, "No auth")

    def test_quotes_credentials(self) -> None:
        outbound = hysteria_outbound()
        outbound["streamSettings"]["hysteriaSettings"]["auth"] = "us@er:p@ss:word"

        uri = hysteria_uri(outbound, "Quoted auth")

        self.assertEqual(urlsplit(uri).username, "us%40er")
        self.assertEqual(urlsplit(uri).password, "p%40ss%3Aword")


if __name__ == "__main__":
    unittest.main()
