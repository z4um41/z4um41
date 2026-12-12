## ADDED Requirements

### Requirement: APIs are never public
zaum's APIs SHALL listen only on localhost and the tailnet. No API port SHALL be
exposed to the internet, by Funnel or otherwise. A public surface SHALL be an
outside, which authenticates its own callers and reaches the APIs with its own
key.

#### Scenario: Exposure check
- **WHEN** the host's listening sockets and Tailscale serve and funnel status are read
- **THEN** every API port is bound to localhost or the tailnet address, and none is funneled

### Requirement: Only registered callers' nodes connect
The tailnet policy SHALL allow a connection to an API port only from a node that
runs a side or device registered with that API. Other tailnet nodes SHALL be
refused at the network, before the API sees the request.

#### Scenario: A laptop on the tailnet
- **WHEN** a tailnet node that runs no registered side opens a connection to the being API or model API
- **THEN** the tailnet drops it

#### Scenario: Prime's outside
- **WHEN** Prime's outside on primary-host calls Prime's being API or the model API
- **THEN** the connection is allowed and the request is checked by its signature

### Requirement: The policy is reviewed code
The tailnet policy SHALL be kept in this repository and applied from it. The
applied policy SHALL match the repository's.

#### Scenario: Drift
- **WHEN** the applied tailnet policy differs from the repository's
- **THEN** the check that compares them fails and says how

### Requirement: Refusals are recorded and announced
Every API SHALL count each refused request by cause (unknown key, bad
signature, replayed nonce, stale timestamp, revoked or unknown token) and record
its source address and time. Any refusal SHALL notify Owner.

#### Scenario: A probe with no key
- **WHEN** a request without a registered key reaches the being API
- **THEN** it is refused, the refusal is counted under its cause with its source address, and Owner is notified

#### Scenario: A caller whose key was replaced
- **WHEN** a side keeps signing with a key its being no longer lists
- **THEN** every refusal is counted, and Owner's notification names the API and cause
