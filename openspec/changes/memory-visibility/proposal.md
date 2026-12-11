Approved: no

# Memory visibility comes from provenance

Owner approved the concept in chat on 2026-12-10.

## Why

The architecture's Memory section says the indexer writes semantic and graph
entries "for each message that lands in Matrix", and that "a search returns
only what the caller's room memberships let it see". It does not say:

- whose messages are indexed;
- what a chunk records about where its content came from;
- how a chunk that cites a document, ticket or event is limited by that
  source's access;
- what a summary or graph entity built from several chunks may show;
- whether invisible vectors take part in similarity ranking;
- how a person's private rooms are protected.

## What changes

1. **Only insides write to memory.** The indexer accepts only events sent by
   an inside's own Matrix identity. Messages from people, outsides' virtual
   users and the API's receipts user stay in the record and are not chunked.
   Raw outside data, such as a person's inbox, is never chunked; only what an
   inside said or produced about it is.
2. **Every chunk carries provenance.** A chunk names the Matrix room and
   event it was said in, and every source it cites (document, ticket, event),
   each with the identity that read it.
3. **Visibility is computed from provenance at query time.** A chunk is
   visible to a searcher when the searcher can read the room it was said in
   and can read every source it cites. Both checks run live against current
   access. Revoked access hides the chunk on the next search. No chunk has a
   visibility or marking field to set.
4. **Narrowing and widening are messages.** To narrow, an inside says it in
   a narrower room. To widen, the Prime posts it into a wider room with its
   person's permission. The post is a new event in the record; chunks from it
   still require access to every source they cite.
5. **Combined content gets the narrowest visibility.** A chunk or summary
   built from several sources is visible only to a searcher who can see every
   one of them. A graph entity or edge is visible only to a searcher who can
   see at least one chunk that supports it.
6. **Embeddings are content.** The API filters by visibility before
   similarity search. Invisible vectors are never compared, ranked or
   counted, and a result reveals nothing about hidden chunks.
7. **The API names the searcher.** The Zaum API takes the searcher's
   identity from authentication, never from the query, and derives the
   searchable scope from that identity.
8. **Private rooms are encrypted to their person.** A room that holds only a
   person and their Prime is encrypted with a key bound to that person's
   identity. Its index is searchable only in that person's session.
9. **Memory is derived and rebuildable.** Chunks, vectors and the graph are
   derived from Matrix. Changing the embedding model or rotating a key means
   re-indexing.

## Architecture edit on approval

The Memory section of `docs/ARCHITECTURE.md` changes from "The indexer
writes semantic and graph entries for each message that lands in Matrix,
keyed by event id. A search returns only what the caller's room memberships
let it see." to:

> The indexer writes semantic and graph entries only for events an inside
> sends under its own identity, keyed by event id. Each entry names the room
> it was said in and every source it cites. A search returns an entry only
> when the authenticated caller can, at that moment, read its room and every
> source it cites; the API applies this before similarity search. Combined
> entries take the narrowest visibility of their parts. A person's private
> room with their Prime is encrypted to that person and searchable only in
> their session.

## Open questions

- How long a live source-access check may be cached.
- Which embedding model to use. It is an open model, self-hosted.
- Whether the graph lives in the same Postgres database or a separate store.
- `BUILD_PLAN.md` stage 8 lets the owner edit semantic memory and the graph
  by hand. An edit to derived memory does not survive a rebuild from Matrix.
  Which of the two holds is Owner's call.

## Impact

- Replaces membership-only filtering in the indexer and in `search_memory`'s
  meaning mode. Literal and span modes (`memory-read-modes`) already read the
  record under current membership and do not change.
- Existing index entries have no source provenance and are rebuilt.
- The person's key is the one the installation holds (`BUILD_PLAN.md`,
  section 5, item 2).
