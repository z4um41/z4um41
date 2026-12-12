## ADDED Requirements

### Requirement: Every pull request passes an offline check
Every pull request to `main` SHALL run the full test
suite, the disposable-PostgreSQL tests and strict OpenSpec validation on a runner
with no production secrets and no access to ЗАУМ hosts. Merge SHALL be blocked
until the check passes.

#### Scenario: A test fails
- **WHEN** a pull request's check reports a failing test
- **THEN** the pull request cannot merge

#### Scenario: A spec is invalid
- **WHEN** `openspec validate --all --strict` fails on a pull request
- **THEN** the pull request cannot merge

### Requirement: A deploy needs a passing check for its exact commit
The primary-host and workstation deploy jobs SHALL start only after
the offline check has passed for the exact commit being deployed, run on that
merged commit itself and not only on a pull request's head. No test SHALL run on
primary-host or workstation.

#### Scenario: Check failed for the commit
- **WHEN** the offline check has failed, or has not run, for the commit on `main`
- **THEN** neither host job starts and neither host is contacted

#### Scenario: Check passed for the commit
- **WHEN** the offline check has passed for the exact commit on `main`
- **THEN** the host jobs deploy that commit and run no tests on the hosts
