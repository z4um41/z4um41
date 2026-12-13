## ADDED Requirements

### Requirement: The record claims only what was recorded and when
A disclosure SHALL assert only that the disclosed entry was committed, unaltered, no later than its timestamp.

#### Scenario: A reader verifies a disclosed photo
- **WHEN** a reader verifies a disclosure that contains a photo
- **THEN** the result states when the photo was committed and makes no statement about what the photo shows

### Requirement: Sign-ins leave a receipt in the record
When an outside completes an authentication for the person, the system SHALL store what the other party signed, with the keys needed to check it later, and SHALL commit its hash.

#### Scenario: The person signs in to a service
- **WHEN** a sign-in returns a signed token
- **THEN** the token is stored on the person's side and its hash is in the next commit

### Requirement: Observations include the radio surroundings
A signed device observation SHALL carry the cell, Wi-Fi, Bluetooth and satellite signals the device can read at that moment, and SHALL state which of them the device could not read.

#### Scenario: A phone that cannot read cell identifiers
- **WHEN** the device platform withholds cell identifiers
- **THEN** the observation records them as unavailable, not as absent

### Requirement: Nearby installs witness each other
A device SHALL broadcast a short-lived identifier derived from a secret it holds, and SHALL record the identifiers it hears with their time. The person SHALL be able to show that one identifier was theirs without revealing the others.

#### Scenario: Two people prove they met
- **WHEN** one person discloses the origin of an identifier and the other discloses the entry that heard it
- **THEN** a reader can check both against their timestamps

### Requirement: Verification needs no network between people
Verifying a disclosure SHALL need only the disclosure and public timestamp data.

#### Scenario: A reader is offline
- **WHEN** a reader holds a disclosure and the relevant block headers
- **THEN** verification completes with no call to the person's install

### Requirement: A person can prove a property of their record
The system SHALL let the person run a published program over their own record and produce its output with a proof bound to a committed root.

#### Scenario: Presence in a region
- **WHEN** the person runs a published program that tests presence in a region over a month
- **THEN** the reader learns the answer and no observation

### Requirement: Each relying site gets its own pseudonym
The system SHALL derive a different, stable pseudonym for each relying site, with a proof that it belongs to a record of a stated minimum age.

#### Scenario: Two sites compare
- **WHEN** two sites compare the pseudonyms the same person gave them
- **THEN** they cannot tell the pseudonyms belong to one person

### Requirement: Another install's prime is an outside
A person's prime SHALL reach an install it does not own only through an outside that signs in as the person.

#### Scenario: A workplace install
- **WHEN** the person's prime asks their workplace prime a question
- **THEN** the workplace applies the person's role, and the sign-in is an entry in the person's own record

### Requirement: The prime owns every loop
Only the prime SHALL start, reschedule or stop a loop. An inside SHALL be woken only by an inside or by its own outside; an outside SHALL be driven only through its own interface.

#### Scenario: A child tries to start a loop
- **WHEN** a child being requests a schedule for another being
- **THEN** the request is refused and the prime is told

### Requirement: A disclosure states who attests each entry
A disclosure SHALL mark each entry as self-reported, device-signed, or attested by a named third party, and SHALL show any period in its range for which the person was not observed.

#### Scenario: A location with no outside support
- **WHEN** a disclosed location entry has no device signature and no third-party record
- **THEN** the reader sees it marked self-reported

#### Scenario: The phone was left behind
- **WHEN** the device reports it was separated from the person for part of the disclosed range
- **THEN** the disclosure shows that part as unobserved

### Requirement: Only the person answers an authentication prompt
The system SHALL carry an authentication or approval prompt to the person and SHALL NOT answer one on their behalf. Only the owner principal SHALL decide an outside action request or issue a standing grant. An inside, the prime's included, SHALL only relay such a request. A recorded confirmation SHALL be the device's signed statement, never biometric data.

#### Scenario: A being could approve its own request
- **WHEN** a being is the origin of a request that needs the person's approval
- **THEN** no being can supply that approval

#### Scenario: The prime's inside decides another being's request
- **WHEN** the prime's inside submits a decision on an outside action request that a different being originated
- **THEN** the decision is refused and the request stays pending for the owner

#### Scenario: An inside issues a standing grant
- **WHEN** any inside submits a standing grant, with or without constraints
- **THEN** the grant is refused
