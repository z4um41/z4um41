Approved: Owner, 2026-11-20, chat: "yes both"

## Why

zaum's APIs (the beings' APIs, the model API and the other service APIs) are
reachable only on the tailnet, and every request must be signed by a key or
device a being registered. Two gaps remain. Any device on the tailnet can open
a connection to every API port, though it can do nothing without a key, and a
refused request fails silently, so probing would go unnoticed.

The rule this keeps: zaum's APIs are never public. Only an outside faces the
internet, through its own front door (sign-in for the web app, the provider's
signature for a webhook), and it reaches the APIs over the tailnet with its own
key. A public request never passes through to an API.

## What Changes

- The tailnet policy lets a node reach an API port only when that node runs a
  side or device registered for it. Today that is primary-host, for every being's
  sides, and workstation, for roevweight's outside device. Owner's phone and laptops
  reach the outsides' pages (the lab, the app, the admin views), not the APIs.
- The policy lives in this repository and is applied from it; a change to who
  may connect is a reviewed change.
- Every refused request (an unknown key, a bad signature, a replayed nonce, a
  stale timestamp, a revoked token) is counted by API and cause, with the
  source address, and any refusal notifies Owner.

## Capabilities

### New Capabilities

- `api-edge`: who may connect to zaum's APIs, and what happens when a request
  is refused.

## Impact

- New: tailnet policy file and its apply script; refusal counters on the being
  and model APIs; an alert in home-ops monitoring.
- A new caller (a new host for a side, a new device) needs a policy change
  before it can connect, in addition to its key.
