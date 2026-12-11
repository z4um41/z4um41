## ADDED Requirements

### Requirement: Proposed plans are rendered by code
Prime's outside SHALL propose only a plan that `render_plan` produced from a
being's committed configs in the same work. The model SHALL NOT supply plan
contents.

#### Scenario: A rendered plan is proposed
- **WHEN** the outside calls `render_plan("skywatch", "rebirth")` and then `propose_plan` with the returned SHA-256
- **THEN** the lifecycle record holds that exact plan under that SHA-256, attributed to Prime's outside

#### Scenario: Free-form plan JSON is refused
- **WHEN** the outside calls `propose_plan` with plan contents instead of a rendered SHA-256
- **THEN** the call is refused and nothing is recorded

#### Scenario: A being without committed configs cannot be planned
- **WHEN** `render_plan` is called for a being whose inside or outside config is missing or invalid
- **THEN** it returns a tool error naming the missing file, and no plan exists to propose
