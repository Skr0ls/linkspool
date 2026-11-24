"""Rehearse migration and rollback using isolated synthetic Docker volumes."""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "benchmarks" / "fixtures"
PYTHON = "liberty-reference-719f8a6:local"
RUST = "liberty-production-rust:local"


def generated_volumes(project: str) -> dict[str, str]:
    return {
        name: project + "_" + name
        for name in ("python_sub", "python_tokens", "rust_sub", "rust_tokens")
    }


def cleanup_files(directory: Path) -> None:
    """Remove only files created by this rehearsal, preserving other contents."""
    for name in (
        "state.json",
        "overlay.json",
        "url",
        "origin/feed",
        "tls/server.py",
        "tls/stalled.py",
        "tls/key.pem",
        "tls/ca.crt",
    ):
        path = directory / name
        if path.parent.is_symlink():
            continue
        with contextlib.suppress(FileNotFoundError, IsADirectoryError):
            path.unlink()
    for path in (directory / "origin", directory / "tls", directory):
        with contextlib.suppress(OSError):
            path.rmdir()


def load_state(directory: Path) -> tuple[str, dict[str, str], dict[str, str]]:
    if directory.is_symlink() or any(
        (directory / name).is_symlink()
        for name in (
            "tls",
            "origin",
            "state.json",
            "overlay.json",
            "url",
            "origin/feed",
            "tls/server.py",
            "tls/stalled.py",
            "tls/key.pem",
            "tls/ca.crt",
        )
    ):
        raise ValueError("Rehearsal paths must not be symbolic links")
    data = json.loads((directory / "state.json").read_text())
    project = data.get("project")
    if not isinstance(project, str) or not re.fullmatch(r"libertymigration[0-9a-f]{8}", project):
        raise ValueError("Invalid rehearsal project")
    volumes = generated_volumes(project)
    if data.get("volumes") != volumes:
        raise ValueError("Rehearsal volumes do not match project")
    overlay = json.loads((directory / "overlay.json").read_text())
    if overlay != make_overlay(directory, volumes):
        raise ValueError("Rehearsal overlay does not match project")
    tokens = data.get("tokens")
    if not isinstance(tokens, dict) or any(
        not isinstance(tokens.get(key), str) for key in ("path", "bearer")
    ):
        raise ValueError("Invalid rehearsal credentials")
    return project, volumes, tokens


def make_overlay(directory: Path, volumes: dict[str, str]) -> dict[str, Any]:
    return {
        "volumes": {
            "subscription": {"external": True, "name": volumes["rust_sub"]},
            "tokens": {"external": True, "name": volumes["rust_tokens"]},
        },
        "services": {
            "origin": {
                "image": "python:3.13-slim",
                "command": ["python", "/tls/server.py"],
                "volumes": [f"{directory / 'origin'}:/srv:ro", f"{directory / 'tls'}:/tls:ro"],
                "networks": ["upstream"],
            },
            "refresh": {
                "environment": {"SSL_CERT_FILE": "/ca.crt", "REFRESH_INTERVAL_SECONDS": "3600"},
                "volumes": [f"{directory / 'tls' / 'ca.crt'}:/ca.crt:ro"],
            },
        },
    }


def command(*args: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(args, input=data, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"{args[:3]} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout


def docker(*args: str, data: bytes | None = None) -> bytes:
    return command("docker", *args, data=data)


def compose(directory: Path, project: str, *args: str) -> bytes:
    env = {
        **os.environ,
        "COMPOSE_PROJECT_NAME": project,
        "SUBSCRIPTION_DOMAIN": "stage.example.test",
        "LIBERTY_URL_FILE": str(directory / "url"),
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            project,
            "-f",
            str(ROOT / "compose.yaml"),
            "-f",
            str(ROOT / "compose.rust.yaml"),
            "-f",
            str(directory / "overlay.json"),
            *args,
        ],
        env=env,
        capture_output=True,
        timeout=120,
    )
    if result.returncode:
        raise RuntimeError(f"compose {args[:2]} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout


def copy_volume(source: str, target: str) -> None:
    docker(
        "run",
        "--rm",
        "--network",
        "none",
        "-v",
        f"{source}:/from:ro",
        "-v",
        f"{target}:/to",
        "alpine:latest",
        "sh",
        "-c",
        "cp -a /from/. /to/",
    )


def volume_file(volume: str, name: str) -> bytes:
    return docker(
        "run",
        "--rm",
        "--network",
        "none",
        "-v",
        f"{volume}:/state:ro",
        "python:3.13-slim",
        "python",
        "-c",
        "import pathlib,sys; sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes())",
        f"/state/{name}",
    )


def probe(network: str, host: str, token: str, bearer: bool) -> tuple[int, bytes]:
    script = """import base64,json,sys,urllib.error,urllib.request
host,token,bearer=json.loads(sys.stdin.read())
url='http://'+host+':8080/sub'+('' if bearer else '/'+token)
request=urllib.request.Request(url,headers={'Authorization':'Bearer '+token} if bearer else {})
try:
    with urllib.request.urlopen(request,timeout=5) as response:
        code,body=response.status,response.read()
except urllib.error.HTTPError as error: code,body=error.code,error.read()
print(json.dumps([code,base64.b64encode(body).decode()]))
"""
    result = docker(
        "run",
        "--rm",
        "-i",
        "--network",
        network,
        "python:3.13-slim",
        "python",
        "-c",
        script,
        data=json.dumps([host, token, bearer]).encode(),
    )
    code, body = json.loads(result)
    return int(code), base64.b64decode(body)


def wait_log(container: str, text: str, timeout: int = 40) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if text in docker("logs", container).decode(errors="replace"):
            return
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {text}")


def prepare(directory: Path) -> None:
    directory.mkdir(mode=0o700)
    project = "libertymigration" + uuid4().hex[:8]
    network = project + "_reference"
    volumes = generated_volumes(project)
    containers: list[str] = []
    completed = False
    try:
        (directory / "tls").mkdir()
        (directory / "origin").mkdir()
        shutil.copy(ROOT / "benchmarks" / "origin.py", directory / "tls" / "server.py")
        (directory / "origin" / "feed").write_bytes((FIX / "initial.json").read_bytes())
        (directory / "url").write_text("https://origin:8443/feed", encoding="utf-8")
        command(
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
            str(directory / "tls" / "key.pem"),
            "-out",
            str(directory / "tls" / "ca.crt"),
        )
        for volume in volumes.values():
            docker("volume", "create", volume)
        docker("network", "create", network)
        origin = (
            docker(
                "run",
                "-d",
                "--network",
                network,
                "--network-alias",
                "origin",
                "-v",
                f"{directory / 'origin'}:/srv:ro",
                "-v",
                f"{directory / 'tls'}:/tls:ro",
                "python:3.13-slim",
                "python",
                "/tls/server.py",
            )
            .decode()
            .strip()
        )
        containers.append(origin)
        for _ in range(40):
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    origin,
                    "python",
                    "-c",
                    "import socket; socket.create_connection(('localhost',8443),1).close()",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Origin did not start")
        refresh = (
            docker(
                "run",
                "-d",
                "--network",
                network,
                "-e",
                "SSL_CERT_FILE=/ca.crt",
                "-e",
                "REFRESH_INTERVAL_SECONDS=3600",
                "-v",
                f"{directory / 'tls' / 'ca.crt'}:/ca.crt:ro",
                "-v",
                f"{directory / 'url'}:/run/secrets/liberty_url:ro",
                "-v",
                f"{volumes['python_sub']}:/var/lib/liberty/subscription",
                PYTHON,
                "python",
                "-m",
                "liberty_converter.refresh",
            )
            .decode()
            .strip()
        )
        containers.append(refresh)
        wait_log(refresh, "refresh_published")
        docker("stop", refresh)
        issued: dict[str, str] = {}
        for client, fmt, auth in (
            ("path-client", "plain", "path"),
            ("header-client", "base64", "bearer"),
        ):
            output = (
                docker(
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "-e",
                    "SUBSCRIPTION_DOMAIN=stage.example.test",
                    "-v",
                    f"{volumes['python_tokens']}:/var/lib/liberty/tokens",
                    PYTHON,
                    "python",
                    "-m",
                    "liberty_converter.tokens",
                    "issue",
                    client,
                    "--format",
                    fmt,
                    "--auth",
                    auth,
                )
                .decode()
                .strip()
            )
            issued[auth] = (
                output.rsplit("Bearer ", 1)[-1] if auth == "bearer" else output.rsplit("/", 1)[-1]
            )
            if len(issued[auth]) != 43:
                raise RuntimeError("Invalid synthetic credential")
        for source, target in (("python_sub", "rust_sub"), ("python_tokens", "rust_tokens")):
            copy_volume(volumes[source], volumes[target])
        original = volume_file(volumes["python_sub"], "snapshot.json")
        status = volume_file(volumes["python_sub"], "refresh.json")
        if original != volume_file(volumes["rust_sub"], "snapshot.json") or status != volume_file(
            volumes["rust_sub"], "refresh.json"
        ):
            raise RuntimeError("Copied Python state differs")
        overlay = make_overlay(directory, volumes)
        (directory / "overlay.json").write_text(json.dumps(overlay), encoding="utf-8")
        docker("tag", RUST, project + "-rust:local")
        compose(directory, project, "up", "-d", "--no-build", "subscription")
        if compose(
            directory, project, "ps", "--status", "running", "--services"
        ).decode().split() != ["subscription"]:
            raise RuntimeError("Unexpected service started before first Rust refresh")
        serving = project + "_serving"
        for auth, fixture in (("path", "initial.plain"), ("bearer", "initial.base64")):
            code, body = probe(serving, "subscription", issued[auth], auth == "bearer")
            if code != 200 or body != (FIX / fixture).read_bytes():
                raise RuntimeError("Copied Python subscription mismatch")
        if status != volume_file(volumes["rust_sub"], "refresh.json"):
            raise RuntimeError("Rust refresh started before verification")
        compose(directory, project, "down")
        state = {"project": project, "volumes": volumes, "tokens": issued}
        state_path = directory / "state.json"
        descriptor = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(state, stream)
        completed = True
        print(
            "3.1 passed: copied Python snapshot and both credentials served before Rust refresh",
            flush=True,
        )
    finally:
        for container in containers:
            subprocess.run(
                ["docker", "rm", "-f", container],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        subprocess.run(
            ["docker", "network", "rm", network],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for name in ("python_sub", "python_tokens"):
            subprocess.run(
                ["docker", "volume", "rm", volumes[name]],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if not completed:
            if (directory / "overlay.json").exists():
                with contextlib.suppress(RuntimeError):
                    compose(directory, project, "down")
            for name in ("rust_sub", "rust_tokens"):
                subprocess.run(
                    ["docker", "volume", "rm", volumes[name]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            subprocess.run(
                ["docker", "image", "rm", project + "-rust:local"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            cleanup_files(directory)


def prove_active_unpublished(
    directory: Path, project: str, volumes: dict[str, str], tokens: dict[str, str]
) -> None:
    """Serve copied Python state while the first Rust download is held open."""
    stalled_origin = """\
import ssl,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        print("migration_request_held",flush=True)
        time.sleep(60)
    def log_message(self,format,*args):
        pass
server=ThreadingHTTPServer(("0.0.0.0",8443),Handler)
context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/tls/ca.crt","/tls/key.pem")
server.socket=context.wrap_socket(server.socket,server_side=True)
server.serve_forever()
"""
    (directory / "tls" / "stalled.py").write_text(stalled_origin, encoding="utf-8")
    overlay_path = directory / "overlay.json"
    overlay = json.loads(overlay_path.read_text())
    overlay["services"]["origin"]["command"] = ["python", "/tls/stalled.py"]
    overlay_path.write_text(json.dumps(overlay), encoding="utf-8")
    previous = volume_file(volumes["rust_sub"], "snapshot.json")
    status = volume_file(volumes["rust_sub"], "refresh.json")
    try:
        compose(directory, project, "up", "-d", "--no-build", "origin", "refresh", "subscription")
        origin = compose(directory, project, "ps", "-q", "origin").decode().strip()
        wait_log(origin, "migration_request_held")
        running = set(
            compose(directory, project, "ps", "--status", "running", "--services").decode().split()
        )
        if running != {"origin", "refresh", "subscription"}:
            raise RuntimeError("Rust stack did not remain running during held download")
        serving = project + "_serving"
        for auth, fixture in (("path", "initial.plain"), ("bearer", "initial.base64")):
            if probe(serving, "subscription", tokens[auth], auth == "bearer") != (
                200,
                (FIX / fixture).read_bytes(),
            ):
                raise RuntimeError("Copied Python credential failed during held Rust download")
        if (
            volume_file(volumes["rust_sub"], "snapshot.json") != previous
            or volume_file(volumes["rust_sub"], "refresh.json") != status
        ):
            raise RuntimeError("State changed before the first Rust download completed")
        compose(directory, project, "stop", "refresh")
        if (
            volume_file(volumes["rust_sub"], "snapshot.json") != previous
            or volume_file(volumes["rust_sub"], "refresh.json") != status
        ):
            raise RuntimeError("Canceled first download changed the copied state")
        print(
            "3.1 active-stack check passed: copied credentials served during held first download",
            flush=True,
        )
    finally:
        compose(directory, project, "down")
        overlay["services"]["origin"]["command"] = ["python", "/tls/server.py"]
        overlay_path.write_text(json.dumps(overlay), encoding="utf-8")


def finish(directory: Path) -> None:
    project, volumes, tokens = load_state(directory)
    rollback_sub, rollback_tokens = project + "_rollback_sub", project + "_rollback_tokens"
    containers: list[str] = []
    try:
        prove_active_unpublished(directory, project, volumes, tokens)
        (directory / "origin" / "feed").write_bytes((FIX / "updated.json").read_bytes())
        compose(directory, project, "up", "-d", "--no-build", "origin", "refresh", "subscription")
        serving = project + "_serving"
        expected = (FIX / "updated.base64").read_bytes()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if probe(serving, "subscription", tokens["bearer"], True) == (200, expected):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Rust refresh did not publish updated fixture")
        rotated = (
            compose(
                directory,
                project,
                "run",
                "--rm",
                "-T",
                "--no-deps",
                "token-admin",
                "rotate",
                "path-client",
            )
            .decode()
            .strip()
            .rsplit("/", 1)[-1]
        )
        if len(rotated) != 43 or rotated == tokens["path"]:
            raise RuntimeError("Rust rotation failed")
        if probe(serving, "subscription", tokens["path"], False)[0] != 404:
            raise RuntimeError("Old credential survived")
        if probe(serving, "subscription", rotated, False) != (
            200,
            (FIX / "updated.plain").read_bytes(),
        ):
            raise RuntimeError("New credential failed")
        compose(directory, project, "stop", "refresh")
        docker("volume", "create", rollback_sub)
        docker("volume", "create", rollback_tokens)
        copy_volume(volumes["rust_sub"], rollback_sub)
        copy_volume(volumes["rust_tokens"], rollback_tokens)
        saved = volume_file(rollback_sub, "snapshot.json")
        server = (
            docker(
                "run",
                "-d",
                "--network",
                serving,
                "--network-alias",
                "rollback",
                "-v",
                f"{rollback_sub}:/var/lib/liberty/subscription:ro",
                "-v",
                f"{rollback_tokens}:/var/lib/liberty/tokens:ro",
                PYTHON,
                "gunicorn",
                "--bind=:8080",
                "--workers=1",
                "--threads=4",
                "--worker-connections=64",
                "--log-level=critical",
                "liberty_converter.serving:application",
            )
            .decode()
            .strip()
        )
        containers.append(server)
        for _ in range(40):
            try:
                if probe(serving, "rollback", rotated, False) == (
                    200,
                    (FIX / "updated.plain").read_bytes(),
                ):
                    break
            except RuntimeError:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("Python rollback server did not serve Rust state")
        if probe(serving, "rollback", tokens["bearer"], True) != (200, expected):
            raise RuntimeError("Surviving bearer failed after rollback")
        if probe(serving, "rollback", tokens["path"], False)[0] != 404:
            raise RuntimeError("Old credential worked after rollback")
        (directory / "origin" / "feed").write_bytes(b"[]")
        refresh = (
            docker(
                "run",
                "-d",
                "--network",
                project + "_upstream",
                "-e",
                "SSL_CERT_FILE=/ca.crt",
                "-e",
                "REFRESH_INTERVAL_SECONDS=3600",
                "-v",
                f"{directory / 'tls' / 'ca.crt'}:/ca.crt:ro",
                "-v",
                f"{directory / 'url'}:/run/secrets/liberty_url:ro",
                "-v",
                f"{rollback_sub}:/var/lib/liberty/subscription",
                PYTHON,
                "python",
                "-m",
                "liberty_converter.refresh",
            )
            .decode()
            .strip()
        )
        containers.append(refresh)
        wait_log(refresh, "refresh_candidate_rejected")
        if volume_file(rollback_sub, "snapshot.json") != saved:
            raise RuntimeError("Python replaced last-good snapshot")
        if json.loads(volume_file(rollback_sub, "refresh.json"))["successful"] != 0:
            raise RuntimeError("Python rejection status missing")
        if probe(serving, "rollback", rotated, False) != (
            200,
            (FIX / "updated.plain").read_bytes(),
        ):
            raise RuntimeError("Last-good response changed")
        if probe(serving, "rollback", tokens["bearer"], True) != (200, expected):
            raise RuntimeError("Surviving client lost access after rejection")
        print(
            "3.3 rehearsal passed: Python serves Rust-refreshed/rotated state "
            "and retains last-good after rejection",
            flush=True,
        )
    finally:
        for container in containers:
            subprocess.run(
                ["docker", "rm", "-f", container],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        compose(directory, project, "down")
        for volume in (rollback_sub, rollback_tokens, volumes["rust_sub"], volumes["rust_tokens"]):
            subprocess.run(
                ["docker", "volume", "rm", volume],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        subprocess.run(
            ["docker", "image", "rm", project + "-rust:local"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cleanup_files(directory)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("prepare", "finish"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.phase == "prepare":
        prepare(args.directory)
    else:
        finish(args.directory)


if __name__ == "__main__":
    main()
