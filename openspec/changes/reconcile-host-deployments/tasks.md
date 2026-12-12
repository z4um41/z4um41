## 1. Implementation
- [x] Add cumulative successful/pending host journal with atomic writes.
- [x] Validate complete persisted journals before retry, phase advance or completion.
- [x] Wire Primary-Host and Workstation to the journal and host locks.
- [x] Advance success only after existing restart health checks.
- [x] Test skipped/interrupted/reverted histories and shell failure recovery.
- [x] Parse the PowerShell script on Workstation without executing deployment.
- [x] Execute five isolated PowerShell scenarios on Workstation: success, failed copy, failed health, reverted partial copy/removal and mutex exclusion.
- [x] Document coordinated operator installation/bootstrap and rollback instructions.
- [x] Obtain peer review at the final head.

## 2. Activation
- [x] Verify a baseline on each host under a coordinated deployment pause.
- [x] Install the root-owned Primary-Host wrapper/helper and initialize private journals.
- [x] Perform one bounded deployment and check journal, files and process evidence.
- [x] Record live results and limitations on #67.

Release evidence: [2026-11-14 upgrade record](../../../deploy/ci/UPGRADE_2026-11-14.md).
Peer review applies to deployer head `dba9e2b`; later documentation changes receive separate review.
