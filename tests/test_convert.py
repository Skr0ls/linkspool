"""Tests for the pure Xray profile to proxy URI conversion."""

from __future__ import annotations

import unittest
from urllib.parse import parse_qs, unquote, urlsplit

from liberty_converter.convert import (
    ConversionError,
    convert,
    format_host,
    validate_port,
    vless_uri,
)

VLESS_OUTBOUND = {
    "protocol": "vless",
    "settings": {
        "vnext": [
            {
                "address": "example.com",
                "port": 443,
                "users": [
                    {
                        "id": "00000000-0000-0000-0000-000000000001",
                        "encryption": "none",
                        "flow": "xtls-rprx-vision",
                    }
                ],
            }
        ],
    },
    "streamSettings": {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
            "serverName": "example.org",
            "publicKey": "example-public-key",
            "shortId": "abcdef",
            "fingerprint": "chrome",
        },
    },
}


def shadowsocks_outbound() -> dict:
    return {
        "protocol": "shadowsocks",
        "settings": {
            "servers": [
                {
                    "address": "example.com",
                    "port": 8388,
                    "method": "aes-256-gcm",
                    "password": "test-password",
                }
            ]
        },
    }


class VlessTests(unittest.TestCase):
    def test_vless_reality(self) -> None:
        uri = vless_uri(VLESS_OUTBOUND, "🇫🇷 Франция")
        parsed = urlsplit(uri)
        params = parse_qs(parsed.query)

        self.assertEqual(parsed.scheme, "vless")
        self.assertEqual(parsed.hostname, "example.com")
        self.assertEqual(parsed.port, 443)
        self.assertEqual(unquote(parsed.fragment), "🇫🇷 Франция")
        self.assertEqual(params["security"], ["reality"])
        self.assertEqual(params["pbk"], ["example-public-key"])
        self.assertEqual(params["flow"], ["xtls-rprx-vision"])

    def test_vless_requires_reality(self) -> None:
        outbound = {
            **VLESS_OUTBOUND,
            "streamSettings": {"network": "tcp", "security": "tls"},
        }

        with self.assertRaisesRegex(ConversionError, "Unsupported security"):
            vless_uri(outbound, "TLS profile")

    def test_vless_rejects_unmapped_reality_settings(self) -> None:
        stream = {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                **VLESS_OUTBOUND["streamSettings"]["realitySettings"],
                "unknownOption": True,
            },
        }
        outbound = {**VLESS_OUTBOUND, "streamSettings": stream}

        with self.assertRaisesRegex(ConversionError, "Unmapped Reality settings"):
            vless_uri(outbound, "Reality profile")

    def test_vless_rejects_multiple_servers(self) -> None:
        servers = VLESS_OUTBOUND["settings"]["vnext"]
        outbound = {
            **VLESS_OUTBOUND,
            "settings": {"vnext": [servers[0], servers[0]]},
        }

        with self.assertRaisesRegex(ConversionError, "Multiple VLESS servers"):
            vless_uri(outbound, "Duplicate server")


class ShadowsocksTests(unittest.TestCase):
    def test_shadowsocks(self) -> None:
        uri = convert_one(shadowsocks_outbound(), "🇮🇹 Италия SS")

        self.assertTrue(uri.startswith("ss://"))
        self.assertIn("example.com:8388", uri)
        self.assertEqual(unquote(urlsplit(uri).fragment), "🇮🇹 Италия SS")

    def test_shadowsocks_rejects_plugins(self) -> None:
        outbound = shadowsocks_outbound()
        outbound["settings"]["servers"][0]["plugin"] = "obfs-local"

        from liberty_converter.convert import shadowsocks_uri

        with self.assertRaisesRegex(ConversionError, "plugins are unsupported"):
            shadowsocks_uri(outbound, "SS plugin")


class HostAndPortTests(unittest.TestCase):
    def test_ipv6_host_is_bracketed(self) -> None:
        self.assertEqual(format_host("2001:db8::1"), "[2001:db8::1]")
        self.assertEqual(format_host("[2001:db8::1]"), "[2001:db8::1]")
        self.assertEqual(format_host("example.com"), "example.com")

    def test_missing_host_is_rejected(self) -> None:
        for host in (None, "", 42):
            with (
                self.subTest(host=host),
                self.assertRaisesRegex(ConversionError, "Missing server address"),
            ):
                format_host(host)  # type: ignore[arg-type]

    def test_invalid_port_is_rejected(self) -> None:
        for port in (0, 65536, -1, "443", None, True):
            with (
                self.subTest(port=port),
                self.assertRaisesRegex(ConversionError, "Invalid server port"),
            ):
                validate_port(port)  # type: ignore[arg-type]

    def test_valid_port_is_returned(self) -> None:
        for port in (1, 443, 65535):
            self.assertEqual(validate_port(port), port)


class ConvertTests(unittest.TestCase):
    def test_balancer_is_skipped(self) -> None:
        config = {
            "routing": {"balancers": [{"tag": "Auto_Balancer"}]},
            "outbounds": [],
        }

        from liberty_converter.convert import get_single_proxy

        with self.assertRaisesRegex(ConversionError, "Balancer profile"):
            get_single_proxy(config)

    def test_section_headers_and_failures_are_reported(self) -> None:
        configs = [
            {"remarks": "⬇️ Europe", "outbounds": []},
            {"remarks": "SS", "outbounds": [shadowsocks_outbound()]},
            {"remarks": "Broken", "outbounds": []},
        ]
        messages: list[str] = []

        links, skipped = convert(configs, log=messages.append)

        self.assertEqual(len(links), 1)
        self.assertEqual(
            skipped,
            [
                ("⬇️ Europe", "Section header"),
                ("Broken", "Expected one proxy outbound, found 0"),
            ],
        )
        self.assertTrue(any(message.startswith("[OK] SS") for message in messages))
        self.assertTrue(any(message.startswith("[SKIP] Broken") for message in messages))

    def test_unnamed_profiles_get_indexed_names(self) -> None:
        links, skipped = convert([{"outbounds": [shadowsocks_outbound()]}])

        self.assertEqual(skipped, [])
        self.assertEqual(unquote(urlsplit(links[0]).fragment), "Server 1")


def convert_one(outbound: dict, name: str) -> str:
    links, skipped = convert([{"remarks": name, "outbounds": [outbound]}])
    assert not skipped, skipped
    return links[0]


if __name__ == "__main__":
    unittest.main()
