## ADDED Requirements

### Requirement: Replies use an explicit destination
The inside SHALL offer no `reply` tool. `ask_outside` SHALL remain unchanged. `send_matrix` SHALL retain its
complete existing definition, including required `room_id`, and SHALL
check current joined-room membership before sending.

#### Scenario: Existing grant remains valid
- **WHEN** the new tool set is compared with main's tool set
- **THEN** the complete `send_matrix` definition and its definition_sha256 are unchanged
- **AND** `reply` is absent and `ask_outside` remains unchanged

#### Scenario: Outside receives an explicit pair-room answer
- **WHEN** an outside's pair-room message wakes its inside and the inside calls `send_matrix` with that room and message ID
- **THEN** the send passes the joined-room check and the outside reads the answer through the pair stream

### Requirement: Closing text stays in the work record
A model call with no tools SHALL end its turn with its closing text saved
as the record's note and sent to no one. Resuming saved closing text SHALL
NOT send it. Historical work with delivery steps SHALL remain readable.

#### Scenario: Text without a tool
- **WHEN** a call ends with text and no tool
- **THEN** the text is retained as the turn's note and no message is sent

#### Scenario: Resume an old work record
- **WHEN** saved work contains a closing answer, with or without a historical delivery step
- **THEN** recovery loads the work without sending or resending the closing answer
- **AND** newly joined input remains eligible for processing

### Requirement: Context describes actual communication
Turn facts SHALL state where text is retained and that closing text is
sent to no one. Context SHALL state that send_matrix and ask_outside send
messages and SHALL contain no implicit reply target. Incoming Matrix and
dialogue messages SHALL retain room_id and event_id. Matrix dialogue SHALL
expose its thread when present; store dialogue does not support threads and
SHALL retain its existing input shape.

#### Scenario: Message identifiers are available
- **WHEN** context is assembled for either a Matrix message or a dialogue message
- **THEN** incoming retains its room_id and event_id
- **AND** Matrix dialogue retains thread information without inventing threads for store dialogue
- **AND** the context makes no claim that closing text will be delivered
