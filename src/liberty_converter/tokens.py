"""Issue and revoke subscription credentials from a local operator session."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import sys
import time
from pathlib import Path

from .output import FORMATS
from .service_state import TOKENS, lock, read_state, write_state

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


class TokenError(ValueError):
    """An operator error with a message safe to display."""


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def update_tokens(args: argparse.Namespace, path: Path) -> tuple[str, str] | None:
    with lock(path):
        clients = read_state(path)
        if args.command == "revoke":
            if clients.pop(args.client, None) is not None:
                write_state(path, clients)
            return None
        if args.command == "issue":
            if args.client in clients:
                raise TokenError("Client already exists. Use rotate to replace its credential.")
            record = {"format": args.format, "auth": args.auth, "expires_at": None}
        else:
            if args.client not in clients:
                raise TokenError("Client does not exist.")
            record = clients[args.client]
        now = int(time.time())
        if args.expires_in is not None:
            record["expires_at"] = now + args.expires_in
        expires_at = record["expires_at"]
        if expires_at is not None and expires_at <= now:
            raise TokenError("Credential has expired. Set a new lifetime with --expires-in.")
        token = secrets.token_urlsafe(32)
        record["digest"] = token_digest(token)
        clients[args.client] = record
        write_state(path, clients)
        return token, record["auth"]


def positive_seconds(value: str) -> int:
    seconds = int(value)
    if seconds < 1:
        raise argparse.ArgumentTypeError("Expected a positive number of seconds.")
    return seconds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("issue", "rotate", "revoke"):
        subparser = commands.add_parser(command)
        subparser.add_argument("client")
        if command != "revoke":
            subparser.add_argument("--expires-in", type=positive_seconds, metavar="SECONDS")
        if command == "issue":
            subparser.add_argument("--format", choices=FORMATS, required=True)
            subparser.add_argument("--auth", choices=("path", "bearer"), default="path")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.client):
        parser.error("Client name must be 1–64 letters, digits, dashes or underscores.")
    domain = os.getenv("SUBSCRIPTION_DOMAIN", "")
    if args.command != "revoke" and not re.fullmatch(r"[A-Za-z0-9.-]+", domain):
        parser.error("Set SUBSCRIPTION_DOMAIN to the public hostname.")
    try:
        issued = update_tokens(args, TOKENS)
    except TokenError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        print("Could not update client credentials.", file=sys.stderr)
        return 1
    if issued is not None:
        token, auth = issued
        if auth == "bearer":
            print(f"https://{domain}/sub\nAuthorization: Bearer {token}")
        else:
            print(f"https://{domain}/sub/{token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
