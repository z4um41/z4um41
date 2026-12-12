## Read model

/api/state returns services, a bounded unfinished-work list with its total count,
waiting count, latest session metadata, store counts and 24-hour spend aggregates.
It does not return archive history, model-call history, dialogue bodies, old work
or old turn notes. Counts still query the database; this is a bounded response,
not a claim of constant-time SQL. Configuration history is loaded explicitly on
the Config tab and remains outside recurring polling.

/api/history/{kind} accepts only a server-owned whitelist of six datasets. It
uses `id < before`, descending IDs and page_size+1 rows to determine whether
another page exists. next_before is a decimal string to preserve cursor precision.
The before value must be a positive PostgreSQL bigint. No query-supplied SQL,
columns or table identifiers are accepted. Calls and call detail retain a being
filter. Other histories use the configured being-specific database.

The cursor is a live key boundary, not a snapshot: new higher IDs appear on
Latest, and existing records may change. The UI states this. One extra row is
used only to determine continuation, never silently discarded from access.
No rows are removed. Full work, turn and archive details retain existing routes;
dialogue, queue and model-call details gain scoped read-only routes. Opening a
full record may still be large; it is deliberate and no longer a recurring load.

## UI behavior

History starts unloaded and each table has Latest and Older controls. Loading
replaces only that table's page. Status refresh does not reset a cursor or reload
history. A failed page keeps the old page/cursor and displays the failure; it is
not shown as an empty successful result. Current-state failures explicitly mark
displayed data as potentially stale.

A single timeout is scheduled after a status request ends. The in-flight guard
prevents overlap. Hidden documents, the Config tab and open detail panels make
no status requests. Visibility restoration and manual refresh can refresh status.
If the first settings-bearing status response fails, manual retry remains
available; no unstated polling default is substituted. Page size 50 and polling
4000 ms are the initial operator settings chosen for #57, not model budgets.

## Verification and deployment

Python route tests cover all pages, cursor errors, concurrent inserts, missing
records and model-call scoping. A disposable local PostgreSQL integration test
executes the real SQL and ASGI routes with 123 synthetic records per history and
10k-character detail bodies. It verifies current-state bounds, all six traversals,
full details and call isolation. Run it only on a fresh database using
ZAUM_TEST_ADMIN_DSN and `python -m tests.integration_admin_history`; it refuses
existing being/models schemas.

Node tests execute the actual page script with DOM/fetch doubles to verify
polling and independent history state. They are not browser-rendering tests.
Run `node --test tests/admin_history.test.cjs tests/admin_archive_click.test.cjs`.
A real browser check with a large synthetic fixture and a bounded production
read check remain separate release evidence. Peer review precedes merge under
standing authorization. Revert API and page together; no database rollback.
