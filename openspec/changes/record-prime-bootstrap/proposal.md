Approved: no

## Why

#35 requires Prime-first birth with independently verified user approval,
resumable state and a single Prime enforced by storage. Existing birth scripts
render and provision resources without this operation record. #51 takes the
first executable prerequisite from the foundation's member-lifecycle contract.

## What Changes

Add a local lifecycle store that verifies content-bound Ed25519 approvals from
explicitly configured principal public keys and atomically reserves one Prime.
Persist declaration, signed approval, nonce binding, revocations and audit rows.
Expose no HTTP/MCP endpoint and invoke no provisioning or activation code.

## Impact

New inactive Python module and offline tests only. No service, installation key,
Terraform, deployment mapping or existing member changes. This does not complete
the lifecycle API or authorize a real Prime birth.
