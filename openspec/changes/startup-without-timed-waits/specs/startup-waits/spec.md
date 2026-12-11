## ADDED Requirements

### Requirement: Startup does not wait on a timer for another process
An inside SHALL invite the installation indexer to its notebook and self room and start without waiting for the join. Until the join arrives, its context SHALL state that the room is not indexed. Unexpected membership or a missing invitation SHALL stop startup visibly. Child reconciliation SHALL read the container state reported for the start it requested, without a fixed sleep.

#### Scenario: Indexer stopped at startup
- **WHEN** an inside starts while the indexer is stopped
- **THEN** it takes a turn and its context names the unindexed room
- **AND** after the indexer joins, the next context no longer names it

#### Scenario: Child exits at start
- **WHEN** a child's container exits as it starts
- **THEN** reconciliation fails for that child
- **AND** no sleep runs in that path
