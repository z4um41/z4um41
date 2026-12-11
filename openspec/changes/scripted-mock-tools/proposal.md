Approved: Owner, 2026-11-15, chat

Ratified at commit bc501cc with the recommended choices (Owner, 2026-11-15, chat:
"obviously create the scripts and do a thorough, still non-cost run to prove the
whole chain"). This revision records those choices and changes nothing else.

## Why

Owner funds paid inference only after he has seen each agent work end to end on
mock inference. The approved `mock-rehearsal` change requires that mock answers
are text only and never call a tool. A text-only answer ends every turn at the
first model call, so a rehearsal cannot show the path Owner needs to see: input →
model request → mocked response → tool call → tool result → dialogue outcome.

## What Changes (proposed)

- **Scripted answers.** A rehearsal names a script, fixed and hash-pinned before
  it starts. Each model call in the rehearsal gets the script's next answer for
  that being, side and step. An answer is either labelled text or a tool call
  with exact arguments. The same inputs always produce the same answers.
- **Uncovered requests fail.** A model call that the script does not cover is not
  answered by default text. It fails, is recorded, and ends the rehearsal.
- **Fixture tools only.** A scripted tool call may name only a fixture tool: a
  tool that reads fixed rehearsal data or writes only to the rehearsal's own
  record, makes no network request, and changes nothing outside that record. A
  script that names any other tool is refused before the rehearsal starts. In a
  rehearsal the runtime runs only fixture tools.
- **No external effects.** A rehearsal sends no Matrix event, joins or creates no
  room, schedules no real work, and contacts no external service. Inside↔outside
  dialogue and messages to people or other beings are simulated and recorded in
  the rehearsal record only. A rehearsal over real Matrix or other connected paths
  would be a separate change and a separate decision for Owner.
- **The chain is recorded.** Each step records the causal input, the model
  request, the scripted answer, the tool call, the fixture result and the
  dialogue outcome, labelled as a rehearsal. Owner reads it as one run per agent.
- **Real accounting unchanged.** Every call still passes the pointer, size,
  allowance and $0 limit checks of `mock-rehearsal`.
- This amends one requirement of the approved `mock-rehearsal` change, "Mock
  answers cannot act". Text answers stay labelled and unable to act. Scripted tool
  calls are allowed only in the form above. Its other requirements stand.

## Decisions (ratified 2026-11-15)

1. **Where the script is chosen:** the model API answers scripted calls itself;
   the mock host is not involved.
2. **Where it runs:** first as a local, isolated run with no network, then on
   primary-host under the same no-external-effects rule.
3. **First fixtures:** Skywatch's inside tools (`read_store`, `read_matrix`,
   `read_summary`, `read_repo`, `schedule` recorded, `ask_outside` simulated),
   then its outside's receiver and archive reads, each over fixed rehearsal data.

## Capabilities

### New Capabilities
- `scripted-mock-tools`: deterministic scripted answers and fixture tools for a
  rehearsal.

### Modified Capabilities

None. `mock-rehearsal` is not yet archived to `openspec/specs/`. Its amended
requirement is named above and is reconciled when both changes are archived.

## Impact

`services/mock_chat` or the model API (decision 1), the inside and outside
runtimes' tool dispatch in rehearsal mode, a script format and fixture data per
being. Skywatch's rehearsal still waits for the `internal-dialogue` ratification.
No code changes until Owner approves this text.
