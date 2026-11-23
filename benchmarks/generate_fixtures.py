"""Regenerate the public benchmark corpus and its Python reference outputs."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from liberty_converter.convert import convert
from liberty_converter.output import encode_links

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "benchmarks" / "fixtures"


def write_case(name: str, profiles: list[dict[str, Any]]) -> None:
    links, skipped = convert(profiles)
    (OUTPUT / f"{name}.json").write_text(json.dumps(profiles, ensure_ascii=False) + "\n")
    (OUTPUT / f"{name}.skips.json").write_text(json.dumps(skipped, ensure_ascii=False) + "\n")
    for fmt in ("plain", "base64"):
        (OUTPUT / f"{name}.{fmt}").write_bytes(encode_links(links, fmt).encode())


def main() -> None:
    header, vless, ss, hy, balancer = json.loads(
        (ROOT / "tests/fixtures/sample-xray.json").read_bytes()
    )
    profiles = []
    for i in range(40):
        profile = deepcopy((vless, ss, hy)[i % 3])
        profile["remarks"] += f" / {i + 1}"
        settings = profile["outbounds"][0]["settings"]
        server = (settings.get("vnext") or settings.get("servers") or [settings])[0]
        server["address"] = f"node-{i + 1}.example.invalid"
        profiles.append(profile)
    write_case("initial", profiles)
    profiles[0]["remarks"] += " updated"
    write_case("updated", profiles)
    write_case("rejections", [header, balancer, {}, {"remarks": 7}])


if __name__ == "__main__":
    main()
