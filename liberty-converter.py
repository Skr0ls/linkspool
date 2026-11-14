#!/usr/bin/env python3
"""Convert Liberty Xray JSON profiles to standard proxy URI subscriptions."""  # noqa: EXE001

import argparse
import base64
import json
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode


JsonObject = Dict[str, Any]
SkippedProfile = Tuple[str, str]


class ConversionError(Exception):
    pass


def load_configs(
    source_url: Optional[str] = None,
    input_path: Optional[str] = None,
    user_agent: str = "Happ/1.0",
) -> List[JsonObject]:
    if source_url:
        if not source_url.startswith("https://"):
            raise ConversionError("Only HTTPS subscription URLs are accepted")

        request = urllib.request.Request(
            source_url,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
            },
        )

        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024:
                raise ConversionError("Subscription exceeds 10 MiB")
    elif input_path is not None:
        raw = Path(input_path).read_bytes()
    else:
        raise ConversionError("Missing subscription source")

    data = json.loads(raw)

    if not isinstance(data, list):
        raise ConversionError("Expected a JSON array of Xray profiles")

    return data


def get_single_proxy(config: JsonObject) -> JsonObject:
    routing = config.get("routing", {})

    if routing.get("balancers"):
        raise ConversionError("Balancer profile")

    outbounds = [
        ob for ob in config.get("outbounds", [])
        if ob.get("protocol") in ("vless", "shadowsocks", "hysteria")
    ]

    if len(outbounds) != 1:
        raise ConversionError(
            f"Expected one proxy outbound, found {len(outbounds)}"
        )

    return outbounds[0]


def format_host(host: Optional[str]) -> str:
    if not isinstance(host, str) or not host:
        raise ConversionError("Missing server address")

    if ":" in host and not host.startswith("["):
        return f"[{host}]"

    return host


def validate_port(port: Optional[int]) -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConversionError("Invalid server port")
    return port


def vless_uri(outbound: JsonObject, name: str) -> str:
    settings = outbound["settings"]
    servers = settings["vnext"]

    if len(servers) != 1:
        raise ConversionError("Multiple VLESS servers")

    server = servers[0]
    users = server["users"]

    if len(users) != 1:
        raise ConversionError("Multiple VLESS users")

    user = users[0]
    stream = outbound.get("streamSettings", {})

    network = stream.get("network", "tcp")
    security = stream.get("security", "none")

    if network != "tcp":
        raise ConversionError(f"Unsupported transport: {network}")

    if security != "reality":
        raise ConversionError(f"Unsupported security: {security}")

    if stream.get("tcpSettings"):
        raise ConversionError("Custom TCP settings require manual review")

    if stream.get("sockopt"):
        raise ConversionError("Custom socket options require manual review")

    reality = stream.get("realitySettings", {})

    if reality.get("show"):
        raise ConversionError("Unsupported Reality show option")

    required = ["serverName", "publicKey", "shortId"]
    for key in required:
        if key not in reality:
            raise ConversionError(f"Missing Reality parameter: {key}")

    if user.get("encryption", "none") != "none":
        raise ConversionError("Unsupported VLESS encryption")

    params = {
        "encryption": "none",
        "security": "reality",
        "type": "tcp",
        "sni": reality["serverName"],
        "pbk": reality["publicKey"],
        "sid": reality["shortId"],
    }

    optional = {
        "fingerprint": "fp",
        "spiderX": "spx",
    }

    for source, target in optional.items():
        if reality.get(source):
            params[target] = reality[source]

    if user.get("flow"):
        params["flow"] = user["flow"]

    if reality.get("alpn"):
        params["alpn"] = ",".join(reality["alpn"])

    known_reality = {
        "show", "serverName", "publicKey", "shortId",
        "fingerprint", "spiderX", "alpn",
    }
    extra = set(reality) - known_reality
    if extra:
        raise ConversionError(
            f"Unmapped Reality settings: {', '.join(sorted(extra))}"
        )

    host = format_host(server["address"])
    port = validate_port(server["port"])
    uuid = quote(user["id"], safe="")

    return (
        f"vless://{uuid}@{host}:{port}"
        f"?{urlencode(params)}"
        f"#{quote(name, safe='')}"
    )


def shadowsocks_uri(outbound: JsonObject, name: str) -> str:
    servers = outbound["settings"]["servers"]

    if len(servers) != 1:
        raise ConversionError("Multiple Shadowsocks servers")

    server = servers[0]

    if server.get("plugin") or server.get("pluginOpts"):
        raise ConversionError("Shadowsocks plugins are unsupported")

    method = server["method"]
    password = server["password"]

    credentials = f"{method}:{password}"
    encoded = base64.urlsafe_b64encode(
        credentials.encode("utf-8")
    ).decode("ascii").rstrip("=")

    host = format_host(server["address"])
    port = validate_port(server["port"])

    return (
        f"ss://{encoded}@{host}:{port}"
        f"#{quote(name, safe='')}"
    )


def hysteria_uri(outbound: JsonObject, name: str) -> str:
    settings = hysteria_settings(outbound, "settings", {"version", "address", "port"})
    stream = hysteria_settings(
        outbound,
        "streamSettings",
        {"network", "security", "hysteriaSettings", "tlsSettings", "finalmask"},
    )
    if stream.get("network") != "hysteria" or stream.get("security") != "tls":
        raise ConversionError("Hysteria requires hysteria transport with TLS")

    transport = hysteria_settings(stream, "hysteriaSettings", {"version", "auth"})
    for version in (settings.get("version"), transport.get("version")):
        if type(version) is not int or version != 2:
            raise ConversionError("Expected Hysteria version 2 in settings and transport")

    auth = transport.get("auth")
    if not isinstance(auth, str) or not auth:
        raise ConversionError("Missing Hysteria authentication")
    credentials = ":".join(quote(part, safe="") for part in auth.split(":", 1))

    params = {}
    if "tlsSettings" in stream:
        tls = hysteria_settings(stream, "tlsSettings", {"serverName", "fingerprint", "alpn"})
        if "alpn" in tls and tls["alpn"] != ["h3"]:
            raise ConversionError("Unsupported Hysteria ALPN")
        if "fingerprint" in tls and tls["fingerprint"] != "firefox":
            raise ConversionError("Unmapped Hysteria TLS fingerprint")
        if "serverName" in tls:
            sni = tls["serverName"]
            if not isinstance(sni, str) or not sni:
                raise ConversionError("Invalid Hysteria TLS server name")
            params["sni"] = sni

    # The portable URI leaves TLS fingerprint and congestion control to the client.
    if "finalmask" in stream:
        mask = hysteria_settings(stream, "finalmask", {"quicParams"})
        quic = hysteria_settings(mask, "quicParams", {"congestion", "debug"})
        if quic.get("congestion", "bbr") != "bbr" or quic.get("debug", False) is not False:
            raise ConversionError("Unmapped Hysteria QUIC tuning")

    host = format_host(settings.get("address"))
    port = validate_port(settings.get("port"))
    query = f"?{urlencode(params)}" if params else ""
    return f"hysteria2://{credentials}@{host}:{port}/{query}#{quote(name, safe='')}"


def hysteria_settings(
    parent: JsonObject, key: str, supported_fields: set[str]
) -> JsonObject:
    settings = parent.get(key)
    if not isinstance(settings, dict):
        raise ConversionError(f"Missing or invalid Hysteria {key} object")
    if settings.keys() - supported_fields:
        raise ConversionError(f"Unmapped fields in Hysteria {key}")
    return settings


def convert(configs: List[JsonObject]) -> Tuple[List[str], List[SkippedProfile]]:
    links = []
    skipped = []

    for index, config in enumerate(configs, start=1):
        name = config.get("remarks") or f"Server {index}"

        if not isinstance(name, str):
            skipped.append((str(index), "Invalid remarks"))
            continue

        if "⬇️" in name:
            skipped.append((name, "Section header"))
            continue

        try:
            outbound = get_single_proxy(config)
            protocol = outbound["protocol"]

            if protocol == "vless":
                link = vless_uri(outbound, name)
            elif protocol == "shadowsocks":
                link = shadowsocks_uri(outbound, name)
            elif protocol == "hysteria":
                link = hysteria_uri(outbound, name)
            else:
                raise ConversionError(f"Unsupported protocol: {protocol}")

            links.append(link)
            print(f"[OK] {name}", file=sys.stderr)

        except (ConversionError, KeyError, IndexError, TypeError, ValueError) as exc:
            skipped.append((name, str(exc)))
            print(f"[SKIP] {name}: {exc}", file=sys.stderr)

    return links, skipped


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert Liberty Xray JSON to Shadowrocket-compatible URI lists"
    )

    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="HTTPS subscription endpoint")
    source.add_argument("--input", help="Local Xray JSON file")

    parser.add_argument(
        "--output", "-o",
        default="liberty.txt",
        help="Output file (default: liberty.txt)",
    )
    parser.add_argument(
        "--format",
        choices=["plain", "base64"],
        default="plain",
        help="Output encoding (default: plain)",
    )
    parser.add_argument(
        "--user-agent",
        default="Happ/1.0",
        help="HTTP User-Agent",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail if any profile is skipped",
    )

    args = parser.parse_args()

    try:
        configs = load_configs(
            source_url=args.url,
            input_path=args.input,
            user_agent=args.user_agent,
        )

        print(f"Loaded {len(configs)} profiles", file=sys.stderr)

        links, skipped = convert(configs)

        if not links:
            raise ConversionError("No compatible nodes found")

        if args.strict and skipped:
            raise ConversionError(
                f"Strict mode: {len(skipped)} profiles were skipped"
            )

        content = "\n".join(links) + "\n"

        if args.format == "base64":
            content = base64.b64encode(
                content.encode("utf-8")
            ).decode("ascii") + "\n"

        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            try:
                temporary.write(content)
                temporary.close()
                temporary_path.replace(output)
            finally:
                temporary_path.unlink(missing_ok=True)

        print(
            f"\nExported {len(links)} nodes; "
            f"skipped {len(skipped)} profiles"
        )
        print(f"Output: {output.resolve()}")

    except (ConversionError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
