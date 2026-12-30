# Reference context memory

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

The integration draft for #95/#98 uses `history.recall.retrieve` on both owned
reference sides. This is implementation evidence for the active four-field context
change, not completion of the full memory or admission contract.

Configure `passive_memory` explicitly. This example is for an inside:

```json
{
  "query_chars": 2000,
  "count": 4,
  "scopes": [
    {"room_id": "!private-dialogue:example"},
    {"room_id": "!shared-room:example", "thread": null}
  ]
}
```

These illustrative values are not deployed defaults. A side with this configuration
requires an injected memory client. Missing configuration appears as `not_configured`
in situation; it is not evidence that a readiness candidate has working recall.
The owned outside accepts only scopes in its own private dialogue room; it does
not gain a shared-room memory interface. Inside scopes select indexed Matrix rooms and optionally threads or senders. The memory
service still checks access on every search. Configuration does not grant access.

The query is a bounded serialization of the actual incoming records, with no
query-writing inference. Situation records the query, omitted-character count,
settings and each scope's retrieval time. Matches retain their original timestamp,
sender, room and event ID and are labeled recalled history, not fresh observations.
Source references can identify the raw Matrix event. Results from passive recall
are not mislabeled as current-run tool results.

Empty success and failure differ. A failed search records its error explicitly;
other scopes remain independently visible. A malformed or out-of-scope response
contributes no match text. Each model round re-queries rather than caching access
across revocation; resource accounting must include these embedding requests.

The offline tests cover both context builders with scripted inference and fake
memory responses, plus the scoped HTTP path with fake database/embedding adapters.
The HTTP doubles alone do not establish vector-query correctness; the separate
real-database tests below cover that layer. They do not establish deployed indexing,
private outside-archive semantic indexing, lifecycle-issued memory grants, or
resource-limit integration. Those remain readiness requirements. No production
configuration is enabled by this change.

## Server-side semantic memory grants

The memory service reads `MEMORY_API_BEINGS_DIR/<being>/memory-access.json`
on every search. The signed caller selects the being and side; request fields
cannot change either. The operator-owned file grants each side an explicit Matrix
identity and room list, independently of communication membership:

```json
{
  "inside": {
    "matrix_id": "@skywatch:example",
    "rooms": ["!private-dialogue:example", "!shared-room:example"]
  },
  "outside": {
    "matrix_id": "@skywatch-outside:example",
    "rooms": ["!private-dialogue:example"]
  }
}
```

These are illustrative IDs, not installed grants. Keep this directory outside
agent-writable storage. Provision only owner-authorized grants; lifecycle issuance
and revocation remain to be connected. Replace the file atomically when changing
it. Removing a side or file refuses subsequent searches; removing a room excludes
it on the next search. An empty room list grants no indexed memory. Invalid or
unreadable files return an explicit service error, without embedding or querying
chunks. There is no fallback to the inside's identity or all joined rooms.

Search intersects the explicit room list with the granted identity's current
membership in rooms indexed by the service. Both active semantic search and
passive recall use this check. A grant cannot restore departed-room access, and
joining another room cannot add memory access. Existing installations without
these files will refuse semantic searches after release; the candidate migration
must provision reviewed grants before activation. No files are installed by this
change.

The signed `POST /access` endpoint takes only `room_id` and checks the same
current authority without embedding or querying chunks. Owned inside tools
`read_matrix`, `read_summary`, and `search_matrix`, and the owned outside's
`read_dialogue`, call it before reading. They require a configured memory client,
verify the returned Matrix identity matches their own, and recheck membership.
Refusals become tool errors, without source reads. This endpoint currently requires
the indexer's room membership even for raw-source access; candidate provisioning
must establish that membership explicitly.

Both owned context builders also require memory authority before loading their
private dialogue window. The inside checks each additional room before loading
its window or resolving a causal source/reply target. A configured background
conversation is a relevance hint, not a memory grant. These checks run again on
every assembly, before history or summary reads; failure preserves the work and
records an error without a model call. A retry requires restored authority or an
operator's disposition of the queued work. Tests supply explicit fake memory
clients rather than treating absent authorization as permission.

Before resuming pending actions or making another model call, the owned loops
recheck rooms retained in prior recorded model contexts and completed memory-tool
returns. This includes previous conversation windows, passive matches, raw-source
reads, structured semantic results, and pages retrieved from another work. A
revoked dependency blocks the whole reuse; removing only a snippet would leave
model decisions that may contain the same source. Original work records remain
unchanged and inspectable by the owner.

`search_memory` now returns the service's structured result, preserving room IDs.
`read_work_result` checks the source work before returning a page and propagates
its room dependencies for later checks. Old prose-only semantic results and old
result pages without source fields cannot be automatically reused; disposition
of those stopped works belongs in the candidate migration checklist.

These checks cover the owned reference paths and their recorded provenance. They
do not erase knowledge already copied into self-descriptions, arbitrary outside
archives or older unstructured records. The legacy general SQL/recall interfaces
still need replacement or exclusion from the candidate's grants under #95; these
checks are not evidence that arbitrary legacy archive reads have equivalent
source authorization. The service currently indexes whole-room history, so
per-event Matrix history visibility is also not established by these tests.

## Private Being dialogue index

The owned Skywatch outside can separately ask the Memory API to index and
search only its continuous inside/outside dialogue. The signed caller identity
selects the being; the request supplies no message text, source IDs, database
name or room. For indexing, the service connects to the configured being
database as `zaum_memory`, switches to that database's `*_memory_reader` role,
and reads only `being.dialogue` rows with no session. The role has no archive,
summary, schedule or other table grants. The database name and role name come
from installation configuration and the verified being name, respectively.

Retrieved rows are the source of indexed chunks, with the stored dialogue row
ID and timestamp as provenance. Repeated indexing verifies existing chunk
content and embeds only missing chunks. Memory search uses a private namespace
for that being, derived from the verified caller; Matrix room grants cannot
select or reveal it. Replies are checked against the outside's own stored
dialogue before they enter context. The dialogue-only reader grants are
`beings/skywatch/db/015_memory_dialogue_reader.sql` and
`beings/prime/db/015_memory_dialogue_reader.sql`. They are candidate migrations,
not applied host state, and belong to #99's backed-up release plan.

The Memory API is a trusted data processor with narrowly scoped read roles for
configured beings. A request signed by one side cannot choose another side's
database, and the API refuses indexing for an identity without a configured
source. This does not grant a being access to another being's dialogue.

## Follow a source

The inside's granted `read_summary` tool takes `room_id`, `summary_id`, and an
optional `thread`. It rechecks current room membership, then reads the caller's
summaries for that exact scope. One expansion returns either raw Matrix messages
or finer summaries with explicit next-expansion arguments. Missing source links
raise an error instead of returning an empty history. `read_matrix` also accepts
`event_id` to retrieve one exact recalled source.

The owned outside's local `read_dialogue` tool reads an `event_id` or expands a
`summary_id` (with optional `thread`), exclusively in its configured dialogue room.
It rechecks the dialogue membership boundary before reading. It does not expose
arbitrary-room access. Both context builders keep thread windows separate from
unthreaded room history. These are owned implementation tools, not requirements
on an independent outside's hidden implementation.

## Literal text search

The granted inside tool `search_matrix` searches one page from one currently joined
room. Supply `room_id`, a nonempty case-sensitive literal `query`, and `count`
(1–100 messages per page, the tool's stated page limit). Optional `sender` narrows
to one account; optional `thread` narrows to its root and replies, while explicit
null selects unthreaded messages. Omitting either filter searches across it.

Results preserve message IDs, sender, time, thread and exact body. `scanned_messages`
and `earlier` describe this page; pass `earlier` as `before` for the next page.
An empty match list is not evidence that older history contains no matches.
`exhausted` is true only when Matrix supplies no earlier cursor. Room membership
is read again on every call. This uses existing Matrix history and no embedding
or inference call; semantic retrieval remains the separate `search_memory` tool.

## Owned outside search

Skywatch's reference outside exposes `search_dialogue` with required `kind`
(`text` or `semantic`), `query`, and `count`. The implementation supplies its own
private dialogue room. Callers cannot supply another room or scope. Optional
`sender` and `thread` (including null for unthreaded messages) narrow that room.
Text mode uses the existing paged literal search and accepts `before`; semantic
mode uses the memory service's configured count limit and refuses pagination.

Both modes check the current memory grant and membership before querying. Semantic
responses must match the outside identity, room and requested filters, stay within
the requested count, and retain source provenance. Tool returns enter `results`;
`read_dialogue` can follow their message IDs. Retained search returns depend on the
same dialogue grant when work resumes. None of this defines a tool registry for
independent outsides or grants access to other inside conversations.

Tests exercise actual owned-outside turns with scripted model decisions, fake
Matrix pages and semantic responses. They prove dispatch, scope and result
assembly, not live embedding quality or PostgreSQL vector correctness.

## Disposable PostgreSQL evidence

Run `python -m pytest tests/test_memory_postgres.py -q` with PostgreSQL's `initdb`,
`pg_ctl`, `psql` and pgvector installed locally. The test creates its own temporary
cluster with TCP disabled, applies the memory schema and operation-receipt migrations,
and applies the model-ledger migrations to a separate disposable database. The memory
API connects as the nonsuperuser `zaum_memory`; its separate ledger pool uses
`SET ROLE zaum_memory_service`. The test removes the cluster at teardown. It never
uses an existing database or production credentials.

Local evidence uses PostgreSQL 14.15 and pgvector 0.8.7, built from upstream commit
`f37c13f68b57d2c3472b2214fbcff699d6d34876` following the
[pgvector installation instructions](https://github.com/pgvector/pgvector#installation).
This is not a claim about the installed production version.

Tests use deterministic 1024-dimensional vectors and fake Matrix authority, with
real ingestion, schema, cosine-distance SQL, search audit records, and model-ledger
admissions. They cover ranking, room exclusion, thread/null-thread/sender filters,
grant revocation, chunk provenance, unfunded refusal before embedding, replay of a
saved search result, operation-key/model conflict, stop-before-start refusal and
retry after reopening, lost-settlement recovery, owner reconciliation conflicts,
missing-only indexing, uncertain rebatching, and malformed or reordered embedding
indices. An uncertain batch remains visible and is not automatically embedded again;
the partial indexing result needs owner inspection and explicit reconciliation. They
do not establish model relevance quality, large-index approximate recall, or live
homeserver synchronization.

Each search and index batch receives a durable operation key. The key binds the
authenticated subject and exact request, including the configured embedding model.
Completed results are stored with their search record or vectors before the model
ledger call is settled. Repeating that operation returns the saved result without a
second embedding request. An interrupted embedding is recorded as uncertain and
refuses automatic replay, because the provider may already have completed it.
Embedding responses must identify every input exactly once; a mismatched batch
cannot silently truncate the rows written.

Indexing embeds only chunks not already stored. A durable source-chunk association
prevents changed Matrix page or batch boundaries from resubmitting a chunk held by
another uncertain operation. If vectors have been stored but the model-ledger
acknowledgement was lost, the index loop settles the saved receipt without calling
the embedding provider again. If a model allowance refuses the operation before
dispatch, the local starting receipt is removed while the ledger admission remains
available for owner inspection; once the ledger says dispatch may have started, the
operation stays uncertain and is not retried automatically.

The saved search result includes returned source text so a lost HTTP response can
be replayed exactly. `memory.embedding_operations` therefore duplicates those
matches in the memory database. This candidate has no receipt-retention or cleanup
job; do not treat the receipts as short-lived. Any future cleanup must retain
uncertain operations and account for client retry windows before deleting finished
receipts.

The service unit's `MEMORY_MODEL_DSN` points at the local `zaum_models` database.
Installers must apply model migration `012_service_subject.sql`, apply memory
migrations `001_memory.sql`, `002_embedding_operations.sql` and
`003_owner_read.sql` in order, and grant
the peer login `zaum_memory` membership in `zaum_memory_service` with `SET` allowed
but not inherited. The unit establishes that role only on its model-ledger pool.
These are candidate setup instructions; no production migration, role grant, or
unit change has been applied by offline verification.

The owner command `zaum inspect-memory-operation <being> <operation>` reads one
saved result, its source chunk provenance and the corresponding model admission.
It uses the `zaum_memory_owner` login, which has `CONNECT`, schema `USAGE` and
`SELECT` only on the operation and source-chunk tables. It is separate from both
the table-owning `zaum_memory` API login and `zaum_memory_service` ledger role.
The owner binding may include a `memory_store` PostgreSQL DSN for that role;
without it, the command refuses. The host and Matrix owner command paths use the
same bound owner role. Do not grant this role to an agent, Prime, or the memory
API service. These are proposed migration/setup steps; they do not establish
that a production owner listener or database role is installed.
