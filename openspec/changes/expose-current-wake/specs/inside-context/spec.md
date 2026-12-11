## ADDED Requirements

### Requirement: Current wake facts follow historical context
The inside SHALL append a factual index of the current input events after its
existing historical input. The index SHALL distinguish Matrix sources from
private outside, schedule and GitHub events without inferring relevance or a
private event's destination. Existing history SHALL remain available under its
existing rendering policy.

#### Scenario: Unrelated Matrix wake while outside requests await an answer
- **WHEN** a Matrix event wakes work whose observed dialogue ends with consecutive inside requests
- **THEN** the index identifies that Matrix event and all trailing request sequence IDs, states that no outside answer follows them, and does not claim a worker is running

#### Scenario: Private outside report
- **WHEN** an outside answer wakes work without a Matrix source
- **THEN** the index states that no implicit reply destination exists and assistant text remains a private record

### Requirement: Context presentation does not publish or require action
The index SHALL leave publication behind existing explicit sending tools and
SHALL NOT introduce automatic dispatch, forced retries or a relevance filter.

#### Scenario: Model writes prose without a sending tool
- **WHEN** a model ends the turn with prose and no sending call
- **THEN** the runtime retains that prose as a private note and sends no Matrix message
