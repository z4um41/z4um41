## ADDED Requirements

### Requirement: Mock answers cannot act
The mock chat host SHALL answer every request with a text message that says it
is a mock, SHALL never return a tool call, and SHALL make no outbound request.

#### Scenario: Tools offered
- **WHEN** a request offers tools and requires one
- **THEN** the answer is still text only

### Requirement: Rehearsals use the real accounting path
A rehearsal SHALL route an agent's chat and summary calls to mock routes through
the same pointer, size, allowance and limit checks as live calls, under a $0
installation limit, so a paid route is refused.

#### Scenario: Paid route during a rehearsal
- **WHEN** a call during a rehearsal reaches a paid route
- **THEN** the $0 limit refuses it and the refusal is recorded

### Requirement: One agent at a time, after its rehearsal
An agent SHALL use paid inference only after Owner has seen its mock rehearsal
pass, and only one newly activated agent at a time, in the order Skywatch, model
doctor, roe.

#### Scenario: Next agent
- **WHEN** an agent has run on paid inference under its limit and Owner has reviewed it
- **THEN** the next agent in order starts its mock rehearsal
