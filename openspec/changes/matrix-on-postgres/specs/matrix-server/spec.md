## ADDED Requirements

### Requirement: Matrix integration runs use Synapse on Postgres
The pair, dialogue, birth and child integration runs SHALL start a disposable
Synapse whose database is Postgres, from images pinned by digest, and SHALL
remove it afterwards.

#### Scenario: A candidate image is checked
- **WHEN** an integration run starts
- **THEN** its Matrix tests run against Synapse on Postgres and no installation is touched

### Requirement: A birth room is handed over when its child has joined
The creator of a parent room SHALL stay until the child, having joined the room
with its own identity, claims it through the API. On that claim the creator
SHALL give the owners control and leave. No step SHALL wait for or predict how
long another process takes. A claim made while no invited member has joined
SHALL be refused, and a repeated claim SHALL change nothing.

#### Scenario: The child claims its room
- **WHEN** a started child has joined its parent room and claims it
- **THEN** the creator raises the owners' power and leaves, and the remaining members can join

#### Scenario: Nobody has joined
- **WHEN** a handoff is asked for while only the creator is in the room
- **THEN** it is refused at once and the creator remains

### Requirement: Child registration follows the server's token flow
The provisioner SHALL register a child through the registration-token flow the
homeserver offers, completing an empty stage after the token stage where one is
required, and SHALL refuse any other flow.

#### Scenario: Synapse asks for two stages
- **WHEN** the server offers the token stage followed by the empty stage
- **THEN** registration completes both and stores the issued identity
