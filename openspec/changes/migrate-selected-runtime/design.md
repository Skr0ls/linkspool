## Package and process boundaries

Create one Cargo package with a library and a binary named `liberty-converter`.
The synchronous library accepts decoded Xray profiles and returns ordered links
and skipped profiles with their names and reasons. A second operation encodes
the links as plain text or Base64. Conversion has no filesystem, network or
runtime dependency. Python bindings are deferred.

Invoking the binary with the existing flags runs the converter. The same image
runs `refresh`, `serve` and `token-admin` as separate commands. Keep the
Compose service names, commands used by operators, service networks, secret
mounts and UID/GID settings. Only the refresh service receives the upstream URL.
The serving process reads subscription and token volumes. Token administration
retains exclusive write access to the token volume.

## HTTP service

Use Axum on a Tokio current-thread runtime. The expected workload is a small
set of cached responses. One event-loop thread can handle concurrent clients.
Delegate blocking file metadata checks, reads and JSON decoding to blocking
tasks. Cache the immutable plain and Base64 byte buffers together for one
snapshot generation. Cache the token index independently. Check file identity
and modification time on each relevant request so replacements by the other
processes are visible. Associate decoded content with the identity of the
opened file. Serialize cache refreshes so an older read cannot overwrite a
newer generation. Release cache locks before sending bytes to clients.

Apply the existing path and bearer authentication rules, including expiration
checks against the current time on every request. Preserve exact request path
and method handling, including Axum's implicit HEAD and method fallback paths.
Handle SIGTERM through graceful shutdown and drain in-flight responses within
the container's termination window.

## Refresh and persistence

Use the Python snapshot, status, token record and lock-file formats at their
existing paths. Hold the existing cross-process advisory lock across each
read-modify-write operation, with the Python contention behavior for each
command. Publish private files by replacing them atomically from the same
directory. A token rotation or refresh must remain readable by either version.

Fetch the upstream subscription over HTTPS and check every redirect. Preserve
the 10 MiB download limit, 30-second fetch timeout, retry classification and
backoff. Race in-flight downloads, retry delays and the interval timer against
shutdown. On cancellation discard any unpublished candidate and exit within
the 35-second refresh grace period. Validate the complete conversion, required
protocols and drop/error thresholds before publishing. Preserve attempt status,
intentional skip counts, stale warnings and the last successful snapshot.

## Verification and rollout

Work in a dedicated Rust migration worktree. Use the experimental branch as a
reference and the archived Python behavior as the compatibility oracle. Start
with shared external tests against the current Python revision. Use the public
40-profile corpus and a local TLS origin with synthetic tokens. Record each
intentional bug correction with its prior behavior and a regression fixture.

Use one full release-build comparison round with the existing five-minute idle
and recovery windows. Report combined refresh and serving memory on the same
host alongside the Python baseline and the tiny_http prototype. The measured
4.89 MiB is a comparison point. The final Axum service includes additional
production behavior. After acceptance, archive the last working Python revision,
rehearse rollback on copied volumes and switch the default implementation.
