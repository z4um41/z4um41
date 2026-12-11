## ADDED Requirements

### Requirement: Older tool results stand by their first line and ID
Each outside model call SHALL show whole the newest `verbatim_tool_results` tool
results and every result since the last assistant turn. An older result with a
unique `tool_call_id` SHALL stand as its first line and that ID. The saved
messages SHALL NOT change.

#### Scenario: A long app session
- **WHEN** a unit of work has more tool results than the setting
- **THEN** the call shows the newest ones whole and older ones by their first line and ID
- **AND** the work's saved messages still hold every result whole

#### Scenario: A batch larger than the setting
- **WHEN** one assistant turn returns more tool results than the setting
- **THEN** the next call shows every result of that batch whole

#### Scenario: A duplicate tool_call_id
- **WHEN** two saved results share an ID
- **THEN** neither folds, and reading that ID back is refused

### Requirement: A folded result reads back whole
`read_tool_result` SHALL return the saved result with the given `tool_call_id`
from the messages the call was composed from, whole.

#### Scenario: A paginated listing folded earlier
- **WHEN** the model reads back an older result by its ID
- **THEN** it receives the whole saved text, including any continuation it held

### Requirement: The setting is validated at start
`verbatim_tool_results` SHALL be a non-negative integer in the being's
`runtime.json`. An invalid value SHALL stop the outside before it takes work.

#### Scenario: Invalid setting
- **WHEN** the setting is negative, a boolean, a float or a string
- **THEN** the outside fails at start and records no model outage

### Requirement: The record states the composition
Each outside model step SHALL record how many tool results stood by their first line.

#### Scenario: A composed call
- **WHEN** a call folds older results
- **THEN** its recorded step names the count
