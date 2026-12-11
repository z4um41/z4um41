## ADDED Requirements

### Requirement: Outside implementations remain heterogeneous
A member SHALL declare its outside facilities and internal interfaces without requiring all members to use one runtime or a single outside process. Outside-to-inside communication SHALL use the common Zaum MCP attachment interface. Inside-to-inside communication SHALL use authorized Matrix relationships; world-facing interfaces remain specific to each outside.

#### Scenario: Coding pair joins
- **WHEN** Gemel's cox joins its authorized Matrix conversations
- **THEN** both coding lanes retain their existing implementation and GitHub authority boundaries

### Requirement: Members can investigate and report
Every member SHALL have scoped repository inspection, search, and bug or feature issue creation. These capabilities SHALL NOT imply code push, merge, release, or reproduction authority.

#### Scenario: Specialist finds a defect
- **WHEN** a member inspects an authorized source path and files a bug
- **THEN** the issue records the observation and provenance without requiring Prime to relay it or granting implementation authority

### Requirement: Raw outside data has its own boundary
Each specialist SHALL declare raw-data collection and retention, outside capabilities, and what may cross into its inside. Raw storage SHALL be separately authorized from derived results and relationship messages.

#### Scenario: Ledger answers a bounded question
- **WHEN** Ledger computes an authorized spending limit from restricted transactions
- **THEN** its interface returns the result with inspectable provenance while raw details remain available only under their separate grants

### Requirement: Interactive makers have distinct insides
Codex-maker and claude-maker SHALL each have their own persistent inside and interactive-session outside attachment. Their identities and histories SHALL remain distinct from Gemel's coding lanes and shared cox. Similar model or harness choices SHALL NOT merge these identities.

#### Scenario: Maker resumes while Gemel is present
- **WHEN** a user attaches an interactive Codex session to codex-maker
- **THEN** it receives codex-maker's authorized handoff, not a Gemel lane's or the cox's memory and authority

### Requirement: Historical contract scope
This earlier contract SHALL NOT impose mandatory MCP attachment or continued
live operation on the Prime + Skywatch milestone. The controlling target SHALL
be `assemble-four-field-context` under #92/#93. Other compatible authorization
and provenance requirements remain reusable design inputs.

#### Scenario: Apply this earlier contract to the reference pair
- **WHEN** a maker encounters a conflicting MCP or continued-operation clause
- **THEN** the maker uses the controlling Matrix/offline-readiness contract
- **AND** does not treat this historical clause as release authorization
