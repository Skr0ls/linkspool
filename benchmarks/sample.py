"""Read only the two benchmark cgroups from a separate observer container."""

import json
import sys
import time
from pathlib import Path


def locate(container: str) -> Path:
    for path in Path("/measure").rglob(f"*{container}*"):
        if (path / "memory.current").exists():
            return path
    raise RuntimeError(f"Missing cgroup for {container}")


def sample(path: Path) -> dict[str, int]:
    stats = dict(line.split() for line in (path / "memory.stat").read_text().splitlines())
    return {
        "current": int((path / "memory.current").read_text()),
        "peak": int((path / "memory.peak").read_text()),
        "anon": int(stats["anon"]),
        "file": int(stats["file"]),
    }


if __name__ == "__main__":
    groups = [locate(identifier) for identifier in sys.argv[1:]]
    while True:
        print(json.dumps([time.time(), *map(sample, groups)]), flush=True)
        time.sleep(0.1)
