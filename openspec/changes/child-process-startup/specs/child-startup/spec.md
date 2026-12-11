## ADDED Requirements

### Requirement: Birth creates one private token
The provisioner SHALL register an ordinary account with the host-only registration
token, store its access token for that child only and discard the password.
The API SHALL receive neither credential. This slice SHALL remove inside IDs
from AS namespaces.

#### Scenario: First birth
- **WHEN** the provisioner registers a child
- **THEN** only that inside can read its secret entry; AS impersonation is denied

#### Scenario: Recovery
- **WHEN** provisioning retries or the child restarts
- **THEN** it reuses confirmed credentials; ambiguous issuance blocks for repair

### Requirement: Host starts the child's process
A root provisioner SHALL start one standard-Inside Compose process per API-authorized
birth and report success/failure. It SHALL have no API identity or Postgres
access; the API SHALL have no general host-execution authority. Birth SHALL record
optional `run_mode`, default `always`, and reject every other value. Cloud
provisioners SHALL use the same jobs with a per-being secret and workload identity.

#### Scenario: Unsupported run mode
- **WHEN** birth requests a mode other than `always`
- **THEN** it refuses before provisioning; no different mode is substituted

#### Scenario: Birth order
- **WHEN** the API records the inside ID and the provisioner registers it
- **THEN** the API creates rooms/invitations; child, parent and indexer join
  using their own tokens
- **AND** the AS sender transfers parent-room control and leaves; the outside
  remains only in its pair room

### Requirement: Children use their own authority
Children SHALL use inside-authenticated shared stores without assignments.
Basic do_nothing/send_matrix grants SHALL require exact current parent grants
and preserve expiry. Text outside tool calls SHALL go to the child’s private notebook. Birth SHALL provide notebook configuration and a memory grant for that inside alone.

#### Scenario: Acceptance
- **WHEN** a new child takes reply and silence test turns
- **THEN** it sends explicitly or sends nothing, with work/calls attributed to it

#### Scenario: Missing grant
- **WHEN** either basic grant is absent
- **THEN** initialization refuses without starting the child
