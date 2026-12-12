Approved: no

## Why

#67 records a verified stale-process release: copied admin code contained #62,
but the running process still served #58. Intermediate queued jobs were cancelled
and later jobs diffed only the latest push parent. DEPLOYED advanced before restart
verification, so a green workflow and marker overstated the serving revision.

## What Changes

Use a private per-host journal with a verified successful baseline and pending
reconciliation. Compute cumulative changes, removals and restart needs. Serialize
host deployments, retain interrupted work and record success after health checks.

## Capabilities

### New Capabilities
- `deployment-state`: cumulative host deployment reconciliation across skipped and interrupted runs.

### Modified Capabilities

None.

## Impact

Changes Primary-Host's installed deployer and Workstation's checkout deployer. The private
state directories and initial baselines need explicit operator preparation after
review; merging source alone does not install Primary-Host's root-owned deployer.
No migration, service restart or pipeline configuration change has been performed
by preparing this PR. Activation must be coordinated across both hosts.
