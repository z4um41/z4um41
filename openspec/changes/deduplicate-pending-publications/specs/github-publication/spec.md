## ADDED Requirements

### Requirement: Equivalent unresolved proposals share one approval
The broker SHALL atomically reuse one unresolved publication ID for identical actor, repository, endpoint and exact payload submissions. Every submitted key SHALL remain bound to that proposal. Changed content under a bound key SHALL be refused. Different actors, destinations or payloads SHALL remain separate.

#### Scenario: Two turns propose the same issue
- **WHEN** one member submits identical issue content with different request keys before approval
- **THEN** both receive the same publication ID and approval produces one POST and one private completion event

#### Scenario: Simultaneous proposals at capacity
- **WHEN** equivalent requests arrive concurrently with capacity for one pending proposal
- **THEN** they share one proposal rather than racing into duplicates or consuming additional proposal slots

### Requirement: Aliases preserve receipt outcomes
Retries through a pending key alias SHALL resolve to the original receipt after approval and restart. An unknown or retired original key SHALL NOT be bypassed through an alias.

#### Scenario: An alias retries after restart
- **WHEN** the original publication succeeded and a second submitted key retries after restart
- **THEN** the broker returns the existing result without another POST

#### Scenario: The original outcome is unknown
- **WHEN** a request retries through an alias of an unknown original publication
- **THEN** it remains unknown and no additional POST occurs
