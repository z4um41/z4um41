## ADDED Requirements

### Requirement: An inside owns its gate
Each inside SHALL have a durable gate, shown with its revision in every inference context as a fact and editable by that inside through a tool. A new gate SHALL explicitly admit all messages eligible for waking under the existing runtime.

#### Scenario: Birth and edit
- **WHEN** an inside begins with its initial gate and then edits it successfully
- **THEN** its first gate preserves existing wake behavior and its next context and subsequent admissions use the recorded edit

#### Scenario: Isolation or failure
- **WHEN** another being attempts an edit, or a gate read or write fails
- **THEN** the operation fails visibly without substituting an open gate or claiming an edit succeeded

### Requirement: The waker gates admission without a turn
The waker SHALL apply the inside's gate before admitting eligible messages to the wake queue, without starting an inside turn. A gate edit SHALL NOT itself wake the inside. The gate SHALL NOT poll or wait on an estimated timeout for another process to become ready.

#### Scenario: Hold a message
- **WHEN** a fixture gate holds an incoming message
- **THEN** no inside turn is queued for that message, and the decision remains recoverable across restart

### Requirement: Waker model selection uses the universal adapter
The gate SHALL include an editable waker model setting, including `none` for plain rules. A selected model SHALL be called through `/v1/model-calls`, metered and attributed to the being, with the same recorded instrumentation for evaluation and model changes as other calls. A failed call SHALL fail visibly without falling back to rules.

#### Scenario: Plain rules
- **WHEN** the gate's model setting is `none`
- **THEN** the waker evaluates the rules through the adapter’s function route without model inference

#### Scenario: Model-backed hold and model change
- **WHEN** a selected model holds a message and the inside later changes its gate's model setting
- **THEN** the hold has a metered, attributed and instrumented `/v1/model-calls` record without an inside turn, and subsequent evaluations use the changed setting

### Requirement: Holding preserves history
A held message SHALL remain in Matrix and available to indexing and authorized memory reads. The next admitted turn SHALL include held messages as observed history, through the existing conversation windows and source links, without labelling them as wake causes. Cursor advancement and retries SHALL neither lose held messages nor duplicate admitted wakes.

#### Scenario: Later wake after restart
- **WHEN** a message is held, the process restarts, and another message is admitted
- **THEN** the admitted message wakes one turn whose context represents both messages with their original provenance and distinguishes the wake from the held history

#### Scenario: Admission interrupted
- **WHEN** execution is interrupted between recording a gate decision and advancing sync or queuing work
- **THEN** retry preserves the message and produces at most one admitted wake

### Requirement: Adapter calls retain complete input and output
Every adapter call SHALL retain its full input, including supplied context, and returned output, for model and function routes alike. The parsed reply SHALL suffice; a raw provider response SHALL NOT be added. The current media paths SHALL meet the same requirement.

#### Scenario: Function-backed wake evaluation
- **WHEN** the gate uses its function route
- **THEN** its complete input and output are recorded just as for a model-backed evaluation, without starting an inside turn

#### Scenario: Media response
- **WHEN** a fixture call exercises look, transcript, speech, image, voice, video or sound
- **THEN** the retained input and parsed output reproduce what entered and left the adapter, including the media content rather than metadata alone
