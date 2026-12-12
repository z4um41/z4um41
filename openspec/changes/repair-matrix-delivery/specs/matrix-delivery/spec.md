## ADDED Requirements

### Requirement: Reply availability follows the source event
The inside SHALL offer reply only when its work contains a Matrix source event.
Private wakeups SHALL retain explicit send_matrix, without an inferred destination.
The recorded tool list SHALL match the tools offered to the model.

#### Scenario: Private schedule or outside response
- **WHEN** work contains only private scheduled or outside events
- **THEN** reply is absent, send_matrix remains available, and no room is selected implicitly

#### Scenario: Mixed sources
- **WHEN** work contains Matrix and private events
- **THEN** reply remains available and targets the newest Matrix event using existing thread semantics

#### Scenario: Stale invalid tool call
- **WHEN** a resumed or unsolicited reply call has no Matrix source event
- **THEN** dispatch refuses it without sending any Matrix message

### Requirement: Reminder repairs preserve history and destination
Repair of the two diagnosed daily jobs SHALL cancel original records and append
private wakeups preserving cadence, next due time and intended destination.

#### Scenario: Expected schedules changed
- **WHEN** either original is missing, changed, cancelled or already due
- **THEN** the entire repair aborts without cancelling or creating any schedule

#### Scenario: Reviewed reminder jobs
- **WHEN** both original jobs match the reviewed future daily schedules
- **THEN** both become cancelled and replacements wake privately with their original intended room recorded
