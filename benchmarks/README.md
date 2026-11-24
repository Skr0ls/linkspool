# Runtime comparison

The experiment uses only the tracked example Xray profiles. It needs Docker Engine
with Linux cgroup v2, Python 3.10+, OpenSSL and Go on the driver. Python 3.13,
Go 1.26.2 and Rust 1.92 are used in the measured images. The public synthetic
corpus has 14 VLESS, 13 Shadowsocks and 13 Hysteria profiles. Its JSON is 16,138
bytes. Plain and Base64 responses are 7,136 and 9,517 bytes. The updated feed
changes one display name so stale output is detectable.

## Reproduce

The two prototype branches share the Python baseline at `719f8a6`.
From the comparison checkout, create worktrees at available paths and build:

```sh
git worktree add --detach ../liberty-bench-go 7d992f4
git worktree add --detach ../liberty-bench-rust 3af0842
docker build -t liberty-exp-go:local ../liberty-bench-go/native
docker build -t liberty-exp-rust:local ../liberty-bench-rust/native
reference_dir=$(mktemp -d /tmp/liberty-python-reference.XXXXXX)
git archive 719f8a66b325fc3c18dff990b7af5b6f68c97aae | tar -x -C "$reference_dir"
docker build -t liberty-exp-python:local "$reference_dir"
python3 benchmarks/run.py --smoke --output benchmarks/smoke.json
python3 benchmarks/run.py --output benchmarks/results.json
python3 benchmarks/report.py benchmarks/results.json > benchmarks/RESULTS.md
```

To regenerate the oracle from the migration checkout using the archived reference
created above, run `PYTHONPATH="$reference_dir/src" python3 benchmarks/generate_fixtures.py`.
Build the Go binary with `go build` in its
native module and the Rust binary with `cargo build --locked --release` in its
native crate. Run `python3 benchmarks/check_candidate.py /path/to/binary` for
each. The malformed input cases are measured only for compatibility.

To measure the complete Rust release image using the same workload and windows:

```sh
docker build -t liberty-production-rust:local .
python3 benchmarks/run.py --runtime rust-production --output benchmarks/migration-results.json
python3 benchmarks/report.py benchmarks/migration-results.json
```

Use `--smoke` for a short harness check; its results are not acceptance
measurements. The single-runtime JSON is separate from the historical
three-runtime report; `report.py` renders either form.

## Measurement

Each trial creates an isolated network, a TLS origin with a temporary self-signed
certificate, fresh snapshot state, and two application containers. The driver
checks both bearer-authenticated representations, sends four concurrent clients,
and verifies anonymous requests receive 404. A separate read-only cgroup observer
samples memory every 100 ms. The default runs one complete round. Optional additional rounds (up to five via
`--rounds 5`) rotate the order of runtimes. Each
runtime receives its own five-minute idle and recovery windows. CLI RSS is read
from wait4 accounting in a separate container. Smoke runs shorten both windows
to five seconds and run once per runtime.

The primary metric is the median of the paired memory.current sum over the
last minute of warm idle. Reported per-service memory.peak values are lifetime
high-water marks and can occur at different times. The sample-based combined
peak can miss brief spikes. The JSON retains current, anon and file breakdowns
for both containers. The HTTPS origin, observer, CLI and load driver are outside
their cgroups. All published ports bind to loopback. Each trial removes only its
own containers and network.

Production Python retains its fetch subprocess, token index, quality gates and
Gunicorn worker. The native candidates implement the shared workload, fixed
benchmark tokens and atomic snapshot replacement. The corpus measures one
distribution of protocols on one host. The completed production release
measurement is recorded in [MIGRATION.md](MIGRATION.md).
