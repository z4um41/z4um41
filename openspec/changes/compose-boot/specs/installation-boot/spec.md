## ADDED Requirements

### Requirement: Boot starts installed services in dependency order
The installation SHALL start the provisioner before the API, verify host and
identity readiness, and start its installed SPIRE server, agent and API containers
without building, pulling or substituting them. Prime consumers SHALL wait for
successful boot startup. Readiness checks SHALL have deadlines.

#### Scenario: API returns after boot
- **WHEN** the host boots with its reviewed containers installed
- **THEN** identity readiness precedes API readiness and child startup
- **AND** the existing core container identities and durable state are retained

#### Scenario: A prerequisite fails
- **WHEN** a configured container is missing, paused, misidentified or fails readiness
- **THEN** startup fails visibly and dependent consumers remain stopped

### Requirement: Boot and deploy use one child operation
After API readiness, boot and deployment SHALL invoke the same root-only operation
for recorded `always` children. It SHALL validate each child's recorded identity
and Compose boundary, and recreate intended-running children on the running API's
image, preserving their individual credentials and `restart: no`. Failure SHALL
fail the boundary visibly. Operations SHALL serialize with deployment and birth.

#### Scenario: Deploy replaces the API
- **WHEN** the new API is healthy and a child's recorded intent is running
- **THEN** the child starts from its recorded Compose file on that API image before e2e
- **AND** its process receipt records the new container and image

### Requirement: Explicit stop intent survives boundaries
Running or stopped intent SHALL be durable and separate from Docker process state.
Birth SHALL record running; root SHALL record a deliberate stop before stopping.
A missing intent SHALL fail preflight until explicitly supplied. No operation
SHALL restart a stopped-intent child, and no supervisor SHALL revive a crash.

#### Scenario: Deliberate stop precedes deploy or boot
- **WHEN** root records stopped intent for a child
- **THEN** boot, deploy and birth retries leave it stopped

#### Scenario: Child crashes outside a boundary
- **WHEN** a running-intent child exits after startup
- **THEN** it stays down and visible until an explicit boot, deploy or root reconciliation
