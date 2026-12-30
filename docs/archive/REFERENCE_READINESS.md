# Prime and Skywatch offline readiness

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

This evidence map is current as of 2026-11-18. The offline integration
candidate is [PR #146](https://github.com/z4um41/zaum/pull/146). Its code head
`e43e22ecef9246b9533094652868f45107ca160b` is approved by Claude at that exact
head; this documentation update is part of the candidate and awaits exact-head
review. This document does not authorize a merge, deployment or agent start. The
controlling requirements are issue #92 and
[the reconciled plan](../../openspec/changes/assemble-four-field-context/reconciliation.md).

## Current milestone snapshot

- #94–#97 are recorded complete in #92. Offline acceptance issue #98 is closed
  with the current Being API dialogue criteria and exact evidence.
- Prime then Skywatch ran sequentially through `rehearsal.local` under
  `no_network()`, using disposable PostgreSQL, the real local Model API and
  Being API, and fixture Matrix, memory and specialty data. Prime completed 8
  scripted model steps; Skywatch completed 7. Every call used a `script/` route
  at `$0`; neither run had missing fixtures. Records are in
  `/tmp/zaum-offline-mock-rehearsals-20261118/{prime,skywatch}/` on the maker
  workstation.
- At code head `e43e22e`, the full suite passed: 1,218 passed and one existing
  deprecation warning. Strict OpenSpec validation passed 22 of 22 changes.
- #93 remains open to publish this candidate and the draft #99 trial proposal.
  #146 stays draft and off `main`; this milestone makes no production changes.
  #99 remains the separate gate for live activation and budget.
- This is offline readiness, not deployment readiness. Before a live trial,
  #99 must reconcile Prime's signing keys, store and migration ledger; apply
  candidate migrations under the reviewed backup procedure; configure and
  verify the owner-authorized lifecycle, permissions and model allowances; and
  recheck stopped-state/deployment safeguards on the actual hosts. No current
  host state is inferred from the historical snapshot below.

The detailed table and remaining sequence below record the earlier
2026-11-15 assessment at PR #105. They are historical evidence, not the current
candidate or its private dialogue transport. The current acceptance and exact
evidence are recorded in #98.

## Historical evidence and limits (2026-11-15, PR #105)

Use the named tests to assess the stated behavior. A passing scripted response
proves that the runtime handles that decision; it does not prove model judgment,
conversation quality or a working production installation.

| Requirement | Candidate evidence | Remaining gate |
|---|---|---|
| Four fields, editable side-specific self, explicit tools/results | `agent_context.py`, `inside/runtime.py`, `outsides/planes/reference.py`; `test_agent_context.py`, `test_inside_context.py`, `test_inside_extensions.py`, `test_planes_reference.py` | Lifecycle must provision both sides' identity-bound self files and authorized tool grants. |
| Exact inside tool grants at offer and dispatch | `test_inside_live_grants.py` checks fresh API reads for builtins and extensions, changed definitions, removal and failed/malformed reads with no configuration fallback | #119 store/API is composed at reviewed `cf9837d`; `test_inside_grants_postgres.py` connects the actual runtime and handler to real database roles. Owner bootstrap and actual lifecycle provisioning remain required. Older being APIs cannot serve this runtime. Fake-store baseline grants in other runtime tests do not prove owner authorization. |
| Durable provisioning protocol and Prime startup | Reviewed #123 `3e2f2c6` is composed: `lifecycle/provisioning.py`, `lifecycle/provisioning.sql`, `test_provisioning.py`. Exact confirmation, immutable supersession receipts, per-being serialization and provider operation identities are tested with PostgreSQL and an idempotent fake across before/after-effect crashes. `test_prime_first_then_skywatch_through_the_same_path` uses installation-specific evidence, applies Prime before making the owner's Skywatch admission, then applies the confirmed rebirth exactly once. PR #130 adds `outsides/prime/main.py` and `PrimeRunner`; its 58-test targeted suite exercises configured startup, an admitted lifecycle watch, a scripted turn and visible known watch failures. | This remains a Python protocol with a fake provider and fake Matrix/service clients. Real provider adapters, schema/role installation and full end-to-end execution from lifecycle-produced configs remain release work. Owner commands and grants are implemented and covered offline; their production services are not installed. |
| Continuous dialogue, either trigger, silence, causal replies | `dialogue.py`, `inside/matrix.py`, `ReferenceRunner`; `test_matrix_dialogue.py`, `test_inside_matrix_dialogue.py`, `test_reference_pair.py`, `test_planes_reference_runner.py`, and Prime startup tests from #130 | Reference tests exercise scripted directions, startup and denial. The older per-being `/sessions` API still supports `end_session` for unconverted agents; `tests/integration_dialogue_api.py` is a compatibility check for that old contract, not evidence for the reference contract. Retire it only when its remaining consumers are migrated. |
| Scheduled self-message and ordered intake | Inside schedule loop and `room_events`; `test_inside_turns.py`, `test_matrix_room_order.py` | Provision explicit birth cursors and schedule authority; complete durable resource bounds across wakes. |
| Independent history, degradation, source expansion, context fit | `history/`, `context_composition.py`; `test_history_layers.py`, `test_history_pressure.py`, `test_history_sources.py`, `test_runtime_context_fit.py`, `test_summary_fit.py` | Validate final configured routes/tokenizers and preserved histories in the release migration. Scripted tests do not establish summary quality. |
| Passive and active scoped memory | `apis/memory/grants.py`, `history/access.py`; `test_memory_scope.py`, `test_memory_postgres.py`, `test_history_access.py`, `test_outside_dialogue_search.py` | Provision reviewed per-side grants. The reference inside example excludes legacy `read_store`/`recall`; retain that boundary in lifecycle-authorized grants. Their SQL/archive access is not covered by room grants. No retroactive unlearning claim. |
| Quote and durable funded-call admission | `apis/model/allowances.py`, `request_funding.py`; `test_model_allowances.py`, `test_request_funding.py`, `test_reference_quotes.py`, `test_reference_funding_stop.py` | Owned-call duration reservations, total deadlines and unknown completion retention are composed from #112. Owner reconciliation and non-chat/tool/elapsed/retry/schedule resource criteria remain incomplete. |
| Owner control without a model decision | `lifecycle/owner_binding.py`, `owner_commands.py`, `owner_listener.py`, `owner_memory.py`; `test_owner_commands.py`, `test_owner_listener.py`, `test_owner_memory.py`, `test_lifecycle_dialogue_stop.py` | Offline tests cover owner-bound stop/recovery, grants, schedules, operations, memory provenance and resource receipts. Reviewed #131 adds paged room chunks, embedding operations, search history, and per-operation result/source/model-ledger inspection; the owner role cannot read vectors and is read-only. The owner migration and DSN are not installed, and there is no live owner listener/provider. |
| Retry source binding | `test_inside_retry_identity.py` resumes a saved reply against its original incoming event after a later event joins; audit steps do not change action transaction IDs | Queue serialization correction and old retry-PR disposition still require review. Ambiguous legacy batches refuse; no automatic repair is claimed. |
| Owned SQLite work | `test_reference_database_limits.py` checks per-connection VM instruction and busy-time limits, rollback and close | Per-connection limits do not bound aggregate work, filesystem I/O, web/archive operations or memory embeddings. |
| Owned specialty dispatch | `test_specialty_execution.py` checks durable operation identity, admission/start/finish acknowledgement loss, saved-outcome settlement and no repeated execution; runtime scenarios use explicit fixture ledgers | #118 is composed at reviewed `6b66e7d`. `test_specialty_ledger_postgres.py` connects dispatch, client and handlers to real PostgreSQL for stop/exhaustion and lost start/finish acknowledgements; transport, caller identity and work append are fixtures. Background watch/spool batches now use the same protocol with durable runner identities; `test_planes_reference_runner.py` covers refusal and restart replay. Reviewed #121 supplies owner reconciliation; the same PostgreSQL test module now covers real receipt recovery for lost-start and saved-uncertain work. Owner inspect/cancel and memory-operation inspection are covered offline; production owner stores remain uninstalled. Timeouts do not terminate threads or upstream requests. |
| Memory embedding attempts | `apis/memory/app.py` reserves model-ledger admission before search/index dispatch, persists results with operation receipts, refuses automatic replay after uncertain dispatch, and settles saved results without re-embedding. `test_memory_postgres.py` covers refusal between admit/start and retry after reopen, missing-only indexing, uncertain rebatching, lost settlement acknowledgement and owner reconciliation conflict. `test_embedding_limits.py` checks input/wire size, streamed response size, total HTTP deadline and finite schema-sized vectors. Reviewed #131 completes the owner-inspection command surface on the candidate. | Apply the memory and owner-inspection migrations, bind the read-only owner DSN, and configure explicit model/memory limits before release. Timeouts do not cancel upstream work. |
| Local spool bounds | `test_reference_spool.py` verifies bounded metadata/payload reads, writes, upload batches and confirmed-cache eviction; startup exposes explicit settings | Remote archive retrieval/upload admission, filesystem duration and aggregate resource limits remain open. Configure limits and inspect existing data before migration. |
| Remote archive text pages | `test_archive_text_pages.py` checks database-side substring, Unicode offsets, full lengths, empty/binary items and outside-only access against PostgreSQL; `test_archive_read_metadata.py` checks tool propagation | Finite `shown_chars` makes `read_archive_item` request an explicit page; API caps count at its own runtime `shown_chars`. Required `archive_read_limits` bounds metadata transfer and SQL statement duration; real PostgreSQL tests check overflow and cancellation. Owned reference dispatch uses the specialty ledger. Configure the limits and final grants before release. Full-item media retrieval and legacy `shown_chars=None` are not bounded by this path. |
| Web fetch bounds | `test_web_limits.py` exercises byte caps and whole-fetch deadlines with HTTPX streams | Approve/configure `web.search_max_mb` before release. This is not durable admission, upstream cancellation, archive protection or a peak-memory guarantee. |
| Prime bootstrap, recovery and Skywatch rebirth | `test_provisioning.py::test_prime_first_then_skywatch_through_the_same_path`, lifecycle crash/concurrency cases, `test_outside_admission.py`, and #130 Prime startup tests. #97's eight offline criteria are closed with Claude's audit and exact-head review. | The fake provider and Matrix observer are fixtures. Real provider/observer configuration, installed roles/migrations and execution from lifecycle-produced configurations remain #99 release gates. |
| Skywatch receiver observations and conversational continuity | `test_skywatch_scenarios.py`, `test_planes_freshness.py`, `test_reference_pair.py` | The source-backed scenarios load both checked-in Skywatch reference configurations, retaining identities, grants, scopes and limits; only local state paths change. Receiver files/SQLite are real fixtures, while Matrix, inference, grants and memory remain fakes. This is not a lifecycle-created Prime/Skywatch installation or full outside startup/catalog test. Live narrative quality remains a later bounded trial question. |
| Candidate startup | Skywatch: `outsides/planes/reference_main.py`; `test_reference_startup.py` verifies identity/grants/cursor before tools and serial cadence. A configured finite startup case constructs the real runner, bounded tools and spool, reads a receiver fixture, saves an observation and accepts later funded dialogue after silence. Prime: `outsides/prime/main.py`, `outsides/prime/runner.py`, and `test_prime_startup.py` exercise configured startup and one admitted watch. Service clients, Matrix, model and external `planes_daily` remain fixtures. | Illustrative inside/outside examples exist; `test_skywatch_reference_config.py` exercises the inside with both input paths. `beings/skywatch/inside.json` is still legacy. Production outside entry point remains `outsides.planes.run`. No cutover has occurred. |
| Black-box admission | `test_outside_admission.py` proves event-coverage checks, own-room conformance, refusal of unprompted/out-of-room activity, and a separate owner trust decision bound to evidence; `test_matrix_dialogue.py` and `test_reference_pair.py` cover the owned dialogue route. | This evidence covers observed Matrix behavior only. It cannot establish or constrain an independent outside's hidden activity. |

Test filenames in the table are under `tests/`. Read each scenario's assertions
before using it to close an issue. PostgreSQL memory tests use the real pgvector
schema with deterministic vectors; they test access/ranking mechanics, not live
embedding relevance or production database parity.

The current owned reference pair uses continuous Being API dialogue; see the
current acceptance evidence in #98. The older per-being API still stores
historical sessions and exposes start/end routes for existing consumers. The
Matrix-dialogue tests below cover the superseded #105 transport. Do not remove the compatibility routes or
`tests/integration_dialogue_api.py` as part of this offline pair milestone: Roe,
the doctor and existing Skywatch deployment have not all migrated. Retire each
legacy consumer and its old contract test as part of its separately reviewed
migration.

For the background-conversation part of old PR #89, `test_inside_context.py`
now checks a configured thread on an outside wake and retry, duplicate configured
scopes, overlap with the trigger room, and revoked memory access before history
retrieval or inference. Background messages remain outside `incoming` and do not
create implicit reply authority. `test_skywatch_scenarios.py` also exercises an
independent outside observation with the owner's prior conversation. The new
runtime rebuilds each context with one window per scope instead of appending old
background windows to retry input. Startup and each assembly validate the complete configured scope list before
reading history: only room_id and an optional thread event ID are accepted.
Tests reject malformed lists, missing room IDs, null/invalid threads and unknown
fields before startup state or inference. A Matrix self-reminder keeps the
background conversation without turning the owner into its implicit reply target.
The old private scheduled-event path is replaced by that Matrix self-message
contract. The replacement has peer approval through `22c1436`; old PR #89 is closed as
superseded. Production configuration migration remains required under #99.

Completed non-200 search-engine responses carry an explicit web-service receipt.
`test_web_limits.py` follows that response through the real WebClient and
specialty execution seam: the failed tool result settles known and replay does
not fetch again. Transport failures, deadlines, oversized interrupted responses
and unmarked proxy errors remain uncertain. This classifies the owned request's
completion, not search quality or upstream billing.

See [Skywatch cutover preparation](SKYWATCH_CUTOVER.md) for the concrete
entrypoint, credential, writable-path, spool, queue and schedule differences.
It is a migration inventory, not an executable or approved release.

Archive listing and paged text reads require `archive_read_limits` in the being
API runtime configuration: `statement_timeout_ms`, `page_items`, `metadata_bytes`.
The reference runtime example supplies illustrative values only; deployed runtime
files have not changed. PostgreSQL tests cover real lock-wait cancellation,
transaction-local cleanup, configured page sizes and rejection of oversized
metadata before driver transfer. These are statement/transfer bounds, not total
PostgreSQL memory limits or aggregate funding. Legacy unpaged reads and blob
transfers retain their separate release requirements.

The owned reference outside exposes a class-level `resource_kinds` mapping for
application subclasses. This lets Prime's proposed lifecycle tools use the same
execution bookkeeping without modifying Skywatch's tool map. The mapping is not
a grant: the ledger must recognize the kind and the owner must authorize its
limits. `test_owned_outside_resources.py` checks both triggers, actual tool
dispatch, result association, silence and refusal before effects with a fixture
ledger. That mapping fixture alone does not prove Prime's tools or role.
Reviewed #124 adds `test_prime_reference.py`: actual lifecycle reads/proposals
through PrimeOutside and the disposable PostgreSQL role, known refusals,
bounded queries, fair watch paging and lossless plan cursors. Reviewed #130
adds process startup and a durable admitted lifecycle watch. Reviewed #131
adds paged owner memory inspection. Real role/migration installation and owner
lifecycle command wiring remain open.

## Historical remaining sequence (2026-11-15; superseded by #92/#98)

1. Complete the remaining resource criteria in #96 for the
   reference capabilities without adding unrelated tools. Memory embedding
   admission and saved-result replay are implemented at `98642f6`; owner-visible
   inspection/reconciliation of memory operation receipts remains open. #112 now
   preserves unknown remote outcomes as outstanding; a local timeout is not proof
   that remote work ended. Owner reconciliation remains part of #97.
2. Complete #97's owner recovery, durable proposal grants and fake lifecycle.
   Provision explicit reference configurations, memory grants, self files and
   Matrix cursors. Use the same lifecycle path for Prime first and Skywatch next.
3. Run the configured pair's admission and failure scenarios against the final
   composed head. Include restart/replay, revoked authority, exhausted resources,
   both trigger directions and silence. Resolve legacy path and PR dispositions
   from #93 rather than leaving competing runtime choices implicit.
4. Obtain peer review of the final combined diff and record exact-head evidence.
   Audit every #94–#98 exit criterion; partial coverage remains open.
5. Prepare #99's release proposal: exact revisions, migration/rollback, stopped
   state safeguards, finite trial limits and live quality questions. Inspect
   installed deployment behavior read-only before proposing production effects.
   The candidate Linux wrapper now preserves inactive/failed units and uses
   try-restart, with fake-service shell coverage; the installed wrapper was inspected read-only on 2026-11-15 and lacks these
   safeguards (see the host snapshot below). The Windows candidate preserves Ready/Disabled tasks in portable
   mocked tests; native Windows verification remains outstanding. Main pushes deploy;
   do not merge to main as an offline integration step.
6. Ask Owner to approve that concrete release and trial. Doctor, Roe and all other
   agents stay stopped until separately conformed and approved.

The pending owner-reporting choice in #104 affects scheduled self-check
publication. It does not block independent context, lifecycle or resource work.
Do not treat it as permission for unsolicited publication or as a reason to stop
all implementation.


## Read-only host snapshot: 2026-11-15

At 02:18:47 UTC, Primary-Host reported `skywatch-inside` and `skywatch-planes` active
and running. Both report their current start at 2026-11-14 19:17:04 UTC.
`modeldoctor-inside`, `modeldoctor-records` and `roevweight-inside` were loaded
and inactive/dead. The Workstation `zaum roevweight-tiktok` scheduled task was Disabled.
This is observed state at that time, not a continuing health guarantee. The
Skywatch state contradicts the milestone's stopped-state assumption; owner
clarification is tracked in [#122](https://github.com/z4um41/zaum/issues/122).
No production intervention was made under the no-production-change instruction.

The installed `/usr/local/sbin/zaum-deploy` SHA-256 was
`688505ba7cefe507eb10a0cc05db787b65776a64b6a85b1b8b67d716ae60883f`.
It preserves only `inactive` units and uses `systemctl restart` for other states,
including failed units. The candidate's failed-unit preservation and
`try-restart` changes are therefore a required explicit deployment prerequisite,
not an installed protection. Durable host state showed successful commit
`094d7d43d6909a2531720760e5c7102e9e8a5fc8` and no pending deployment operation.
Those facts do not establish why Skywatch started. Native Windows candidate
wrapper behavior remains unverified; the task query only establishes task state.
