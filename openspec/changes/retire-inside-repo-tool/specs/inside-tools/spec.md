## ADDED Requirements

### Requirement: Insides delegate source reading
Insides SHALL NOT offer or execute read_repo. Its grants SHALL be revoked without deleting history.

#### Scenario: Saved pending call
- **WHEN** an unfinished work decision contains read_repo
- **THEN** the work fails visibly without executing it or making a replacement decision

#### Scenario: Current turn
- **WHEN** an inside receives its tools
- **THEN** read_repo is absent and the remaining definitions are unchanged
