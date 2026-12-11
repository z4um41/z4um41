Approved: no

> Supersession notice (2026-11-14, issues #92/#93): for Prime + Skywatch,
> [assemble-four-field-context](../assemble-four-field-context/proposal.md) is the
> controlling target. Mandatory MCP attachment, closable dialogue, doctor-first
> rollout and continued live operation are historical directions, not current
> requirements. Preserve reusable authorization and provenance invariants.

## Why

#52 and #55 reserve signed bootstrap intent, but a declaration currently receives
only identity and digest checks. #63 records why the existing birth scripts
cannot serve as the new lifecycle executor. Before provisioning Prime, you need
a complete plan whose exact artifacts and effects are covered by approval.

## What Changes

Define the declaration, resolved plan, approval binding and execution boundary
for the next lifecycle slice. Plan generation is pure and versioned. Execution
uses a journal and resource reconciliation rather than rerunning a shell script.

This proposal does not implement a planner, change approval version 1, migrate a
store, enroll keys, provision resources or activate Prime. The tasks below retain
those distinctions. Review the contract before implementing its schemas.

## Capabilities

### New Capabilities
- `birth-plan`: validated and pinned plans for Prime provisioning.

### Modified Capabilities

None. The foundation remains the product contract; this is its next bounded
implementation design, alongside authentication and MCP work in #54.

## Impact

Future implementation affects `apis/lifecycle/` and new local fixtures. Existing
members continue. Existing `tools/birth.py` and `tools/birth_host.sh` remain
historical/manual tooling, not a permitted shortcut around lifecycle gates.
