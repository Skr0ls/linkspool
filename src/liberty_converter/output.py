"""Encode and atomically write the generated subscription file."""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path

from .convert import ConversionError

FORMATS = ("plain", "base64")


def encode_links(links: list[str], fmt: str = "plain") -> str:
    if fmt not in FORMATS:
        raise ConversionError(f"Unsupported output format: {fmt}")

    content = "\n".join(links) + "\n"

    if fmt == "base64":
        content = base64.b64encode(content.encode("utf-8")).decode("ascii") + "\n"

    return content


def write_atomic(path: Path, content: str) -> Path:
    """Write to a sibling temporary file, then rename over the target."""
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return path
