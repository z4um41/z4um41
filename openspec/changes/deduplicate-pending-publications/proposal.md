Approved: no

## Why

Issue #40 records that identical content submitted under different request keys
creates multiple pending approvals. Approving both publishes twice.

## What Changes

- Deduplicate unresolved proposals atomically by actor, repository, endpoint and exact payload.
- Retain submitted keys as aliases of the original publication and receipt.
- Preserve changed-content refusal, actor/destination isolation and unknown-outcome handling.

## Capabilities

### New Capabilities
- `github-publication`: identity and retry semantics for pending publication approval.

### Modified Capabilities

None. The foundation's audience-authority and pending-approval scenarios remain proposed contracts.

## Impact

GitHub broker SQLite schema, pending creation and retry resolution; offline tests.
No live activation, grants, infrastructure or member configuration changes.
