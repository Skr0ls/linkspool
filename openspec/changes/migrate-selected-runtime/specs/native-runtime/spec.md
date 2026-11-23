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
