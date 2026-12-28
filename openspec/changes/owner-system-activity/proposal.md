Approved: Owner, 2026-12-28, Codex chat, “Approve this first change”

# See your system and ask Prime

## Why

You can sign in at app.zaum.ai, but the controls, heartbeat files, Face history
and Prime's inbox answer different questions. You need to see which component
reported what, when it happened, what failed and where the evidence stops.

## What changes

In z4um41/z4um41, add a signed-in System view and an owner-only way to ask
Prime about the latest activity. Show who reported each item, a short excerpt
of an owner-visible report, its UTC time and its source. Keep private memory,
unrelated messages and tool arguments out of this view. Use the existing
installation, owner verifier and Prime pair. Label gaps and unanswered questions.

## Impact

The owner can read the approved subset of reports and send questions in
Prime's pair. No new outside grant, third-party disclosure, model subscription,
database migration, release, infrastructure change or video feature is approved.
