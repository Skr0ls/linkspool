"""Measure release images on a single Linux Docker Engine with cgroup v2."""

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
TOKENS = {"plain": "a" * 43, "base64": "b" * 43}
RUNTIMES = ("python", "go", "rust")
PRODUCTION_RUST = "rust-production"


def image_name(runtime: str) -> str:
    if runtime == PRODUCTION_RUST:
        return "liberty-production-rust:local"
    return f"liberty-exp-{runtime}:local"


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


def mount(source: Path, target: str, *, writable: bool = False) -> list[str]:
    return ["-v", f"{source}:{target}" + ("" if writable else ":ro")]


def request(endpoint: str, fmt: str) -> bytes:
    req = urllib.request.Request(endpoint, headers={"Authorization": "Bearer " + TOKENS[fmt]})
    with urllib.request.urlopen(req, timeout=3) as response:
        return response.read()


def verify(endpoint: str, case: str) -> None:
    for fmt in TOKENS:
        if request(endpoint, fmt) != (FIX / f"{case}.{fmt}").read_bytes():
            raise ValueError(f"{case}.{fmt} mismatch")


def wait_ready(endpoint: str, case: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            verify(endpoint, case)
            return
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def publish(directory: Path, content: bytes) -> None:
    tmp = directory / "pending"
    tmp.write_bytes(content)
    tmp.replace(directory / "feed")


def trial(runtime: str, seconds: int, root: Path, rss: Path) -> dict[str, Any]:
    image = image_name(runtime)
    network = "liberty-test-" + uuid4().hex[:12]
    interval = seconds + 10
    with tempfile.TemporaryDirectory(dir=root) as tmp, contextlib.ExitStack() as cleanup:
        directory = Path(tmp)
        origin = directory / "origin"
        origin.mkdir()
        state = directory / "state"
        state.mkdir(mode=0o777)
        state.chmod(0o777)
        publish(origin, (FIX / "initial.json").read_bytes())
        (directory / "url").write_text("https://origin:8443/feed")
        (directory / "clients").write_text(
            json.dumps(
                {
                    fmt: {
                        "digest": hashlib.sha256(token.encode()).hexdigest(),
                        "format": fmt,
                        "auth": "bearer",
                        "expires_at": None,
                    }
                    for fmt, token in TOKENS.items()
                }
            )
        )
        docker("network", "create", network)
        cleanup.callback(docker, "network", "rm", network)

        def start(*args: str) -> str:
            cid = docker("run", "-d", "--network", network, *args)
            cleanup.callback(docker, "rm", "-f", cid)
            return cid

        origin_id = start(
            "--network-alias",
            "origin",
            *mount(origin, "/srv"),
            *mount(root / "tls", "/tls"),
            "python:3.13-slim",
            "python",
            "/tls/server.py",
        )
        for _ in range(40):
            ready = docker("inspect", "--format", "{{.State.Running}}", origin_id)
            if ready != "true":
                raise RuntimeError("HTTPS fixture server exited")
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    origin_id,
                    "python",
                    "-c",
                    "import socket; socket.create_connection(('localhost',8443),1).close()",
                ],
                capture_output=True,
            )
            if probe.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("HTTPS fixture server did not become ready")
        upstream_args = [
            "-e",
            "SSL_CERT_FILE=/ca.crt",
            *mount(root / "tls/ca.crt", "/ca.crt"),
            *mount(directory / "url", "/run/secrets/liberty_url"),
            *mount(state, "/var/lib/liberty/subscription", writable=True),
        ]
        serve_args = ["-p", "127.0.0.1::8080", *mount(state, "/var/lib/liberty/subscription")]
        if runtime == "python":
            refresh = start(
                *upstream_args,
                "-e",
                f"REFRESH_INTERVAL_SECONDS={interval}",
                image,
                "python",
                "-m",
                "liberty_converter.refresh",
            )
            serve = start(
                *serve_args,
                *mount(directory / "clients", "/var/lib/liberty/tokens/clients.json"),
                image,
                "gunicorn",
                "--bind=:8080",
                "--workers=1",
                "--threads=4",
                "--worker-connections=64",
                "--log-level=critical",
                "liberty_converter.serving:application",
            )
            cmd = ["liberty-converter", "--input", "/fixtures/initial.json", "--output", "/tmp/out"]
        elif runtime == PRODUCTION_RUST:
            refresh = start(
                *upstream_args,
                "-e",
                f"REFRESH_INTERVAL_SECONDS={interval}",
                image,
                "liberty-converter",
                "refresh",
            )
            serve = start(
                *serve_args,
                *mount(directory / "clients", "/var/lib/liberty/tokens/clients.json"),
                image,
                "liberty-converter",
                "serve",
            )
            cmd = ["liberty-converter", "--input", "/fixtures/initial.json", "--output", "/tmp/out"]
        else:
            refresh = start(
                *upstream_args,
                "-e",
                f"INTERVAL={interval}s",
                "-e",
                f"INTERVAL_SECONDS={interval}",
                image,
                "refresh",
            )
            serve = start(
                *serve_args,
                "-e",
                "TOKEN_PLAIN=" + TOKENS["plain"],
                "-e",
                "TOKEN_BASE64=" + TOKENS["base64"],
                image,
                "serve",
            )
            cmd = ["liberty", "convert", "/fixtures/initial.json", "plain"]
        port = docker("port", serve, "8080/tcp").split(":")[-1]
        endpoint = f"http://127.0.0.1:{port}/sub"
        wait_ready(endpoint, "initial", 40)
        try:
            urllib.request.urlopen(endpoint, timeout=3).close()
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        else:
            raise ValueError("anonymous request succeeded")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: verify(endpoint, "initial"), range(16)))
        monitor = start(
            "--cgroupns=host",
            "-v",
            "/sys/fs/cgroup:/measure:ro",
            *mount(HERE / "sample.py", "/sample.py"),
            "python:3.13-slim",
            "python",
            "/sample.py",
            refresh,
            serve,
        )
        warm = time.time()
        time.sleep(seconds)
        peak_start = time.time()
        publish(origin, (FIX / "updated.json").read_bytes())
        wait_ready(endpoint, "updated", interval + 8)
        updated = time.time()
        publish(origin, b"[]")
        time.sleep(seconds)
        end = time.time()
        time.sleep(max(0, updated + interval + 1 - time.time()))
        verify(endpoint, "updated")
        samples = [json.loads(line) for line in docker("logs", monitor).splitlines()]

        def total(row: list[Any]) -> int:
            return row[1]["current"] + row[2]["current"]

        idle = [row for row in samples if warm + seconds * 0.8 <= row[0] <= peak_start]

        def nearest(timestamp: float) -> list[Any]:
            return min(samples, key=lambda row: abs(row[0] - timestamp))

        peak = max((r for r in samples if peak_start <= r[0] <= updated), key=total)
        cli_peak = int(
            docker(
                "run",
                "--rm",
                "--network",
                "none",
                *mount(rss, "/rss"),
                *mount(FIX, "/fixtures"),
                "--entrypoint",
                "/rss",
                image,
                *cmd,
            )
        )
        return {
            "runtime": runtime,
            "idle": statistics.median(map(total, idle)),
            "idle_services": [
                {k: statistics.median(r[i][k] for r in idle) for k in ("current", "anon", "file")}
                for i in (1, 2)
            ],
            "observed_peak": total(peak),
            "container_peaks": [nearest(end)[i]["peak"] for i in (1, 2)],
            "recovery_1": total(nearest(updated + seconds / 5)),
            "recovery_5": total(nearest(end)),
            "cli_rss_kib": cli_peak,
            "idle_samples": len(idle),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--rounds", type=int, choices=range(1, 6), default=1)
    parser.add_argument(
        "--runtime",
        choices=(*RUNTIMES, PRODUCTION_RUST),
        help="Measure one runtime instead of the historical comparison set",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    seconds, rounds = (5, 1) if args.smoke else (300, args.rounds)
    runtimes = (args.runtime,) if args.runtime else RUNTIMES
    info = json.loads(docker("info", "--format", "{{json .}}"))
    if info["OSType"] != "linux" or str(info["CgroupVersion"]) != "2":
        raise RuntimeError("Linux cgroup v2 is required")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tls = root / "tls"
        tls.mkdir()
        shutil.copy(HERE / "origin.py", tls / "server.py")
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "2",
                "-subj",
                "/CN=origin",
                "-addext",
                "subjectAltName=DNS:origin",
                "-keyout",
                str(tls / "key.pem"),
                "-out",
                str(tls / "ca.crt"),
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64"}[info["Architecture"]]
        rss = root / "rss"
        subprocess.run(
            ["go", "build", "-o", str(rss), str(HERE / "rss.go")],
            env={**os.environ, "GOOS": "linux", "GOARCH": arch, "CGO_ENABLED": "0"},
            check=True,
        )
        result = {
            "smoke": args.smoke,
            "rounds": rounds,
            "window_seconds": seconds,
            "kernel": info["KernelVersion"],
            "architecture": arch,
            "engine": info["ServerVersion"],
            "images": {
                r: docker("image", "inspect", "--format", "{{.Id}}", image_name(r))
                for r in runtimes
            },
            "runs": [],
        }
        for n in range(rounds):
            offset = n % len(runtimes)
            for runtime in runtimes[offset:] + runtimes[:offset]:
                run = trial(runtime, seconds, root, rss)
                result["runs"].append(run)
                args.output.write_text(json.dumps(result, indent=2) + "\n")
                print(f"{runtime} round {n + 1}: {run['idle'] / 2**20:.2f} MiB", flush=True)


if __name__ == "__main__":
    main()
