## ADDED Requirements

### Requirement: Source synchronization is recorded
A communications member SHALL schedule or receive source updates under declared connection scopes and retain processing checkpoints. Repeated delivery SHALL NOT silently duplicate notifications, and source failures SHALL remain distinguishable from no new messages.

#### Scenario: Source update repeats
- **WHEN** a Gmail connector delivers an already processed event again
- **THEN** the member recognizes its recorded disposition and does not issue a duplicate notification

### Requirement: Importance has provenance
A communications inside SHALL maintain revisable importance and delivery criteria, distinguishing explicit user instructions from inferred preferences and Prime feedback. Notifications SHALL identify their source and reason within the recipient's permissions.

#### Scenario: Importance rule changes
- **WHEN** the person changes which school messages warrant attention
- **THEN** subsequent filtering uses the revised rule and its record identifies who changed it

### Requirement: Private queries remain private
Communications members SHALL support authorized on-demand searches from Prime through private conversations. Query results SHALL follow source and recipient permissions rather than being automatically posted to the common room.

#### Scenario: Prime searches mail
- **WHEN** Prime privately requests an authorized Gmail search
- **THEN** results return through that relationship and are not indexed as common-room material

