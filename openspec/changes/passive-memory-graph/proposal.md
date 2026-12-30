Approved: Owner, 2026-12-12, PR #8

# Passive memory walks a graph, and surprise decides attention

Owner described the concept in chat on 2026-12-12. This change builds on
`memory-visibility` and `inside-gate` and changes neither.

## Why

Passive recall today sends the serialized incoming records as one query and
returns the nearest chunks (`history/recall.py`). That gives one hop of
recall. Owner wants what follows more than one edge:

- association chains: this reminds me of X, which was connected to Y;
- bridges: a new chunk that links two clusters never connected before;
- clusters: topics that emerge without anyone naming them;
- questions that mix edge kinds, such as what was said in reply to things
  like this.

Most of a context does not change from one round to the next. Searching it
again on every wake repeats work and hides which changes matter. The gate
(`inside-gate`) can use rules or a model; there is no deterministic way yet
to tell that an event is news.

## What changes

1. **Memory keeps edges.** One table holds two kinds of edge between chunks.
   Exact edges come from the record: reply-to, thread, same sender, mention,
   same cited source. Similar edges are nearest neighbours by embedding, each
   with a distance. Exact edges are facts. Similar edges are derived and are
   rebuilt when the embedding model changes.
2. **Neighbours are found once, at write.** When the indexer writes a chunk
   it finds that chunk's nearest neighbours and stores them. Each neighbour
   gains the new chunk as a neighbour in the same write, so older chunks stay
   current without being searched again.
3. **Each chunk has two scores.** Novelty is its distance from anything the
   searcher has had in a loaded context recently. Familiarity is its
   closeness to anything in the searcher's memory. Code computes both; no
   model does.
4. **The two scores sort every new chunk.** Novel and familiar: it reminds
   the being of something, so it becomes a passive query. Novel and
   unfamiliar: it is news. Not novel: it is redundant.
5. **A wake reads only what changed.** The API records which events were in
   each loaded context. At a wake it compares the new context's events with
   the last one's, reads the cached scores of the new events, and orders
   them.
6. **Passive recall is a bounded walk.** Starting from the chunks chosen in
   item 4, recall follows edges for a set number of hops, with a set number
   of edges per chunk and a weight that decays with each hop. Each result
   carries the path that led to it.
7. **A bridge is a kind of surprise.** A new chunk whose neighbours fall in
   two or more clusters with no edge between them is reported as a bridge.
8. **Every part is per searcher.** A searcher's graph is the chunks it can
   see under `memory-visibility` and the edges between them. Neighbours,
   scores, clusters, bridges and walks are computed over that graph only. A
   chunk the searcher cannot see is not a node, so no path passes through it
   and no score, order or count changes because it exists.
9. **A being's own memory gets the same machinery.** Owner, 2026-12-12:
   edges, scores and walks also run over a being's own memory, the chunks
   its outside ingests and its sides' own dialogue. That graph is visible
   only to that being's outside and inside, and it is kept apart from the
   shared graph: no edge joins a chunk in one to a chunk in the other for
   any other searcher.
10. **The gate can use surprise.** A gate setting selects the surprise scorer
   in place of a model. Rules still run first. The scorer's thresholds are
   settings the inside can read, expressed as a percentile of that inside's
   own past scores.
11. **It runs in shadow first.** With shadow on, the scorer and the gate's
    configured model both decide on every event, the configured one acts,
    and both decisions are recorded with their scores.

## Architecture edit on approval

The Memory section of `docs/ARCHITECTURE.md` gains, after the sentence on the
three primitives:

> The graph holds exact edges taken from the record and similar edges found
> by embedding when a chunk is written. Passive recall is a bounded walk over
> the edges a caller can see, and each result carries its path. Code scores
> each new chunk for novelty and familiarity; a gate can use those scores to
> decide a wake.

## Decisions (approved)

- **Neighbour lists:** Per-searcher neighbour lists (upholds `memory-visibility` item 6 so invisible chunks never influence another searcher's edges, distances, or scores).
- **Raw outside history:** Two-tier split — each being's outside may ingest raw history into that being's own private graph (visible only to that outside and its paired inside); shared memory holds only what insides say, with zero cross-edges.
- **Starting defaults (tunable from shadow logs):** `hops=2`, `edges_per_chunk=6`, `decay=0.5`, recency window = last `5` loaded contexts, novelty + familiarity only to start.

## Open questions

- Owner, in chat on 2026-12-12, on raw outside data: an outside writes what
  it ingests into the semantic store as chunks and builds the graph from it
  directly, and that data is available only to that outside and its paired
  inside. Shared memory still holds only what insides say, as
  `memory-visibility` requires. The memory API already keeps a side's own
  dialogue apart from room memory. How the paired inside reads its being's
  own memory through the API is not specified here.
- The hop limit, edges per chunk and decay to start with. None is measured.
- How clusters are computed and how stable their identities stay as chunks
  are added.
- Whether an importance score joins the two distance scores. Distance
  measures topic, not importance.
- Whether per-searcher neighbour lists are stored for each inside or
  computed from one neighbour list filtered at read. `memory-visibility`
  item 6 forbids comparing invisible vectors, which the second form does at
  write.
- How long "recently" is for novelty: a number of wakes, or a time.
