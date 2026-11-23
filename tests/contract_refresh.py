"""Adapt the Python worker's fixed deployment paths to an isolated directory."""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path
from threading import Event

from liberty_converter import refresh


def main() -> int:
    directory = Path(sys.argv[1])
    refresh.LIBERTY_URL = directory / "liberty_url"
    if len(sys.argv) > 2 and sys.argv[2] == "--fetch-child":
        return refresh.fetch_child()

    run = subprocess.run

    def run_child(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return run([sys.executable, __file__, str(directory), "--fetch-child"], **kwargs)

    refresh.subprocess.run = run_child
    stop = Event()
    signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())
    settings = refresh.Settings.from_env()
    while not stop.is_set():
        refresh.refresh_once(
            settings, stop, directory / "snapshot.json", directory / "refresh.json"
        )
        stop.wait(settings.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
