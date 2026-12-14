## ADDED Requirements

### Requirement: A commit includes the state of the install
Each commit SHALL include one salted leaf for the code, one for the settings and model choices, and one for each database table, where each leaf is the root of a hash tree over that data.

#### Scenario: The person shows which code was running
- **WHEN** the person discloses the code leaf of a commit with its salt
- **THEN** a reader can check that code against the commit's timestamp and learns nothing about any other leaf

#### Scenario: The person shows one database row
- **WHEN** the person discloses one row, its path to the table root, and the table root's path to the commit root
- **THEN** a reader verifies the row and learns no other row

### Requirement: Committed entries are stored unchanged
The system SHALL store the exact bytes of each committed entry with its salt, and SHALL record a change as a new entry that names the entry it replaces.

#### Scenario: A remembered fact is corrected
- **WHEN** the person corrects a committed memory entry
- **THEN** the original entry still verifies against its commit and the correction is a later entry that names it

### Requirement: Small facts are recorded as separate entries
When the system records an item, it SHALL record the time, the place and the other small facts the item carries as entries of their own in the same commit.

#### Scenario: A photo is let go
- **WHEN** the person lets a photo go after it was committed
- **THEN** the entries for its time and place still verify

### Requirement: Keep rules are set per kind of data and only the owner loosens them
Prime SHALL set a keep rule for each kind of data. Only the owner SHALL be able to make a keep rule less strict. Letting an entry go SHALL remove its data and salt and SHALL leave its hash in the tree.

#### Scenario: An inside asks to let a kind of data go sooner
- **WHEN** an inside proposes a shorter keep period for a kind of data
- **THEN** the rule changes only after the owner decides it

#### Scenario: An entry is let go
- **WHEN** an entry is let go
- **THEN** every other entry in the same commit still verifies

### Requirement: The system verifies a memory before it relies on it
Before the system uses a committed memory entry, and on a schedule, it SHALL re-hash the stored entry and compare it with the commit that covers it. If the comparison fails, the system SHALL report the failure to the owner and SHALL NOT use the entry.

#### Scenario: A stored entry was altered
- **WHEN** a stored memory entry no longer matches its committed hash
- **THEN** the entry is left out of the context and the owner sees which entry failed and when it was committed

### Requirement: Memory is stored independent of any model
The system SHALL keep each memory as text with the identifier of the event it came from, and SHALL be able to rebuild every model-derived form of it from that text.

#### Scenario: The model behind one side is replaced
- **WHEN** the owner changes the model that a side uses
- **THEN** every memory that side could read before the change is readable after it

### Requirement: Each side has a decision setting
Each side SHALL have a setting that names what decides for it: a model from a named provider, or a function. The rest of the system SHALL treat both the same way.

#### Scenario: An outside that only relays
- **WHEN** an outside's setting is a function
- **THEN** the outside makes no model call and reports each result to its inside as before

### Requirement: Commits carry two signatures
A commit made after this change SHALL carry an Ed25519 signature and a signature from a scheme designed to resist quantum attack. A verifier SHALL require both on those commits and SHALL verify earlier commits with the signature they have.

#### Scenario: A commit with one signature missing
- **WHEN** a verifier checks a commit made after this change that carries only one signature
- **THEN** verification fails and states which signature is missing
