# Inside tool registration and grants

An inside application can supply trusted `Extension(definition, invoke)` objects
to `Inside(..., extensions=...)`. The definition is the existing function-tool
schema; `invoke(arguments, transaction_id)` is an asynchronous implementation
returning text. The transaction ID is stable for a resumed invocation; a tool
that produces effects must use it to make those effects idempotent.

Registration makes an implementation known. The runtime reads the authenticated
being API's `/tool-grants` before offering tools and again immediately before
dispatch. Only installed definitions whose name and digest match an active grant
are callable, including builtins. Configuration `tool_grants` names confer no
authority. Missing, malformed or unavailable API responses fail without a
configuration or cached-grant fallback. The API enforces installation scope,
expiry and revocation; dispatch uses a fresh read after the model's decision. Results retain the invocation ID and success/error status. Extensions
cannot replace builtins or duplicate another registered tool name.

There is no import-from-model-text, executable upload or self-grant endpoint.
Lifecycle still has to authenticate owner approval for creating/installing a tool
and for granting it to particular insides. This constructor seam does not supply
that authority. It is not the tool registry for outside applications.

`tests/test_inside_extensions.py` uses a small local echo fixture to prove separate
registration/grant, invocation association, dispatch-time revocation and collision
rejection under scripted inference and the network guard. No live tools are added
by these tests.

## Exact definition identity for durable grants

`inside.extensions.definition_sha256(definition)` defines the v1 digest shared
with lifecycle. Validate the complete function-tool declaration, then encode it
with Python JSON using `sort_keys=True`, `ensure_ascii=False`,
`separators=(',', ':')`, and `allow_nan=False`. Hash the UTF-8 bytes with SHA-256
and return lowercase hexadecimal. Only JSON types and string object keys are
accepted. Do not normalize Unicode, reorder arrays, remove extra fields or
coerce numbers. Finite fractional schema constraints are supported; `1` and
`1.0` retain different encodings. Use this helper rather than a different
language's default JSON serializer.

The digest binds the declared interface, including its description, not Python
implementation bytes. Implementations still require trusted installation and
release review. It grants no permission by itself.

This implements the runtime half of #97 under the OpenSpec
`assemble-four-field-context` requirement “Inside tools have independently
authorized grants.” The matching API/store from #119 is composed at its reviewed
revision `cf9837d`. This branch cannot run against an older being API: it
fails on the missing grant endpoint. Apply approved migrations and provision
owner-confirmed baseline grants before any release. Do not interpret example
configuration name lists as installed authorization. Prime bootstrap provisioning
and the complete lifecycle acceptance test remain unfinished.

`tests/test_tool_definition_identity.py` pins the digest encoding.
`tests/test_inside_live_grants.py` exercises the actual runtime with no fixture
provisioning: configuration cannot grant a builtin, changed definitions lose
access, dispatch rereads grants, and malformed/unavailable grants fail closed.
Other runtime scenarios explicitly call `tests.harness.grants.provision_inside`
to install a fake owner's baseline into their fake store once. Restarts preserve
that store's grants and revocations. This fixture is not production lifecycle
authorization; the database/store tests must independently establish that.

`tests/test_inside_grants_postgres.py` connects actual runtime offer/dispatch to
the actual grant handler and real PostgreSQL inside/owner roles. A proposal alone
permits no tool; an owner grant enables a builtin; revocation after offering it
prevents its next effect. The HTTP signature verifier is stubbed in this test;
cryptographic authentication has separate checks. Owner host/listener store wiring
is covered by `tests/test_owner_being_stores.py`.
