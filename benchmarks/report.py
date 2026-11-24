"""Summarize complete comparison results as Markdown."""

import json
import statistics
import sys
from pathlib import Path
from typing import Any


def main(path: Path) -> None:
    data = json.loads(path.read_text())
    rounds = data.get("rounds", 1 if data["smoke"] else 5)
    runtimes = tuple(data["images"])
    if not runtimes or any(run["runtime"] not in runtimes for run in data["runs"]):
        raise ValueError("Result has missing or unexpected runtime entries")
    for runtime in runtimes:
        if sum(run["runtime"] == runtime for run in data["runs"]) != rounds:
            raise ValueError(f"Incomplete {runtime} trials")
    print("# Native runtime comparison\n")
    print(
        f"Linux {data['kernel']}, {data['architecture']}, Docker {data['engine']}. "
        f"{rounds} trial(s) per runtime with {data['window_seconds']}-second idle windows.\n"
    )
    print(
        "| Runtime | Idle MiB (range) | Refresh / HTTP idle MiB | Sampled peak MiB | "
        "Recovery at 20% / 100% of window, MiB | CLI RSS MiB |"
    )
    print("|---|---:|---:|---:|---:|---:|")
    medians = {}
    for runtime in runtimes:
        runs = [r for r in data["runs"] if r["runtime"] == runtime]
        idle = [r["idle"] / 2**20 for r in runs]
        medians[runtime] = statistics.median(idle)

        def mib(key: str, runs: list[dict[str, Any]] = runs) -> float:
            return statistics.median(r[key] for r in runs) / 2**20

        services = [
            statistics.median(r["idle_services"][i]["current"] for r in runs) / 2**20
            for i in (0, 1)
        ]
        print(
            f"| {runtime} | {medians[runtime]:.2f} ({min(idle):.2f}–{max(idle):.2f}) | "
            f"{services[0]:.2f} / {services[1]:.2f} | {mib('observed_peak'):.2f} | "
            f"{mib('recovery_1'):.2f} / {mib('recovery_5'):.2f} | "
            f"{statistics.median(r['cli_rss_kib'] for r in runs) / 1024:.2f} |"
        )
    print()
    if set(runtimes) == {"python", "go", "rust"}:
        for first, second in (("python", "go"), ("python", "rust"), ("go", "rust")):
            print(
                f"- {first} minus {second}, combined idle: "
                f"{medians[first] - medians[second]:.2f} MiB."
            )
        print(
            "\nGo uses only the standard library. Rust uses serde_json, base64, tiny_http and "
            "libcurl through the curl crate. The Rust handler serves requests sequentially. "
            "Both native prototypes use fixed benchmark bearer credentials, omit token "
            "administration "
            "and metrics, and implement only the conversion subset exercised by the corpus. "
            "Python runs its shipping Gunicorn and refresh processes. Recheck the selected "
            "implementation after completing production compatibility."
        )
    elif "rust-production" in runtimes:
        print("Rust production uses the release Axum service and refresh worker.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
