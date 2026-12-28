## ADDED Requirements

### Requirement: Owner sees evidence with gaps
The API SHALL authenticate the owner, scope the view to this installation,
and distinguish recorded activity, errors, overdue ticks and missing evidence.
It SHALL keep settings separate from observed health.

#### Scenario: One side stops reporting
- **WHEN** its next tick is overdue or its record cannot be read
- **THEN** the view names that condition and retains other readable sections

#### Scenario: Other caller
- **WHEN** a visitor, outside or inside requests the view or posts a question
- **THEN** the API refuses before reading records or sending a message

#### Scenario: Ordinary pair message
- **WHEN** the outside sends regular dialogue with the text of a question
- **THEN** Prime ignores it for owner activity and the console omits it from the owner's questions

### Requirement: Show only relevant reports
The view SHALL check live Prime pair membership and show bounded excerpts from
recognized reports or findings with an event identifier, actor and UTC timestamp.

#### Scenario: A report reaches Prime
- **WHEN** a registered component reports an event in Prime's room
- **THEN** the owner can inspect the excerpt and its source without raw payloads

#### Scenario: Visibility disappears
- **WHEN** a report is redacted or the room no longer passes the membership check
- **THEN** the view withholds that content and shows the gap

### Requirement: Ask Prime directly
The owner SHALL be able to send a scoped question through the registered Prime
pair and identify the matching answer, its evidence and any limitations.

#### Scenario: Prime answers
- **WHEN** Prime reads the question
- **THEN** Prime answers from recent records, cites sources and takes no outside action

#### Scenario: No response
- **WHEN** the question is accepted but Prime has not answered
- **THEN** the UI distinguishes delivery from an answer and never substitutes a Face reply
