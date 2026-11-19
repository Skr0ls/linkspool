"""Read-only WSGI endpoints for subscriptions and internal metrics."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import encode_links
from .output import FORMATS
from .service_state import SCHEMES, SNAPSHOT, STATUS, TOKENS, read_state
from .tokens import TOKEN_PATTERN, token_digest


@lru_cache(maxsize=1)
def token_index(path: Path, inode: int, modified_ns: int) -> dict[str, dict[str, Any]]:
    return {record["digest"]: record for record in read_state(path).values()}


@lru_cache(maxsize=1)
def snapshot_formats(path: Path, inode: int, modified_ns: int) -> dict[str, bytes]:
    links = read_state(path).get("links")
    if not links:
        return {}
    return {fmt: encode_links(links, fmt).encode("utf-8") for fmt in FORMATS}


def subscription_content(path: Path, encoding: str) -> bytes | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return snapshot_formats(path, stat.st_ino, stat.st_mtime_ns).get(encoding)


def authorized_format(path: str, authorization: str, tokens: Path) -> str | None:
    prefix = "/sub/"
    if path.startswith(prefix):
        auth, token = "path", path[len(prefix) :]
    elif path == "/sub" and authorization.startswith("Bearer "):
        auth, token = "bearer", authorization[len("Bearer ") :]
    else:
        return None
    if not TOKEN_PATTERN.fullmatch(token):
        return None
    try:
        stat = tokens.stat()
    except FileNotFoundError:
        return None
    record = token_index(tokens, stat.st_ino, stat.st_mtime_ns).get(token_digest(token))
    if record is None or record["auth"] != auth:
        return None
    expires_at = record["expires_at"]
    if expires_at is not None and expires_at <= time.time():
        return None
    return record["format"]


def render_metrics(snapshot: Path, status_path: Path) -> bytes:
    published = read_state(snapshot)
    status = read_state(status_path)
    stamp = published.get("published_at", 0)
    started = status.get("started_at", 0)
    metrics = {
        "last_success_timestamp_seconds": stamp,
        "worker_first_attempt_timestamp_seconds": started,
        "last_attempt_timestamp_seconds": status.get("last_attempt", 0),
        "last_attempt_successful": status.get("successful", 0),
        "last_attempt_intentional_skips": status.get("intentional_skips", 0),
        "last_attempt_conversion_errors": status.get("conversion_errors", 0),
        "stale_after_seconds": int(os.getenv("STALE_AFTER_SECONDS", "7200")),
    }
    samples = [f"liberty_subscription_{key} {value}" for key, value in metrics.items()]
    counts = published.get("counts", {})
    samples.extend(
        f'liberty_subscription_nodes{{protocol="{scheme}"}} {counts.get(scheme, 0)}'
        for scheme in SCHEMES
    )
    return ("\n".join(samples) + "\n").encode("ascii")


def create_app(
    snapshot: Path = SNAPSHOT, status_path: Path = STATUS, tokens: Path = TOKENS
) -> Callable[[dict[str, Any], Callable[..., Any]], Iterable[bytes]]:
    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        path = environ["PATH_INFO"]
        status = "404 Not Found"
        body = b"Not found\n"
        content_type = "text/plain; charset=utf-8"
        try:
            if environ["REQUEST_METHOD"] == "GET" and path == "/metrics":
                status, body = "200 OK", render_metrics(snapshot, status_path)
                content_type = "text/plain; version=0.0.4; charset=utf-8"
            elif environ["REQUEST_METHOD"] == "GET":
                encoding = authorized_format(path, environ.get("HTTP_AUTHORIZATION", ""), tokens)
                if encoding is not None:
                    content = subscription_content(snapshot, encoding)
                    if content is not None:
                        status, body = "200 OK", content
                    else:
                        status, body = "503 Service Unavailable", b"Subscription unavailable\n"
        except (OSError, ValueError, KeyError, TypeError):
            status, body = "503 Service Unavailable", b"Subscription unavailable\n"
        start_response(
            status,
            [
                ("Content-Type", content_type),
                ("Cache-Control", "no-store"),
                ("Content-Length", str(len(body))),
            ],
        )
        return [body]

    return app


application = create_app()
