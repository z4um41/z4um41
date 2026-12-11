## ADDED Requirements

### Requirement: Recurrent state excludes historical bodies
The recurring operator-state endpoint SHALL return current status, counts and a
bounded unfinished-work list. Historical bodies SHALL load through explicit
history/detail requests. Configured page size and polling interval SHALL be visible.

#### Scenario: History grows
- **WHEN** the database contains more historical records than the page size
- **THEN** state polling does not return those histories and its unfinished-work list identifies how many records are not displayed

### Requirement: Every historical record remains reachable
Whitelisted histories SHALL support descending-ID keyset pages with explicit
continuation and consistency semantics. Full records SHALL remain readable by
ID. Model-call reads SHALL be scoped to the configured being.

#### Scenario: Traverse a stable dataset
- **WHEN** an operator follows Older until no continuation remains
- **THEN** every record in that stable dataset is returned once without gaps

#### Scenario: New record arrives between pages
- **WHEN** a higher-ID record arrives after the first page
- **THEN** older-page boundaries do not shift and Latest exposes the new record

#### Scenario: Another being's model call
- **WHEN** a caller requests a call belonging to another being through this admin instance
- **THEN** list and detail endpoints do not disclose it

### Requirement: Polling and page failures remain explicit
Status refresh SHALL NOT overlap, reload historical pages, or run while the
document is hidden or detail is open. A history request failure SHALL retain
the prior page and cursor while displaying failure.

#### Scenario: Slow status request
- **WHEN** another refresh is requested before the first completes
- **THEN** no second status request starts concurrently

#### Scenario: Older page fails
- **WHEN** an older-page request fails
- **THEN** the existing page remains visible, its continuation is retained and failure is shown


#### Scenario: First status load fails
- **WHEN** status loading fails before a valid polling setting has been received
- **THEN** the page states that automatic polling stopped and identifies Refresh status as the retry action
- **AND** a successful manual retry resumes polling using the returned setting

### Requirement: Numeric detail identifiers fit the database
Numeric detail routes SHALL reject identifiers outside the positive PostgreSQL
bigint range with HTTP 404 before database access. Valid identifiers SHALL retain
the existing full-detail and being-scope behavior.

#### Scenario: Detail identifier exceeds bigint
- **WHEN** a queue, dialogue, call, work or turn detail identifier exceeds 9223372036854775807
- **THEN** the route returns 404 without querying the database
