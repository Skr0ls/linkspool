"""Command line interface for the Liberty subscription converter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .convert import ConversionError, convert
from .fetch import DEFAULT_USER_AGENT, load_configs
from .output import FORMATS, encode_links, write_atomic


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="liberty-converter",
        description="Convert Liberty Xray JSON to Shadowrocket-compatible URI lists",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="HTTPS subscription endpoint")
    source.add_argument("--input", help="Local Xray JSON file")

    parser.add_argument(
        "--output",
        "-o",
        default="liberty.txt",
        help="Output file (default: liberty.txt)",
    )
    parser.add_argument(
        "--format",
        choices=list(FORMATS),
        default="plain",
        help="Output encoding (default: plain)",
    )
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="HTTP User-Agent",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail if any profile is skipped",
    )
    return parser


def _log_to_stderr(message: str) -> None:
    print(message, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        configs = load_configs(
            source_url=args.url,
            input_path=args.input,
            user_agent=args.user_agent,
        )

        print(f"Loaded {len(configs)} profiles", file=sys.stderr)

        links, skipped = convert(configs, log=_log_to_stderr)

        if not links:
            raise ConversionError("No compatible nodes found")

        if args.strict and skipped:
            raise ConversionError(f"Strict mode: {len(skipped)} profiles were skipped")

        content = encode_links(links, args.format)
        output = write_atomic(Path(args.output), content)

        print(f"\nExported {len(links)} nodes; skipped {len(skipped)} profiles")
        print(f"Output: {output.resolve()}")

    except (ConversionError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
