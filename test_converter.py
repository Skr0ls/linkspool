
#!/usr/bin/env python3

import importlib.util
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit, parse_qs


SCRIPT = Path(__file__).with_name("liberty-converter.py")

spec = importlib.util.spec_from_file_location(
    "liberty_converter", SCRIPT
)
converter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(converter)


class ConverterTests(unittest.TestCase):

    def test_vless_reality(self):
        outbound = {
            "protocol": "vless",
            "settings": {
                "vnext": [{
                    "address": "example.com",
                    "port": 443,
                    "users": [{
                        "id": "00000000-0000-0000-0000-000000000001",
                        "encryption": "none",
                        "flow": "xtls-rprx-vision",
                    }],
                }],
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

        uri = converter.vless_uri(outbound, "🇫🇷 Франция")
        parsed = urlsplit(uri)
        params = parse_qs(parsed.query)

        self.assertEqual(parsed.scheme, "vless")
        self.assertEqual(parsed.hostname, "example.com")
        self.assertEqual(parsed.port, 443)
        self.assertEqual(unquote(parsed.fragment), "🇫🇷 Франция")
        self.assertEqual(params["security"], ["reality"])
        self.assertEqual(params["pbk"], ["example-public-key"])
        self.assertEqual(params["flow"], ["xtls-rprx-vision"])

    def test_shadowsocks(self):
        outbound = {
            "protocol": "shadowsocks",
            "settings": {
                "servers": [{
                    "address": "example.com",
                    "port": 8388,
                    "method": "aes-256-gcm",
                    "password": "test-password",
                }]
            },
        }

        uri = converter.shadowsocks_uri(
            outbound, "🇮🇹 Италия SS"
        )

        self.assertTrue(uri.startswith("ss://"))
        self.assertIn("example.com:8388", uri)
        self.assertEqual(
            unquote(urlsplit(uri).fragment),
            "🇮🇹 Италия SS",
        )

    def test_balancer_is_skipped(self):
        config = {
            "routing": {
                "balancers": [{"tag": "Auto_Balancer"}]
            },
            "outbounds": [],
        }

        with self.assertRaises(converter.ConversionError):
            converter.get_single_proxy(config)


if __name__ == "__main__":
    unittest.main()
