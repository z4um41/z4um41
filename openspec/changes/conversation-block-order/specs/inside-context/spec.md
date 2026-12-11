## ADDED Requirements

### Requirement: Conversation blocks show source order
Inside contexts SHALL order conversation blocks by last activity, oldest first, with waking conversations last. Raw messages SHALL retain timestamps and identify waking messages. Ordering SHALL not change stored summaries.

#### Scenario: Another conversation wakes
- **WHEN** the waking conversation changes without new history
- **THEN** block order and wake markers change without rewriting summaries or changing other blocks
