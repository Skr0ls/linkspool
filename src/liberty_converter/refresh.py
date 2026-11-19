"""Refresh and validate the persisted subscription independently of HTTP requests."""

from __future__ import annotations

import argparse
import errno
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

from . import ConversionError, convert_profiles
from .convert import JsonObject
from .fetch import FETCH_TIMEOUT_SECONDS, load_configs
from .service_state import LIBERTY_URL, SCHEMES, SNAPSHOT, STATUS, lock, read_state, write_state

TRANSIENT_ERRNOS = {
    errno.ECONNREFUSED,
    errno.ECONNRESET,
    errno.EHOSTUNREACH,
    errno.ENETUNREACH,
    errno.ETIMEDOUT,
}
RETRY_DELAYS = (0, 5, 15)
INTENTIONAL_SKIPS = {"Section header", "Balancer profile"}
PROTOCOL_SCHEMES = {"vless": "vless", "shadowsocks": "ss", "hysteria2": "hysteria2"}


@dataclass(frozen=True)
class Settings:
    interval: int = 1800
    stale_after: int = 7200
    max_errors: int = 0
    max_drop_percent: int = 30
    required_schemes: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls) -> Settings:
        protocols = os.getenv("REQUIRED_PROTOCOLS", "").split(",")
        return cls(
            interval=env_int("REFRESH_INTERVAL_SECONDS", 1800, 1),
            stale_after=env_int("STALE_AFTER_SECONDS", 7200, 1),
            max_errors=env_int("MAX_CONVERSION_ERRORS", 0, 0),
            max_drop_percent=env_int("MAX_NODE_DROP_PERCENT", 30, 0, 100),
            required_schemes=frozenset(
                PROTOCOL_SCHEMES[protocol] for protocol in map(str.strip, protocols) if protocol
            ),
        )


def env_int(name: str, default: int, minimum: int, maximum: int | None = None) -> int:
    value = int(os.getenv(name, str(default)))
    if value < minimum or (maximum is not None and value > maximum):
        raise ValueError("Setting is outside its allowed range")
    return value


def transient(error: BaseException) -> bool:
    cause = error.__cause__ or error
    if isinstance(cause, urllib.error.HTTPError):
        return cause.code == 429 or 500 <= cause.code < 600
    if isinstance(cause, urllib.error.URLError):
        cause = cause.reason
    if isinstance(cause, socket.gaierror):
        return cause.errno == socket.EAI_AGAIN
    return isinstance(cause, (TimeoutError, http.client.IncompleteRead, ConnectionError)) or (
        isinstance(cause, OSError) and cause.errno in TRANSIENT_ERRNOS
    )


def fetch_child() -> int:
    """Run the download in a killable child with a private output pipe."""
    try:
        source = LIBERTY_URL.read_text(encoding="utf-8").strip()
        if not source:
            return 1
        configs = load_configs(source_url=source, https_redirects_only=True)
        json.dump(configs, sys.stdout, ensure_ascii=True)
    except (ConversionError, ValueError, OSError, http.client.HTTPException, RecursionError) as exc:
        return 2 if transient(exc) else 1
    return 0


def fetch_with_retries(stop: Event) -> list[JsonObject] | None:
    for delay in RETRY_DELAYS:
        if stop.wait(delay):
            return None
        try:
            result = subprocess.run(
                [sys.executable, "-m", "liberty_converter.refresh", "--fetch-child"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=FETCH_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            print("refresh_download_timeout", flush=True)
            continue
        if result.returncode == 0:
            return json.loads(result.stdout)
        if result.returncode != 2:
            break
        print("refresh_download_retryable_failure", flush=True)
    return None


def count_protocols(links: list[str]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for link in links:
        if any(ord(char) <= 32 or ord(char) == 127 for char in link):
            raise ValueError("Invalid URI characters")
        uri = urlsplit(link)
        if uri.scheme not in SCHEMES or not uri.hostname or not uri.port:
            raise ValueError("Invalid node URI")
        counts[uri.scheme] += 1
    return dict(counts)


def refresh_once(
    settings: Settings,
    stop: Event,
    snapshot_path: Path = SNAPSHOT,
    status_path: Path = STATUS,
) -> None:
    try:
        with lock(snapshot_path, wait=False):
            refresh_locked(settings, stop, snapshot_path, status_path)
    except BlockingIOError:
        print("refresh_already_running", flush=True)


def refresh_locked(settings: Settings, stop: Event, snapshot_path: Path, status_path: Path) -> None:
    previous = read_state(snapshot_path)
    now = int(time.time())
    previous_status = read_state(status_path)
    started_at = previous_status.get("started_at", now)
    if not previous_status:
        write_state(status_path, {"started_at": started_at})
    status = {
        "started_at": started_at,
        "last_attempt": now,
        "successful": 0,
        "intentional_skips": 0,
        "conversion_errors": 0,
    }
    configs = fetch_with_retries(stop)
    outcome = "refresh_download_failed"
    if stop.is_set():
        return
    if configs is not None:
        links, skipped = convert_profiles(configs)
        intentional = sum(reason in INTENTIONAL_SKIPS for _, reason in skipped)
        errors = len(skipped) - intentional
        status.update(intentional_skips=intentional, conversion_errors=errors)
        try:
            counts = count_protocols(links)
        except ValueError:
            counts = {}
        old_count = len(previous.get("links", []))
        drop = old_count - len(links)
        if (
            counts
            and settings.required_schemes <= counts.keys()
            and errors <= settings.max_errors
            and 100 * drop <= settings.max_drop_percent * old_count
        ):
            previous = {"links": links, "counts": counts, "published_at": int(time.time())}
            write_state(snapshot_path, previous)
            status["successful"] = 1
            outcome = "refresh_published"
        else:
            outcome = "refresh_candidate_rejected"
    write_state(status_path, status)
    print(outcome, flush=True)
    if time.time() - previous.get("published_at", started_at) >= settings.stale_after:
        print("WARNING subscription_stale", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-child", action="store_true", help=argparse.SUPPRESS)
    if parser.parse_args().fetch_child:
        return fetch_child()

    stop = Event()

    def shutdown(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        settings = Settings.from_env()
    except (KeyError, ValueError):
        print("invalid_refresh_settings", file=sys.stderr)
        return 1
    while not stop.is_set():
        try:
            refresh_once(settings, stop)
        except (OSError, ValueError, RecursionError):
            print("refresh_failed", file=sys.stderr, flush=True)
        stop.wait(settings.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
