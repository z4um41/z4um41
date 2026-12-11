## ADDED Requirements

### Requirement: Private namespaces follow authenticated member identity
The store SHALL derive effective installation/member identity from verified
credentials and enforce separate operation grants. Matrix membership, Prime's
role and possession of a reference SHALL NOT confer cross-member access.

#### Scenario: Caller names another member
- **WHEN** an authenticated being submits another member's namespace or entry reference without a grant
- **THEN** the service refuses without returning its value, private label or existence metadata

#### Scenario: Both sides use their own namespace
- **WHEN** an inside or outside performs an operation allowed by its current grant
- **THEN** it can use the stable member namespace without another human approval for that operation

### Requirement: Values and sensitive labels are encrypted with integrity
Stored values and sensitive labels SHALL be protected with authenticated
encryption or a reviewed keyed lookup scheme for labels. Ciphertext SHALL bind
its owner, entry, version and purpose. Missing keys or failed authentication SHALL
fail without a plaintext fallback. Human approval-signing keys are excluded.

#### Scenario: Ciphertext is moved between members
- **WHEN** a stored record is substituted into another member's entry
- **THEN** decryption or ownership verification fails and no plaintext is returned

### Requirement: Private data retrieval differs from credential use
The API SHALL distinguish ordinary private-data reads, credential use and explicit
reveal. A credential reference SHALL require current authorization for the actor,
destination and operation at dispatch. It SHALL NOT grant arbitrary export.

#### Scenario: Agent uses a saved account credential
- **WHEN** the outside invokes an allowed adapter operation using its credential reference
- **THEN** the adapter consumes the value and returns the operation result without putting the credential into model context

#### Scenario: Reference is sent to a different service
- **WHEN** an operation attempts to use a credential for an ungranted destination
- **THEN** dispatch refuses before credential disclosure, including through redirects

### Requirement: Protected acquisition precedes ordinary persistence
Supported credential acquisition SHALL deliver values to storage without ordinary
model/tool transcripts, Matrix, captures, archives or diagnostic logs retaining
them. Unsupported acquisition paths SHALL be identified before claiming this
protection. The doctor's diagnostic grant SHALL NOT imply vault decryption.

#### Scenario: Signup returns a new credential
- **WHEN** a supported outside connector receives a synthetic credential
- **THEN** the store returns a reference and the value is absent from model calls, tool records, screenshots/DOM archives, Matrix and diagnostic logs

#### Scenario: Acquisition fails after receipt
- **WHEN** storing a received credential fails
- **THEN** errors and audit records report failure without retaining or echoing the credential

### Requirement: Updates and retries preserve exact intent
Writes SHALL use explicit versions and idempotency scoped to actor, namespace and
operation. Conflicting retries and stale updates SHALL fail. Receipts SHALL NOT
contain plaintext values. Limits and retention SHALL be explicit settings.

#### Scenario: Store succeeds but its reply is lost
- **WHEN** the same authorized request is retried
- **THEN** it returns the original version/reference without creating another value or mutation

#### Scenario: Two updates race
- **WHEN** two writers update the same expected version
- **THEN** at most one succeeds and the other receives a version conflict

### Requirement: Revocation and recovery preserve access boundaries
Later reads/use SHALL honor current grants, deletion and revocation. Rotation and
restore SHALL preserve member ownership and entry identity. Restore SHALL reconcile
newer revocations/deletions before serving values. Backup retention and the trusted
administrator boundary SHALL be documented.

#### Scenario: Backup predates a revoked grant
- **WHEN** the store is restored from that backup
- **THEN** it does not serve the restored values under the obsolete grant

#### Scenario: Key rotation and restore are exercised
- **WHEN** synthetic entries are rotated, backed up and restored
- **THEN** authorized reads succeed, unauthorized reads fail, and values/versions match the recorded recovery expectations
