## ADDED Requirements

### Requirement: Matrix reads use the memory tool
The inside SHALL offer search_memory instead of read_matrix, search_matrix and read_summary, preserving exact reads and summary expansion under current source authority.

#### Scenario: Open history
- **WHEN** an inside requests a literal match, page, thread, event or summary
- **THEN** search_memory returns the corresponding source records under the existing access checks

### Requirement: Retirement preserves the record
Retirement SHALL revoke active grants and refuse saved pending retired calls without deleting historical records.

#### Scenario: Resume a retired call
- **WHEN** work contains a pending retired read invocation
- **THEN** work fails visibly before the invocation or a replacement model call
