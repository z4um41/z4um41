## Scope and relationship to the foundation

This slice implements authorized intent and uniqueness for bootstrap only. Its
sole operation state is `reserved`; it cannot represent readiness or activation.
Later births, rebirths and recovery are refused rather than mapped to bootstrap.
No runtime imports this module. Existing manual scripts remain migration inputs,
not authorized paths for birthing another member before Prime.

## Principal evidence

The trusted caller configures principal public keys separately from submitted
approvals. Each signature covers a domain-separated version-1 JSON object with
installation, operation, action, member, declaration digest, principal, nonce,
issue time and expiry. The entire declaration is hashed, including capabilities,
connections, remit and resources. Semantic validation of the birth declaration
remains a subsequent gate; a reservation is not proof of a valid deployment.

The byte encoding is UTF-8 sorted-key compact JSON, without Unicode normalization,
with only integer numeric values. It is explicitly not JCS. Unknown approval
fields and unsupported versions/actions fail. Times are UTC epoch seconds and
expiry is exclusive. No configured key means no authorization. A key supplied by
an agent or the GitHub maker App is not principal enrollment.

No real key is enrolled by this change. Selecting an existing human-authentication
flow and verifying ownership during enrollment remain prerequisite work. Tests
use generated keys. The signature utility prepares bytes, not an authorized
signing service. A future approval UI must show the exact declaration and bind
its independently authenticated confirmation to this record.

## Storage and concurrency

SQLite BEGIN IMMEDIATE serializes reservation, nonce insertion and the unique
installation-to-Prime row. Foreign keys and full synchronous writes are enabled.
The same operation and identical approval/declaration return the existing record
only after current authorization is rechecked. Another operation using the nonce
fails. Another Prime reservation fails. An injected storage error rolls back the
entire reservation, with no partial operation or nonce left behind.

A revoked or expired approval does not release a Prime identity. There is no
reset/delete method and no approval-renewal method in this slice. Recovery must
later bind the existing identity and fence its workers before activation.
Unsupported recovery fails rather than pretending reservation is recovery.

The local revoke method is trusted operator-only infrastructure: no remote or
agent route exposes it. It can withdraw a nonce before submission and cannot
remove revocations. Authorization checks re-read revocation state and use the
currently configured public key. The result is not a reusable dispatch permit;
a future effect worker needs its own atomic admission and dispatch fencing.

Schema initialization is for a new store; upgrades will need explicit versioned
migrations before deployment. The future service must provide private storage
permissions, authenticated access, retention, backup/restore, revocation admission
and audit access controls. No private production declaration enters this test store.

## Verification and remaining work

Tests cover forged signatures, altered approval fields and full declarations,
expiry, unknown/removed principal keys, nonce reuse, exact restart retry, conflicting
operation content, pre-submission and post-reservation revocation, concurrent
bootstrap and rollback on a database failure. These establish the local store
contract only, not HTTP auth, human identity, provisioning or end-to-end recovery.

Remaining #35 prerequisites: human auth/enrollment and content approval UI,
authenticated API admission, MCP discovery/attachment/dialogue, effect checkpoints
and unknown-outcome reconciliation, principal-only Prime recovery with fencing,
readiness evidence and activation. Prime must not activate before those gates.

Peer review precedes merge under Owner's standing authorization. There are no live
effects to roll back; removing the unused module does not change existing beings.

Independent-installation tests also exercise the same operation/nonce identifiers
in one physical test database with distinct configured principal keys. This
verifies SQL scoping, cross-installation refusal and isolated revocation; it is
not a second deployment or an API access-control test. A concurrent exact-retry
test complements the competing-bootstrap test. Existing reservations still
require a valid signature on retry.
