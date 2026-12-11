## ADDED Requirements

### Requirement: The watcher is managed like any child
The Gmail watcher SHALL be born, configured and retired through the Zaum
API's being-management interface, with no setup path of its own.

#### Scenario: Prime changes the watcher's model
- **WHEN** Prime sets the watcher's model through being management
- **THEN** the watcher's next judgment uses that model and the change is recorded

### Requirement: New mail reaches the inside without a public endpoint
The outside SHALL learn of new mail by pulling Gmail change notifications
from a Pub/Sub subscription and reading the Gmail history since its last
stored id, and SHALL pass each new message to its inside through the API.

#### Scenario: Surprising message arrives
- **WHEN** a new message surprises the outside or matches a standing request from its inside
- **THEN** the outside passes its id, headers, labels, plain-text body, attachment names and the reason it passed, to its inside, once

#### Scenario: Expected message arrives
- **WHEN** a new message matches the outside's expectations and no standing request
- **THEN** the outside keeps it in its own memory with its comparison result and passes nothing inward

### Requirement: The outside confirms its expectations on request
The outside SHALL answer its inside's questions about what has or has not
arrived from its own memory, with the messages or comparisons that support
the answer.

#### Scenario: Inside asks about a sender
- **WHEN** the inside asks whether a given sender wrote this week
- **THEN** the outside answers yes or no and names the supporting message ids or the history it checked

### Requirement: Connection failures stop visibly
An expired watch that fails to renew, an expired history id or a revoked
token SHALL stop the outside and post the failure to its pair room. The
outside SHALL NOT substitute polling or skip ahead.

#### Scenario: Token revoked
- **WHEN** the person revokes ZAUM's Google access
- **THEN** the outside stops, the failure is posted, and Prime can tell the person

### Requirement: The inside reports upward to Prime
The inside SHALL judge each message against what Prime asked it to watch
for and SHALL post reports, naming the Gmail message id, only in its room
with Prime. It SHALL NOT reply to, send or change email.

#### Scenario: Message matches a request
- **WHEN** a message matches something Prime asked the watcher to watch for
- **THEN** the watcher posts a report naming the message id and its judgment of urgency

### Requirement: Email stays private
Email content SHALL appear only in the person's private rooms (the
watcher's pair room and its room with Prime).

#### Scenario: Collective being searches memory
- **WHEN** a collective being searches semantic memory
- **THEN** no email content is returned
