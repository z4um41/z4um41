# Design

## Four fields, assembled for one member and one side

| Field | Source | Contents |
|---|---|---|
| `self` | This side's stored self-description | One text value: whatever this side tells itself about itself. Optionally editable with a tool. |
| `situation` | Incoming message records, clock/turn records, conversation-history functions and passive semantic retrieval | Observable circumstances, the incoming message, separate conversation windows and relevant recalled memories. |
| `tools` | This side's actual available tool registry | One list, tool by tool: description and exact invocation/output tags and arguments. |
| `results` | Tool invocations in this run | Ordered returns, each tied to its tool and invocation, including errors and explicit memory retrievals. |

These are the only top-level logical context fields. Labels inside `situation`
keep sources distinguishable; they are not extra top-level prompts. Provider
system/user/tool roles and native function-call schemas are transport mappings
of this assembly. An adapter must preserve the four-field meaning and call/result
association, not invent a fifth hidden biography or instruction source.

`self` belongs to that side, not to a shared editable identity for every side.
A biography or autobiography may be what the side chooses to write there; they
are not separately appended fields. A message from Owner or a supervising being
is an attributed incoming message and later conversation history. Do not silently
rewrite it as the agent's own self-description.

## Messages start engagements

The inside has two input paths:

1. Matrix messages from people, agents, or itself.
2. Messages from its outside through their ongoing private Matrix dialogue.

These are two semantic sources over Matrix, not two required transports.

The bot can schedule a message to its future self. It supplies the body and
delivery time (and recurrence if requested). Scheduling machinery stores and
delivers that message through Matrix as a self-message. The message explains
why it wanted to wake; the context builder does not generate another explanation.
No scheduling agent or model is needed. The self-message must wake the bot even
though ordinary outgoing messages must not create an automatic self-reply loop.

An outside can answer an inside request or initiate a message because its world
interface received a push/feed event or a scheduled gathering task became due.
Its inside may arrange that task. Outside facilities differ; this contract does
not require every outside event to originate in Matrix.

The inside chooses whether to talk to its outside, speak in an authorized Matrix
conversation, or do neither and wait. It may execute any available tools, or none, whether or not it communicates. A wake,
a recalled memory or a tool result does not require publication. An outside
report is input to a conversation, not a message automatically forwarded to Owner.

## Continuous dialogue, finite turns and separate tasks

The internal dialogue persists between the two sides. Neither side opens or
closes it to grant the other permission to speak. Remove `end_session` from the
target tool set. Historical session IDs may remain references for existing
records, but they cannot gate future messages or erase conversation continuity.

A turn ends when the side finishes its engagement. Silence does not close the
conversation, cancel queued work or prevent a later answer. A task is separately
requested work; cancelling a task, if supported, is an explicit operation on
that task, not a side effect of ending a turn.

An outside can message its inside whenever it has something to say after being
triggered: by automation, a push, a subscription, a scheduled task, an inside
message, or completion of earlier work. It needs neither a pending request nor
an open session. This replaces the old restriction that only configured watches
may initiate outside messages.

## Modular agent and outside application

An agent consists of a standard inside paired with its distinct outside app:

```text
Shared Zaum runtime
  inside context assembly and tool loop
  Matrix messaging and scheduled self-messages
  history windows, summaries and memory retrieval
  persistent internal dialogue

Agent definition
  identity and configuration
  inside self-description and available tools
  connection to its own outside

Outside application
  outside self-description and context assembly
  specialized tools and dependencies
  world triggers, subscriptions and automation
  connection to its own inside
```

An owned outside can live in a dedicated folder with its own entry point,
dependencies and tests. Other outsides may be independently operated black boxes.
Neither code access nor a shared context/tool implementation is a universal
integration requirement. Our owned reference outsides use the four-field design
and expose extra non-Matrix instrumentation.

Matrix carries the authenticated private dialogue with the outside's own inside.
Prime administers admission and scoped connection authority. MCP is optional
inside an outside or an adapter; it is not the mandatory Zaum boundary.
The uniform registration/enablement mechanism applies to inside tools only.
Webspace is a future tool using this mechanism, not a runtime prerequisite.

The installation grants an outside access to its own inside's dialogue, not
other internal agents or private rooms. Enforce that grant at the controlled
boundary. This cannot prevent an external application from separately using
Matrix, MCP or any other service with independent credentials. Admission records
observable conformance, additional evidence and trust criteria separately; it
does not certify hidden conduct. Each evidence record names the rooms, events
and time window the trusted observer actually covered. A partial room timeline
or a current-membership snapshot cannot prove that no event occurred elsewhere
or earlier in the window. If a check's observation coverage is incomplete, record
it as unverified and do not report passing conformance or admit it as passing
evidence. Owner controls cover Zaum and its funded services, not a third party's
independent work or spending.

## Deterministic conformance for every agent pair

Use scripted model outputs and fake world/tool adapters to test the real
trigger, context, dispatch and delivery paths. Do not rely on a live model
choosing the expected action. Run the same contract tests for each agent's
configured inside/outside pair, not just one generic demonstration.

| Trigger | Choices to exercise | Evidence |
|---|---|---|
| Matrix message to inside | Message outside; send to Matrix; execute a noncommunication tool; execute no tools | Exact input/context, expected calls and delivery, no unintended sends |
| Internal message to outside | Message inside; use specialized tools without messaging; execute no tools | Exact dialogue input, correctly associated results, optional delivery |
| World automation/push to outside | Message inside without a pending request; tools only; no tools | Trigger accepted, no session prerequisite, correct optional inside wake |
| Internal message to inside | Message outside again; speak in Matrix; other tools; no tools | Same inside choices as a Matrix wake, with conversation continuity |
| Later message after either side was silent | Resume either direction | Dialogue remains available and prior context is retrievable |
| Outside attempts another Zaum route | Use installation-issued authority to address another member/private room | Access rejected at the controlled boundary |

Test combined tool use followed by communication as well as tools-only and
no-tool completion. No-tool completion must require no `do_nothing` invocation.
These tests establish machinery and boundaries, not the quality of conversational
judgment. They require no live phone action, real-world publication or paid model
call. An outside replacement must pass observable interface checks without changes to
the inside's core implementation. Inspect context/tool internals only when that
implementation is owned or supplies verifiable instrumentation; do not infer them
from a successful reply.

## Adoption order

Build Prime and Skywatch together using scripted inference and fake Matrix/world
adapters. Keep all live agents stopped. Activate Prime first, then rebirth
Skywatch through the same lifecycle API, only after Owner's release and finite
trial-budget approval. Doctor, Roe and other members are later work.

Prime starts with no autonomous creation authority: owner confirmation binds the
specific agent/tool creation, admission criteria, resources and separate grants.
The Matrix sender must be independently authenticated as the installation owner;
Prime's text saying that Owner agreed is not authorization. Revocation and replay
checks occur before effects. Future scoped delegation must remain inspectable
and revocable. The owner retains independent inspection, stop, cancellation and
recovery controls over all internal Zaum even when Prime cannot respond. These
owner rights do not grant other agents access to private conversations/memory.
Memory-operation inspection uses a separate database role that can read only
saved operation receipts and their indexed source chunks. The memory service and
Prime receive no membership in that owner role.

Resource limits are enforced outside inference for owned execution and funded
services. They include durable allowances across retries, concurrent requests,
schedules and restarts. No hidden provider fallback may bypass them. Expose
configured limits, sources, exhaustion and unknown charges without requiring a
paid inference call to stop. Values for a live trial require owner approval.

## Build situation from identifiable sources

Present the original incoming message body as one value, with its sender, time,
and conversation identity. For Matrix, read these from the event. For internal
dialogue, read them from the dialogue record. Keep multiple received messages
separately attributed if an implementation groups them. Current time and elapsed
time since this side's preceding engagement come from clock and turn records;
a first engagement has no invented previous-turn time.

Each relevant Matrix thread and each internal-dialogue conversation contributes
its own history window. An unthreaded room timeline has its own scope too. Show
recent messages verbatim, older messages in summaries, and increasingly old
history in broader summaries. Keep conversation identities and time spans visible.
Every summary links to the raw records or finer summaries it covers.

Conversation continuity must survive a change of wake source. A scheduled message
about a conversation, or an outside answer to a request made for that conversation,
brings the relevant conversation window into view. Do not require a new message
from Owner before his conversation can be loaded. Use recorded conversation links
where available, and passive retrieval for associations; do not fabricate links.

Incoming messages/observations also supply queries for passive semantic retrieval.
Place the returned private and authorized shared memories alongside that input in
`situation`, marked as recalled material with source, time and retrieval links.
A retrieval function may synthesize queries; it does not rewrite the incoming
message or turn a similarity match into a fresh observation. Empty results and
retrieval failures are distinguishable.

Memory tools provide active text and semantic search scoped to a thread, the
internal dialogue, or history with a particular person/agent across conversations.
They also expand summaries and retrieve original history. Their outputs enter
`results`. Passive and active retrieval enforce the same access boundaries,
including raw-source links. No caller acquires private memory merely by sharing
a room with its owner.

## Assembly cycle

```text
receive message or outside-world input
  -> load this side's self-description
  -> build situation from incoming data, clock, relevant history windows
     and associative memory retrieval
  -> enumerate this side's available tools
  -> start results for this run
  -> call the model
  -> execute its tool invocations and append their returns
  -> refresh current facts and any changed self/tool state
  -> call the model again with the same four fields
```

Keep incoming-message identity and conversation continuity through the run.
Results of earlier runs belong to retrievable history, not an ever-growing
current-run results field. Original records remain accessible when history is
summarized. Window sizes and retrieval limits are explicit settings; this design
does not select their values or introduce automatic memory deletion.

## Current implementation and reconciliation

The 2026-11-14 inspection of the deployed Skywatch code found that `_input` loads
Matrix history only for Matrix events in that work. Scheduled and outside wakes
can therefore receive internal-dialogue history without Owner's conversation.
The inspected 06:30 UTC wake sent directly to Matrix without asking its outside.
The runtime already has layered summaries, memory-search tools and recorded tool
results, but those pieces do not establish this assembled contract.

This proposal replaces the separate private scheduled-wake presentation in
`expose-current-wake` and the schedule-specific portion of
`repair-matrix-delivery` for the target design. Preserve their distinction between
private records and explicit publication; do not rewrite old schedule history.
Implementation must reconcile scheduled self-message recognition with existing
Matrix filtering and delivery behavior.

`advisory-summary-room` remains evidence of an advisory summary allowance, not a
completed context budget. `compose-work-results` may compact presentation while
retaining exact results and links; it must preserve per-run invocation identity.
The access boundaries in `deployable-swarm-foundation`/`relationships-memory`
continue to apply to all memory components. The separate development-reset work
is not a prerequisite for defining or implementing this assembly.

The existing `end_session` tool, ended-session message rejection and queued-work
abandonment conflict with the continuous-dialogue target. Migration must preserve
historical references and pending work without preserving those speaking gates.
The existing outside implementations and directories are a starting point, not
proof that independent packaging or the sole-inside boundary is complete.

## Price before funded work

A request's budget is explicit data, not an inference instruction. The owned
outside receives it with the request; its current accumulated cost and remaining
allowance follow the same request across wakes and retries. Quote each prepared
call using actual input accounting, route prices and bounded output assumptions;
record price source/time and distinguish estimate from billing. Surface this in
situation as well as enforcing it before provider dispatch. Summary calls count.
An unaffordable step stops without another paid call to compose an explanation;
return the accumulated records/findings and a deterministic stop reason.

Serializing the quote adds some input: calculate the final dispatch reservation
against the final serialized request and stated maximum output, not a stale
pre-serialization count. A model-visible quote is informative; independent
reservation is the hard limit. Unknown prices or uncertain charges never imply
free work. Different fallback routes need their own authorized quote/reservation.
