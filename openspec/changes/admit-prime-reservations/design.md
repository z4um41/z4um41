## Contract

`create_app(store, max_request_bytes=...)` receives a store already configured
with trusted installation/principal keys. It opens no socket and supplies no
implicit configuration. `POST /v1/prime/reservations` accepts exactly three
fields: approval object, base64 signature string and declaration object. The
versioned signature from #52 authorizes reservation of this exact intent; there
is no unrelated transport header that can authorize an unsigned payload.

The body must use application/json and UTF-8. Duplicate object keys at any depth,
noninteger numeric values, invalid encoding and unexpected fields fail before
store admission. The actual streamed body is bounded by the required setting,
independent of Content-Length. Slow clients, ingress rate limits, TLS, host
binding and deployment remain host-adapter work; this is not production-ready
network exposure. Signature verification runs off the event loop with the store.

Successful admission and exact authorized retry return HTTP 200 with only
installation, operation, member, reserved state and creation time. They do not
return stored signature, declaration or history. Invalid input is 400,
unsupported content type 415, oversized input 413, and signature/scope/state
refusal 403 with the generic body `{"error": "reservation refused"}`. The store
retains the precise refusal reason in its operator audit; the HTTP body does not
disclose configured principal keys, nonce usage or Prime reservation state. This
is response-body privacy, not a claim of constant-time authorization. Unexpected storage failure remains 500 rather than being described
as an authorization refusal or a successful birth. All responses have
private/no-store and nosniff headers, including errors.

Possession of a valid unrevoked approval permits submission or exact retry of
that approved intent, not a change to it. The endpoint does not provide general
login or an account session. No discovery, enrollment, revocation, recovery,
activation or arbitrary operation-read endpoint is exposed. Any future read or
mutation route needs its own authenticated admission contract. The local trusted
operator revoke method is not made remotely callable.

## Relationship to MCP and human authorization

This HTTP route is a bootstrap-approval admission boundary, not an MCP transport
or a substitute for #54. Real human enrollment and key custody are unresolved;
all tests use generated local fixture keys. A delegated MCP session must not gain
the human approval signing key. Before any live birth, implement the separately
verified human flow, MCP readiness, effect reconciliation, recovery and activation
gates from the foundation. This factory must not be exposed as a production
service merely because request-level tests pass.

## Evidence and rollback

Starlette request tests cover signed and unsigned submissions, exact retries,
revocation, malformed/duplicate JSON, request size without Content-Length, absent
privileged routes, numeric configuration validation and a failing SQLite insert.
They exercise the real store, not a mock authorization result. They do not test a
network listener, browser human login, OAuth or live provisioning.

Deployment mapping has no prefix for these new inactive files. Merge restarts no
services. Removing this module leaves existing beings and the operation-store
contract unchanged. Peer review is required under standing merge authorization.
