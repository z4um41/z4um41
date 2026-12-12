## Evidence and scope

At main e12c3bb, `LifecycleStore.reserve_prime` binds the entire declaration but
checks only its ID. It records `reserved`, not provisioning or readiness.

`tools/birth.py` takes SQL templates and runtime defaults from the current Roe
tree, writes into the checkout, and leaves existing runtime/origin files alone.
`tools/birth_host.sh db` skips all migrations if a database exists. Its `units`
step enables the being API, restarts the model API and publishes a tailnet port.
These behaviors do not provide a reproducible plan, resumable migrations or
separation between preparation and activation. Do not invoke these tools from
the future lifecycle endpoint.

The first implementation targets Prime bootstrap on a declared Linux host with
PostgreSQL and systemd. It must report unsupported resource adapters explicitly.
This scope does not establish that other platforms or members use that layout.
MCP attachment and independently verified principal approval remain prerequisites
for live activation. A pure planner can be implemented and tested before them.

## Declaration envelope

Use an explicit `schema_version` and reject unknown fields at every structured
level. The following are required fields, not defaults inferred from Roe:

| Field | Meaning |
| --- | --- |
| `id` | Stable member identity, equal to the approval's member. |
| `installation` | Installation identity, equal to the configured store and approval. |
| `role` | `prime` for bootstrap; this is a request, not an installed capability. |
| `remit` | Purpose shown to the human approving the birth. |
| `inside` | Stable Matrix account, homeserver, explicit direct and room connections. |
| `outside` | Stable outside identity, implementation revision, execution mode and MCP attachment target. |
| `grants` | Separate discovery, contact, retrieval, disclosure and tool-capability requests. |
| `runtime` | Explicit model pointers, history/context settings and scheduling settings with their sources. |
| `resources` | Named host, database, role, artifact, credential-reference, service and endpoint intents. |
| `retention` | Named storage retention and backup/restore policy references with pinned revisions. |
| `origin` | Initial attributable account of this member, with source provenance. |

The schema implementation must enumerate supported fields within each row;
these rows do not authorize free-form executable dictionaries. Free text belongs
only in designated descriptive fields. No field accepts shell snippets, SQL,
Python module expressions or arbitrary filesystem paths as executable intent.
An implementation name resolves through a trusted, revision-pinned adapter
registry. Reject unsupported adapters rather than substituting a generic shell.

Validate identifiers for each target namespace, including derived PostgreSQL
roles and systemd unit names. Check collisions after derivation; validating only
the member's spelling is insufficient. Endpoints and file targets must fit the
installation policy's permitted hosts, roots and address scopes. Explicitly
reject path traversal, symlink escapes and configuration-line injection.

Secret material is not part of the declaration. Credential fields contain typed
references to an installation-owned scope and version, or a request to generate
a specific credential during provisioning. Secret values never enter generated
repository artifacts, plan receipts or approval display. Descriptive text may
still be private: schema validation cannot prove arbitrary prose contains no
secret, so declarations and plans remain private operator records by default.

## Resolve a plan without effects

The planner receives the declaration plus a trusted installation policy snapshot,
a pinned adapter bundle and explicit nonsecret configuration. It does not read
ambient runtime defaults, credentials or the current network state to fill gaps.
It returns a resolved package or a structured refusal. It writes no files, makes
no network calls and starts no subprocesses.

The resolved package records:

- The validated declaration, including its member ID.
- Planner/schema version, adapter bundle digest, source repository revisions,
  template blob digests and installation-policy digest.
- Every generated nonsecret artifact's bytes, target resource reference and
  digest. Display artifact diffs as well as permission and connection changes.
- A dependency-ordered set of typed resource steps, each with a stable step ID,
  adapter/version, exact inputs, expected ownership/configuration, allowed action
  (`create` or explicit `adopt`), and the evidence required to reconcile it.
- Explicit readiness and activation prerequisites. Preparation cannot contain
  service starts, public endpoint publication or capability activation disguised
  as file installation.

Treat external identity registration, room joins, credential issuance and network
publication as effects too. A resource that already exists requires an explicit
adoption intent and attributable ownership evidence. Do not adopt it merely
because its name matches. Record discovery observations separately from the
immutable plan, with their time and source; they can become stale.

Identical inputs produce identical bytes and digests. The compiler does not
silently reorder meaningful lists or normalize human text after approval.
Dependency cycles, undeclared references, duplicate IDs and target collisions
are errors. An unsupported or unresolved dependency prevents an executable plan.

## Bind approval to the resolved package

Approval version 1 already signs a declaration digest. The resolved package can
be the declaration submitted to that boundary, with its top-level `id` intact;
its complete bytes, including all plan artifacts and inputs, are then covered by
that digest. Do not add an unsigned adjacent `plan` field to the HTTP envelope.

This representation needs an explicit schema marker. The planner and future
executor must validate it rather than accepting any dictionary that the current
reservation store can persist. A legacy untyped reservation remains an intent
record; it cannot be dispatched. Never reinterpret or rewrite its signed data.

Before gated dispatch, verify the stored principal evidence again and compare
the actual adapter, policy and artifacts to the approved package. Changed bytes,
capabilities, targets or resources require a new principal-approved operation or
explicit renewal/recovery protocol. Current version 1 does not implement approval
renewal; do not work around that by deleting the reservation or changing its row.

An installation policy is an additional ceiling. An approval does not override
a revoked or narrowed policy. A policy change makes the old plan non-dispatchable
until explicitly reconciled and approved; it cannot silently rewrite the plan.

## Journal execution and uncertainty

Keep the signed intent immutable and store append-only attempts/evidence beside
it. Each step distinguishes `intended`, `attempted`, `completed`, `failed` and
`unknown`. An attempt records operation, step, plan digest, worker generation,
principal authorization check, timestamps and external idempotency/resource IDs.

Persist `attempted` before crossing the external boundary. A timeout, lost reply
or worker crash after admission is unresolved; it is not a confirmed failure and
must not cause blind replay. A restart reconciles external state through the
adapter and records evidence before deciding whether further action is safe.
A reconciliation result must identify the exact expected resource and properties.

A step cannot complete from narrative text alone. Database existence is not
schema readiness: verify role ownership, permissions, migration ledger and schema
expectations. A partial migration resumes from verified migration evidence;
conflicting content stops the operation. Preserve prior attempts and failures.

Authorization checks and worker fencing must be coupled to dispatch, not issued
as a cached reusable permit. Where an external system cannot enforce the fence,
record the remaining race and prohibit concurrent replacement dispatch until the
old attempt is reconciled. Revocation cannot undo an already issued external call.
Recording its eventual outcome is still allowed; further effects require current
authorization. Do not hold a SQLite transaction across an unbounded network call.

## Readiness and activation

Provisioned is not active. Activation requires verified MCP dialogue under the
expected identity, scoped grants, backup/restore evidence, declared dependencies
and a principal-only recovery/fencing path. Evidence binds the operation, plan,
resource and implementation revision. A model's statement is not readiness.

Only activation installs Prime's reproduction capability, and it does not confer
human approval authority. No other member birth/rebirth passes activation before
Prime. Existing Roe, Skywatch and modeldoctor continue under the migration rule.

Recovery preserves the one Prime assignment and history. This design does not
implement recovery by freeing a uniqueness row, reenabling bootstrap, or allowing
a failed operation to reserve a second identity.

## Delivery order

1. Review this contract and implement its complete strict declaration schema and
   pure planner with synthetic Linux/PostgreSQL/systemd fixtures.
2. Add versioned store migrations and the operation/step journal. Test crashes,
   conflicting observations and concurrency with deterministic fake adapters.
3. Implement one real adapter at a time against disposable local resources, with
   explicit ownership checks and interrupted-operation recovery tests.
4. Integrate #54's verified principal and MCP path, recovery and readiness checks.
5. Present the exact real Prime plan for authorization and release verification.

No production host action, secret enrollment, Matrix account or permission
change follows from merging this design.
