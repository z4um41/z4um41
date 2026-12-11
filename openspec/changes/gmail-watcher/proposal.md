Approved: Owner, 2026-11-28, PR #208 review

# The Gmail watcher

## Why

Email is one of the three core watchers (`docs/ARCHITECTURE.md`). Prime
needs a child that watches the person's Gmail and the rest of their Google
services around the clock and reports what matters upward, so Prime can
hold it for the next conversation or reach out.

## What changes

- A new pair, the Gmail watcher, born and managed through the Zaum API's
  being-management interface like any child of Prime.
- Its outside connects to the person's Google account with the person's
  OAuth consent, starting read-only: Gmail, then Calendar and Drive.
- The outside learns of new mail through Gmail's change notifications,
  pulled from a Pub/Sub subscription, so no public endpoint is needed. It
  reads each change through the Gmail history.
- The outside keeps a memory of the person's email and builds
  expectations from it. It passes inward, unasked, only messages that
  surprise it, plus anything matching its inside's standing requests, and
  confirms or denies its expectations when the inside asks.
- The inside judges each message against what Prime has asked it to
  watch for and reports upward into its Matrix room with Prime. Prime
  triages.
- Prime conveys what to watch for in that room, in plain language. The
  watcher keeps those requests as facts in its context.
- Acting on email (drafting, sending, labeling) is not in this change. It
  comes later through the Zaum API's gate.

## Impact

- New outside container: the Google connector.
- New inside config, born through being management.
- A Matrix room between Prime and the watcher; a pair room between the
  watcher's inside and outside.
- The person grants OAuth consent once; the refresh token lives only in
  the outside's secret store.
- Email content stays in the person's private rooms. No collective being
  can read those rooms.
