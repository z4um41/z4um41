## ADDED Requirements

### Requirement: All outsides use the common MCP interface
Every outside SHALL connect to its inside through the Zaum MCP interface. Native MCP clients and custom outside applications SHALL use the same attachment, dialogue, outcome-reporting, and recovery contract. Outside implementations MAY retain specialized world-facing tools and runtimes.

#### Scenario: Interactive client attaches
- **WHEN** an authorized MCP-capable coding session selects codex-maker
- **THEN** it attaches through the same Zaum interface used by custom outsides

#### Scenario: Custom outside connects
- **WHEN** Skywatch's custom outside starts
- **THEN** it acts as an MCP client, authenticates, and attaches to Skywatch's inside before exchanging observations

### Requirement: Authentication and attachment are separate
The server SHALL authenticate a principal before discovery or attachment. Connecting an MCP client SHALL NOT automatically select a being or grant access to every inside. Discovery SHALL return only authorized attachment targets and their permitted outside roles.

#### Scenario: Authorized discovery
- **WHEN** an authenticated user requests available insides
- **THEN** the response includes only insides that user may discover and identifies which attachment roles are permitted

#### Scenario: Unauthorized target
- **WHEN** a client requests an inside outside its grants
- **THEN** attachment is refused without returning that inside's private history

### Requirement: Human and workload authorization resolve to explicit grants
Interactive attachment SHALL use a supported authorization flow mapped to the installation's verified human principal. Unattended outsides SHALL use provisioned workload identities. Both SHALL resolve to explicit grants for an installation, being, and named outside. A prompt, local repository name, or claimed user identity SHALL NOT authenticate a client.

#### Scenario: Human authorizes a connection
- **WHEN** an interactive client completes the installation's supported authorization flow
- **THEN** Zaum checks the verified principal's grants before issuing a scoped attachment credential and does not borrow the client's unrelated private login credentials

#### Scenario: Workload attempts another role
- **WHEN** Skywatch's workload identity requests attachment as codex-maker
- **THEN** the server refuses unless a separate explicit grant permits that attachment

### Requirement: Attachments have scoped leases and generations
Each attachment SHALL have a unique identifier, generation, expiry, and permissions. Interactive maker outsides SHALL allow one active attachment per named outside by default. Admission and generation changes SHALL be atomic for that outside. Different named outsides MAY coexist under their own grants.

#### Scenario: Concurrent attachment attempts
- **WHEN** two sessions request the same unoccupied interactive outside concurrently
- **THEN** at most one obtains the active attachment and the other receives an explicit conflict

#### Scenario: Lease expires
- **WHEN** an attachment expires without renewal
- **THEN** subsequent attachment-scoped calls are rejected until a new authorized attachment is established

### Requirement: Takeover invalidates the previous attachment
Replacing an active attachment SHALL require an explicit takeover operation by an authorized principal. It SHALL advance the generation, revoke the previous attachment's Zaum authority, and record the transition. Calls SHALL be checked against the active generation when admitted; queued effects SHALL be checked again before dispatch.

#### Scenario: Old session returns
- **WHEN** an old session submits a request after another session takes over
- **THEN** the request is refused even if the old session still possesses its former attachment credential

#### Scenario: Work was already dispatched
- **WHEN** takeover occurs while a shell command or external operation is already running
- **THEN** the handoff identifies it as outstanding or unknown until reconciled and does not claim that attachment revocation stopped that execution or revoked unrelated credentials

### Requirement: Resume delivers attributable continuity
Attachment SHALL provide an authorized handoff containing commitments, pending messages, relevant history references, and known work outcomes. Session records SHALL retain their originating attachment and generation. A resumed session SHALL distinguish intended, attempted, completed, failed, and unknown work; it SHALL NOT infer completion from a prior narrative alone.

#### Scenario: Session drops before reporting an outcome
- **WHEN** a new session resumes the same maker after an interrupted action
- **THEN** the action remains outstanding or unknown until evidence resolves it, and the original session attribution remains intact

### Requirement: Dialogue delivery is recoverable
The MCP interface SHALL support sending observations, questions, and outcomes, reading inside messages, and acknowledging receipt. Exchanges SHALL carry stable identifiers and ordering information. Retries SHALL reconcile acknowledged deliveries without duplicate dialogue entries; failed or uncertain delivery SHALL remain explicit.

#### Scenario: Response is lost
- **WHEN** an outside retries a message whose acceptance response was lost
- **THEN** the same message identifier resolves to the recorded delivery rather than creating a second entry

#### Scenario: Connection resumes
- **WHEN** an outside reconnects after missing inside messages
- **THEN** it can retrieve the unacknowledged messages from its recorded delivery position

### Requirement: Clients negotiate capabilities
Attachment SHALL declare supported protocol versions and client facilities, including notifications, polling, lease renewal, and media handling. The server SHALL refuse incompatible mandatory capabilities and make optional limitations visible. It SHALL NOT assume a client can receive messages or renew a lease while inactive.

#### Scenario: Turn-bound client
- **WHEN** an interactive client cannot run background heartbeats or receive unsolicited messages
- **THEN** the negotiated mode uses explicit reads and expiry/resume behavior without claiming continuous availability

### Requirement: Media access remains attachment-scoped
MCP SHALL coordinate media access where a dedicated streaming or artifact transport is needed. Media grants SHALL retain the attachment's identity, scope, lifetime, and revocation boundary. A media reference SHALL NOT grant unrestricted access to a member's raw archive.

#### Scenario: Voice stream ends with attachment authority
- **WHEN** a voice attachment loses its authority
- **THEN** its media grant stops authorizing further access and the recorded state distinguishes any already transmitted data

### Requirement: Inside controls disclosure to the swarm
An outside session's transcript SHALL NOT automatically become shared Matrix memory. Its inside SHALL receive the permitted internal dialogue and determine what to communicate under the member's relationship and disclosure grants. Swarm messages SHALL retain authorship distinct from the outside's session records.

#### Scenario: Coding session contains private context
- **WHEN** a maker reports work that includes private user context
- **THEN** its inside can retain the authorized internal record while sharing only permitted findings with other members

### Requirement: Historical contract scope
This earlier contract SHALL NOT impose mandatory MCP attachment or continued
live operation on the Prime + Skywatch milestone. The controlling target SHALL
be `assemble-four-field-context` under #92/#93. Other compatible authorization
and provenance requirements remain reusable design inputs.

#### Scenario: Apply this earlier contract to the reference pair
- **WHEN** a maker encounters a conflicting MCP or continued-operation clause
- **THEN** the maker uses the controlling Matrix/offline-readiness contract
- **AND** does not treat this historical clause as release authorization
