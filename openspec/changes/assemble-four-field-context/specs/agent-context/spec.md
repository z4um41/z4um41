## ADDED Requirements

### Requirement: Each side uses four explicit context fields
Each member's inside and each owned reference outside SHALL assemble exactly four logical fields:
`self`, `situation`, `tools`, and `results`. Each field SHALL come from identifiable
stored state, incoming data, retrieval functions or recorded tool returns.
Provider-specific serialization SHALL preserve these meanings and SHALL NOT add
unaccounted biography, memory or instruction fields.

#### Scenario: Assemble either side
- **WHEN** an inside or owned reference outside prepares a model call
- **THEN** the assembly contains the four fields for that member and side
- **AND** each field's contents can be traced to its source or assembly function

### Requirement: Self is one side-owned editable value
`self` SHALL contain one stored text value expressing what that side tells itself
about itself. A side MAY have a tool to update that value. Edits SHALL affect that
side's subsequent context without changing another side's self-description.

#### Scenario: The outside updates its self-description
- **WHEN** the outside successfully invokes its self-editing tool
- **THEN** its next model call contains the updated value
- **AND** its inside's self-description remains unchanged

### Requirement: Inside engagement starts from one of two message paths
An inside SHALL wake from a Matrix conversation message or a message from its
outside through their private Matrix internal dialogue. It SHALL be able to talk to its outside, speak in Matrix,
or remain silent and wait. After either input path it SHALL be able to execute
any of its available tools, or none, with or without communication. Neither incoming
path SHALL automatically publish a response or forward outside content.

#### Scenario: An outside subscription produces an observation
- **WHEN** the outside sends a message after a subscribed feed, world event or scheduled gathering task
- **THEN** the internal-dialogue message wakes the inside with its provenance
- **AND** the inside can investigate, communicate or remain silent

#### Scenario: No communication is chosen
- **WHEN** the inside completes a run without a communication tool invocation
- **THEN** no Matrix message or internal-dialogue request is sent

### Requirement: A scheduled wake is a message to the future self
A bot SHALL be able to schedule its own message for later delivery. Scheduling
machinery SHALL deliver its supplied body through Matrix as an identifiable
self-message. This SHALL use the Matrix input path, not a separate private
schedule context path or an invented explanation from a scheduling agent.

#### Scenario: A self-message becomes due
- **WHEN** the requested delivery time arrives
- **THEN** the stored message is delivered through Matrix and wakes the bot
- **AND** situation presents its original body, sender, timestamp and conversation identity

#### Scenario: Ordinary outgoing message
- **WHEN** the bot sends an ordinary message without scheduling a self-engagement
- **THEN** the scheduling mechanism does not turn that send into an automatic self-reply loop

### Requirement: Situation presents actual incoming data and current facts
`situation` SHALL contain the original incoming message body, attributed to its
source and conversation, alongside mechanically obtained current facts such as
time and elapsed time since that side's preceding engagement. It SHALL distinguish
messages, observations, reminders and recalled material. Synthesized associations
SHALL NOT replace the original message or be presented as current observations.

#### Scenario: A scheduled reminder asks for fresh data
- **WHEN** the reminder arrives without any new outside observation
- **THEN** situation identifies it as a reminder and does not imply that data was refreshed

#### Scenario: First engagement
- **WHEN** no preceding engagement exists for the side
- **THEN** the elapsed-time fact states that absence rather than inventing a timestamp

### Requirement: Each conversation has an independent degrading history window
Situation SHALL present relevant Matrix threads and internal-dialogue conversations
with independently maintained history windows. Unthreaded room history SHALL have
its own scope. Recent messages SHALL be available verbatim and older history SHALL
appear at progressively coarser summary levels. Every summary SHALL retain links
to its constituent raw records or finer summaries, accessible through tools.

#### Scenario: Two conversations enter context
- **WHEN** a Matrix thread and the internal dialogue are relevant to a wake
- **THEN** each appears with its own identity, time spans, recent messages and summaries
- **AND** their records are not flattened into one undifferentiated conversation

#### Scenario: Expand an older summary
- **WHEN** the side follows a summary's source links through an authorized tool
- **THEN** it can retrieve the underlying messages or descend through finer summaries to them

### Requirement: Conversation continuity does not depend on wake type
The assembly SHALL make relevant conversation windows available for both Matrix
and internal-dialogue wakes. A scheduled self-message or outside answer linked
to an ongoing Matrix conversation SHALL bring that conversation into context,
without requiring a new message from its human or agent participant.

#### Scenario: An outside answers a question asked for Owner
- **WHEN** the answer arrives through the internal dialogue with a recorded link to Owner's conversation
- **THEN** situation includes the answer, the relevant internal-dialogue window and the relevant Matrix conversation window
- **AND** it does not treat the answer as a ready-made message to forward

#### Scenario: Follow up by scheduled self-message
- **WHEN** a scheduled self-message concerns a recorded ongoing conversation
- **THEN** that conversation's relevant window accompanies the reminder

### Requirement: Incoming experience passively retrieves associative memory
Before presenting new incoming experience to a model, the assembly SHALL derive
queries from it and retrieve relevant semantic memories from the side's private
and authorized shared stores. These matches SHALL appear alongside the incoming
experience in situation, with provenance, time and source-retrieval references.
Empty retrieval and retrieval failure SHALL remain distinguishable.

#### Scenario: A related earlier investigation exists
- **WHEN** an incoming Matrix or outside message yields a relevant authorized memory match
- **THEN** the match accompanies the message without requiring an explicit search call by the side
- **AND** the match remains labeled as recalled material rather than fresh evidence

#### Scenario: Shared memory is not authorized
- **WHEN** an associative query would match material outside the side's access
- **THEN** that material and its snippets or summaries do not enter context

### Requirement: Active memory access is available through tools
Available memory tools SHALL support text and semantic searches scoped to a
Matrix thread, internal dialogue, or history with a particular person or agent
across conversations. They SHALL support retrieval of original conversation
history and expansion of summaries. Active retrieval and source-link reads SHALL
enforce the same access boundaries as passive retrieval.

#### Scenario: Search history with a conversant
- **WHEN** the side searches its accessible history with a named person or agent
- **THEN** results may span conversations while retaining each match's original conversation identity
- **AND** those tool returns enter results, not a new top-level context field

### Requirement: Tools and returns are explicit and associated
`tools` SHALL list the available tools one by one, each with its description and
exact output/invocation tags and arguments. `results` SHALL contain the ordered
returns of tool invocations in the current run, each associated with its tool and
particular invocation, including failures. The next model round SHALL receive
those returns with refreshed current facts and any changed self or tool state.

#### Scenario: Multiple tools return
- **WHEN** the side invokes tools and receives outputs or errors
- **THEN** results identifies which invocation produced each return
- **AND** the subsequent model call uses the same four-field structure

#### Scenario: A new run begins
- **WHEN** a later engagement starts
- **THEN** earlier-run tool results remain accessible through history and retrieval
- **AND** they are not mislabeled as tool returns from the new run


### Requirement: Internal dialogue persists independently of turns and tasks
The internal dialogue SHALL remain available to both sides without opening or
closing a conversation session. The inside SHALL NOT have an `end_session`
action that prevents its outside from speaking. Ending a turn silently SHALL NOT
cancel work, reject a later answer or remove conversation history. Task
cancellation, when supported, SHALL name the task explicitly.

#### Scenario: Outside answers after the inside finishes its turn
- **WHEN** the inside finishes silently while outside work remains pending
- **THEN** the outside can complete its work and send a message that wakes the inside
- **AND** no new conversation session must be opened

#### Scenario: Historical closed session records
- **WHEN** the deployment retains old session IDs and end timestamps
- **THEN** those references remain readable without blocking new internal messages or abandoning pending work

### Requirement: Outside initiation does not require a request
An outside SHALL be able to initiate a message to its inside after its own
trigger, including automation, external push, subscription, scheduled work or
completion of earlier activity. It SHALL NOT require a pending inside request,
an open session or a configured watch as permission to speak. It MAY use its
specialized tools and MAY finish without tools or communication.

#### Scenario: External push with no inside request
- **WHEN** an outside receives an external event with no pending inside request
- **THEN** it can send an internal-dialogue message that wakes its inside
- **AND** it can instead use tools without messaging or finish without any tool call

### Requirement: Matrix bounds admitted outside authority
The installation SHALL authenticate and authorize the outside's private Matrix
connection to its own inside. Installation-issued authority SHALL NOT grant
access to other internal agents or private rooms. Admission SHALL distinguish
observable protocol conformance from trust criteria and additional evidence.
The system SHALL NOT claim knowledge or control of a black box's hidden activity.

#### Scenario: Outside attempts another internal room
- **WHEN** an outside uses its installation-issued authority outside its grant
- **THEN** the controlled Matrix/application boundary rejects that interaction
- **AND** its authorized dialogue remains available unless explicitly revoked

### Requirement: Admission records observation coverage
Admission evidence SHALL identify the rooms, events and time window the trusted
observer actually covered. A missing event in a partial observation SHALL NOT
count as evidence that no event occurred. If the observer cannot establish
coverage for a conformance check, that check SHALL be marked unverified and the
evidence SHALL NOT report passing conformance.

#### Scenario: Observation does not cover the claimed window
- **WHEN** an admission observer has only the dialogue timeline and current room
  membership, but the check claims to cover activity in all rooms throughout a
  probe window
- **THEN** the record marks the cross-room check unverified rather than passing it
- **AND** the incomplete evidence cannot be admitted as passing conformance

### Requirement: Outside implementations may be black boxes
An outside MAY use arbitrary tools, runtimes and external services. The standard
inside tool registry SHALL NOT govern outside tools. Admission SHALL require the
observable message contract and the inviter's explicit trust criteria, not access
to context or source code. Owned reference applications SHALL additionally supply
deterministic internal context/tool tests and instrumentation.

#### Scenario: Admit an independently operated outside
- **WHEN** an authorized inviter proposes a black-box outside
- **THEN** the admission record identifies tested observations, trust criteria and unknowns
- **AND** a successful response does not certify its hidden implementation

### Requirement: Every agent pair passes deterministic interface tests
Reference pairs SHALL pass deterministic tests for both triggers, context,
tools, optional communication and continued dialogue. Cases SHALL preserve input,
conversation and invocation identity and reject unintended sends. No-tool
completion SHALL require no `do_nothing` call. Tests SHALL use scripted inference
and fake world adapters without paid calls. Black-box admission SHALL assert only
observable behavior and explicitly available evidence.

#### Scenario: Matrix-triggered inside choices
- **WHEN** the harness delivers a Matrix message to the inside
- **THEN** separate scripted cases successfully message its outside, send to Matrix, use another available tool, and finish with no tools
- **AND** only the chosen actions occur

#### Scenario: Inside-triggered outside choices
- **WHEN** the harness delivers an inside message through internal dialogue
- **THEN** separate scripted cases message the inside, use a specialized tool without messaging, combine tool use with a message, and finish with no tools
- **AND** each return is associated with its invocation

#### Scenario: World-triggered outside choices
- **WHEN** the harness supplies an automation or external-push event without a pending request
- **THEN** separate scripted cases message the inside, use specialized tools without messaging, and finish with no tools
- **AND** only a chosen internal message wakes the inside

#### Scenario: Outside-triggered inside choices
- **WHEN** the harness delivers an outside message through internal dialogue
- **THEN** the inside can message the outside again, send to Matrix, use another available tool, or finish with no tools
- **AND** its relevant conversation windows remain available

#### Scenario: Silence followed by renewed communication
- **WHEN** either side has finished without tools and a later message arrives from the other side
- **THEN** the receiving side is triggered with continuing dialogue history and no session-opening prerequisite

#### Scenario: Per-agent boundary verification
- **WHEN** the harness tests a configured outside using installation-issued authority
- **THEN** attempts at another member's private channel fail
- **AND** the authorized channel to its own inside still works

### Requirement: Inside tools have independently authorized grants
The standard inside runtime SHALL expose registered tools according to explicit
grants. Creating a tool SHALL NOT implicitly authorize all agents to use it.
Initially Prime SHALL obtain authenticated owner confirmation bound to the exact
creation and grants. Future delegation SHALL be scoped, inspectable and revocable.

#### Scenario: Prime changes an approved tool proposal
- **WHEN** creation or requested grants differ from the owner-confirmed proposal
- **THEN** the system refuses those effects until independently authorized

### Requirement: The central owner retains internal control
The verified installation owner SHALL retain inspection of internal messages,
memory, tools, grants, schedules, operations and usage, and direct stop, revoke,
cancel and recovery controls independent of inference or Prime availability.
Agent-to-agent private access restrictions SHALL remain enforced.

#### Scenario: Prime is unavailable
- **WHEN** the owner stops work or revokes a grant without a responding Prime
- **THEN** the system enforces the control and records its result without a model decision

#### Scenario: Owner inspects a saved memory operation
- **WHEN** the verified owner reads a saved search or indexing operation
- **THEN** the result shows its saved state, returned material, source provenance and corresponding funding admission
- **AND** the inspection is read-only and agents cannot use the owner's memory-reader role

### Requirement: Owned execution is durably bounded
Owned reference agents and installation-funded services SHALL enforce configured
resource allowances before dispatch, across retries, schedules, concurrent calls
and restarts. Exhaustion SHALL stop further funded work and expose its reason.
Unknown charges SHALL remain explicit; provider fallback SHALL NOT bypass limits.

#### Scenario: Research continues across wakes and restart
- **WHEN** scripted inference repeatedly requests research and the applicable allowance is exhausted
- **THEN** subsequent wakes and process restart do not authorize additional funded calls
- **AND** the owner can inspect the stop reason without further paid inference

### Requirement: Funded work exposes its price before dispatch
Before a funded step, the system SHALL calculate an estimate from the selected
route's stated prices, actual prepared input and bounded expected output. Situation
SHALL expose the estimate, price source/time, assumptions, current request's
accumulated cost and the asker's remaining budget. Requests to the owned outside
SHALL carry a bounded budget. An estimate SHALL NOT be presented as a guaranteed
bill. Unknown pricing SHALL require explicit authority, not become free usage.

#### Scenario: A model round is prepared
- **WHEN** an owned side prepares its next chat or summary call
- **THEN** its pre-dispatch record contains input-token accounting, output allowance, route prices and estimated cost
- **AND** its available situation includes the quote and current request budget/cost
- **AND** enforcement reserves an authorized upper bound before dispatch independently of model judgment

#### Scenario: An investigation cannot afford another step
- **WHEN** an owned outside has accumulated findings but its next requested step exceeds the asker's remaining budget
- **THEN** no further funded step executes
- **AND** the inside can receive the accumulated findings and explicit budget-stop reason without requiring another paid synthesis call

#### Scenario: A cheaper route is unavailable
- **WHEN** a proposed fallback has a different price
- **THEN** the system recalculates the quote and checks its authority and allowance before dispatch
- **AND** a prior quote for another route does not authorize the fallback's spend
