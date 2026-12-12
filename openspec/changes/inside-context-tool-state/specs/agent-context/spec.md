## ADDED Requirements

### Requirement: An inside's context is its tools' state
An inside's model context SHALL consist only of tool slots. Each slot SHALL
carry what the tool is and what you can do with it, its status and its current value:
the return of its most recent call with that call's metadata. Matrix, memory,
the model and `ask_outside` SHALL each be a tool with a slot.

#### Scenario: A message arrives
- **WHEN** a verified person posts in a room the inside has joined
- **THEN** the Matrix slot's value holds that message with its metadata, and no separate prompt section exists

#### Scenario: A search carries into the next round
- **WHEN** the inside searched memory in the previous round
- **THEN** the memory slot holds that query's metadata and results in this round

### Requirement: Every round's output answers its input
Each round's output SHALL be delivered back toward where its input came from,
unless the output is the choice not to reply, which the Matrix slot offers. On
that choice the harness SHALL record it and send nothing.

#### Scenario: The model replies
- **WHEN** a round triggered by a message in a room ends with a reply
- **THEN** the harness posts the reply in that room

#### Scenario: The model chooses not to reply
- **WHEN** a round ends with the choice not to reply or to end the conversation
- **THEN** the harness records the choice and posts nothing
