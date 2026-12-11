## MODIFIED Requirements
### Requirement: Context contains identity without static owner quotations
Context assembly SHALL keep the installation center's name and Matrix ID and
SHALL NOT inject installation purpose, owner quotations or account anecdotes.

#### Scenario: Old private configuration
- **WHEN** configuration still contains said_to_all, purpose and account anecdotes
- **THEN** generated context omits those blocks and retains center identity and granted handles

#### Scenario: Conversational memory
- **WHEN** an owner message appears in conversation history
- **THEN** ordinary history and memory processing remains unchanged
