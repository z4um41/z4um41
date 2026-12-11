Approved: no

> Supersession notice (2026-11-14, issues #92/#93): for Prime + Skywatch,
> [assemble-four-field-context](../assemble-four-field-context/proposal.md) is the
> controlling target. Mandatory MCP attachment, closable dialogue, doctor-first
> rollout and continued live operation are historical directions, not current
> requirements. Preserve reusable authorization and provenance invariants.

## Why

#52's operation store makes bootstrap intent durable but has no request boundary.
#35 needs a lifecycle API. This next slice exercises signed intent through HTTP
without introducing provisioning or claiming complete human enrollment.

## What Changes

Add an explicitly constructed ASGI app with one POST reservation route, strict
JSON parsing, a required request-size setting, private noncacheable receipts and
request-level authorization tests. It delegates signature, scope, replay,
revocation and atomic uniqueness checks to #52's store.

## Impact

Stacked on #52. No module-level deployed app, unit, endpoint, configuration,
credential, migration or existing member changes. This is not the MCP OAuth
endpoint planned in #54 and does not replace its authentication work.
