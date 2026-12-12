Approved: Owner, 2026-12-02, chat

# An envelope spend notice

Owner: "it can be $20, i just want to know as soon as it hits $5".

An owner can set a notice amount on the open installation envelope, without
reopening it. Funding reads show that amount. A notice changes no funding limit
or decision.

Spend means settled + reserved + unknown USD: settled cost plus the exposure
still held for in-flight or uncertain calls. This is the earliest honest figure
the ledger knows, not a claim that all of it has been billed. Capture the first
committed crossing as one durable notice per envelope and amount, including
when the owner sets an amount already reached.

Deliver through the API's stderr and the existing journal exporter to home-ops.
The line contains only envelope id, notice amount and spend. Retain pending
delivery across restart and exporter downtime. Widening the exporter's strict
contract is smaller than a sibling service: it already owns this journal cursor,
durable outbox and Cloud Logging connection.

Exactly once means one durable logical notice per envelope and amount; duplicate downstream emails from at-least-once delivery are acceptable.

The API emits zaum.envelope_notice with envelope_id, notice_usd and spend_usd
only. Emission receipts and exporter deduplication survive restart. The existing
journal-retention requirement still applies to exporter downtime. Delivery runs
independently of funding; a delivery failure is logged and retried.
No host or GCP changes are made by this PR.
