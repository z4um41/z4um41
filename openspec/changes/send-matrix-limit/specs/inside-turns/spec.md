## ADDED Requirements
### Requirement: Parameterized Matrix sends
Each inside SHALL expose and enforce its configured send_matrix_limit per turn
without changing the send_matrix tool definition.

#### Scenario: Exhaustion
- **WHEN** a turn has reserved its configured number of sends
- **THEN** another invocation returns an error without sending

#### Scenario: Uncertain delivery
- **WHEN** a reserved send loses its response
- **THEN** work retries the same transaction without another reservation
