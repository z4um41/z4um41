## ADDED Requirements

### Requirement: Host state supplies the deployment baseline
A deployment SHALL calculate cumulative changes from a durable successful host
baseline and any pending reconciliation, not only the Git push parent. Unknown
state or unverifiable ancestry SHALL refuse deployment.

#### Scenario: An intermediate push is skipped
- **WHEN** a runtime change is followed by a docs-only push before deployment
- **THEN** deploying the latter includes the runtime change's required restart

### Requirement: Pending effects survive interruption
A deployment SHALL persist its pending target and reconciliation set before copy.
Interrupted attempts SHALL contribute changed paths, removals and restarts to
subsequent attempts until verified completion.

#### Scenario: A copied new file disappears in the next target
- **WHEN** a file added by an interrupted attempt is absent from both the successful baseline and the new target
- **THEN** the new attempt removes that file and retains its required restart

### Requirement: Success follows restart verification
Only successful required restart checks SHALL advance the successful journal.
Failed copy, restart or verification SHALL leave pending reconciliation and the
prior successful baseline intact. Stale operation IDs SHALL NOT complete a newer
attempt. Host deployments SHALL be serialized.

#### Scenario: Service health fails
- **WHEN** an affected service fails its active check
- **THEN** the deployment fails without advancing successful state and a retry retains the restart requirement

#### Scenario: Two deployers run together
- **WHEN** one deployment holds the host lock
- **THEN** another refuses before copying or changing journal state

### Requirement: Bootstrap is explicit
The first journal baseline SHALL require operator verification evidence and SHALL
NOT be silently copied from the old pre-verification DEPLOYED marker.

#### Scenario: No journal exists
- **WHEN** deployment begins without initialized host state
- **THEN** it refuses and directs the operator to initialize a verified baseline


### Requirement: Persisted reconciliation is validated before reuse
Every state operation SHALL validate the complete stored journal before planning
or changing state. Invalid fields, types, paths, service names, duplicate JSON
keys and inconsistent host/baseline records SHALL fail without rewriting the
journal or issuing deployment effects.

#### Scenario: A pending journal contains an invalid retained path
- **WHEN** a retry reads a pending changed path that escapes the deployment tree
- **THEN** it refuses before Git planning, copying, removal or service actions
- **AND** it leaves the malformed journal unchanged for diagnosis

#### Scenario: An invalid journal is presented for completion
- **WHEN** a caller supplies a matching operation ID but the stored journal has invalid fields
- **THEN** completion refuses without advancing successful state
