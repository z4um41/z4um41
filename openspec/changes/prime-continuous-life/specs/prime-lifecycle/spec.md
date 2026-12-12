## ADDED Requirements

### Requirement: Prime wakes on its person's demand
While Prime has no children, its outside SHALL wake on a message from its
verified person, including a scheduled message set as a result of that person's
demand, and its inside SHALL wake on its outside's dialogue messages and on
Matrix messages from other insides. Neither side SHALL have a built-in cadence.

#### Scenario: Nothing asked
- **WHEN** Prime's person sends nothing and nothing is scheduled
- **THEN** neither side makes a tool admission or a model attempt

#### Scenario: A cadence the person asked for
- **WHEN** Owner asks Prime to check in every morning and a scheduled message is set
- **THEN** each scheduled message wakes Prime like any other message from Owner

### Requirement: Refusals are recorded, not crashes
A funding refusal SHALL be recorded and SHALL NOT end the process. When a new
envelope opens, Prime SHALL serve the next request with no other step.

#### Scenario: No open envelope
- **WHEN** Owner messages Prime while no envelope is open
- **THEN** the refusal is recorded with being, side and request, and Prime waits for its next wake

#### Scenario: Envelope reopened
- **WHEN** Owner opens an envelope and messages Prime again
- **THEN** Prime serves the message without a unit restart, grant renewal or allowance reopening

### Requirement: A crashed unit stays stopped
Prime's units SHALL NOT restart themselves after a failure.

#### Scenario: Unhandled error
- **WHEN** a Prime process exits with an error
- **THEN** its unit stays stopped until an operator starts it

### Requirement: Records name their being
Every tool admission and model attempt Prime makes SHALL name Prime as its
being, in its operation and its record.

#### Scenario: Prime reads the lifecycle record
- **WHEN** Prime's inside admits a lifecycle_read
- **THEN** the admission's operation and being name Prime
