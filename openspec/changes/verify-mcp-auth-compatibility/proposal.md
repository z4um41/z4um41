Approved: no

> Supersession notice (2026-11-14, issues #92/#93): for Prime + Skywatch,
> [assemble-four-field-context](../assemble-four-field-context/proposal.md) is the
> controlling target. Mandatory MCP attachment, closable dialogue, doctor-first
> rollout and continued live operation are historical directions, not current
> requirements. Preserve reusable authorization and provenance invariants.

## Why

Issue #54 needs evidence that installed maker clients can authenticate to a common
MCP interface. CLI help alone does not prove a complete login or usable credential.
The production issuer and independent human enrollment are still undecided.

## What Changes

Add isolated synthetic probes against the pinned upstream MCP Python SDK example.
Verify HTTP discovery/PKCE/resource checks and installed Codex/Claude CLI login,
credential use and local logout. Keep dependencies and credentials separate from
production. Record unsupported or unverified behavior explicitly.

## Capabilities

### New Capabilities
- `mcp-auth-compatibility`: reproducible synthetic client authentication evidence.

### Modified Capabilities
None. This fixture does not implement Zaum authentication or outside attachment.

## Impact

Adds optional operator-run probes under tools/mcp_auth_fixture and a separate
runtime dependency lock. No deployment unit, live endpoint, maker configuration
or production requirements change. Source issue: #54; foundation capability:
outside-attachment.
