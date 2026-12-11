## MODIFIED Requirements
### Requirement: Explicit turn completion
An inside SHALL end a turn on a model response without tool calls, recording
its text in the notebook and turn record without sending to a conversation.

#### Scenario: Silent completion
- **WHEN** the model returns text without tool calls
- **THEN** the turn ends and no conversation message or new work is produced

#### Scenario: Pending retired invocation
- **WHEN** saved work contains an unfinished do_nothing invocation
- **THEN** the work fails visibly without executing pending tools or discarding the decision
