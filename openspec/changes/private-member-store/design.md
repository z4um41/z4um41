## Evidence and intended experience

Owner's example is an agent obtaining account data and keeping it for later use.
The desired experience is: acquire a value, store it in the being's namespace,
receive a reference, and use or retrieve it later under the being's grants. Routine
operations within a standing grant need no new per-operation human approval.

Current `inside.run` consumes operator-supplied credentials and the API clients
sign requests. Those mechanisms identify callers; they are not an encrypted
agent-managed store. `docs/BEINGS.md` defers wallets, while the earlier Zaum tree
contains wallet code. Wallet migration and activation need separate evidence.

## Identity and ownership

Derive installation, member and side from verified server-side identity. Never
choose an effective namespace solely from a model's `member` argument. Both sides
can receive permissions to the same member namespace, with different operations
allowed. Stable member identity outlives a transient outside attachment. Attachment
generation/expiry checks still apply to attached clients.

Separate create/update, ordinary-data read, metadata listing, credential use,
explicit reveal, deletion and grant administration. A reference is an identifier,
not bearer authority. Prime, makers and Matrix-connected peers receive no implicit
cross-member read grant. Operator recovery and administrator trust are explicit
parts of the installation policy, not described as impossible access.

## Data and credential paths

Store arbitrary bounded private data with a content type, version and encrypted
value. Private labels/keys are sensitive too: encrypt them or use a keyed lookup
index. Publish only opaque IDs and permitted metadata to ordinary audit records.
Limits, retention and supported content types are explicit visible settings.

Ordinary private data can be returned to an authorized reader and included in its
private context under the applicable retention/diagnostic policy. It remains
subject to source/disclosure restrictions; encryption at rest does not authorize
sharing it with another being.

Credential entries use an opaque reference for routine work. A trusted adapter
resolves that reference for a named service/account and permitted operation, then
returns a result without the credential. The service checks the current actor,
namespace, grant, destination and operation at use/dispatch. The reference cannot
be used to send credentials to an arbitrary URL chosen by the model. Redirects,
request headers, error bodies and adapter output belong to the same boundary.
An explicit reveal grant is separate from ordinary use; a reveal channel must
have a reviewed recipient and retention policy before it is supported.

## Acquire before ordinary logging

A protected acquisition operation accepts a credential directly from the trusted
outside connector, browser integration or human input channel and writes it before
returning a reference. The value must not first pass through model-visible tool
arguments/results or normal transcript/capture middleware. Avoid claiming that
redacting a value after those components have stored it removes the earlier copy.

Browser/phone screenshots, DOM dumps, clipboard captures, OCR, exceptions and
network traces can contain a newly issued secret. Each supported acquisition path
needs an explicit capture mode and redaction/omission boundary before persistence,
not a model instruction to keep it private. If that path cannot prevent capture,
report it unsupported rather than promise secret-free acquisition. This does not
retroactively clean existing history.

The doctor's existing access to full model-call diagnostics remains intact for
those records. It is not access to vault values. Credential operations bypass
ordinary full-text request/response logging; audit actor, entry/version, operation,
outcome and time without plaintext, private labels or decryptable request payloads.
Use synthetic canary values to verify the whole path, including failure handling.

## Persistence and cryptography

Use a maintained authenticated-encryption implementation or managed service, not
custom cryptography. Bind ciphertext to installation, member, entry, version and
content purpose so moving records cannot change their owner or interpretation.
Specify key wrapping, nonces, key versions and associated-data encoding in the
implementation design before accepting real values. Missing keys or authentication
failures are errors; never fall back to plaintext storage.

Keep wrapping/decryption authority separate from database and backup access.
Encryption at rest protects only the stated boundary: an administrator who can
change the service or extract its decryption authority may still obtain plaintext.
It does not undo an earlier authorized reveal or prove protection against that
administrator. Human lifecycle-approval keys are outside this facility.

Versioned compare-and-set updates prevent lost writes. Idempotency binds actor,
namespace, operation and exact content intent without storing plaintext in receipts.
A lost response retries the same operation, not a new version or another secret.
Deletion makes later reads/use fail; retention of historical versions, backups and
key material is explicit. Do not call ordinary deletion cryptographic erasure.

Rotation and restore preserve entry identity/version and scope. A restore must
reconcile later revocations/deletions before serving restored values; an old backup
must not silently restore revoked access. Test actual decryption and access policy
after recovery, not just that ciphertext files were restored.

## Integration and sequencing

1. Confirm the supported acquisition path, storage/key backend, trusted operator
   boundary, version model and initial scopes. Record exact dependency versions.
2. Implement isolated storage/admission tests with synthetic identities and values.
3. Integrate one outside adapter and its protected logging/capture path; expose
   discovery facts and reference-based tools to the inside through Zaum API/MCP.
4. Verify rotation, restore, revocation and lifecycle readiness using synthetic data.
5. Obtain review and applicable deployment approval before a bounded real trial.

Prime's birth plan can eventually declare a namespace and scoped grants; activation
must verify them if required by that plan. Do not birth another being to test this
facility ahead of Prime. Existing members can gain the capability through reviewed
migration, preserving their current identities and private records.
