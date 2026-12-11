## ADDED Requirements

### Requirement: HTTP bootstrap intent requires a signed exact payload
The reservation endpoint SHALL accept only the explicit approval, signature and
declaration envelope, and SHALL delegate authorization to the configured
lifecycle store. It SHALL NOT infer human authorization from caller-provided
names, prose or unrelated credentials.

#### Scenario: Forged human approval
- **WHEN** the signature field contains a claim that the human agreed rather than a valid signature
- **THEN** the endpoint refuses admission without a reservation

#### Scenario: Authorized retry after withdrawal
- **WHEN** an earlier signed request is retried after durable revocation
- **THEN** the endpoint refuses it and does not return a successful reservation receipt

### Requirement: Admission bounds and parses the actual body
The endpoint SHALL enforce its required max_request_bytes setting while reading
the body and SHALL reject malformed, ambiguous or unsupported JSON before store
admission. Duplicate keys SHALL be rejected at every object depth.

#### Scenario: Stream exceeds the setting
- **WHEN** a body without Content-Length exceeds max_request_bytes
- **THEN** the endpoint returns 413 with the effective limit

#### Scenario: Duplicate approval fields
- **WHEN** the JSON body contains duplicate keys
- **THEN** it returns 400 and records no operation

### Requirement: Admission returns private intent receipts only
The endpoint SHALL return only a reservation receipt for a valid request and
SHALL NOT expose history, enrollment, activation or recovery routes. Responses,
including failures, SHALL be noncacheable. Unexpected storage failures SHALL
remain server failures and SHALL NOT be reported as successful reservations.

#### Scenario: Storage fails
- **WHEN** reservation insertion fails unexpectedly
- **THEN** the endpoint returns 500 with no successful receipt or private error details


### Requirement: Authorization refusal details remain private
All store authorization refusals SHALL return HTTP 403 with the same generic
reservation-refused body. The store SHALL retain its precise reason in the
operator audit. This requirement does not promise constant-time authorization.

#### Scenario: Different authorization failures
- **WHEN** a request names an unknown principal, has an invalid signature or expired approval, reuses a bound nonce, encounters an occupied Prime reservation, or uses a revoked approval
- **THEN** the response is 403 with `{"error": "reservation refused"}` and private/no-store headers
- **AND** the operator audit records the specific reason and no additional reservation is created
