## ADDED Requirements

### Requirement: Outside investigation follows the inside's request
An outside SHALL receive the specific request and authorized context its inside
provides, and return findings, supporting observations, interpretations and
limits relevant to that request. Unsolicited watches SHALL retain their own cause
and SHALL NOT stand as evidence that an unrelated request was completed.

#### Scenario: Question arising in a shared room
- **WHEN** the inside asks a focused question arising from conversation with people or agents in a room
- **THEN** the outside's response addresses that question and identifies what it could and could not establish
- **AND** the response remains private to the authorized inside until an explicit publication action

### Requirement: Inside replies relate evidence to the conversation
The inside's context SHALL describe outside responses as evidence for its own
thinking and conversation. Conversation admission SHALL assess relevance to the
question and prior exchanges, rather than merely successful delivery or a fixed
writing format.

#### Scenario: Follow-up about one observation
- **WHEN** a participant follows up on one observation
- **THEN** the admission evaluation checks that the reply develops that observation using appropriate evidence
- **AND** replacing that discussion with a full unrelated status inventory does not satisfy the scenario

### Requirement: Source time differs from access and publication time
Observation records SHALL retain source time when available, access time and
source identity separately from reply time. A source with unknown time SHALL
remain explicitly unknown. Historical intervals and separately aged fields
SHALL retain their meaning.

#### Scenario: Old receiver file read successfully
- **WHEN** sky_now reads a snapshot produced 30 minutes earlier
- **THEN** its visible result and archive retain the source and read times and the 30-minute age
- **AND** its 15-second hearing window is relative to that snapshot, not the current clock

#### Scenario: Recent transmission with an older position
- **WHEN** an aircraft was heard recently but its position is older or its age is unavailable
- **THEN** the result retains the separate position age or explicitly marks it unknown

#### Scenario: Empty observation and clock discrepancy
- **WHEN** a valid snapshot contains no aircraft
- **THEN** it remains successful evidence with its own source time
- **WHEN** the source time is ahead of the read clock
- **THEN** the discrepancy is shown and is not converted to zero age

### Requirement: Context distinguishes failed refresh from no attempt
The system SHALL retain source-scoped attempt times and outcomes independently
of the last successful observation. Inside context SHALL derive freshness facts
from those records at composition time, including across restart and retry.
Missing completion SHALL remain unknown. New narration SHALL NOT advance the
last observation time.

#### Scenario: Failed refresh after a successful observation
- **WHEN** a source read fails after an earlier successful observation
- **THEN** context identifies the failed attempt and its time alongside the last observation and its current age
- **AND** the earlier observation remains available without being relabeled fresh

#### Scenario: No refresh attempted
- **WHEN** the record contains no refresh attempt after the last observation
- **THEN** context states that no later attempt is recorded
- **AND** it does not describe the absence of a check as a failed refresh

#### Scenario: Repeated read of unchanged data
- **WHEN** a later successful read returns the same old source timestamp
- **THEN** the access record advances but the observation time does not
