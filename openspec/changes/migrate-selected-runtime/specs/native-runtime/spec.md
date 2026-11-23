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
- **THEN** the process exits with code 1 and exhibits the Python reference file and diagnostic behavior.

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
