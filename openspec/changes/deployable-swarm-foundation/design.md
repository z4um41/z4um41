## Context and evidence

Source of intended behavior: Owner's discussion on 2026-11-12 in this session.
Current implementation inspected at zaum main `1430d92`; this is a code snapshot,
not a certification of the running installation.

- `inside/`, `apis/`, `history/`, and `outsides/` already supply the common runtime.
- `tools/birth.py` renders a member from a declaration, using Roe as its template.
  `tools/birth_host.sh` still leaves Matrix and infrastructure steps manual and
  skips database setup when a database exists, even after partial provisioning.
- `apis/memory/app.py` filters retrieval by current Matrix membership. Its header
  explicitly treats history visibility as shared. This is not yet proof of the
  stronger private-memory and derived-data boundaries proposed here.
- `infrastructure/beings.tf` names current members and site resources directly.
- `deploy/ci/README.md` and the workflow deploy main to Primary-Host and Workstation.
  Installation configuration and example configuration both exist in the tree.
- `docs/BEINGS.md` allows varied runtimes, but also describes upward visibility.
  Read access, contact permission, and permission to disclose now need separate grants.
- Gemel main `42cfb2a` supplies the coding pair and its cox. README work in
  gemel#233 records Matrix integration and standing-PR behavior.

## Decisions proposed

### One system repository, explicit component boundaries

Keep `z4um41/zaum` (currently checked out as `zaum-beings`) as the canonical
product repository. No new repository or immediate directory rename is needed.
Keep system-wide specs, core APIs, installation schemas, release manifests,
and cross-component acceptance evidence here. Keep Gemel independently developed;
record its compatible revision in the eventual installation manifest. Apply the
same rule initially to voice/Twilio: inventory and adapt the existing zaumai
implementation before deciding whether to move its code into this repository.
Do not duplicate authoritative component specs across repositories.

### Core and optional members

Prime coordinates the installation around its principal person and alone has
reproduction access initially. Voice/realtime text supplies the person's
conversational continuity. Gemel's cox joins Matrix as the coding member's inside;
its two lanes remain its own outside. Optional members include the Twitterbots,
ocsky, financial and school facilities, and source-connected communications agents.
Existing specialists can continue during this transition.

Voice may be Prime's own outside or a distinct closely related member. This
remains open; the continuity and permission contract must work either way.
Likewise, retain the existing collective-primary design as historical context;
this proposal does not silently create a second mandatory coordinator.

### Boundaries precede broad memory aggregation

Membership in a common room is optional. Sensitive members may communicate only
with Prime privately. A hierarchy does not grant blanket reads. Separate raw
outside storage, inside context, relationship messages, and common-room material.
Derived summaries, embeddings, caches, and diagnostics retain source restrictions.
Revocation can stop future retrieval; it cannot make an already authorized
recipient forget copies. State this limit and specify retention separately.
Prime's cross-domain knowledge requires explicit disclosure rules when it asks
another member to act. Matrix routing alone cannot enforce semantic disclosure.

### Birth is a recorded procedure

Separate a proposal, user authorization, provisioning, verification, and activation.
Retain the authorized specification and operation identity so retries reconcile
completed steps without duplicating members or discarding history. A returning
member keeps its identity and imports records with provenance. Ordinary inspection
and issue creation do not require reproduction authority.

### Deployability is a product capability

Separate product defaults from installation-specific identities, domains, resource
names, credentials, storage, and contacts. Ship a versioned installation manifest,
preflight, migrations, backup/restore, and stop/rollback procedures. Start with one
supported deployment topology before generalizing to every host platform.
another person's installation has its own principal, identities, grants, and stores;
sharing with Owner's installation requires explicit authorization.

### One outside connection contract

Owner's further direction on 2026-11-12: every outside connects through Zaum MCP.
Native MCP-capable sessions use that connection directly; custom applications
such as Skywatch and the Twilio voice outside implement MCP clients. Their
world-facing apparatus remains their own. The common boundary supports discovery,
attachment, handoff, internal dialogue, outcome reports, renewal, detach, and
explicit takeover. These are semantic operations; exact tool names and schemas
remain implementation work.

Codex-maker and claude-maker each have a persistent inside and an interactive
outside. Their insides participate in Matrix and decide what from a session to
communicate under the applicable disclosure grants. They are distinct from
Gemel's two coding lanes and shared cox. A session can end without ending its
maker; a new session attaches to that same inside and recovers its commitments.

Separate three principals in the record: the human or workload authorizing the
connection, the persistent being, and the particular outside attachment. Use a
supported delegated authorization flow for interactive clients and provisioned
workload identities for unattended processes. Installation configuration maps
trusted issuers and verified subjects to grants. GitHub App identity still
attributes coding operations; it does not by itself authenticate the human.
Existing signed API credentials are migration inputs, not an assumed MCP login.
Do not extract host-app credentials or assume host login is conveyed to our MCP
server. Verify actual client authorization support before choosing the flow.

Use an atomic lease and generation per named outside. One active interactive
session per maker outside is the default, not a ban on a being having multiple
named outsides. Explicit authorized takeover advances the generation. Check
attachment authority at admission and again before queued effects dispatch.
Maintain separate evidence for work already dispatched: revocation cannot undo
an external effect or stop an unrelated shell process. Surface uncertain work in
the handoff and reconcile it before repeating non-idempotent actions.

Negotiate client capabilities and protocol versions. A client that runs only
while responding to the user needs polling and expiry/resume semantics; it must
not be presented as an always-connected listener. Persist message identifiers,
acknowledgments, ordering, and attachment provenance for reconnect recovery.
MCP coordinates separately authorized media streams or large artifacts where
needed; it need not transport every audio frame as a tool result. Media access
must obey attachment scope and revocation too.

After Prime is born through the shared lifecycle API, attachment migration begins
with the interactive makers, then adapts custom outsides one at
a time. Keep their last working path until the replacement has explicit parity
and reconnection evidence; do not introduce an unreported runtime fallback.
Birth must provision the outside identity and attachment grant and verify an MCP
dialogue before activation. Matrix remains the inter-member communication plane.

## Sequencing and verification

First establish independently verified principal authorization, Prime recovery,
and the shared MCP attachment/dialogue prerequisites. Implement the lifecycle
API and birth Prime through it. Then restore Gemel and its Matrix connection;
use that capacity for subsequent issue slices.
Then return the Twitterbots, bring ocsky into the member protocol, and establish
voice/Twilio continuity as the central user experience. Design voice's contract
now so earlier infrastructure serves it. Add private specialists and validate a
second isolated installation before calling the product deployable.

Use fixtures and local checks before bounded live trials. Record a member's real
readiness from an observed exchange, restart continuity, and permission checks.
Do not infer deployment readiness from a spec validation result or an active process.

## Risks and open questions

- Current main merges deploy automatically. Documentation merge and release
  approval need explicit handling until a separate release mechanism is agreed.
- Map existing credentials and historical records to the now-distinct interactive
  maker and Gemel identities without replacing or conflating them.
- Select the supported initial hosting topology and required external services.
- Choose how narrowly user authorization may delegate future reproduction.
- Specify standing-PR behavior from first principles before adapting it.

## Rollback

This change adds only specifications and a README pointer. Reverting it changes
no runtime. Each implementation change must supply its own migration and rollback
plan, preserving member history and the last working installation.

## Prime-first lifecycle bootstrap

Prime's birth is the first real use of the lifecycle API. A human-authorized
bootstrap establishes one Prime, with recorded authorization, resumable steps,
and readiness evidence. Completion consumes bootstrap authority. Recovery resumes
that operation or uses explicit recovery authorization without producing another
Prime. Every subsequent birth or rebirth goes through the same API, invoked by
Prime under user authorization. Existing manual scripts can supply provisioning
steps but cannot bypass lifecycle or activation records. Shared infrastructure
can be prepared beforehand; no further member is activated before Prime is ready.

## Review resolutions

The lifecycle API verifies principal evidence independently of Prime. Its durable
record binds the approval subject, installation, operation, declaration digest,
expiry, nonce, revocation state, and effect checkpoints. An atomic unique Prime
reservation precedes external provisioning. The human can recover that same Prime
without Prime being available, fencing old workers and credentials; this does not
reopen bootstrap or authorize unrelated births.

The MCP core is a prerequisite to Prime activation, not a later exemption. Existing
roevweight, skywatch, and modeldoctor continue as they are; any later rebirth or
migration into the lifecycle goes through Prime and the API.

Issue #32's connection-derived reads are compatible with separate grant types:
policy may derive a read grant from a qualifying Matrix connection, but never for
private captures. The definition of qualifying connection remains an explicit
installation decision; sharing the all-insides room must not silently authorize
private archives. The modeldoctor full-call diagnostic grant from #28 is recorded
explicitly. Read authority does not confer disclosure authority.

Prompt wording cannot enforce semantic secrecy. Gateways enforce source reach,
recipient scope, and content-bound publication approval. An unrestricted writer
whose context contains private material cannot be certified safe by a deterministic
text classifier. For public or otherwise unapproved audiences, a privileged inside's free text
requires approval bound to exact content and destination until isolated publication
contexts exist. The principal can also explicitly grant a member standing
publication authority to a named private repository and audience. Owner's direction
that members file and discuss issues on the private Zaum repository supplies the
intended use; no blanket authority to other repositories follows. The gateway
checks repository identity/private visibility; operators reevaluate grants when
membership changes. Pending publications retain exact content, allowing approval
and result delivery without model resubmission or broker restart.
