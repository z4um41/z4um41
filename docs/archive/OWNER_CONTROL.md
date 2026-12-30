# Owner control in the offline candidate

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

The owner commands from PR #111 and listener from PR #113 are composed into the
reference candidate. They are not installed as a service and do not activate
Prime or change production.
The host-written binding names the installation, owner Matrix account,
homeserver, control room and owned sides' self files. Loading refuses a mismatch
with the installation's configured center. Setup must protect that binding from
agent modification; merely supplying a matching string is not authentication.

The parser accepts strict `zaum` commands from a homeserver-authenticated event
whose sender and room match the binding. It ignores edits as commands.
`OwnerListener` supplies events from authenticated Matrix sync, recovers limited
timeline gaps, preserves room order and deduplicates event IDs. Setup supplies
the initial cursor; state is bound to the listener account and control room. The
parser is not an endpoint that accepts arbitrary caller-supplied event JSON.

The listener answers owner commands with their results or refusals. Reply
transaction IDs derive from command event IDs, and the cursor advances only after
the batch completes. A lost acknowledgement retries without repeating receipted
allowance effects. These behaviors have offline tests, not live homeserver evidence.

The host entry point is `tools/owner <binding.json> <verb> <args...>`. It records
the effective OS account and UID, rather than environment-provided user names.
Allowance and admission commands require the owner's database privileges through MODEL_API_DSN.
The binding may include `being_stores`, mapping each owned being to its
PostgreSQL connection DSN. A missing mapping refuses work/grant access; no agent
connection or inferred database is substituted. Both entry points verify that
the database reports `current_user = <being>_owner` and close a mismatched
connection. Store these connection settings in the protected owner binding,
not agent-readable configuration. No owner binding or production credentials
are created by the offline tests.

Supported verbs:

- `inspect-stop <being> <side>`
- `clear-stop <being> <side> <fingerprint> <reason>`
- `inspect-allowance <id>`
- `stop-allowance <id> <reason>`
- `reopen-allowance <id> <stop-receipt-id> <reason>`
- `inspect-admissions <being> <side>`
- `reconcile-admission <being> <side> <admission-id> <known|lost> <reason>`
- `inspect-work <being> <side>`
- `reopen-work <being> <side> <work-id> <stop-sha256> <reason>`
- `inspect-grants <being>`
- `propose-tool <being> <tool> <definition-sha256> <seconds|none> <purpose>`
- `grant-tool <being> <proposal-id> <reason>`
- `revoke-grant <being> <grant-id> <reason>`

Inspect first. A dialogue clear compares its complete inspected stop under the
file lock. An allowance reopen compares the named stop receipt under its row
lock. Reopening changes neither budget, accumulated spending nor expiry.

Migration `008_allowance_controls.sql` adds append-only control receipts and
`stop_control_id`. Allowance state changes and receipts commit in one transaction.
A replayed Matrix operation returns its existing receipt and cannot clear a
newer stop. Inspection reports the current stop receipt ID. No production
migration has been applied; this schema is a required release dependency.

Concurrent copies of an allowance operation lock the allowance before reading
its receipt. The first applies the change; later copies return that receipt.

PR #119 supplies proposal-bound tool grants and revocation; #120 connects the
host/listener to each explicitly bound owner-role store. The tests in
`test_owner_being_stores.py` run host inspection and Matrix work recovery,
baseline proposal/grant and revocation against real PostgreSQL roles with fake
Matrix. These entry points do not depend on Prime or inference. Remaining work
includes production service configuration, complete inspect/cancel coverage,
and Prime birth/rebirth provisioning.

Reviewed #121 adds append-only admission reconciliation receipts through model
database owner privileges. Inspect the outstanding admission, establish what
happened externally, then name its known/lost disposition and your reason.
An unstarted admission can only be lost. The same operation replays only the
same full command. This neither re-executes the action nor fabricates its output. The runtime
preserves a known output already saved before settlement; otherwise it states
that the original output is unavailable.
Reconciled duration counts its whole reservation for the following rolling hour;
previously unknown monetary charges remain counted. Migration
`010_tool_reconciliations.sql` and the status client/API must deploy together.
They are tested offline, not installed by this change.

Pending inside actions retain their work ID and execution position when audit
records are added. Only model/tool records advance the transaction position;
inspection or stop records do not. This prepares runtime retry identity for
owner recovery without granting recovery authority. A field named
`owner_recovery` in agent-writable steps does not override a resource stop.
Migration `011_owner_recovery.sql` and the being API supply that transition and
receipt. Both runtimes match the receipt kind, hash and position to the server's
latest stop and its actual place in saved steps. Agent-authored steps or queue
payloads do not supply this authority. The receipt permits resuming the same
work; it grants no budget, membership, tool access or context capacity. Existing
checks run again before inference or effects.

A resumed work that is refused again appends a new stop, even for identical
refusal text. Its earlier receipt cannot lift that new stop. The first budget
stop retains its existing notice/report transaction IDs; later stops add their
saved step position. Delivery retries reuse each stop's saved report and IDs,
without another model call. Historical steps and findings remain intact.
`test_runtime_work_recovery.py` exercises both sides and stop kinds, including
pending actions and lost report acknowledgements. `test_runtime_recovery_receipts.py`
checks interpretation of receipts returned from a real disposable PostgreSQL
store. These tests do not establish production migration. Owner entry-point wiring has separate tests in `test_owner_being_stores.py`.

A resumed `send_matrix` checks current joined rooms before dispatch instead of
using the context cache, which is empty after process restart. A refused target
is recorded as a tool error. This membership check is not atomic with the send;
the homeserver still enforces membership when it handles the transaction.

A pending inside action uses the incoming events saved with its original model
decision. Messages that join later remain available to the next decision; they
cannot change a pending reply's destination or an outside request's causes.
Duplicate/unassociated invocation IDs and missing/ambiguous source records refuse
before pending effects or inference. Historical records without a saved decision
context can resume only if their work contains a single unambiguous queue event.
Other malformed work stays on the existing visible retry/error path for inspection;
this does not supply an automatic history repair or owner recovery authorization.

The queue API keeps its own event ID, kind, source key, assignment attempt and
queue time authoritative. An event's original payload is also available under
`payload`; a legacy dialogue turn ID is `payload.id`, not the queue ID.
Saved inside decisions from before this envelope was added can resume only if
all previously recorded event fields still match exactly. A changed or formerly
shadowed server field requires inspection; the runtime does not guess its source.
