## ADDED Requirements

### Requirement: Summaries are told an advisory allowance
Each summary call SHALL state the side's configured target and the allowance in
words for the history being summarized, and SHALL say the allowance is advisory.

#### Scenario: Allowance from the setting
- **WHEN** a history reaches two blocks and a summary is requested
- **THEN** the summarizer's prompt names the target tokens, the number of summary slots and the allowance in words

#### Scenario: Overlong summary
- **WHEN** the summary model returns more text than its allowance
- **THEN** the summary is stored as written, without truncation

### Requirement: Invalid budgets fail loud
A context budget SHALL be a positive integer. An invalid explicit or configured
budget SHALL be refused before any summary call.

#### Scenario: Invalid configured budget
- **WHEN** `context_budget_tokens` for a side is zero, negative, a boolean, a float or a string
- **THEN** building that side's history raises an error and no model call is made

### Requirement: Existing summaries are unchanged
Summaries stored before this change SHALL remain as stored and continue to be shown.

#### Scenario: Release with long existing summaries
- **WHEN** the change is deployed
- **THEN** no stored summary is rewritten or deleted, and new summaries carry the allowance
