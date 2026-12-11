## ADDED Requirements

### Requirement: Bootstrap reservation requires content-bound principal evidence
The store SHALL verify a versioned signature from a configured principal key over
installation, operation, action, member, full declaration digest, principal,
nonce, issue time and expiry before reserving Prime. Unsupported actions SHALL
be refused. A reservation SHALL NOT provision resources or activate a member.

#### Scenario: Agent invents or changes approval
- **WHEN** an approval lacks a valid configured-principal signature or its declaration differs from the signed digest
- **THEN** no operation, nonce binding or Prime reservation is created

#### Scenario: Unsupported lifecycle action
- **WHEN** an approval asks this initial store for birth, rebirth or recovery
- **THEN** it is refused without treating the request as bootstrap

### Requirement: Reservation is atomic and idempotent
The store SHALL reserve at most one Prime per installation and bind a nonce to
one operation. Exact authorized retries SHALL return the existing durable record.
Storage failure SHALL NOT leave a partial reservation.

#### Scenario: Concurrent bootstrap
- **WHEN** two independently authorized operations race to reserve Prime in one installation
- **THEN** one succeeds and the other fails before external effects, with only one operation and nonce binding retained

#### Scenario: Restart and retry
- **WHEN** the store is reopened and the same still-authorized approval and declaration are submitted
- **THEN** the existing reservation is returned without a duplicate operation

### Requirement: Withdrawal does not erase Prime continuity
Authorization checks SHALL reject expired approvals, removed principal keys and
durably revoked nonces. These failures SHALL NOT release the Prime reservation.
The store SHALL NOT expose a reset, activation or recovery bypass.

#### Scenario: Approval revoked after reservation
- **WHEN** the store restarts after revocation
- **THEN** the original approval remains refused and a different bootstrap cannot claim the installation's reserved Prime slot

### Requirement: Installation records remain independent
Reservation, nonce binding and revocation SHALL be scoped to the configured
installation. The same operation or nonce identifiers in another installation
SHALL NOT inherit authority or revocation from the first.

#### Scenario: Two installations use the same identifiers
- **WHEN** two separately configured principals authorize their own installation's Prime with the same operation and nonce IDs
- **THEN** each installation can retain its own reservation, cross-installation submission fails, and revoking one approval does not revoke the other

#### Scenario: Concurrent exact retries
- **WHEN** two callers submit the same still-authorized operation concurrently
- **THEN** both receive the same reservation with one operation and one nonce binding
