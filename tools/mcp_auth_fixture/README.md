# Synthetic MCP authentication fixture

Use these probes for issue #54. They exercise a pinned upstream demo, not Zaum's
production authorization service. They do not authenticate the human, attach an
outside, grant birth approval, or invoke a model. The demo's fixed credentials
are synthetic. Its resource server offers only a time tool.

## Prepare an isolated environment

Use Python 3.12 on macOS. Keep this environment separate from production and
from the main test environment: the SDK uses newer framework dependencies.
Choose unused scratch directories for the following commands.

```sh
git clone --branch v2.3.0 --depth 1 https://github.com/modelcontextprotocol/python-sdk.git /tmp/zaum-sdk-fixture
git -C /tmp/zaum-sdk-fixture rev-parse HEAD
```

The commit must be `2118f14f8a19bc158d8a1cf90af58d85d187f849`. Inspect its
`examples/servers/simple-auth/` source before installing. The lock pins the
fixture's runtime dependencies; it is not a production dependency decision.

```sh
python3.12 -m venv /tmp/zaum-auth-fixture-env
/tmp/zaum-auth-fixture-env/bin/python -m pip install -r tools/mcp_auth_fixture/requirements.lock
/tmp/zaum-auth-fixture-env/bin/python -m pip install --no-deps /tmp/zaum-sdk-fixture/examples/servers/simple-auth
/tmp/zaum-auth-fixture-env/bin/python tools/mcp_auth_fixture/probe_http.py
```

The probe starts two loopback servers on temporary ports and tests protected
resource discovery, OAuth metadata, S256 PKCE, an authenticated MCP initialization
wrong-audience rejection and hostile Origin/Host rejection. It requests protocol 2025-11-25. Invalid credentials
are not a substitute for the wrong-audience test: the latter uses a valid token
issued for a different resource.

## Exercise the installed clients

```sh
/tmp/zaum-auth-fixture-env/bin/python tools/mcp_auth_fixture/probe_codex.py
/tmp/zaum-auth-fixture-env/bin/python tools/mcp_auth_fixture/probe_claude.py
```

The probes require Codex 0.167.2 and Claude Code 2.1.323 respectively. Reinspect
configuration and credential-storage behavior before changing these guards.
They use the CLI binaries on PATH and only their MCP configuration/login commands.
They never start a coding/model turn. No browser is opened.

Codex uses a fresh Codex home and the file OAuth credential backend. The probe
checks that the token saved there can initialize MCP and that local logout removes
it. It does not read your normal credential file.

Claude's probe is macOS-specific. It sets a fresh configuration and secure-storage
directory. In the inspected binary, that directory's SHA-256 prefix namespaces
the keychain service. Before login, the probe checks that its exact generated
service is absent and, after login, confirms that the synthetic item exists.
It compares the default `Claude Code-credentials` item attributes before the CLI
runs and after cleanup; they must be unchanged. Cleanup deletes only the
synthetic service. Missing isolation evidence produces `credentials_isolated: false`
and a failed run. Success is reported only after cleanup and these checks.
The probe never reads real keychain credential contents. Login needs a pseudo-terminal even with
`--no-browser`. Terminal hyperlink formatting is removed before parsing the
printed authorization URL. After login, `mcp get` must report Connected; after
logout it must report Needs authentication.

The scripts repeat the HTTP baseline intentionally so each client result is
independently reproducible with its own servers. Failed probes are not retried
automatically. Process and credential cleanup runs in `finally`. Do not use
Python `-O`, which would disable the outcome assertions; the probes refuse it.
Only synthetic credentials enter ephemeral server logs, which are deleted with
the fixture directory. Final output contains outcomes, not token values.

## Verify revocation and expired-token admission separately

```sh
/tmp/zaum-auth-fixture-env/bin/python tools/mcp_auth_fixture/probe_revocation.py
```

This probe uses in-memory ASGI transports and seeded synthetic tokens. It enables
the SDK revocation route with a small fixture provider adapter. The upstream demo
has an old string-based `revoke_token` hook; the SDK handler passes a typed token
object. The fixture adapter implements that current contract explicitly. It does
not silently patch the upstream demo used by the client probes.

The owner can revoke its token; the next resource request is refused, including
one using an existing MCP transport session ID. Another client cannot revoke it;
an unknown client is refused. Repeated revocation succeeds without restoring the
token. A seeded expired token is refused. These checks establish SDK route and
provider behavior, not a real issuer's revocation propagation, client logout
revocation, or clock-driven client refresh.

## Evidence and limits

All four probes passed on the human's Mac against the pinned SDK example on
2026-11-14. The results establish compatibility with this synthetic DCR server.
They do not establish desktop-app behavior or compatibility with a production
identity provider, pre-registered clients, or client metadata documents.

The upstream demo does not advertise a revocation endpoint. Local logout is not
server-side revocation. The separate in-memory probe supplies the limited
revocation/expired-record evidence above. Installed-client expiry and refresh,
production revocation, real issuer/subject enrollment and Zaum attachment
generations remain unverified. There is no new
live route, unit, credential enrollment or production requirement here.

Sources:
- [Pinned upstream demo](https://github.com/modelcontextprotocol/python-sdk/tree/2118f14f8a19bc158d8a1cf90af58d85d187f849/examples/servers/simple-auth)
- [Codex configuration schema](https://github.com/openai/codex/blob/main/codex-rs/core/config.schema.json)
- [Claude configuration documentation](https://code.claude.com/docs/en/settings)

The installed binary supplied the Claude keychain namespace evidence; configuration
documentation alone does not establish that detail.
