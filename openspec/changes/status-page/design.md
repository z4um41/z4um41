# Design

## Source of truth

The page reads what already exists: turn and failure records, envelope
records, and the connection state each outside reports to the API. It
keeps nothing of its own. If a record cannot be read, the page shows that
section as unreadable with the error; it never shows a guessed or cached
value.

## Connection state

Each outside reports its connections through the API as (name, state,
detail, expires_at), where state is `connected`, `lapsed` or `stopped`.
The Gmail outside reports its authorization and its watch expiry. An
outside with no external connection reports none.

## Settings

The page shows each being's settings by reading the being-management
interface and changes them by calling it, with the owner as the actor. It
has no separate write path, so a change from the page and a change from
Prime are recorded the same way and Prime sees the new values as facts.

## Signing in again

For a lapsed connection, the page links to the outside's own sign-in
start (for Gmail, the OAuth consent flow from gmail-watcher task 1.1). The
API records who started it and when. The page never sees the resulting
token; it goes to the outside's secret store.

## Who can open it

Only the owner. The API authenticates the owner the same way it
authenticates the owner for being management. On primary-host today that is
the tailnet identity of Owner's devices.

## Shape

Server-rendered HTML with no build step and no client framework, readable
on a phone. It refreshes on reload.
