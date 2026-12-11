## ADDED Requirements

### Requirement: Outside answers name the requests they answer from the queue
An outside's reply SHALL record the dialogue turn IDs of the inside requests its
unit of work took in the reply's own session. The inside SHALL name those requests, and only those, under
the answer in its current-wake index.

#### Scenario: Interleaved requests
- **WHEN** request A arrives, its work starts, request B arrives, and answers to A then B follow
- **THEN** answer A names only A's Matrix source and answer B names only B's

#### Scenario: Work holding events from two sessions
- **WHEN** one unit of work holds a request from session 1 and one from session 2, and replies in session 2
- **THEN** the reply names only the session-2 request

#### Scenario: Answer without provenance
- **WHEN** an outside answer carries no recorded requests
- **THEN** the index names no request for it, whatever the dialogue order

### Requirement: The index states where an answer has not gone
For each named request made while handling a Matrix message, the index SHALL
state the message, sender and room, and that nothing of the answer has been sent
there. The runtime SHALL NOT send on the being's behalf.

#### Scenario: Request from a Matrix wake
- **WHEN** an outside answer wakes the inside and its request came from a Matrix message
- **THEN** the index names that message and room, and no Matrix message is sent until the being sends one
