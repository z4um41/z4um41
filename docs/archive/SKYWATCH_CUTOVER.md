# Skywatch reference cutover preparation

> **Historical.** This document records an earlier state of ZAUM. Where it disagrees with
> [`ARCHITECTURE.md`](../ARCHITECTURE.md), the architecture holds. See [`README.md`](../README.md) for what is current.

This inventory follows PR #105 and issues #93, #98 and #99. It describes the
repository candidate, not installed host state. Do not execute a cutover until
Prime provisioning, resource admission, peer review and Owner's release approval
are complete. Record the exact approved revision and installation in the final
release proposal; this document does not supply either approval or configuration.

## Changes the release must make explicit

| Surface | Current repository deployment | Reference requirement |
|---|---|---|
| Outside command | `deploy/skywatch-planes.service` runs `outsides.planes.run` with `beings/skywatch/outside.json`. | Run `outsides.planes.reference_main` with the lifecycle-produced configuration. Do not run both processes against the same queue, watches or spool. |
| Inside command | `deploy/skywatch-inside.service` runs `inside.run` with the legacy inside configuration. | Keep that entrypoint, but supply the lifecycle-produced four-field configuration and live tool grants. The example JSON's tool list does not grant authority. |
| Outside credentials and dialogue | The unit supplies `outside-key`; the legacy outside uses Matrix for its private pair dialogue. | Run the store-backed reference outside with its admitted `outside-key` and Being API endpoint. It has no Matrix account, token, homeserver or sync cursor. Keep the key in systemd credentials, separate from its self/history/archive data. The Being API queue is its only Zaum command/control channel. |
| Inside writable state | The unit uses `DynamicUser=yes`, `ProtectSystem=strict` and `StateDirectory=zaum/skywatch-inside`. | Place the inside self file and dialogue stop receipt in its writable state directory, or explicitly approve another writable path. The example `/var/lib/zaum/skywatch-reference/inside-self.json` is not automatically writable by this unit. |
| Outside state | The unit provides `StateDirectory=zaum/skywatch-planes`; the legacy runner persists its Matrix cursor and work state. | Reconcile legacy cursor/work state with the Being API queue before cutover. The reference runner has no Matrix cursor; preserve its identity, pending work/finish and maintenance records on restarts. Do not invent an initial Matrix cursor for the outside. |
| Outside self | No legacy side-specific self file is configured. | Initialize the identity-bound outside self file through the approved lifecycle plan. Its adjacent `.dialogue-stop.json` is owner-control state, not disposable cache. |
| Spool | `beings/skywatch/outside.json` names `/var/lib/zaum/skywatch-planes/spool`. | Retain that data or explicitly migrate it. The example names a different directory; copying the example unchanged would leave the old pending uploads behind. Validate the chosen limits against existing files before activation. |
| API/schema/configuration | Existing service versions do not establish support for candidate contracts. | Pin compatible being/model/memory/web revisions, required schema migrations, exact grants, explicit embedding limits, `archive_read_limits` in `beings/skywatch/runtime.json` (currently absent), route profiles and allowances. The candidate own-dialogue semantic index also requires migration 015 on Skywatch and Prime; it grants `zaum_memory` CONNECT plus SELECT on `being.dialogue` only through each `*_memory_reader` role. These are not applied host changes. No agent starts while prerequisites are incomplete. |

The legacy per-being API still exposes session start/end behavior, and
`tests/integration_dialogue_api.py` checks that old contract. The reference
inside uses continuous Matrix dialogue and has no `end_session` tool. Keep the
legacy API route and compatibility test while unconverted agents still use
them; Skywatch's cutover must not retire a shared API used by Roe or the doctor.

The reference outside receives pair messages from the Being API queue and sends
only to its paired inside through that dialogue. It does not receive the inside's
Matrix conversations, other rooms, or Matrix semantic memory. Its first watch
and spool batches are due immediately; account for those calls in the approved
trial limits. A startup failure is not proof that no earlier startup action
occurred: inspect saved state and receipts before retrying.

## Why the deployed unit is not switched in this candidate

The checked-in reference JSON files are fixtures, not deployable configurations:
they contain `example.invalid` identities/endpoints and placeholders. They must
not be copied into the installation. `lifecycle.provisioning.Provider` is still
a protocol; the owner listener and host command do not configure a real
provider, and `apply-plan` refuses when one is absent. The lifecycle tests
inject `FakeProvider`, which cannot provision the inside's Matrix identity or
room access, credentials, service files, database roles or grants on a host.

Therefore `deploy/skywatch-inside.service` and
`deploy/skywatch-planes.service` intentionally remain on the existing
configuration and entrypoint in this offline candidate. The outside's new Being
API transport is tested locally, but no deployment broker/provider yet
provisions its production credentials, service configuration or API admission.
The inside still needs its own lifecycle-produced configuration and writable
self/stop paths. Keep this as an explicit incomplete #97/#98/#99 cutover item:
finish the authorized provider and owner controls, prepare lifecycle-produced
configuration and credentials, migrate or reconcile saved work, then update the
units and remove superseded entrypoint/config assumptions in one reviewed
release package. Do not present reference examples or fake lifecycle tests as
evidence that this switch is executable.

## Preserve data and reconcile pending work

Before changing service definitions, capture a consistent recovery set while the
agent processes are stopped under the approved release procedure. Include the
being database, model allowance/admission records, both sides' state and self
files, stop receipts, spool metadata and unsynced payloads, approved configuration
and unit definitions. Record hashes and backup locations without copying secrets
into GitHub. The receiver database and its collection services are separate from
the agent process; changing the agent does not authorize stopping collection or
resetting its data.

Inspect these records and attach their disposition to the release proposal:

- **Outside queue and active work.** New outside work must contain exactly one
  `world` or `dialogue` event. The candidate refuses empty/mixed legacy batches or
  an unsupported pending head before changing its lease. Do not delete, split,
  reassign or skip them by hand. A reviewed owner recovery/set-aside path is a
  prerequisite if such records exist. Retain the original records and receipts.
- **Inside saved state and pending events.** `Inside.run` imports legacy `pending`
  entries into the queue before removing them from its state file. Inspect their
  identities and payloads before adopting that state. Do not clear `pending` to
  make startup succeed. Preserve the inside's Matrix cursor; a fresh cursor must
  have an explicit history-boundary decision, not silently skip existing
  messages.
- **Outside pair dialogue.** Inventory the legacy outside's Matrix pair-room
  events and cursor, then reconcile the pair's needed history into the Being API
  dialogue store through a reviewed migration. Preserve source IDs, timestamps,
  delivery receipts and pending messages so cutover does not lose or duplicate
  pair work. Do not grant the outside the inside's Matrix history as a shortcut.
- **Schedules.** `deliver_schedules` accepts the self sentinel or the admitted
  self room, and rejects other destinations. Inventory existing reminders,
  cadence, destination, text and delivery receipts. Owner-approved migration must
  express reminders as messages to the self room; old schedules addressed to Owner
  must not silently become authorization for automatic reports.
- **Spool.** Check unsynced items, metadata/payload sizes, non-regular files and
  scan/item limits. The bounded adapter refuses invalid or oversized data; it
  does not repair it. Never evict unsynced data to satisfy a new limit.
- **Histories and semantic memory.** Preserve raw observations, Matrix events,
  archive provenance and existing history. Do not wipe conversational summaries
  or vector chunks as part of this cutover. Any targeted invalidation is a
  separately authorized operation with source provenance.
- **Unknown admissions and pending finishes.** Inspect saved results and owner
  receipts. Never reset operation IDs, reservations or runner maintenance state
  to bypass an uncertain outcome. Reconcile through the reviewed owner controls.

## Activation and rollback gates

The final proposal must establish Prime first, then apply Skywatch's confirmed
plan through the same lifecycle path. Include exact Matrix identities/rooms,
birth cursors, memory scopes, tool-definition digests and grants, limits and
allowances. Example numbers and placeholder IDs are not approved values.

Install the reviewed deployment safeguards before a merge that can deploy shared
runtime code. The 2026-11-15 host snapshot in `REFERENCE_READINESS.md` found the
candidate safeguards absent and Skywatch running; resolve issue #122 and recheck
state at release time. A dashboard or an old snapshot cannot establish that the
processes are now stopped.

Prepare rollback as a stopped recovery operation. Restore compatible code,
configuration and unit definitions together; assess database/state compatibility
before any restart. Do not blindly restore a pre-trial database snapshot: it could
lose new Matrix delivery receipts and allowance reservations and repeat effects.
Retain post-cutover evidence and reconcile it before choosing a rollback boundary.
Do not promise reversible schema migration without testing that exact downgrade.

Only after these steps have a reviewed implementation and offline evidence should
#99 name the finite live trial, stop conditions and expected observations for
Owner's approval. This inventory alone does not close those gates.
