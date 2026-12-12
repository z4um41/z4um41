## ADDED Requirements

### Requirement: The owner sees each being's state
The Zaum API SHALL serve the owner a web page listing every being with
whether its inside and outside are running, its last turn, and its recent
failures and stops, read from the existing records.

#### Scenario: A being's inside has stopped
- **WHEN** a being's inside has stopped with a recorded failure
- **THEN** the page shows the being as stopped with the failure and its time

#### Scenario: A record cannot be read
- **WHEN** the API cannot read a section's records
- **THEN** the page shows that section as unreadable with the error and shows no substitute value

### Requirement: The owner sees and changes each being's settings
The page SHALL show each being's settings as the being-management
interface holds them, and SHALL let the owner change any of them through
that interface, recorded with the owner as the actor.

#### Scenario: Owner changes a being's model by hand
- **WHEN** the owner sets a being's model on the page
- **THEN** the change goes through being management, is recorded as the owner's, and the being's next turn uses that model

#### Scenario: Prime changed a setting
- **WHEN** Prime has changed a child's cadence
- **THEN** the page shows the new cadence and that Prime set it

### Requirement: The owner sees outside connections
Each outside SHALL report the state of its external connections to the
API, and the page SHALL show each connection's state, detail and expiry.

#### Scenario: Gmail authorization revoked
- **WHEN** the Gmail outside finds its token revoked
- **THEN** the page shows the Gmail connection as lapsed with the reason

### Requirement: The owner signs a lapsed connection in again
The page SHALL offer, for each lapsed connection, a control that starts
that outside's own sign-in, and the API SHALL record who started it.

#### Scenario: Owner signs Gmail in again
- **WHEN** the owner uses the control on a lapsed Gmail connection and completes consent
- **THEN** the token reaches the outside's secret store, the page shows the connection as connected, and the start is recorded

### Requirement: The owner sees funding
The page SHALL show the open funding envelope, its limit, its spend and
its end time.

#### Scenario: No envelope is open
- **WHEN** no envelope is open
- **THEN** the page states that no envelope is open

### Requirement: Only the owner opens the page
The API SHALL refuse the page and its read endpoint to any caller it does
not authenticate as the owner, and record the refusal.

#### Scenario: An unauthenticated request
- **WHEN** a request without owner authentication asks for the page
- **THEN** the API refuses it and records the refusal
