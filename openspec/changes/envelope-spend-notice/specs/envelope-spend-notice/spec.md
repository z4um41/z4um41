## ADDED Requirements

### Requirement: The owner can set an informational spend notice
The owner SHALL be able to set the open envelope's notice amount without reopening
it. GET /v1/funding SHALL show it and the spend basis. Notice amounts SHALL NOT
change admissions, limits, stops or funding decisions.

#### Scenario: Set an amount on the open envelope
- **WHEN** the owner sets 5.00 on the open envelope
- **THEN** the envelope keeps its identity and limits and exposes the notice amount
- **AND** an inside or outside cannot change it

### Requirement: Record one crossing per envelope and amount
The ledger SHALL atomically record one notice when settled + reserved + unknown
USD first reaches the configured amount. Retries, restarts and later spend SHALL
NOT create another notice for the same envelope and amount.
Exactly once means one durable logical notice; duplicate downstream emails from at-least-once delivery are acceptable.

#### Scenario: Cross and continue
- **WHEN** committed spend reaches 5.00 and later exceeds it
- **THEN** exactly one durable notice records the first crossing
- **AND** further otherwise-permitted calls continue

#### Scenario: Set an amount already reached
- **WHEN** the owner sets a notice amount no greater than current spend
- **THEN** the same one-notice rule applies immediately

### Requirement: Deliver through the existing owner alert path
The API SHALL emit a fixed stderr contract containing only envelope id, notice
amount and captured spend. The existing journal exporter SHALL send it to
home-ops for a log-based metric and the owner's existing alert channel.
Delivery failures SHALL be visible and SHALL NOT gate funding requests.

#### Scenario: Restart and exporter downtime
- **WHEN** a committed crossing occurs before API restart or while the exporter is down
- **THEN** the pending notice or retained journal entry survives and is delivered when processing resumes
- **AND** retries refer to the same logical notice
