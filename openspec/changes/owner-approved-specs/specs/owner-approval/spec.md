## ADDED Requirements

### Requirement: Specs record only approved concepts
`openspec/specs/` SHALL contain only requirements Owner has approved. Each change
SHALL state its approval as `Approved: Owner, <UTC date>, <link or "chat">`, or
`Approved: no` until he approves it.

#### Scenario: Unapproved change
- **WHEN** a change says `Approved: no`
- **THEN** it is a proposal, and no maker treats it as a decision

#### Scenario: Archiving
- **WHEN** an approved change is implemented and verified
- **THEN** its requirements move into `specs/` and the change is archived with its evidence

### Requirement: Implementation follows an approved change
A maker SHALL NOT open a pull request that adds or changes system behavior unless
an approved change covers it. Fixes that restore approved behavior, tests,
documentation and configuration of approved behavior need no new change.

#### Scenario: Review against the concept
- **WHEN** a maker reviews a pull request
- **THEN** it checks the pull request against the approved change and the specs, and requests changes where they disagree

### Requirement: Conflicting records go to Owner
When two records of Owner's intent disagree, a maker SHALL ask Owner which holds
and SHALL NOT build on either until he answers.

#### Scenario: Older decision found during review
- **WHEN** a reviewer finds that a change contradicts an earlier decision by Owner
- **THEN** it says so in the review and asks Owner, instead of approving
