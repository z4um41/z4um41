Approved: no

## Why

#57 records an operator page that repeatedly fetches and renders its entire
history. The live tab reached roughly 831 MB and prevented a reliable archive
click check after #53. The current SQL has no history page boundaries.

## What Changes

Separate current state from history. Add explicit before-ID pages for work,
queue, dialogue, turns, archive and model calls. Page rows omit large bodies;
existing or new detail routes retain the full record. Add visible page controls,
loading failures and polling that neither overlaps nor runs while hidden or
viewing detail. Limits come from apis/admin/settings.json and are shown.

## Impact

Only the operator admin API/page and tests. No member, model, history retention,
raw data, database migration or access configuration changes. The API response
shape changes together with its sole repository UI client. roevweight-admin is
the only restart. No third-party script or new production dependency is added.
