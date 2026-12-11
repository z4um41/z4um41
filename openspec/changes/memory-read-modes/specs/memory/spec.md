## ADDED Requirements

### Requirement: One tool preserves exact retrieval
search_memory SHALL provide meaning, literal and span modes. Existing query-only calls SHALL retain meaning-search semantics. Literal and span reads SHALL require current room membership and memory access. Summary expansion SHALL expose one level of source links under the caller’s own store scope.

#### Scenario: Page and open sources
- **WHEN** an inside requests a literal page, exact event, thread or summary span
- **THEN** the result identifies its source room and returns the page cursor or next-level source links

#### Scenario: Authority changes
- **WHEN** access is revoked during a read or another being selects a private summary
- **THEN** no protected result is returned
