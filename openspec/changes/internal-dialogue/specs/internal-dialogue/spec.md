## ADDED Requirements

### Requirement: An outside has no Matrix account
Ratified by Owner, 2026-11-15. An outside SHALL NOT have a
Matrix account. It SHALL reach ЗАУМ only through ЗАУМ's API.

#### Scenario: Provisioning an outside
- **WHEN** a being's outside is provisioned
- **THEN** it is recorded in the outside registry with its workload identity and gets no Matrix account

### Requirement: The dialogue lives in the being's store
Ratified by Owner, 2026-11-15. A being's inside and outside SHALL exchange messages only
through the being API, stored in that being's database, with the sender set to
the authenticated side.

#### Scenario: Inside asks its outside
- **WHEN** the inside sends its outside a message
- **THEN** the being API stores it with the inside as sender and queues it for the outside

#### Scenario: Retried send
- **WHEN** a side sends the same transaction id twice with the same body
- **THEN** the second send returns the first stored message and stores nothing new

### Requirement: An outside sees only its own dialogue
Ratified by Owner, 2026-11-15. By default an outside SHALL read its dialogue's history and
no other ЗАУМ conversation or ЗАУМ semantic memory.

#### Scenario: Outside has no ambient access
- **WHEN** the outside asks for the inside's conversation with Owner, another being's data, or ЗАУМ semantic memory without a grant
- **THEN** it is refused

#### Scenario: Inside relays context
- **WHEN** the inside quotes part of a conversation with Owner in their dialogue
- **THEN** the outside receives only that message and gains no access to the conversation it came from

### Requirement: Outsides hold no long-lived secret
Ratified by Owner, 2026-11-15. An outside SHALL obtain access
only as a short-lived token issued against a verified workload identity: the host
broker's kernel-level identification of the calling process, or a signed identity
token from the outside's platform. No long-lived key or token SHALL be issued to an
outside.

#### Scenario: Unregistered caller asks the broker
- **WHEN** a process that is not a registered outside asks the host broker for a token
- **THEN** the broker refuses it

#### Scenario: Token expires
- **WHEN** an outside presents a token after its lifetime
- **THEN** the call is refused

### Requirement: Every call is checked against several factors
Ratified by Owner, 2026-11-15. Every call SHALL carry a valid token, a fresh proof that
the caller holds the token's session key, and come from the token's context, and
SHALL stay within the token's grants.

#### Scenario: Copied token
- **WHEN** a request carries a valid token but no valid proof of the session key
- **THEN** it is refused and the token is revoked

### Requirement: Sensitive operations need the inside
Ratified by Owner, 2026-11-15. Spending, a new grant and use of a stored credential SHALL
each need a fresh authorization signed by the outside's inside, and SHALL be
refused without one. Only the inside SHALL authorize spending.

#### Scenario: Outside claims funding
- **WHEN** an outside makes a request that would spend, without a current authorization from its inside
- **THEN** it is refused

### Requirement: Suspect tokens are revoked at once
Ratified by Owner, 2026-11-15. Every call SHALL be recorded and
evaluated. A revoked token SHALL be refused on its next call by every ЗАУМ service,
no new token SHALL be issued to that outside until the revocation is cleared, and
the outside and its inside SHALL be told it was revoked and why.

#### Scenario: Token used from the wrong host
- **WHEN** a token is used from a host other than the one it was issued for
- **THEN** the call is refused, the token is revoked, and the outside and its inside receive the reason

### Requirement: Alerts reach insides and Owner over Matrix
Ratified by Owner, 2026-11-15. Every revocation, behaviour
alert, clearance and recovery-channel message SHALL be posted to a Matrix alert
room that insides and Owner can subscribe to, naming the signal that raised it.

#### Scenario: Token revoked
- **WHEN** the evaluator revokes an outside's token
- **THEN** the alert room receives a message naming the outside, the signal and the time

### Requirement: The inside reports on its outside
Ratified by Owner, 2026-11-15. An inside SHALL be able to
read its own outside's call records and alerts, to report what is wrong with its
outside in the alert room, and to revoke its outside's token with the same effect
as an automatic revocation.

#### Scenario: Inside sees a request it never made
- **WHEN** an inside finds its outside calling a service for work the inside never asked for
- **THEN** the inside can report it in the alert room and revoke its outside's token, and the next call with that token is refused

### Requirement: A parent notices when an inside cannot report
Ratified by Owner, 2026-11-15. When an inside stops answering
or leaves its outside's alerts unreported, its parent being SHALL be alerted in
Matrix. If the parent is Prime, Prime MAY try to fix the problem itself and MAY ask
its person for help.

#### Scenario: Inside goes silent
- **WHEN** an outside's alerts go unreported by its inside
- **THEN** the inside's parent is alerted in Matrix, and the alert names the inside and the unreported alerts

### Requirement: Needs rise until someone can grant them
Ratified by Owner, 2026-11-15. An outside's request for access,
for an introduction, or for permission to ask someone SHALL go to its inside, and
a request beyond the inside's authority SHALL go to its parent and on up to Prime
and its person. Each request SHALL state what it unlocks and why. Each grant or
refusal SHALL be recorded with who decided, and only a grant SHALL change the
outside's access.

#### Scenario: Permission to ask someone, within the inside's authority
- **WHEN** an outside asks its inside for permission to ask a known contact for an introduction, and that is within the inside's authority
- **THEN** the inside grants it, the decision is recorded, and the outside's next token carries that permission

#### Scenario: Need beyond the inside's authority
- **WHEN** an outside asks for access its inside cannot grant
- **THEN** the request goes up the chain until Prime asks its person

#### Scenario: Refused need
- **WHEN** whoever has authority refuses a request
- **THEN** the refusal is recorded and the outside's grants are unchanged

### Requirement: A person's decision is verified independently
Ratified by Owner, 2026-11-15. A decision attributed to a person SHALL count only when it
is verified against that person's authenticated principal, independently of
Prime or any model. Prime SHALL NOT record a decision on its person's behalf. A
grant SHALL name the verified decision it came from, and its scope SHALL be
exactly what that decision states.

#### Scenario: Prime claims its person agreed
- **WHEN** Prime records that its person granted a request, with no decision verified against the person's principal
- **THEN** no grant is applied

#### Scenario: Verified grant
- **WHEN** Owner's decision arrives through his owner binding
- **THEN** the grant applied to the outside names that decision record and covers only what it states

### Requirement: Owner sees through his Prime
Ratified by Owner, 2026-11-15. Owner's Prime SHALL be able to read the alert room,
the internal dialogues and the call records, and to answer Owner's questions about
them, voice to voice first, including over an ordinary telephone line. A person
SHALL be able to be onboarded entirely by phone. Dashboards and settings SHALL
also be available in a browser and an app. Owner MAY inspect Matrix directly.

#### Scenario: Owner calls Prime from a phone
- **WHEN** Owner calls his Prime from an ordinary telephone
- **THEN** he can ask about any outside, alert or dialogue and get an answer by voice

#### Scenario: Onboarding by phone only
- **WHEN** a new person is onboarded over an ordinary telephone line
- **THEN** onboarding completes without the person using a website

#### Scenario: Owner asks Prime
- **WHEN** Owner asks his Prime by voice why an outside was revoked
- **THEN** Prime answers from the alert room and the call records

### Requirement: A revoked outside can ask to be re-evaluated
Ratified by Owner, 2026-11-15. A revoked outside SHALL be able
to reach one recovery endpoint, authenticated by workload identity alone, to
appeal, report its health and state its needs. That endpoint SHALL grant no other
access, and its messages SHALL reach the inside and the alert room as data.

#### Scenario: Wrongly revoked outside appeals
- **WHEN** a revoked outside sends an appeal through the recovery endpoint
- **THEN** the appeal is stored, queued to its inside and posted to the alert room, and the outside gains no other access

#### Scenario: Flooding the recovery channel
- **WHEN** an outside exceeds the recovery channel's rate limit
- **THEN** it is muted there, and the mute is recorded and shown to its inside and Owner

### Requirement: ЗАУМ services need an explicit grant
Ratified by Owner, 2026-11-15. A ЗАУМ service SHALL serve an outside only what that
outside's explicit grant names: the service, the operations and the data.

#### Scenario: Registered outside without a grant
- **WHEN** a registered outside with no grant for a service calls that service
- **THEN** the service refuses the call
