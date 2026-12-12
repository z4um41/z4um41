## ADDED Requirements

### Requirement: Prime is born first through the lifecycle API
The installation SHALL birth Prime before birthing or rebirthing further members. Prime's birth SHALL use the shared lifecycle API through a human-authorized bootstrap operation. Bootstrap authority SHALL be limited to establishing one Prime and consumed on success. Recovery SHALL resume the recorded operation or require explicitly authorized recovery without creating a second Prime.

#### Scenario: First installation has no Prime
- **WHEN** the human authorizes Prime's declared birth
- **THEN** the lifecycle API records the bootstrap authorization, provisions and verifies Prime, and activates it before accepting other member births

#### Scenario: Another member is requested before Prime is ready
- **WHEN** a birth or rebirth is requested before Prime passes readiness and activation
- **THEN** the API refuses activation and reports the unmet Prime prerequisite

### Requirement: All later births and returns use one lifecycle API
All subsequent births and rebirths SHALL pass through the same lifecycle API, invoked by Prime with independently verified user authorization, except the principal-only Prime recovery defined below. The procedure SHALL be refined through bounded tests of that API, including returning existing identities. Manual preparation MAY supply authorized inputs or resources but SHALL NOT bypass the recorded lifecycle, verification, or activation gates.

#### Scenario: Existing member is restored after Prime
- **WHEN** Prime requests an authorized rebirth
- **THEN** the API reconciles the existing identity and resources, records bounded readiness evidence, and activates only after all applicable gates pass

### Requirement: Reproduction is explicitly granted
Only Prime SHALL hold the reproduce capability in the default installation. Creation SHALL require recorded user authorization covering the proposed member, remit, connections, capabilities, and resources. Other members MAY propose births without receiving that capability.

#### Scenario: Specialist attempts creation
- **WHEN** a specialist without reproduction authority calls the reproduction API
- **THEN** creation is refused and no member or account is provisioned

### Requirement: Birth resumes without duplicate identities
A birth SHALL record its authorized declaration, operation identity, completed provisioning steps, verification, and activation state. Retrying an interrupted operation SHALL reconcile existing resources and refuse conflicting state.

#### Scenario: Provisioning stops after database creation
- **WHEN** the same birth operation resumes
- **THEN** it verifies the existing database and completes missing authorized steps without treating existence as proof of readiness

### Requirement: Return preserves continuity
Returning members SHALL retain their stable identity and attributable history. Imported records SHALL retain source provenance and integrity evidence. Activation SHALL follow bounded readiness checks; stopping or retiring a member SHALL preserve its record under the declared retention policy.

#### Scenario: Existing member returns
- **WHEN** a Twitterbot is moved to the new runtime
- **THEN** its historical account and records remain attributable to it and its readiness result names the tested revision


### Requirement: The API verifies principal authorization independently
The lifecycle API SHALL verify authorization from the installation's configured human principal through a signature or authenticated out-of-band confirmation. Authorization SHALL bind the installation, operation ID, action, declaration digest, member identity, capabilities, resources, expiry, and replay nonce. The API SHALL check revocation and binding before each gated provisioning step and activation. An agent's claim, transcript, or approval record alone SHALL NOT authorize an operation.

#### Scenario: Prime invents an approval
- **WHEN** Prime submits a statement that the human approved without verifiable principal evidence
- **THEN** the API refuses provisioning and records the refusal

#### Scenario: An approved declaration changes
- **WHEN** the remit, resources, or capabilities differ from the approved declaration digest
- **THEN** the API refuses the request until the principal authorizes the new declaration

#### Scenario: Approval is replayed or revoked
- **WHEN** an approval is reused for a different operation, expires, or is revoked before activation
- **THEN** the API refuses the effect; a retry of the original still-authorized operation resumes its existing record

### Requirement: The principal can recover Prime without Prime
The verified human principal SHALL be able to invoke a bounded Prime recovery operation through the lifecycle API without a functioning Prime. Recovery SHALL bind the existing Prime identity and prior lifecycle record, preserve attributable history, fence old credentials and workers before replacement activation, and record new readiness evidence. Recovery SHALL NOT restore general bootstrap authority or authorize other births.

#### Scenario: Prime's inside is unavailable
- **WHEN** the principal independently authorizes recovery of the registered Prime after bootstrap authority is consumed
- **THEN** the API resumes or repairs that identity and its existing lifecycle record without calling Prime, links any new recovery operation to that original operation ID, and refuses a second Prime identity

### Requirement: The lifecycle store enforces one Prime
The lifecycle store SHALL enforce an atomic unique Prime identity per installation, including provisioning and recovery. The assignment SHALL survive retirement and failed provisioning until explicitly repaired under principal recovery authority. Concurrent bootstrap requests SHALL NOT provision two Prime identities.

#### Scenario: Two bootstrap requests race
- **WHEN** independently submitted operations attempt to reserve Prime for the same installation
- **THEN** one reservation succeeds and the other returns the existing operation or a conflict before external provisioning

### Requirement: Existing members continue during lifecycle migration
The existing roevweight, skywatch, and modeldoctor members MAY continue their current operation while Prime and the lifecycle API are prepared. This continuity SHALL NOT count as a new birth or authorize bypasses. Their later rebirth, replacement, or migration into the new lifecycle SHALL pass through the shared API after Prime is ready, preserving identity and history.

#### Scenario: The new contracts are adopted
- **WHEN** existing members remain on their current runtime
- **THEN** adoption does not stop or rebirth them and creates no claim that they already passed the new lifecycle checks

### Requirement: MCP readiness precedes Prime activation
The shared authenticated MCP discovery, attachment, dialogue, and recovery path SHALL be implemented and verified before Prime's bootstrap activates Prime. Prime SHALL meet the same outside readiness requirements as later members. The implementation order SHALL NOT waive MCP verification for the bootstrap.

#### Scenario: Provisioning succeeds before MCP is ready
- **WHEN** Prime's provisioning finishes but an authenticated MCP dialogue cannot be verified
- **THEN** the operation remains awaiting readiness and activation is refused

### Requirement: Historical contract scope
This earlier contract SHALL NOT impose mandatory MCP attachment or continued
live operation on the Prime + Skywatch milestone. The controlling target SHALL
be `assemble-four-field-context` under #92/#93. Other compatible authorization
and provenance requirements remain reusable design inputs.

#### Scenario: Apply this earlier contract to the reference pair
- **WHEN** a maker encounters a conflicting MCP or continued-operation clause
- **THEN** the maker uses the controlling Matrix/offline-readiness contract
- **AND** does not treat this historical clause as release authorization
