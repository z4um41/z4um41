Approved: Owner, 2026-11-29, chat

# Outside identity

## Why

Outsides authenticate with short-lived platform identity, never static
keys (ARCHITECTURE.md). Today they use signed keys and host-bound tokens.

## What changes

- An outside presents a token from the platform it runs on.
- The Zaum API verifies it and maps the (issuer, subject) pair, registered
  through being management, to one outside.
- SPIRE JWT-SVIDs on primary-host first; GCP, AWS and Kubernetes issuers are
  added when an installation runs there.
- Signed keys and host-bound tokens are turned off once each outside has
  moved.

## Impact

SPIRE server and agent on primary-host; Zaum API authentication; zaumai's
Prime outside fetches its SVID.
