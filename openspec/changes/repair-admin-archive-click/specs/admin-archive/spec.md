## ADDED Requirements

### Requirement: Archive row handlers preserve literal identifiers
The admin page SHALL encode a serialized row identifier for its HTML attribute
context, preserving its original value when the click handler executes. Quote,
ampersand and HTML characters in IDs SHALL NOT create additional attributes or
elements. Turn and work identifiers SHALL retain their numeric type.

#### Scenario: Archive identifier is a string
- **WHEN** an archive row with a string identifier is rendered
- **THEN** it has a well-formed handler whose showItem argument equals that identifier

#### Scenario: Identifier contains markup characters
- **WHEN** an identifier contains quotes, ampersands or HTML delimiters
- **THEN** these remain data in the argument rather than changing the rendered attribute structure

#### Scenario: Turn or work row
- **WHEN** a numeric turn or work identifier is rendered
- **THEN** its corresponding handler still receives the original number
