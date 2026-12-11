## ADDED Requirements

### Requirement: A birth has a complete validated declaration
The planner SHALL require a versioned declaration that explicitly states member
identity, installation, role, remit, inside connections, outside implementation,
grants, runtime settings, resource intents, retention policy and provenance.
Unknown structured fields, unsupported adapters and unresolved references SHALL
be refused. No missing value SHALL be inherited from another member.

#### Scenario: An incomplete declaration is submitted
- **WHEN** required resource or access settings are absent
- **THEN** planning fails before any filesystem, network or provisioning effect

### Requirement: Plans are pure and pinned
The planner SHALL produce deterministic artifacts and ordered typed steps from
explicit pinned inputs. The package SHALL include adapter, policy and template
digests, artifact bytes and targets, dependencies and expected resource evidence.
It SHALL NOT execute scripts or access credentials to produce a plan.

#### Scenario: Inputs are repeated
- **WHEN** the same validated declaration and pinned inputs are planned twice
- **THEN** the resolved package and its digest are identical and no external state changes

#### Scenario: Resource names collide
- **WHEN** distinct declared resources resolve to the same incompatible target
- **THEN** planning fails instead of overwriting one resource intent

### Requirement: Approval binds every planned effect
The full resolved package SHALL be bound by independently verified principal
approval. Dispatch SHALL revalidate that binding and current installation policy.
Untyped legacy reservations SHALL NOT be treated as executable plans.

#### Scenario: A template changes after approval
- **WHEN** an artifact or adapter differs from the approved package
- **THEN** dispatch refuses rather than regenerating and executing new content

### Requirement: Execution preserves uncertain outcomes
Every provisioning step SHALL have durable attempts and attributable evidence.
A lost response or crash after dispatch SHALL remain unresolved until the adapter
reconciles the expected resource. Existence alone SHALL NOT establish readiness.

#### Scenario: Database creation completes but its response is lost
- **WHEN** the operation resumes
- **THEN** it reconciles database identity, ownership and migrations before proceeding
- **AND** it does not create another database or skip unapplied migrations merely because the database exists

#### Scenario: An existing resource belongs to another operation
- **WHEN** reconciliation cannot establish authorized ownership or adoption
- **THEN** the operation records a conflict and issues no replacement effect

### Requirement: Preparation does not activate Prime
The plan SHALL distinguish preparation, externally visible effects, readiness
and activation. Activation SHALL require authenticated MCP dialogue, verified
grants, recovery/fencing and backup/restore evidence for the exact plan revision.

#### Scenario: Files and database exist but MCP is unavailable
- **WHEN** provisioning reaches the readiness gate
- **THEN** Prime remains inactive and receives no reproduction capability

### Requirement: Historical contract scope
This earlier contract SHALL NOT impose mandatory MCP attachment or continued
live operation on the Prime + Skywatch milestone. The controlling target SHALL
be `assemble-four-field-context` under #92/#93. Other compatible authorization
and provenance requirements remain reusable design inputs.

#### Scenario: Apply this earlier contract to the reference pair
- **WHEN** a maker encounters a conflicting MCP or continued-operation clause
- **THEN** the maker uses the controlling Matrix/offline-readiness contract
- **AND** does not treat this historical clause as release authorization
