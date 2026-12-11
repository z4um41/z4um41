## ADDED Requirements

### Requirement: Scripted answers are fixed before the rehearsal
Ratified by Owner, 2026-11-15. A rehearsal SHALL name one script, pinned by its hash
before it starts. Each model call SHALL receive the script's answer for its being,
side and step. Each answer SHALL be labelled text or one tool call with exact
arguments. The same sequence of calls SHALL receive the same answers.

#### Scenario: Repeat run
- **WHEN** a rehearsal is run twice with the same script and inputs
- **THEN** both runs receive the same answers in the same order

### Requirement: An uncovered call ends the rehearsal
Ratified by Owner, 2026-11-15. A model call that the script does not cover SHALL fail,
SHALL be recorded, and SHALL end the rehearsal. It SHALL NOT receive a default
answer.

#### Scenario: Script runs out
- **WHEN** an agent makes one more model call than its script covers
- **THEN** that call fails, the failure is recorded, and the rehearsal ends

### Requirement: Scripted tool calls name fixture tools only
Ratified by Owner, 2026-11-15. A scripted tool call SHALL name only a fixture tool. A
fixture tool SHALL read only fixed rehearsal data or write only to the
rehearsal's record, and SHALL make no network request. A script that names any
other tool SHALL be refused before the rehearsal starts, and the runtime in a
rehearsal SHALL run only fixture tools.

#### Scenario: Script names a real tool
- **WHEN** a script contains a call to a tool that has no fixture
- **THEN** the rehearsal does not start, and the refusal names the tool

#### Scenario: Fixture tool runs
- **WHEN** a scripted answer calls a fixture tool
- **THEN** the runtime runs the fixture, records its result, and nothing outside the rehearsal record changes

### Requirement: A rehearsal has no external effects
Ratified by Owner, 2026-11-15. A rehearsal SHALL send no Matrix event, SHALL join or
create no room, SHALL schedule no real work and SHALL contact no external service.
Inside↔outside dialogue and messages to people or other beings SHALL be simulated
and recorded only in the rehearsal record.

#### Scenario: Inside asks its outside during a rehearsal
- **WHEN** a scripted answer has the inside send a message to its outside
- **THEN** the message is recorded as a simulated dialogue outcome and no Matrix event or network request is made

#### Scenario: Agent messages a person during a rehearsal
- **WHEN** a scripted answer sends a message to a person or another being
- **THEN** it is recorded as a simulated outcome and nothing is delivered

### Requirement: The rehearsal records the whole chain
Ratified by Owner, 2026-11-15. Each rehearsal step SHALL record its causal input, the
model request, the scripted answer, any tool call and fixture result, and the
dialogue outcome, each labelled as a rehearsal.

#### Scenario: Owner reviews a run
- **WHEN** Owner opens a finished rehearsal
- **THEN** he sees each step from input to dialogue outcome, in order, labelled as a rehearsal
