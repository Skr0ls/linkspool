"""Adapt the Python token command to an isolated state directory."""

from __future__ import annotations

import sys
from pathlib import Path

from liberty_converter import tokens


def main() -> int:
    tokens.TOKENS = Path(sys.argv.pop(1)) / "clients.json"
    return tokens.main()


if __name__ == "__main__":
    raise SystemExit(main())
