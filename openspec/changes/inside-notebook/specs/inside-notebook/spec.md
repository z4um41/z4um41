## ADDED Requirements

### Requirement: Free text is a durable private Matrix note
Each inside SHALL write nonempty assistant text, with or without tool calls,
as a notebook message using its own token. The room SHALL contain only that
inside and the indexer. Notes SHALL NOT enqueue work. Missing configuration
SHALL refuse startup. Work/turn notes SHALL remain intact.

#### Scenario: Retry a failed note
- **WHEN** a saved model decision's notebook write fails
- **THEN** the failure is recorded and the attempt stops
- **AND** retry delivers the saved text idempotently before tools or another inference

#### Scenario: First and subsequent startup
- **WHEN** the configured alias returns 404 at startup
- **THEN** the inside creates its own private unfederated room with joined-only history and invites the indexer
- **AND** waits for the indexer's own join within the configured bound, refusing timeout or unexpected membership
- **AND** subsequent startup reuses the room; other lookup failures never create a replacement

### Requirement: The inside sees and searches its notebook
Every turn SHALL present the notebook through the same history layers as dialogue.
The indexer SHALL index its messages; passive recall and room-scoped search_memory
SHALL retrieve them only for the owning inside. Turn facts SHALL describe this.

#### Scenario: Remember without a notebook wake
- **WHEN** a later turn starts elsewhere
- **THEN** its context contains notebook history or source-linked summaries
- **AND** its semantic search can find the note

#### Scenario: Private recall
- **WHEN** another being or the outside searches
- **THEN** it cannot retrieve the notebook through scoped or shared-room search
