# Design

## Framework

FastAPI with Pydantic models. Every route declares its request and
response models, so `/openapi.json` and `/docs` are the reference. Errors
are `application/problem+json` (RFC 9457) and name what failed; nothing
answers with a default.

## Callers

| Caller | Authenticates with |
|---|---|
| Inside | Its Matrix access token, verified with the homeserver |
| Outside | A workload identity token (#216), mapped to one outside |
| Owner | Owner authentication (on primary-host today, the tailnet identity of Owner's devices) |
| Matrix homeserver | The application-service token |

## Resources

| Path | Callers | Purpose |
|---|---|---|
| `GET /v1/context` | inside | The caller's context cascade |
| `POST /v1/model-calls` | inside, outside | A metered model call; names its kind of work |
| `POST /v1/memory/search` | inside, outside | Search limited to what the caller may see |
| `POST /v1/tools/{tool}/calls` | inside | A brokered tool call, decided by the caller's grants |
| `POST /v1/dialogue` | outside | Post to the pair room as the outside's virtual user |
| `GET /v1/dialogue/events` | outside | Stream of the inside's messages in the pair room (SSE) |
| `GET, POST /v1/beings` | inside (Prime), owner | List beings; birth one |
| `GET, PATCH /v1/beings/{id}` | inside (Prime), owner | Read and change settings |
| `POST /v1/beings/{id}/retire` | inside (Prime), owner | Retire a being |
| `GET /v1/approvals`, `POST /v1/approvals/{id}` | owner | Actions waiting for the person; decide one |
| `GET /v1/funding`, `POST /v1/funding/envelopes`, `POST /v1/funding/stop` | owner (reads: all) | The open envelope; open one; stop |
| `PUT /v1/connections/{name}` | outside | Report a connection's state |
| `GET /v1/status`, `GET /status` | owner | Status data; the status page |
| `PUT /_matrix/app/v1/transactions/{txn}` and the other application-service routes | homeserver | Events for virtual users |
| `GET /healthz` | anyone | Liveness only |

## Moving in

Each existing ZAUM service's function moves behind the matching resource,
is checked against Prime's turns, and the old route is then turned off.
Prime keeps working throughout.
