# Migrate Selected Runtime

## Why

Reduce the steady-state memory cost of serving a small subscription while preserving the deployed CLI, HTTP and Docker contracts.

## What Changes

- Build one Rust library and one liberty-converter binary. Use Axum on a Tokio current-thread runtime for the HTTP service.
- Complete compatibility suite and production implementation
- Verify upgrade with copies of Python state and rerun memory comparison
- Archive Python revision and switch after acceptance

## Impact

CLI, HTTP and Docker deployments are the supported user-facing surfaces. The comparison uses isolated synthetic state. Python bindings are deferred.

## Target language

Use Rust for the planned migration. The completed Linux ARM64 round measured 4.89 MiB of combined warm-idle memory for the Rust prototype, 15.99 MiB for Go and 53.00 MiB for Python. Between-run variability remains unmeasured. The measured Rust prototype used tiny_http. Measure the production Axum build separately using the same workload. [Comparison report](../../../benchmarks/RESULTS.md)
