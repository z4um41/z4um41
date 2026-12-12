## ADDED Requirements

### Requirement: Only insides write to memory
The indexer SHALL chunk only events sent by an inside's own Matrix identity.
It SHALL NOT chunk events from people, outsides' virtual users or the API's
receipts user, and SHALL NOT chunk raw outside data.

#### Scenario: An outside passes a mail inward
- **WHEN** an outside posts a mail into its pair room and its inside reports on it
- **THEN** the inside's report is chunked and the outside's message is not

### Requirement: Chunks carry provenance
Every chunk SHALL name the Matrix room and event it was said in, and every
source it cites with the identity that read that source.

#### Scenario: An inside cites a ticket
- **WHEN** an inside's message cites a ticket it read
- **THEN** the chunk names the message's room and event, the ticket, and the identity that read the ticket

### Requirement: Visibility is computed from provenance at query time
A chunk SHALL be visible to a searcher only when the searcher can currently
read the room it was said in and every source it cites. Chunks SHALL have no
stored visibility field.

#### Scenario: Access to a cited source is revoked
- **WHEN** a searcher loses access to a document a chunk cites
- **THEN** the next search by that searcher does not return the chunk

#### Scenario: Widening by the Prime
- **WHEN** the Prime posts content into a wider room with its person's permission
- **THEN** the post is a new event, and its chunks are visible only to readers of that room who can read every source they cite

### Requirement: Combined memory takes the narrowest visibility
A chunk or summary built from several sources SHALL be visible only to a
searcher who can see all of them. A graph entity or edge SHALL be visible only
to a searcher who can see at least one chunk that supports it.

#### Scenario: A summary spans two rooms
- **WHEN** a searcher can read one of the two rooms a summary covers
- **THEN** the summary is not returned to that searcher

### Requirement: Invisible vectors take no part in search
The API SHALL filter by visibility before similarity search. A result SHALL
NOT reveal the existence, count, rank or score of a hidden chunk.

#### Scenario: Hidden near match
- **WHEN** the closest vector to a query belongs to a chunk the searcher cannot see
- **THEN** the results, their order, their scores and any counts are the same as if that chunk did not exist

### Requirement: The searcher is the authenticated caller
The API SHALL take the searcher's identity from authentication and SHALL
refuse a search that asserts a different identity or scope.

#### Scenario: Query names another being
- **WHEN** a search asks for another being's scope
- **THEN** the API refuses it and records the refusal

### Requirement: Private rooms are encrypted to their person
A room holding only a person and their Prime SHALL be encrypted with a key
bound to that person's identity, and its index SHALL be searchable only in
that person's session.

#### Scenario: Another session searches
- **WHEN** a search runs outside that person's session
- **THEN** no chunk from the private room is returned or counted

### Requirement: Memory is rebuildable from Matrix
Chunks, vectors and the graph SHALL be rebuildable from Matrix alone. A change
of embedding model or a key rotation SHALL re-index.

#### Scenario: Embedding model changes
- **WHEN** the configured embedding model changes
- **THEN** the index is rebuilt from Matrix and no vector from the old model is searched
