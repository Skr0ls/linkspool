"""Pure conversion of Xray outbound profiles into portable proxy URIs."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode

JsonObject = dict[str, Any]
SkippedProfile = tuple[str, str]

PROXY_PROTOCOLS = ("vless", "shadowsocks", "hysteria")
SECTION_HEADER_MARKER = "⬇️"


class ConversionError(Exception):
    """Raised when a profile cannot be converted to a portable URI."""


def get_single_proxy(config: JsonObject) -> JsonObject:
    routing = config.get("routing", {})

    if routing.get("balancers"):
        raise ConversionError("Balancer profile")

    outbounds = [
        outbound
        for outbound in config.get("outbounds", [])
        if outbound.get("protocol") in PROXY_PROTOCOLS
    ]

    if len(outbounds) != 1:
        raise ConversionError(f"Expected one proxy outbound, found {len(outbounds)}")

    return outbounds[0]


def format_host(host: str | None) -> str:
    if not isinstance(host, str) or not host:
        raise ConversionError("Missing server address")

    if ":" in host and not host.startswith("["):
        return f"[{host}]"

    return host


def validate_port(port: int | None) -> int:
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
        "show",
        "serverName",
        "publicKey",
        "shortId",
        "fingerprint",
        "spiderX",
        "alpn",
    }
    extra = set(reality) - known_reality
    if extra:
        raise ConversionError(f"Unmapped Reality settings: {', '.join(sorted(extra))}")

    host = format_host(server["address"])
    port = validate_port(server["port"])
    uuid = quote(user["id"], safe="")

    return f"vless://{uuid}@{host}:{port}?{urlencode(params)}#{quote(name, safe='')}"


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
    encoded = base64.urlsafe_b64encode(credentials.encode("utf-8")).decode("ascii").rstrip("=")

    host = format_host(server["address"])
    port = validate_port(server["port"])

    return f"ss://{encoded}@{host}:{port}#{quote(name, safe='')}"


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


def hysteria_settings(parent: JsonObject, key: str, supported_fields: set[str]) -> JsonObject:
    settings = parent.get(key)
    if not isinstance(settings, dict):
        raise ConversionError(f"Missing or invalid Hysteria {key} object")
    if settings.keys() - supported_fields:
        raise ConversionError(f"Unmapped fields in Hysteria {key}")
    return settings


def convert(
    configs: list[JsonObject],
    log: Callable[[str], None] | None = None,
) -> tuple[list[str], list[SkippedProfile]]:
    """Convert decoded profiles in order and report each skipped profile and reason."""
    links: list[str] = []
    skipped: list[SkippedProfile] = []

    for index, config in enumerate(configs, start=1):
        if not isinstance(config, dict):
            skipped.append((str(index), "Invalid profile"))
            continue
        name = config.get("remarks") or f"Server {index}"

        if not isinstance(name, str):
            skipped.append((str(index), "Invalid remarks"))
            continue

        if SECTION_HEADER_MARKER in name:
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
            if log is not None:
                log(f"[OK] {name}")

        except (
            ConversionError,
            AttributeError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
        ) as exc:
            skipped.append((name, str(exc)))
            if log is not None:
                log(f"[SKIP] {name}: {exc}")

    return links, skipped
