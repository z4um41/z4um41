# Skywatch reference runner

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

`outsides.planes.reference_runner.ReferenceRunner` wires the owned outside to the
existing durable being queue. It takes an initialized reference outside, a state
path, explicit runtime settings and (at birth only) an initial Matrix cursor.
It does not load credentials or start production services. The old production
entry point remains unchanged pending the reviewed release and lifecycle cutover.

The three asynchronous operations are independently callable by automation:

- `sync_once` reads the admitted private dialogue, fills limited timeline gaps,
  queues each accepted Matrix event idempotently and then persists its cursor.
- `watches_once` uses the existing aircraft watch queries. Each matching pass has
  a stable key derived from watch name, condition and pass ID. Queue delivery is
  acknowledged before marking the local watch match delivered. This does not
  publish anything to the inside; the outside decides whether to speak.
- `work_once` claims and runs existing work, then stores a pending finish record.
  After an uncertain finish response it reads the existing work state/attempt
  before retrying. Conflicting newer attempts require operator reconciliation.

The cursor and pending finish record survive restart and are bound to the being,
Matrix identity and private room. Stopped dialogues prevent new intake and work;
acknowledging already-completed work does not require inference. Both reference
loops recognize a saved final assistant response after a crash before completion.
They still process new events merged into a retry attempt.

Tests use fake queue/Matrix/watch adapters and scripted inference. They cover
intake failure, watch acknowledgement failure, lost completion responses,
restart identity mismatch and completion recovery with and without new input.
They are not live service evidence. Lifecycle configuration, reviewed credential provisioning,
resource budgets and the final production entry-point cutover remain prerequisites
for release. This module alone is not an approved runnable deployment.

The runner persists each attempt's start time before inference. Subsequent context
shows the previous engagement, elapsed seconds, and the runtime settings with their
source. A fresh birth has no prior engagement rather than an invented timestamp.
A component used without the runner labels its process-local timing limitation.
Watch tool descriptions refer to pending observations; they do not promise an
automatic message to the inside.

Both owned sides now require `max_output_tokens` in their own configuration, with
positive integer `chat` and `summary` values. There are no deployed defaults.
Each chat sends its side's configured `chat` value as `max_tokens`; history
compaction sends `summary`. Situation exposes these values and their configuration
source. A summary stopped by an output/context length limit is not installed as
complete memory; the original history stays available.

These limits are output requests, not spending grants or proof that the entire
input fits the route window. The model service's independent reservations still
apply. Authenticated request budgets and final input-window enforcement are now composed
in the candidate. Owned-call reservations and total wait deadlines are composed from #112; unknown
remote completion retains the reservation. Non-chat limits and owner reconciliation
remain required integration work.

A structured model-service allowance refusal now appends its exact response to the
work history before returning terminal `failed`. Both owned loops recognize this
record on replay and do not ask the model again, even if the process lost the
queue-finish response. Earlier tool results remain in the same history; the turn
note exposes the stop without paid synthesis. Ordinary provider outages retain
retry behavior. Budget refusal during a tool also propagates as a stop rather than
an ordinary tool error for another model to discuss.

The outside also sends the exact refusal and accumulated tool results to its own
inside through the admitted private Matrix dialogue, without another outside
model call. The report records invocation IDs, tool names/arguments, status and
outputs, plus the triggering dialogue event IDs. A single triggering request gets
a Matrix reply relation; a report with several causes names them without guessing
one. This does not publish a report to the owner or grant the inside fresh funds.

Outside configuration requires `budget_report_chars` (100–12000). The serialized
ASCII report is divided into fragments of at most that many characters, each
wrapped with work ID and part/total counts. Concatenating the decoded fragments
recovers the complete report; nothing is silently truncated. The first refusal
persists all parts before sending. Stable per-work/per-part Matrix transaction IDs
allow a lost acknowledgement to retry without duplicate publication. Changed
configuration cannot rewrite a persisted report. Failed delivery retries only the
report; it never reruns tools or inference. Room revocation still stops delivery.

Explicit owner-authorized resumption is still pending; there is no automatic
grant, refill or resurrection of this work item. The inside receives ordinary
private-dialogue events and remains subject to its own allowance.

Before each reference chat inference, the side obtains `/quote` for the prepared
four-field context and its explicit output limit. Situation then includes the
route quotes, governing standing allowance, and a statement that adding this
field changes the final request. `/chat` independently quotes/reserves that final
serialized request. A quote is information, never authority or a guaranteed bill.
Missing/malformed quote data fails explicitly; a structured quote refusal uses the
same durable stop path without a chat call. Summary calls remain independently
quoted/reserved by the model service. Request-bound authority is now supplied by the server before the inside sends
an actionable ask; `request_funding.py` preserves the operation identity across
retries. The outside resolves that authority from the authenticated causal event.
No numeric allowance is accepted from model or dialogue text.

When the inside's own allowance refuses a direct Matrix request from the configured
installation owner, it sends a deterministic runtime notice in that request's
room/thread. The notice says the work stopped and identifies its stored work; it
does not publish tool results, prices or the private API response. Self-reminders,
agent messages and outside dialogue do not trigger owner notices. This is failure
reporting for a received request, not a self-check publication policy.

Notice text and destinations are persisted with the refusal before delivery.
Retries recheck that the configured owner is unchanged and that both parties
remain joined to the target room, then reuse the same Matrix transaction ID.
Lost acknowledgements retry delivery without repeating quote/chat calls. Owner
inspection/reopening of failed work remains part of the pending control surface.

Message intake in the inside, reference outside and owner listener now uses
`inside.matrix.room_events`. It recovers earlier gap events before the current
room timeline and removes duplicate event IDs without sorting by timestamps.
A limited timeline without a gap cursor fails explicitly; intake does not skip
the unknown interval. Cross-room ordering is not inferred from timestamps.

An inside without a saved `since` cursor now requires `initial_matrix_cursor`
from setup, matching the outside runner's explicit birth-cursor contract. Setup
must choose and record that cursor before activation. Restart uses the saved
cursor; a malformed saved cursor fails instead of resetting to a new position.
This is a candidate migration prerequisite, not a deployed setting.

## Candidate startup wiring

`python -m outsides.planes.reference_main CONFIG_JSON` wires the reference outside,
its durable runner, private Matrix dialogue, memory client, existing receiver tools
and archive spool. The old deployed `outsides.planes.run` entry point is unchanged.
No service file points to the candidate, and it must not be activated before the
remaining lifecycle/resource checks and Owner's release approval.

`examples/reference/skywatch-outside.json` documents the required configuration
shape. Its values and `.invalid` endpoints are illustrative, not approved budgets
or deployment settings. Birth must supply real identities, grants, self text and
cursor. `CREDENTIALS_DIRECTORY` supplies `outside-key` and `matrix-token`;
`STATE_DIRECTORY` holds `runner.json`. Signing credentials are not placed in
model context or the agent's archive.

Startup verifies the token's account with Matrix, checks the admitted private
room membership, and checks the outside's memory grant before opening receiver
tools. It constructs no alternate inference loop. The generic inside entry point
also verifies its token's account before starting its runtime.

The candidate uses one serial worker: sync, due watch checks, due spool sync,
then queued work. `loop_delay_s`, `watch_check_s` and `spool_sync_s` are explicit
positive settings exposed in situation. Work can delay intake; the next sync
recovers the gap. Unexpected errors exit visibly, preserving existing queue and
cursor recovery behavior. This is not a guarantee that cancellation stops a
remote inference engine; resource accounting and unresolved-operation handling
remain release gates.

Startup and cadence tests inject fake clients/tools; no credential or endpoint in
the example has been used for a live run. Real receiver tools remain covered by
the separate SQLite-backed Skywatch scenarios.

See [offline readiness](REFERENCE_READINESS.md) for the candidate evidence map
and remaining Prime/Skywatch release gates.

`examples/reference/skywatch-inside.json` supplies the matching inside shape.
It uses the planes outside facts, continuous private dialogue, explicit self room,
passive memory scopes and scoped history/semantic retrieval tools. It excludes
legacy `read_store` and `recall`, whose SQL/archive reads do not enforce the
room-grant boundary. The runtime rejects those calls even if a model emits them.
The list is a proposed reference capability set, not an owner-authorized grant.
Lifecycle must obtain and persist the actual approval before provisioning it.

`tests/test_skywatch_reference_config.py` loads that file unchanged except for
local state/installation paths, delivers both owner and outside messages, and
runs scripted self-editing followed by silence. It checks context, memory
queries, exposed tools and dispatch refusals with networking disabled. The
example endpoints, room IDs, cursor and numeric settings remain illustrative.
No production `beings/skywatch/` file changes, and these tests do not prove Prime
birth or the final lifecycle-provisioned pair.

## Receiver database work

The candidate startup uses `ReferencePlanesTools`, which keeps the existing
receiver tools and requires `database_limits.max_vm_steps` and
`database_limits.busy_timeout_s`. Each database connection shares one VM
instruction budget across its queries. A progress callback counts every
instruction, including many small statements; exhaustion interrupts execution
and returns `DatabaseLimitExceeded`. No partial query result is archived.
Interrupted transactions roll back, and every connection closes. SQLite lock
wait uses the explicit timeout. Startup validates the limits before reading
credentials or constructing clients; context and tool descriptions expose them.

These limits apply to the owned candidate only. They are not a wall-clock,
memory-allocation or daily allowance, and cannot stop time spent outside SQLite's
VM (for example filesystem I/O). Counting every instruction has overhead; the
bounded trial must measure that alongside real query requirements. Durable
admission across connections, tool calls and wakes remains #96. Web/archive
operations and embeddings need their own resource coverage. The example's
numbers are illustrative, not an approved production budget.

### Local archive work limits

The candidate startup uses `ReferenceSpool` with explicit `spool_limits`:
`max_items`, `max_scan_entries`, `max_metadata_bytes`, `max_item_bytes` and
`sync_batch_items`. All are positive integers. A scan counts every directory
entry, including unrelated files, and refuses rather than returning partial
metadata. Reserve at least three scan entries per permitted item for metadata,
blob and temporary file. Metadata reads and binary payload reads are bounded;
oversized writes, malformed metadata, symlinks and non-regular files refuse.
This adapter targets the owned Linux host and uses `O_NOFOLLOW`/`O_NONBLOCK`.

A sync pass attempts at most `sync_batch_items` uploads. Failures propagate from
the candidate loop and retain unsynced data. Successful uploads retain the
existing archive hash check and durable sync marker. After a successful pass,
the serial loop runs cache eviction by age/bytes, then frees one item slot if
needed by evicting the oldest already-synced metadata/blob. Unsynced items are
never evicted. If all slots hold unsynced items, new writes refuse. A corrupt or
oversized existing spool requires owner inspection; startup does not repair or
remove its records implicitly.

The settings appear in runtime situation. Example values are illustrative and
require release review. These are per-pass and local file bounds, not aggregate
funding, filesystem wall-clock guarantees or a total process-memory limit.
Scans may retain up to `max_items * max_metadata_bytes` bytes before JSON/object
overhead. Remote archive query/text/blob transfer and durable upload admission
remain open requirements. No production spool or archive has been changed.

`read_archive_item` describes binary items from metadata alone; it does not read
or download their blobs just to report their kind and byte count. Media-analysis
tools retain their separate content-reading path. Text items still page by
character after metadata/text retrieval; the paged API bounds text by its own `shown_chars` setting and requires the
archive read limits described below.

Archive search projects metadata and `text_chars` in PostgreSQL. It can filter
against stored text without transferring the complete bodies into the API process
for each result page. This avoids bulk transfer that was discarded during response
formatting. Listing and paged reads require `archive_read_limits` in the being API's runtime:
`statement_timeout_ms`, `page_items` and `metadata_bytes`, each a positive integer.
The query runs under a transaction-local PostgreSQL statement timeout. The
metadata bound covers the combined byte lengths of content type, object name,
source JSON and meta JSON; oversized fields are replaced with null in the SQL
projection before transfer, and the API refuses the entire page with HTTP 413.
It never returns that null projection as a successful or silently filtered page.
Page size is configured, not a code constant. Missing settings refuse with 503.

`examples/reference/skywatch-runtime.json` gives illustrative values. No deployed
runtime file has changed. The deadline bounds each statement, including lock waits;
it is not a whole-request deadline, PostgreSQL memory cap or upstream charge
limit. Metadata sizes are database UTF-8 representations, not an exact HTTP-wire
or Python-memory bound. The legacy unpaged read, blob retrieval and archive writes
retain separate limits and migration requirements.
