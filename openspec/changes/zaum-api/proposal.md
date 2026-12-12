Approved: Owner, 2026-11-28, PR #219 review

# The Zaum API

## Why

ZAUM has exactly one API (ARCHITECTURE.md). Its functions are spread over
several ZAUM services today. This change defines the one API every inside,
outside and the owner calls.

## What changes

- One FastAPI service, versioned under `/v1`, that documents itself:
  OpenAPI 3.1 at `/openapi.json`, interactive docs at `/docs`.
- Resources: context, model calls, memory, tools, dialogue, beings,
  approvals, funding, connections, status.
- It is the Matrix application service for outsides' virtual users.
- The existing ZAUM services move behind it one resource at a time, each
  without interrupting Prime.
- Outsides' own APIs are untouched; they are not ZAUM.

## Impact

- New `api/` application in the zaum repository, using FastAPI as the
  current services do.
- Details of being management, the pair dialogue and outside identity
  come from their own changes (#214, #215, #216); this change fixes where
  they live.
