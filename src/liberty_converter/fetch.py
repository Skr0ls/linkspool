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


class HttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects that would leave HTTPS."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.startswith("https://"):
            raise ConversionError("Only HTTPS subscription redirects are accepted")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def load_configs(
    source_url: str | None = None,
    input_path: str | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
    *,
    https_redirects_only: bool = False,
) -> list[JsonObject]:
    """Return the profile list from exactly one source."""
    if source_url:
        raw = _download(source_url, user_agent, https_redirects_only=https_redirects_only)
    elif input_path is not None:
        raw = Path(input_path).read_bytes()
    else:
        raise ConversionError("Missing subscription source")

    data = json.loads(raw)

    if not isinstance(data, list):
        raise ConversionError("Expected a JSON array of Xray profiles")

    return data


def _download(source_url: str, user_agent: str, *, https_redirects_only: bool) -> bytes:
    if not source_url.startswith("https://"):
        raise ConversionError("Only HTTPS subscription URLs are accepted")

    request = urllib.request.Request(
        source_url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json",
        },
    )

    open_url = urllib.request.urlopen
    if https_redirects_only:
        open_url = urllib.request.build_opener(HttpsRedirectHandler()).open
    try:
        with open_url(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_SUBSCRIPTION_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ConversionError(f"Subscription request failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ConversionError(f"Subscription request failed: {exc.reason}") from exc

    if len(raw) > MAX_SUBSCRIPTION_BYTES:
        raise ConversionError("Subscription exceeds 10 MiB")

    return raw
