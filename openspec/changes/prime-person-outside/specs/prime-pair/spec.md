## ADDED Requirements

### Requirement: Prime's outside faces its person
Prime's outside SHALL be its person's channel: browser voice, typed text and,
once routed, phone, with the person verified by the channel. Prime's inside
SHALL NOT be a conversation channel for its person.

#### Scenario: Owner speaks to Prime
- **WHEN** Owner speaks or types to Prime
- **THEN** the outside receives it, and the inside sees it only as the outside's message in their dialogue

### Requirement: The sides share one continuous dialogue
Prime's sides SHALL communicate only through one continuous dialogue in
Prime's store. Both sides SHALL receive that dialogue each turn, with older
history reduced by the same summary layers.

#### Scenario: Both sides see the same conversation
- **WHEN** either side builds its context
- **THEN** it includes the dialogue's summaries and recent messages, identical in content for both sides

### Requirement: The outside does not fall back
A failed context read, refused model route or malformed model output on the
outside SHALL be recorded and shown, without a substitute.

#### Scenario: Context read fails
- **WHEN** the outside cannot read its context
- **THEN** the turn fails visibly and no stale or empty context is served
