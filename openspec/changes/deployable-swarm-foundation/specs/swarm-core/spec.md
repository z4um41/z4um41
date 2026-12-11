## ADDED Requirements

### Requirement: Prime coordinates around one person
Each installation SHALL designate one Prime that maintains attention to its principal person, coordinates members, and observes the installation's common Matrix room. Broad responsibility SHALL NOT imply unrestricted access to member records.

#### Scenario: Private specialist reports a need
- **WHEN** Ledger sends an authorized private finding to Prime
- **THEN** Prime can coordinate a response without granting common-room members access to Ledger

### Requirement: Conversational continuity
The core SHALL provide voice and realtime text with continuity of authorized conversation history and commitments across sessions. It SHALL identify the principal and the responding member without conflating a caller with the installation owner.

#### Scenario: Person resumes through another interface
- **WHEN** an identified person resumes in text after a voice call
- **THEN** the responder can retrieve authorized prior context and distinguish completed actions from pending commitments

### Requirement: Coding member retains its workflow
The core SHALL support Gemel through its cox's Matrix participation while preserving lane identities, claims, paired review, and human release gates.

#### Scenario: Prime requests a code change
- **WHEN** Prime sends a request to the coding member
- **THEN** the request enters the existing issue and review workflow and does not itself authorize a release

