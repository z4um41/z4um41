## ADDED Requirements

### Requirement: Outsides authenticate with platform identity
The Zaum API SHALL accept an outside only with a verified short-lived
token from a configured issuer whose (issuer, subject) pair is registered
to one outside, and SHALL refuse and record every other request.

#### Scenario: Registered outside calls the API
- **WHEN** Prime's outside presents a valid SPIRE JWT-SVID for its registered subject
- **THEN** the API treats the call as Prime's outside

#### Scenario: Unknown or expired token
- **WHEN** a token is expired, from an unconfigured issuer, or for an unregistered subject
- **THEN** the API refuses the call and records the refusal
