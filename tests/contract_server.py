"""Launch the Python reference over HTTP for external contract tests."""

from __future__ import annotations

import sys
from pathlib import Path

from gunicorn.app.base import BaseApplication

from liberty_converter.serving import create_app


class ContractServer(BaseApplication):
    def __init__(self, directory: Path, port: int) -> None:
        self.directory = directory
        self.port = port
        super().__init__()

    def load_config(self) -> None:
        self.cfg.set("bind", f"127.0.0.1:{self.port}")
        self.cfg.set("workers", 1)
        self.cfg.set("threads", 4)
        self.cfg.set("worker_connections", 64)
        self.cfg.set("loglevel", "critical")

    def load(self) -> object:
        return create_app(
            self.directory / "snapshot.json",
            self.directory / "refresh.json",
            self.directory / "clients.json",
        )


def main() -> None:
    directory = Path(sys.argv[1])
    port = int(sys.argv[2])
    ContractServer(directory, port).run()


if __name__ == "__main__":
    main()
