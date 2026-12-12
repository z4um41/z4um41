## 1. Service

- [ ] 1.1 FastAPI application with authentication for the four callers
- [x] 1.2 Problem documents for all failures
- [ ] 1.3 Deploy on primary-host next to the existing services

## 2. Move in, one resource at a time, checked against Prime's turns

- [ ] 2.1 Model calls and funding
- [ ] 2.2 Memory search
- [ ] 2.3 Tools
- [ ] 2.4 Context
- [ ] 2.5 Dialogue and the application service (#215)
- [ ] 2.6 Beings (#214)
- [ ] 2.7 Connections and status (status-page)

## 3. Tests

- [x] 3.1 `/openapi.json` lists every route with its models
- [x] 3.2 An unauthenticated call is refused and recorded
- [x] 3.3 A failure returns a problem document and no substitute

First additive slice: `api/README.md` records implementation, offline tests and
release steps. 1.1 stays open for outside workload identity (#216). 1.3 stays
open for reviewed deployment. 2.1 has chat/summary, quotes and funding in the new
API, but stays open for a real Prime-turn check and reviewed client cutover.
Existing routes and all outside applications remain unchanged. Tests 3.1–3.3
are offline HTTP evidence, not claims of live acceptance.

Tasks 2.2 and 2.4 now have inside-only API routes and a simultaneous Prime/e2e
client cutover. `api/README.md` documents migration 002, preserved context and
memory behavior, offline tests and the extended deploy acceptance. These boxes
remain open until the reviewed release passes its live turn check.

Task 2.3 now brokers Prime's enabled metered tool, `search_memory`, through
`POST /v1/tools/{tool}/calls`. The API enforces its current lifecycle grant and
retains attributed embedding admission/start/finish and durable replay. The
acceptance turn calls it once and checks the saved tool and ledger/API records.
`api/README.md` records migration 003 and the mock-host configuration preparation.
The checkbox remains open until the reviewed release's live acceptance passes.

Task 2.7's status portion now has owner-only `GET /v1/status` and `GET /status`,
with inside turn records and installation funding. Running/stopped is deferred
until insides have a liveness record or run under Compose; no placeholder field. The e2e checks its
last turn through the same reader in-process, without an HTTP owner bypass.
Connection reporting waits for outside identity; settings and sign-in controls
wait for approved being management. See `api/README.md` for migration 004 and
private status configuration. Live HTTP acceptance remains an owner-Mac check.
