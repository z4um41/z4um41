Approved: no

> Supersession notice (2026-11-14, issues #92/#93): for Prime + Skywatch,
> [assemble-four-field-context](../assemble-four-field-context/proposal.md) is the
> controlling target. Mandatory MCP attachment, closable dialogue, doctor-first
> rollout and continued live operation are historical directions, not current
> requirements. Preserve reusable authorization and provenance invariants.

## Why

Zaum has working members and substantial history across repositories, but its
birth, deployment, authority, and memory contracts are not yet one reproducible
system. Owner's November 12 discussion establishes a small core around one person,
Prime-led reproduction, and deliberate private and shared relationships.

## What Changes

- Establish `z4um41/zaum` as the system's canonical specification and deployment home.
- Define Prime, voice/text, and the Gemel coding pair as the core capabilities.
- Birth Prime first through a human-authorized bootstrap of the shared lifecycle API.
- Route all later births and rebirths through that API, invoked by Prime with recorded user authorization.
- Define scoped Matrix relationships, private memory, and controlled disclosure.
- Make repository inspection and issue creation baseline member capabilities.
- Define optional communications members and specialized outside boundaries.
- Specify resumable births, continuity for returning members, and separate installations.
- Standardize all outside connections on a Zaum MCP attachment and dialogue contract.
- Give each interactive maker its own persistent inside, distinct from Gemel.

These are proposed contracts. This PR adds documentation and OpenSpec configuration;
it does not create accounts, run agents, migrate data, or deploy the system.

## Capabilities

### New Capabilities

- `swarm-core`: Prime, conversation continuity, and the coding member.
- `member-lifecycle`: authorized reproduction, return, activation, and retirement.
- `relationships-memory`: communication grants, retrieval boundaries, and disclosure.
- `member-interfaces`: heterogeneous outsides and baseline engineering feedback.
- `outside-attachment`: authenticated MCP discovery, leases, takeover, dialogue, and resume.
- `communications`: source synchronization, importance, and on-demand retrieval.
- `installation-release`: repeatable installation, component versions, and release evidence.

### Modified Capabilities

None: no reconciled OpenSpec baseline exists yet.

## Impact

The core runtime, birth tools, APIs, memory service, and deployment in this
repository need reconciliation. Gemel's cox needs a Matrix interface; its lane
workflow stays in Gemel. Voice/Twilio work starts from `z4um41/zaumai`.
Twitterbot and ocsky histories remain migration inputs. Private financial and
communication records remain installation data, outside the product repository.

Existing custom outsides must migrate to MCP clients one at a time. The proposed
contract does not claim native MCP attachment already exists in the current runtime.
