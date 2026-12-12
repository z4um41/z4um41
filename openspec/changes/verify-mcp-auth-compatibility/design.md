## Test boundary

Use SDK 2.3.0 and its demo source commit
2118f14f8a19bc158d8a1cf90af58d85d187f849. Separate authorization and resource
servers bind loopback and use temporary ports. Demo credentials are not real
human enrollment. Strict audience checking remains enabled. All probes run the
HTTP baseline so client results have independently verified fixture behavior.

The dependency lock applies only to a separate Python 3.12/macOS environment.
Do not add it to Zaum production dependencies. These scripts are explicit
operator probes, outside ordinary pytest collection and deployment tests.

Codex uses a fresh home and file-backed OAuth storage. Its saved synthetic token
must initialize MCP before logout; logout must remove that token locally.
Claude uses a fresh configuration/secure-storage directory and an independently
namespaced keychain entry. Inspect the exact installed binary's namespace logic
before changing the supported version. Confirm the generated entry is absent
before using it, observe its presence after login, and remove only that entry on
cleanup. Compare the default credential item attributes before CLI mutation and
after cleanup without reading secrets. Report isolation failure explicitly if
the synthetic item is missing or the default item changes; report success only
after cleanup. Claude health checks must
transition from Connected after login to Needs authentication after logout.

Codex permits pipe input for --no-browser login; Claude requires a terminal. The
Claude probe uses a pseudo-terminal and removes ANSI/OSC hyperlink formatting
before extracting the authorization URL. This is terminal-output handling, not
rewriting the client's OAuth request. Require exact S256 and resource parameters.

Each script has bounded startup/login/child-exit waits and cleanup in finally.
No model request or browser login is needed. Tokens are synthetic, remain in
temporary storage, and do not appear in result output. No retry follows a failed
probe automatically. A failed run must be diagnosed before another attempt.

## Limits and next work

The demo does not advertise revocation. Local logout establishes local credential
removal, not server-side token invalidation. Expiry, refresh, revocation, other
registration modes, desktop clients, real issuer/subject enrollment and attachment
lease/generation behavior remain separate tasks. This test cannot authorize a
birth, recovery or production configuration change.


## Separate revocation/expiry admission fixture

`probe_revocation.py` uses the SDK's authorization and resource routes with
in-memory ASGI transports and explicitly seeded synthetic tokens. It enables the
revocation endpoint and overrides only the demo provider's outdated string-based
revocation hook with the SDK's current typed-token hook. The original client
probes remain unchanged and cannot claim this endpoint exists in their demo.

The probe checks owner revocation, non-disclosing foreign-client refusal,
unknown-client refusal, idempotent repeated revocation, expired-token admission,
and refusal of an existing MCP session after token revocation. No socket or
production state is used. This does not test real issuer propagation, a running
client's refresh flow or a queued Zaum effect's generation fence.
