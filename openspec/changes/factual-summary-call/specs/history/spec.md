## ADDED Requirements
### Requirement: Factual summary request
A summary request SHALL state its source count and kind, its context replacement
purpose and existing size allowance without persona or editorial guidance.

#### Scenario: Raw messages
- **WHEN** raw messages leave the raw section
- **THEN** the request identifies their count and states that the summary takes their place

#### Scenario: Summaries of summaries
- **WHEN** stored summaries are combined
- **THEN** the request identifies them as summaries and states that the result takes their place
