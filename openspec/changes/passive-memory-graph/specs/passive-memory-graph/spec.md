## ADDED Requirements

### Requirement: Memory keeps exact and similar edges
The indexer SHALL record exact edges between chunks from the record
(reply-to, thread, same sender, mention, same cited source) and similar edges
to each chunk's nearest neighbours by embedding, each with its distance.
Similar edges SHALL be rebuilt when the embedding model changes.

#### Scenario: A reply is indexed
- **WHEN** an inside's message replies to an earlier indexed message
- **THEN** the new chunk has an exact reply-to edge to the earlier chunk and similar edges to its nearest neighbours

### Requirement: Neighbours are found at write
The indexer SHALL find a chunk's neighbours when it writes the chunk, and
SHALL add the new chunk to each of those neighbours in the same write.

#### Scenario: A later message relates to an old one
- **WHEN** a chunk is written whose nearest neighbour is an older chunk
- **THEN** the older chunk lists the new chunk as a neighbour without a new search

### Requirement: Code scores novelty and familiarity
For each chunk in a searcher's context the API SHALL compute novelty against
the events in that searcher's recent loaded contexts and familiarity against
that searcher's visible memory. No model SHALL compute either score.

#### Scenario: A repeated message
- **WHEN** an event matches one that was in the searcher's last loaded context
- **THEN** its novelty is low and it is neither a passive query nor a reason to wake

#### Scenario: A message that recalls old material
- **WHEN** an event is unlike the searcher's recent contexts and close to chunks in its memory
- **THEN** the event is used as a passive query

### Requirement: A wake scores only what changed
The API SHALL record the events in each loaded context and, at a wake, SHALL
read cached scores for the events that are new since the last one.

#### Scenario: One new message in an unchanged room
- **WHEN** a wake's context differs from the last by one event
- **THEN** one event is scored and no search runs for the others

### Requirement: Passive recall is a bounded walk with paths
Passive recall SHALL follow edges from its starting chunks within a hop
limit, an edges-per-chunk limit and a per-hop decay that are settings the
inside can see. Each result SHALL carry the path of edges that led to it.

#### Scenario: A two-hop recall
- **WHEN** a starting chunk is similar to X and X has a reply Y
- **THEN** Y is returned with the path start, similar, X, reply-to, Y

#### Scenario: The limit is reached
- **WHEN** a walk reaches its hop limit
- **THEN** it stops and the result states the limit that stopped it

### Requirement: Bridges are reported
A new chunk whose neighbours fall in two or more clusters that had no edge
between them SHALL be reported as a bridge with the clusters it joins.

#### Scenario: Two topics meet
- **WHEN** a chunk is written that neighbours chunks in two unconnected clusters
- **THEN** the wake's passive memory names the chunk as a bridge between them

### Requirement: The graph is per searcher
Neighbours, scores, clusters, bridges and walks SHALL be computed only over
the chunks the authenticated searcher can see under `memory-visibility`.

#### Scenario: A hidden near match
- **WHEN** a chunk the searcher cannot see is the nearest neighbour of a chunk it can see
- **THEN** no result, path, score, order, cluster or count for that searcher differs from when the hidden chunk does not exist

#### Scenario: Two searchers, one message
- **WHEN** two insides that see different rooms both receive the same event
- **THEN** each one's scores and clusters for it come from its own visible chunks

### Requirement: A being's own memory has its own graph
Edges, scores, clusters, bridges and walks SHALL also be computed over a
being's own memory. That graph SHALL be readable only by that being's outside
and inside, and no other searcher's result SHALL depend on it.

#### Scenario: An outside recalls from what it ingested
- **WHEN** an outside's new input is close to chunks it ingested earlier
- **THEN** its passive memory returns those chunks with their paths, from its being's own graph

#### Scenario: Another being searches
- **WHEN** a different being searches shared memory
- **THEN** no chunk, edge, score or count from the first being's own memory affects the result

### Requirement: The gate can decide by surprise
A gate setting SHALL select the surprise scorer in place of a model. Rules
SHALL run before it. Its thresholds SHALL be settings the inside can read,
expressed as a percentile of that inside's own past scores, and every
decision SHALL be recorded with its scores.

#### Scenario: A rule matches first
- **WHEN** an event matches a gate rule
- **THEN** the rule decides and the scorer does not

#### Scenario: Shadow comparison
- **WHEN** shadow is on and an event arrives
- **THEN** the scorer and the configured model both decide, the configured one acts, and both decisions are recorded
