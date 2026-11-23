## ADDED Requirements

### Requirement: Synthetic parity
The experiment SHALL use deterministic public test data and compare both encodings byte for byte with Python.

#### Scenario: Synthetic parity
- **WHEN** a candidate converts the 40-profile corpus
- **THEN** its ordered URI list, plain output and Base64 output match the checked-in oracle, including trailing newlines.

### Requirement: Equivalent lifecycle
Each candidate SHALL provide separate refresh and serving processes, authenticated reads and an atomic last-good snapshot.

#### Scenario: Equivalent lifecycle
- **WHEN** an upstream refresh fails after a successful publication
- **THEN** both encodings of the last successful snapshot remain available.

### Requirement: Memory measurement
The report SHALL compare five interleaved runs of all three implementations on one Linux cgroup v2 host.

#### Scenario: Memory measurement
- **WHEN** a run completes
- **THEN** record per-service current, anon and file memory, combined idle median, observed refresh peak, per-container peak, one- and five-minute recovery and standalone CLI peak RSS.

### Requirement: Selection
The maintainer SHALL select a language after reviewing memory and maintenance costs.

#### Scenario: Selection
- **WHEN** the difference falls within observed variability
- **THEN** the report states that the experiment cannot distinguish the candidates reliably.
