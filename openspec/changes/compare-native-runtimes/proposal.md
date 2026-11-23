# Compare Native Runtimes

## Why

Compare the two native candidates against the shipping Python service before choosing a language.

## What Changes

- Capture synthetic Python oracles and rejection cases
- Implement and check both vertical prototypes in separate worktrees
- Run five fresh-container trials per implementation
- Report distributions and request the maintainer’s language decision

## Impact

CLI, HTTP and Docker deployments are the supported user-facing surfaces. The comparison uses isolated synthetic state. Python bindings are deferred.
