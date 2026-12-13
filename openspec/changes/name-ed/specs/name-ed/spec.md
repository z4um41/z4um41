## ADDED Requirements

### Requirement: The held record is named 3d
Documentation, interface text and code docstrings SHALL call the person's held record "3d", and SHALL gloss it as "the witness" where a reader first meets it. The `witness` package, CLI, tables and API paths SHALL keep their names.

#### Scenario: The owner opens the console
- **WHEN** the owner opens the first-screen console
- **THEN** the section that reports commits and anchoring is titled "3d, the witness"

#### Scenario: A verifier runs the offline check
- **WHEN** someone runs `python -m witness.verify` on a disclosure bundle
- **THEN** the command name and its behaviour are unchanged
