## ADDED Requirements

### Requirement: Outsides speak through their virtual user
The Zaum API SHALL post an outside's dialogue into its pair room as the
outside's virtual Matrix user, choosing the room from the caller's
identity, and no outside SHALL hold a Matrix credential.

#### Scenario: Outside sends a message
- **WHEN** an authenticated outside posts to `/v1/dialogue` with a transaction id
- **THEN** the message appears in its pair room from its virtual user and the API returns the event id

#### Scenario: Same transaction sent twice
- **WHEN** an outside repeats a transaction id with the same content
- **THEN** the API returns the same event id and posts nothing new

### Requirement: Outsides receive their inside's messages
The Zaum API SHALL stream to an outside the inside's messages in its pair
room, resumable from the last event id the outside received.

#### Scenario: Outside reconnects
- **WHEN** an outside reconnects with the last event id it received
- **THEN** it receives every later message in its pair room once
