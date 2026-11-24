# Rust migration acceptance

The reference is `archive/python-runtime` at
`719f8a66b325fc3c18dff990b7af5b6f68c97aae`. The tests below used synthetic
credentials, the tracked public 40-profile corpus, isolated Docker volumes and
loopback ports. They did not use live deployment volumes.

## Upgrade and rollback

The reference image was built from an archive of the pinned commit. Its Python
refresh created the initial snapshot and status, and its token administration
issued path and bearer credentials. These files were copied into separate Rust
volumes. The Rust Compose subscription served both credentials with the expected
plain and Base64 bytes before its first refresh and without changing status.

An additional active-stack rehearsal started both Rust services with the first
HTTPS download held open. Both old credentials continued to serve the copied
snapshot while the refresh was unpublished; stopping that refresh preserved the
snapshot and status. The completed rehearsal printed:

```text
3.1 active-stack check passed: copied credentials served during held first download
3.3 rehearsal passed: Python serves Rust-refreshed/rotated state and retains last-good after rejection
```

For rollback, Rust refreshed the copied state and rotated a path credential.
Copies of that Rust-updated state were started with the pinned Python image.
Python served the rotated path and retained bearer credentials, rejected the old
path credential, and retained the last-good snapshot and working credentials
after a rejected refresh. The rehearsal cleans up its generated projects and
volumes. The local reference and release image IDs were respectively
`sha256:a66b8dc726ecd9fc5e26611676b6b74e0d82afaca28b2dc04acb8dcf5578aec9`
and `sha256:44aa00cc5c628c5a9939b3f6fcfeddaf1551ed843d2c731278935956dfe3f86c`.

To reproduce, run from the migration checkout with Docker, OpenSSL and Python 3:

```sh
reference_dir=$(mktemp -d /tmp/liberty-python-reference.XXXXXX)
git archive 719f8a66b325fc3c18dff990b7af5b6f68c97aae | tar -x -C "$reference_dir"
docker build -t liberty-reference-719f8a6:local "$reference_dir"
docker build -f Dockerfile.rust -t liberty-production-rust:local .
python3 benchmarks/migration_compat.py prepare /tmp/liberty-migration-rehearsal
python3 benchmarks/migration_compat.py finish /tmp/liberty-migration-rehearsal
```

The rehearsal path must not already exist; retain it between the two commands.

## Release workload

The production Rust image was built fresh at `eee8dc2` and measured with the
full tracked workload on Linux ARM64, kernel `6.12.54-linuxkit`, Docker 29.1.3
and cgroup v2. One round used five-minute idle and recovery windows, with 577
samples in the last idle minute. The raw result is
[`migration-results.json`](migration-results.json).

| Metric | Rust production |
| --- | ---: |
| Combined warm idle median | 4.60 MiB |
| Refresh / HTTP idle medians | 2.36 / 2.24 MiB |
| Sampled combined peak | 5.86 MiB |
| Recovery at 60 / 300 seconds | 4.73 / 5.23 MiB |
| CLI maximum RSS | 10.82 MiB |

The earlier historical comparison in `results.json` recorded 53.00 MiB Python
and 4.89 MiB Rust prototype combined idle, with sampled peaks of 67.73 and
6.14 MiB. Its recorded commit timestamp was 2026-11-23 13:55 UTC; the fresh
release result was written 2026-11-23 21:16 UTC. Both report the same kernel,
architecture and Docker version, but the baseline was not rerun alongside the
release. Each result is one round, so variation is not established. See
`README.md` for the measurement boundaries and reproduction command.

The default deployment remains unchanged pending the separate cutover step.
