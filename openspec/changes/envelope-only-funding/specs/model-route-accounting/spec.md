## ADDED Requirements

### Requirement: The envelope is the only funding limit
Inside an open envelope, no allowance below it SHALL limit spending. Every
funded attempt SHALL be quoted, reserved against the open envelope, settled to
its measured usage and recorded with its being, side, work item and the inside
request that caused it. With no open envelope, no funded attempt SHALL be made.

#### Scenario: An inside asks without a budget
- **WHEN** the inside calls `ask_outside` with only the request text
- **THEN** the outside receives the request and its model calls are reserved against the open envelope

#### Scenario: The envelope cannot cover the next attempt
- **WHEN** the open envelope's remaining dollars, attempts or time cannot cover the next attempt's bound
- **THEN** the attempt is refused before any provider call and the refusal names the envelope

#### Scenario: Spend stays visible per side and request
- **WHEN** an outside settles an attempt made for an inside request
- **THEN** the attempt's record names the being, the side, the work item and that request
