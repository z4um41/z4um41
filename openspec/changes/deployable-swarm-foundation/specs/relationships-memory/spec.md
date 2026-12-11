## ADDED Requirements

### Requirement: Relationships are scoped grants
The installation SHALL distinguish permission to discover a member, contact it, read its records, and disclose received information. A configured Matrix relationship policy MAY derive a scoped outside-memory read grant from a qualifying connection, distinct from permission to contact. Common-room membership SHALL be optional. Sensitive members SHALL support Prime-only private communication.

#### Scenario: Public member seeks private records
- **WHEN** a Twitterbot searches or requests Ledger records without a grant
- **THEN** the request yields no private records, snippets, or derived summaries

### Requirement: Derived memory retains restrictions
Private member memory, relationship memory, and common-room memory SHALL retain their access boundaries through indexing, embeddings, summaries, caches, diagnostics, and context assembly. Retrieval SHALL enforce applicable current access and source history visibility.

#### Scenario: Membership is revoked
- **WHEN** a former room member searches indexed history after losing access
- **THEN** new retrieval is denied even if an index or summary still contains the material

### Requirement: Disclosure is separate from reading
Prime and other members SHALL disclose private-source information only to recipients and for purposes allowed by an explicit disclosure policy. Access to a source SHALL NOT grant unrestricted forwarding.

#### Scenario: Prime delegates a purchase-related task
- **WHEN** Prime has financial records but the recipient has only a spending-limit grant
- **THEN** retrieval and artifact tools expose only the granted spending-limit view to that recipient, and the outbound gateway refuses raw record references and unapproved free text from the privileged context

### Requirement: Outside memory follows connections and capture visibility
Outside-memory queries SHALL enforce the access model recorded in issue #32: an outside reads its own archive; an inside reads its own outside and shareable captures of qualifying Matrix-connected members. Policy SHALL define qualifying connections explicitly. Private captures SHALL remain excluded from other members' retrieval regardless of connection. The same checks SHALL apply to snippets, summaries, and source-link reads.

#### Scenario: A connected member searches private captures
- **WHEN** an inside has a qualifying Matrix connection to Roe but requests a private camera capture
- **THEN** the query and source-link API return no private capture or derived text

### Requirement: Modeldoctor has an explicit diagnostic read grant
Owner's installation SHALL record modeldoctor's existing diagnostic grant to full model call inputs and replies, implemented in #28. This SHALL be an explicit exception to ordinary cross-member read restrictions, not an implicit permission from Matrix contact. Diagnostic storage and derived data SHALL remain restricted to authorized diagnostic readers; the grant SHALL NOT authorize publication or forwarding to other audiences.

#### Scenario: The doctor inspects a call
- **WHEN** modeldoctor reads a full model call using its configured diagnostic identity
- **THEN** the API permits the diagnostic read under the explicit grant and does not grant another member that access through a shared room

### Requirement: Outbound publication enforces audience authority
Publication gateways SHALL treat external destinations, including GitHub, as audiences and verify actor, destination, and disclosure authority before dispatch. Private-source text SHALL require exact-content approval, an explicit private-destination standing grant, or an isolated context containing only audience-authorized inputs. A model's claim that text is safe SHALL NOT authorize publication.

#### Scenario: A privileged inside submits unapproved public text
- **WHEN** an inside with private records attempts a public GitHub comment without content-bound approval or a verified isolated publication context
- **THEN** the gateway refuses before any GitHub POST, regardless of the model's stated intent

### Requirement: Private destinations support explicit standing publication grants
The principal MAY authorize a member to publish to a named private repository without approving each message. The grant SHALL bind member, repository identity, approved audience, purpose, and expiry/revocation. The gateway SHALL verify the repository identity and private visibility before dispatch. Repository access alone SHALL NOT create a grant; public destinations SHALL still require content-bound approval or an isolated publication context.

#### Scenario: A member reports a Zaum bug
- **WHEN** the member has a current principal-authorized standing grant for the private Zaum repository
- **THEN** the gateway permits issue creation or discussion under that grant without a per-message approval or model resubmission

#### Scenario: A granted repository becomes public
- **WHEN** the gateway finds that the repository is public or its identity differs from the grant
- **THEN** standing-grant publication is refused before dispatch

#### Scenario: Content requires individual approval
- **WHEN** a member proposes text for a destination without a standing grant
- **THEN** the exact content is retained under a stable publication ID, and approval dispatches that content and delivers its outcome without requiring the member to regenerate it
