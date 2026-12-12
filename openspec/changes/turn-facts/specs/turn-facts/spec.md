## ADDED Requirements

### Requirement: The context states how a turn works
Every inside context SHALL include a `turn` entry in its situation stating,
as facts read from configuration and Matrix, what a call receives, what
starts and ends a turn, where text goes, and where what the inside writes
is kept.

#### Scenario: Self room is joined
- **WHEN** a context is assembled and the inside has joined its self room
- **THEN** `turn.kept.self_room` gives the room, its members, and whether shared memory is a member

#### Scenario: Self room is not joined
- **WHEN** a context is assembled and the self room is not joined
- **THEN** `turn.kept.self_room.joined` is false and the turn proceeds
