## 1. Reconcile contracts

- [ ] Map each proposed requirement to existing code, tests, missing behavior, and source decisions.
- [ ] Resolve voice/Prime identity and the default room and disclosure policies.
- [ ] Create bounded implementation issues linked to scenarios; preserve the established PR gates.

## 2. Prerequisites for Prime activation

- [ ] Implement principal authentication and content-bound lifecycle approvals with expiry, revocation, and replay checks independent of agents.
- [ ] Implement and verify the MCP core: authenticated discovery, scoped attachment, dialogue, lease generations, and recovery before Prime activation (full migration is below).
- [ ] Implement the unique Prime reservation and principal-only recovery with worker/credential fencing.
- [ ] Test forged approvals, changed declarations, revoked approval, concurrent bootstrap, and loss of Prime.

## 3. Bootstrap Prime and establish the lifecycle API

- [ ] Define the birth/return schema, Prime reproduction grant, and recorded user authorization.
- [ ] Implement human-authorized, single-Prime bootstrap through the same resumable lifecycle API used for later births and returns.
- [ ] Test interruption, duplicate requests, bootstrap authority consumption, and explicit recovery without duplicate Prime identities.
- [ ] Birth and verify Prime first; block activation of other births and rebirths until Prime is ready.
- [ ] Route every subsequent birth and rebirth through Prime and the lifecycle API, with bounded readiness evidence and applicable release approval.
- [ ] Enforce relationship, raw-data, retrieval, derived-memory, and disclosure boundaries.
- [ ] Establish baseline scoped source inspection and issue participation for members (#36).

## 4. Restore the coding members after Prime

- [ ] Inspect Gemel's deployed configuration, identities, history, and pending work.
- [ ] Implement and verify cox Matrix input/output and restart continuity.
- [ ] Specify standing-PR behavior for Gemel.
- [ ] Resume lanes one at a time through the lifecycle API under the applicable release authorization.

## 5. Bring member capabilities forward

- [ ] Return Twitterbots with preserved identities and records, using bounded live checks.
- [ ] Inventory and connect ocsky observations and historical media with provenance.
- [ ] Adapt voice/Twilio and realtime text to the core continuity contract; verify a bounded call and reconnect.
- [ ] Add communications synchronization and negotiated-importance behavior.
- [ ] Specify Ledger and the school view with private outside/inside data boundaries.

## 6. Deliver the installation

- [ ] Separate product code from installation configuration and pin component versions.
- [ ] Define initial hosting, preflight, migration, backup/restore, and rollback contracts.
- [ ] Verify a second isolated installation with synthetic data before importing personal records.
- [ ] Record accepted scenario evidence, reconcile specs, and archive completed changes.

## 7. Complete outside attachment migration after the core prerequisite

- [ ] Specify MCP tool/resource schemas, protocol negotiation, errors, and client compatibility.
- [ ] Verify native clients' supported authorization flows; define trusted issuer/subject mapping and workload provisioning.
- [ ] Implement scoped discovery and atomic attachment leases with generations, renewal, detach, and authorized takeover.
- [ ] Implement attributable handoffs, delivery IDs, acknowledgments, replay, and unknown-outcome reconciliation.
- [ ] Establish separate codex-maker and claude-maker insides and connect interactive sessions to each.
- [ ] Verify simultaneous attachment, stale-session rejection, expired credentials, and takeover during outstanding work.
- [ ] Verify turn-bound clients and notification-capable clients without assuming background execution.
- [ ] Adapt Skywatch and other custom outsides to MCP clients with restart and permission evidence.
- [ ] Specify attachment-scoped media grants for voice and artifacts, including revocation behavior.
- [ ] Add MCP identity, attachment, and dialogue verification to the birth procedure.
