# Migrate Selected Runtime

## Why

Ship the selected implementation after the comparison and maintainer decision.

## What Changes

- Record selected language and comparison report
- Complete compatibility suite and production implementation
- Verify upgrade with copies of Python state and rerun memory comparison
- Archive Python revision and switch after acceptance

## Impact

CLI, HTTP and Docker deployments are the supported user-facing surfaces. The comparison uses isolated synthetic state. Python bindings are deferred.

## Target language

Use Rust for the planned migration. The completed Linux ARM64 round measured 4.89 MiB of combined warm-idle memory for the Rust prototype, 15.99 MiB for Go and 53.00 MiB for Python. Between-run variability remains unmeasured. See `benchmarks/RESULTS.md`.
