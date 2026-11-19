"""Local files shared by the Compose services."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .output import write_atomic

SNAPSHOT = Path("/var/lib/liberty/subscription/snapshot.json")
STATUS = SNAPSHOT.with_name("refresh.json")
TOKENS = Path("/var/lib/liberty/tokens/clients.json")
LIBERTY_URL = Path("/run/secrets/liberty_url")
SCHEMES = ("vless", "ss", "hysteria2")


def read_state(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as stream:
            state = json.load(stream)
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("Invalid service state")
    return state


def write_state(path: Path, state: dict[str, Any]) -> None:
    write_atomic(path, json.dumps(state, ensure_ascii=True))


@contextmanager
def lock(path: Path, *, wait: bool = True) -> Iterator[None]:
    # Keep one lock inode across snapshot replacements and process restarts.
    with path.with_suffix(".lock").open("a") as stream:
        mode = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(stream, mode)
        yield
