## ADDED Requirements

### Requirement: Every deploy proves an inside turn end to end
After deploying to primary-host, the deploy job SHALL run one turn of a test
inside through Matrix, the deployed inside code and the Zaum API, and SHALL
fail when the turn does not complete.

#### Scenario: Turn completes
- **WHEN** the test person sends a message in the test room
- **THEN** the test inside replies in that room
- **AND** the ledger holds a model call attributed to the test inside's work

#### Scenario: Turn fails
- **WHEN** no reply arrives, or the ledger has no attributed call
- **THEN** the deploy run fails and reports which step failed

### Requirement: The test spends nothing and touches no real being
The test SHALL route model calls to the mock chat host and SHALL NOT read
or write Prime's room or work. Its calls count against the installation's
envelope at zero cost, attributed to the test inside.

#### Scenario: Mock route
- **WHEN** the test inside makes a model call
- **THEN** the call is served by the mock chat host and settles at zero cost
