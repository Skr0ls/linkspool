"""Load Xray profile lists from an HTTPS subscription or a local file."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .convert import ConversionError

JsonObject = dict[str, Any]

DEFAULT_USER_AGENT = "Happ/1.0"
MAX_SUBSCRIPTION_BYTES = 10 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 30


def load_configs(
    source_url: str | None = None,
    input_path: str | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> list[JsonObject]:
    """Return the profile list from exactly one source."""
    if source_url:
        raw = _download(source_url, user_agent)
    elif input_path is not None:
        raw = Path(input_path).read_bytes()
    else:
        raise ConversionError("Missing subscription source")

    data = json.loads(raw)

    if not isinstance(data, list):
        raise ConversionError("Expected a JSON array of Xray profiles")

    return data


def _download(source_url: str, user_agent: str) -> bytes:
    if not source_url.startswith("https://"):
        raise ConversionError("Only HTTPS subscription URLs are accepted")

    request = urllib.request.Request(
        source_url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_SUBSCRIPTION_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ConversionError(f"Subscription request failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ConversionError(f"Subscription request failed: {exc.reason}") from exc

    if len(raw) > MAX_SUBSCRIPTION_BYTES:
        raise ConversionError("Subscription exceeds 10 MiB")

    return raw
