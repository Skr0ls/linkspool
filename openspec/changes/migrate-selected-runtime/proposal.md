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
