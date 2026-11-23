"""Check a local native release binary against the checked-in Python oracle."""

import json
import subprocess
import sys
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures"


def main(binary: str) -> None:
    for case in ("initial", "updated", "rejections"):
        for fmt in ("plain", "base64", "skips"):
            output = subprocess.check_output([binary, "convert", FIX / f"{case}.json", fmt])
            if fmt == "skips":
                matches = json.loads(output) == json.loads(
                    (FIX / f"{case}.skips.json").read_bytes()
                )
            else:
                matches = output == (FIX / f"{case}.{fmt}").read_bytes()
            if not matches:
                raise ValueError(f"{case}.{fmt} differs from the Python oracle")
    print("All nine reference comparisons passed.")


if __name__ == "__main__":
    main(sys.argv[1])
