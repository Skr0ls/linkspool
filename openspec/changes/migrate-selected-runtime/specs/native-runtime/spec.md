## ADDED Requirements

### Requirement: External compatibility
The selected implementation SHALL preserve documented CLI, Docker, HTTP, token management and metrics contracts.

#### Scenario: External compatibility
- **WHEN** existing volumes and client links are used at startup
- **THEN** clients receive the previous snapshot before the first refresh and token rotation continues to work.

### Requirement: Conversion compatibility
The library SHALL preserve observable conversion and skip semantics with documented exceptions for confirmed bug fixes.

#### Scenario: Conversion compatibility
- **WHEN** an intentional correction changes Python output
- **THEN** the specification records the old and corrected behavior with a regression case.

#### Scenario: HTTPS redirect downgrade is rejected
- **WHEN** an HTTPS subscription redirects to an HTTP URL
- **THEN** the Rust CLI rejects the redirect without contacting the HTTP origin or replacing the output.

The pinned Python CLI follows this downgrade. The Rust CLI intentionally rejects
it to enforce the HTTPS redirect policy. `tests/test_external_cli_https.py`
exercises both the Python behavior and the Rust rejection against local origins.

### Requirement: Cutover
The migration SHALL retain the last working Python revision in an archive branch.

#### Scenario: Cutover
- **WHEN** all compatibility checks pass
- **THEN** repeat memory measurements on the final build and record the rollback revision before switching the default implementation.

### Requirement: CLI parity
The replacement SHALL accept the documented input, URL, format, output, strict,
user-agent and version options. It SHALL retain profile ordering, skip diagnostics,
exit statuses, atomic replacement and private output permissions.

#### Scenario: Strict mode sees an intentional skip
- **WHEN** a caller converts input containing a section header with strict mode enabled
- **THEN** the process exits with code 1 and reports the strict-mode failure on stderr and leaves any previous output file intact.

### Requirement: Refresh and serving parity
The worker SHALL preserve the production fetch limits, HTTPS redirect policy,
shutdown behavior, retry rules, quality thresholds and status-file semantics.
The serving process SHALL honor both credential modes, configured format,
expiry and revocation, and expose the existing Prometheus metric names and labels.

#### Scenario: Rejected candidate
- **WHEN** a candidate violates the configured node-drop, conversion-error or required-protocol threshold
- **THEN** status reports the unsuccessful attempt and authorized clients continue receiving the previous snapshot.

#### Scenario: Existing tokens after migration
- **WHEN** an operator rotates one existing client's token through the Compose tools profile
- **THEN** the old credential for that client returns 404, its replacement selects the original format, and other clients retain access.

#### Scenario: Authorized request before first publication
- **WHEN** a valid client requests its subscription before a snapshot exists
- **THEN** the service returns 503 with the existing response headers and body.

### Requirement: Deployment and rollback
The stack SHALL retain the documented service names, secret and volume paths,
UID/GID handling, read-only serving mounts and network isolation.

#### Scenario: Rollback rehearsal
- **WHEN** the selected implementation has refreshed and rotated a synthetic client on copied volumes
- **THEN** run the archived Python version against those volumes and verify the surviving client and last-good snapshot.

### Requirement: HTTP wire compatibility
The service SHALL preserve Python's method and path dispatch, status codes,
response bytes, Content-Type, Content-Length and Cache-Control for both
subscription formats, metrics and errors.

#### Scenario: Supported requests
- **WHEN** a client uses a valid path token or bearer credential for its assigned format
- **THEN** status, headers and response bytes match the Python reference, including the trailing newline.

#### Scenario: Unrecognized methods or routes
- **WHEN** a client sends HEAD or POST to a subscription or metrics endpoint, or GET to an unknown path
- **THEN** the service returns the reference 404 response, including the wire-level HEAD semantics and no-store cache policy.

#### Scenario: Expired or revoked credential
- **WHEN** a previously accepted credential expires or is revoked while the token index is warm
- **THEN** the next request with that credential receives the reference 404 response.

#### Scenario: Concurrent publication and rotation
- **WHEN** clients request both formats while a snapshot is replaced and a client token is rotated
- **THEN** each authorized response contains a complete old or new representation, and requests started after rotation honor the updated token index.

### Requirement: Controlled shutdown
Both long-running services SHALL handle SIGTERM within their Compose termination windows.

#### Scenario: Worker stops during download or retry delay
- **WHEN** the refresh process receives SIGTERM during a stalled download or retry backoff
- **THEN** it stops within the 35-second grace period without publishing a partial candidate, and the previous snapshot remains readable.

#### Scenario: HTTP shutdown
- **WHEN** the serving process receives SIGTERM while a client is reading a subscription
- **THEN** it stops accepting connections and lets the in-flight response complete within the termination window.
