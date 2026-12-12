## Context

The broker already stores exact pending payloads and publishes them with a stable
receipt key. Different turns create different keys, so exact-content duplicates
can currently receive separate approvals (#40).

## Decisions

Under SQLite BEGIN IMMEDIATE, first resolve any existing key, then find the oldest
unresolved proposal with the same actor, repository, endpoint and canonical JSON
payload. Store a durable key alias when reusing that proposal. Capacity counts
proposals, not aliases. Include a content lookup index for unresolved proposals.

Resolve aliases before authorization/dispatch so retries after approval use the
original receipt, including across restart. A changed payload under an alias is
refused. An unknown original receipt remains unknown through every alias. A
released original key remains retired; new proposals do not deduplicate onto it.

Only unresolved proposals deduplicate; a fresh key after completion can represent
a deliberate repeat. Existing duplicate rows are not silently collapsed because
operators may already hold their IDs. Review those before approval if any exist.

## Risks and rollback

Aliases retain history and must be included with broker state backups. Rolling
back to code that ignores aliases can duplicate retries; stop publication first
and reconcile pending state before a downgrade. No database is currently activated
by this change. The schema extension creates a table/index without deleting data.

## Verification

Offline tests cover different keys, simultaneous submissions at capacity one,
post-approval retries after restart, actor/destination/content separation and
unknown outcomes. No real GitHub publication is required. This implements the
pending-approval scenario under the foundation's private-destination grants.
