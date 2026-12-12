# Inside requests and envelope funding

The open installation envelope is the only funding limit
(`openspec/changes/envelope-only-funding`, approved by Owner on 2026-11-18). Its
caps (dollars, provider attempts, tool executions and end time) and the owner's
stop bound every funded call across beings and sides. No allowance below it caps
spending. If no envelope is open, the model API refuses every funded call before
any provider call.

## Asking the outside

`ask_outside` takes only the request text. `request_funding.send_ask` sends that
exact text over the private dialogue with `zaum.request_funding` metadata: a
`request_ref` derived from the durable tool invocation's transaction ID, and the
task's SHA-256. It creates no allowance and makes no model API call. A retry
reuses the transaction ID, so it names the same request, and Matrix or the store
deduplicates the delivery. If the delivery outcome is uncertain, the tool stays
pending for retry, without another inference call to recreate the request.

The adapter only accepts this metadata from the inside account and checks its
exact body binding. The metadata attributes work; it authorizes nothing.
Outsides cannot author it.

An ask sent before this change also carries the request allowance ID it was
given. The adapter still accepts that ask and attributes work to its
`request_ref`; the ID authorizes and caps nothing. If old code committed an ask
to the store and lost the acknowledgement, current code retries the same
transaction without the ID. The being API returns the stored message when the
body, reply, sources, `request_ref` and task hash all match, so the retry makes
no second message. Any other difference is still a 409.

## Funding every attempt

The model API quotes every funded attempt, reserves its upper bound against the
open envelope, and settles it to measured usage (or keeps the whole bound as
unknown). If the envelope's dollars, attempts or time cannot cover the next
attempt, or the owner has stopped it, the API refuses before dispatch with HTTP
402 and an error that names the envelope.

Each attempt is recorded under its side's standing allowance. The standing
allowance is the ledger for that being and side: it accumulates reserved,
settled and unknown dollars, but its `budget_usd` caps nothing. It still carries
the owner's per-side stop, and the hourly owned-route and specialty-tool limits,
which are capacity limits rather than funding. A side without a standing
allowance has no ledger, so its funded calls are refused. `/quote` reports the
envelope, its remainder, the side's stop and the hourly limits.

## Attribution

Every chat call's record (`models.calls`) and every tool admission
(`models.tool_admissions`) names its being and side, and, when given, the work
item (`work_ref`) and the inside request that caused it (`request_ref`).
Reservations join to calls by `call_id` and to admissions by `reservation_id`, so
spend sums per side, work item and request. Only an outside names an inside
request, and it names it together with its work item. Migration
`apis/model/db/015_envelope_only_funding.sql` adds these columns; it is additive
and runs as one transaction: `psql -1 -v ON_ERROR_STOP=1 -d zaum_models -f
apis/model/db/015_envelope_only_funding.sql`.

The owned outside creates a per-work model facade (`request_funding.WorkModel`)
with the work's `work_ref`: `work:<id>` for queued work, or the saved maintenance
identity for background batches. For dialogue work, the facade also adds the
request's `request_ref`. Quotes, chat, history summary calls and
`admit_tool(kind, longest_s, operation)` all carry that attribution. Callers
cannot override or remove it, and interleaved work objects do not mutate the
shared client. World-triggered work cannot carry an inside request. The inside
binds its durable work item the same way (`request_funding.AttributedModel`,
`work:<id>`) through its chat call, context-preparation quotes and history
summaries; its own calls name no inside request.

Tool executions pending from before this change still recover. For an old ask,
the Matrix and store adapters (`MatrixDialogue.receive`, `BeingDialogue.accept`)
and `WorkModel.binding` keep the metadata exactly as the ask carried it, allowance
ID included, so saved executions keep their local fingerprint and a saved
known output settles without running again. The model API returns the stored
receipt when an old admission's fingerprint matches its own stored request
allowance ID and the same `request_ref`; that replay admits and charges nothing
new. The expiry of an old request allowance no longer refuses start, settlement
or reconciliation; an owner stop on the side, or an owner-set expiry of its
standing allowance, still does.

The queue claims one event per outside work item and adds no events on retry.
Inside work still batches incoming events. The reference outside refuses mixed,
unsupported or malformed dialogue work before model or tool calls and retains a
deterministic budget-stop report when funding refuses.

`start_tool` and `finish_tool` forward the ledger admission ID; settlement does
not create another admission. The ledger enforces signed caller scope, the side's
stop at start, once-only execution and replayable settlement.
`tests/test_work_tool_funding.py` tests the facade with a recording client;
`test_specialty_ledger_postgres.py` connects specialty dispatch through the
actual client and API handlers to a disposable PostgreSQL ledger. Its transport
and authenticated identity are fixtures, so it does not establish signature
verification or production wiring. `tests/test_envelope_only_funding.py` carries
an ask from the inside through the outside facade to the chat handler and
checks the envelope reservation, refusal before dispatch, and per-request
attribution.

## Remaining before readiness

Embedding spending, local execution caps, model-window composition and route
measurement still need their respective integration. Summary calls carry the
work's attribution, but their quotes are not yet surfaced as separate
pre-dispatch history records. Migration 015 is not applied anywhere; no
production migration, activation, envelope change or paid inference is part of
this change.

## Skywatch specialty dispatch

The reference outside wraps its specialty tools with
`outsides/planes/tool_admission.py`. This is specific to the owned Skywatch
application; it does not govern arbitrary outside tools. Explicit
`specialty_tool_seconds` settings name a maximum wait per resource kind. Tool
descriptions expose these values and their source. The example values are
illustrative and still require approval as part of release configuration.

A stable work/invocation operation key identifies admission. The work-bound
model facade supplies the same work and request attribution as inference. The ledger
reserves duration and any configured price before dispatch and accepts start
only once. A returned result is saved as a `tool_execution` step before
settlement. If settlement acknowledgement is lost, retry settles that exact
saved outcome and returns it without executing the tool again. The saved
fingerprint binds the call, resource kind, configured duration and request
binding. Changed arguments or a different request cannot consume an old result.

A lost start acknowledgement, an admission already started without a saved
result, a timeout or an unclassified tool exception prevents automatic
re-execution. Unknown execution records remain for inspection; their ledger
reservations stay held. Waiting with a timeout does not kill a thread or prove a
remote action stopped. A missing local receiver file is a completed read error,
so the outside can still report data unavailability to its inside.

This candidate includes #118 at reviewed `6b66e7d`, with live checks at start
and replayable admission/settlement. The PostgreSQL dispatch tests cover owner
stop between admission and start, exhausted call count, lost start acknowledgement
and lost settlement acknowledgement. Durable work append is still a fixture in
that test; separate runtime tests cover its recovery path. Owner reconciliation of tool admissions is composed from #121 at reviewed
`a2547a5`. Passive/active embeddings still need admission.

The reference runner now admits background watch polling as `sqlite_query` and
spool sync/eviction as `archive`, under the outside's standing allowance and the open envelope. Each
bounded batch counts as one call and uses that kind's `specialty_tool_seconds`
maximum; the spool item/byte caps and SQLite VM limits still apply. These batches
share the same hourly kind limits as model-requested tools. No inference is used.

Before admission, the runner saves a unique batch identity in its identity-bound
state file. It saves the outcome before settlement. Restart retries the same
operation; lost settlement replies recover without repeating the batch. Unknown
execution (including partial watch delivery or an upload timeout) remains
pending and fails visibly. A thread may still be running after timeout. There is
no automatic clear: the owner must inspect and reconcile the admission through
the owner command interface, then the runtime verifies its server receipt. A refused batch also stays pending with its original
identity. The serial worker exits on these failures, so background refusal can
prevent subsequent queued work until capacity or owner recovery permits progress.
`test_planes_reference_runner.py` covers the persisted identity, refusal and
settlement replay; ledger enforcement is covered separately by PostgreSQL tests.

## Memory embedding attempt limits

The candidate memory service requires `memory.embedding_limits` in its
installation configuration, with exactly four fields: positive integer
`max_texts`, `max_input_bytes`, `max_response_bytes`, and finite positive
`timeout_s`. There are no fallback values. Configure and approve these before
release; the current installation file deliberately has no new limits yet.
The startup check runs before reading credentials or opening clients.

Both indexing and search use this boundary. Input bytes include UTF-8 and JSON
escaping. The response is read incrementally and must use identity encoding;
HTTP errors, excess bytes, invalid input indices, wrong dimensions and non-finite
vector elements fail visibly. Dimensions match the existing 1024-dimensional vector
schema. The deadline covers the HTTP attempt, including the response stream.
It does not interrupt synchronous JSON parsing or prove the upstream server
stopped computing. Byte limits bound retained payload, not total process memory.

`test_embedding_limits.py` uses HTTPX mock streams to test overflow, stalled
responses and cleanup; `test_memory_postgres.py` passes the real transport parser
into actual indexing and checks that reordered vectors retain their input
provenance. This is not durable per-side or indexer admission: the memory-service
funding authority and unknown-outcome reconciliation remain required under #96.


## Completed failures versus unknown execution

SQLite errors after the owned connection closes, the SQLite VM-limit exception,
explicit local spool validation/capacity failures and missing local files are
completed failures. Dispatch saves an error result and settles the admission as
known; it does not claim success or absence of earlier batch effects. A resumed
invocation returns that saved error without executing again. Background batches
clear their pending identity after this settlement and raise a typed error.
The serial cycle logs that known error and continues queued work (which can
repair a bad watch); it waits the configured cadence before another pass. A
later pass needs a new admission and consumes fresh capacity.

The owned spool stops its pass on the first failure and preserves its exception
type. Remote upload failures, generic unclassified exceptions, timeouts and lost
start acknowledgements remain uncertain. Neither generic ValueError nor every
OSError is assumed to prove completion. Invalid local spool metadata has the
explicit SpoolInvalid type so it cannot be confused with an invalid remote reply.

## Owner receipt recovery

The runtime recognizes a reconciled admission only after reading its fresh
caller-scoped `tool_status` from the model API. It matches the admission ID,
operation key, resource kind and duration and requires a reconciliation receipt
with an owner operation and known/lost disposition. Saved agent-authored work
steps cannot substitute for that server receipt. Missing or mismatched status
leaves recovery pending.

The result is explicitly an error carrying the owner's disposition. If a known
output was saved before settlement, it is preserved as `original_output`;
otherwise that field states that the output is unavailable. Recovery neither
fabricates a successful observation nor reruns the original invocation. Background maintenance clears
its pending identity after verified recovery and logs the disposition through
its completed-error path. Later independently admitted batches are separate work.

`test_specialty_execution.py` and `test_planes_reference_runner.py` exercise
these paths with fixture receipts, including restart after lost start and after
saved uncertain output. The WorkModel facade forwards the status query.
The reviewed #121 ModelClient/status endpoint is composed (including
`921587b`, which lets owner reconciliation answer a later known settlement); the actual client,
handler and PostgreSQL tests in `test_specialty_ledger_postgres.py` now verify
both lost-start and saved-uncertain owner recovery without repeating execution.
Transport and authenticated caller identity remain fixtures. No live recovery
or production migration is claimed.
