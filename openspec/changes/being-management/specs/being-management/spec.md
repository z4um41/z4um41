## ADDED Requirements

### Requirement: One interface manages every being
The Zaum API SHALL birth, retire and change the settings of beings
through `/v1/beings` for Prime and the owner alike, recording each change
with its actor.

#### Scenario: Prime changes a child's cadence
- **WHEN** Prime sets a child's cadence
- **THEN** the change is recorded as Prime's and the child's next wake follows it

#### Scenario: A child is retired
- **WHEN** a being is retired
- **THEN** its grants are revoked, it takes no more turns, and its Matrix history stays

### Requirement: Children hold at most their parent's permissions
The Zaum API SHALL refuse to grant a child any tool permission its parent
does not hold.

#### Scenario: Prime grants beyond its own
- **WHEN** Prime grants a child a tool it does not hold itself
- **THEN** the API refuses and records the refusal
