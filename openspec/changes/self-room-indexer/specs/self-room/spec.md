## ADDED Requirements

### Requirement: Self-room indexing starts under the inside identity
The inside SHALL invite the installation indexer to its configured self room at startup, permit that identity in schedule membership checks, and wait within the configured notebook join timeout. Unexpected membership, missing invitation power, or failure to join SHALL stop startup visibly.

#### Scenario: First and repeated startup
- **WHEN** the inside starts with no indexer in its self room
- **THEN** it invites the indexer with its own token and waits for its join
- **AND** a later startup does not repeat the invitation

#### Scenario: Refused startup
- **WHEN** invitation power is insufficient or membership contains an unexpected user
- **THEN** startup fails without borrowing another identity
- **AND** insufficient power reports the room power state
