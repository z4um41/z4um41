## ADDED Requirements

### Requirement: Synthetic authentication checks preserve live configuration
Compatibility probes SHALL use loopback servers, synthetic identities, isolated
configuration and explicit cleanup. Client tests SHALL refuse versions whose
credential-storage isolation has not been inspected. They SHALL NOT make model
calls or enroll a real principal.

#### Scenario: A client completes synthetic login
- **WHEN** a supported installed CLI performs OAuth against the fixture
- **THEN** its resulting credential can access the protected MCP server
- **AND** cleanup removes synthetic credentials and stops fixture processes


#### Scenario: Claude credential isolation is observed
- **WHEN** the supported Claude CLI completes synthetic login
- **THEN** the temporary keychain item must exist before logout
- **AND** the default credential item attributes must be unchanged after cleanup
- **AND** missing evidence reports isolation as false and fails the probe

### Requirement: Protocol checks distinguish login from usable authorization
The fixture SHALL verify protected-resource metadata, S256 PKCE, refusal of
unauthenticated requests, successful authenticated initialization and refusal of
a valid token issued for another resource. Valid credentials SHALL NOT bypass
hostile Origin or Host header refusal.

#### Scenario: A token targets another resource
- **WHEN** the probe sends that token to the fixture resource server
- **THEN** initialization is refused with an authentication error

### Requirement: Evidence states its limits
The probe record SHALL identify tested SDK/client versions and distinguish local
logout from server-side revocation. Passing synthetic checks SHALL NOT establish
real principal enrollment, attachment authority or birth approval.

#### Scenario: The authorization server lacks revocation
- **WHEN** local client logout succeeds but no server revocation path is tested
- **THEN** the evidence records revocation as unverified


### Requirement: Revocation evidence is separate from local logout
The fixture SHALL verify server-side revocation and expired-token admission using
explicitly synthetic provider state, separately from the unmodified upstream
client demo. An existing MCP transport session SHALL NOT preserve authority after
its token is revoked. Evidence SHALL identify the fixture's provider adapter and
SHALL NOT imply installed-client refresh or production-issuer compatibility.

#### Scenario: A token is revoked after MCP initialization
- **WHEN** the owner revokes a synthetic token through the SDK revocation route
- **THEN** subsequent MCP requests using it are refused even with the existing session ID

#### Scenario: Another client submits the owner's token for revocation
- **WHEN** a different registered client uses the revocation route
- **THEN** the response does not disclose token ownership and the owner's token remains usable

#### Scenario: A token record is already expired
- **WHEN** the probe submits that synthetic token to the resource route
- **THEN** the request is refused

### Requirement: Historical contract scope
This earlier contract SHALL NOT impose mandatory MCP attachment or continued
live operation on the Prime + Skywatch milestone. The controlling target SHALL
be `assemble-four-field-context` under #92/#93. Other compatible authorization
and provenance requirements remain reusable design inputs.

#### Scenario: Apply this earlier contract to the reference pair
- **WHEN** a maker encounters a conflicting MCP or continued-operation clause
- **THEN** the maker uses the controlling Matrix/offline-readiness contract
- **AND** does not treat this historical clause as release authorization
