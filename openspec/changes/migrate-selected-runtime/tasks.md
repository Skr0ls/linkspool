## 1. Reference contracts

- [x] 1.1 Select Rust and record the comparison report and HTTP stack.
- [x] 1.2 Create a migration worktree and pin the Python reference revision. Run the existing test suite there before porting.
- [x] 1.3 Capture shared CLI, wire-level HTTP, token, metrics and refresh cases against Python. Include synthetic valid, skipped and malformed inputs. Record each intentional behavior change separately.

## 2. Rust implementation

- [x] 2.1 Implement the synchronous conversion library and CLI. Match reference URI bytes, skips, output permissions, diagnostics and exit codes.
- [x] 2.2 Implement compatible state files, locking and token administration. Verify concurrent updates, rotation, expiration and revocation on synthetic Python state.
- [ ] 2.3 Implement the refresh worker. Exercise HTTPS failures, bounded reads, retries, thresholds, last-good publication and shutdown during download or backoff.
- [ ] 2.4 Implement the Axum service on Tokio current-thread. Run the same external HTTP cases against both implementations, including concurrent snapshot changes and token rotation.
- [ ] 2.5 Build the release container, preserve Compose operator commands and integrate library and contract tests into CI.

## 3. Acceptance and cutover

- [ ] 3.1 Verify the Rust stack starts on copied Python volumes and serves existing credentials and snapshot before its first refresh.
- [ ] 3.2 Measure the complete release build on the public 40-profile workload. Record one full round, including idle, refresh peak and recovery, with the reference results.
- [ ] 3.3 Create the Python archive branch at the verified revision. Run Python against copied state updated by Rust and verify the surviving client and last-good subscription.
- [ ] 3.4 Switch the default implementation after compatibility, measurement and rollback checks pass.
