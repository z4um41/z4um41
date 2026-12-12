## ADDED Requirements

### Requirement: Central product and explicit components
The product SHALL maintain its system contracts and installation definition in z4um41/zaum. An installation SHALL record compatible revisions for separately maintained members, configuration provenance, external services, and secret references without storing secret values in the product source.

#### Scenario: Operator prepares an installation
- **WHEN** the operator selects a product release
- **THEN** preflight identifies required component revisions and missing configuration before activating members

### Requirement: Installations isolate their people
Separate installations SHALL have distinct principals, identities, storage access, relationship grants, and secret scopes. Cross-installation communication and data sharing SHALL require explicit authorization.

#### Scenario: Second person installs Zaum
- **WHEN** another person's installation starts with no sharing grant from Owner
- **THEN** its Prime cannot retrieve Owner's conversations, financial records, or private member memories

### Requirement: Release readiness is observable
A release SHALL distinguish reviewed code, deployed revision, and verified behavior. Installation SHALL provide preflight, resumable migrations, backup/restore, and stop/rollback procedures. Existing owner release and infrastructure gates SHALL remain in force.

#### Scenario: Activation fails
- **WHEN** a member fails its declared readiness check during an authorized rollout
- **THEN** the failure is recorded, further activation stops, and the operator can use the documented recovery procedure without erasing history

