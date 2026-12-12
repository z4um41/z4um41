Approved: no

## Why

Skywatch inside work 1984 (2026-11-14) sent 54,127 prompt tokens, about 80% of
them 26 stored summaries; one runs past 40,000 characters. The summarizer was
never told how much room a summary has (#30).

## What Changes

- Add `context_budget_tokens` per side to each being's `runtime.json`.
- Tell each summary call an advisory allowance in words for that history.
- Refuse an invalid budget before any summary call.
- Restart the sides that use `history/` when it changes.

## Capabilities

### New Capabilities
- `history-summaries`: advisory sizing of layered history summaries.

### Modified Capabilities

None.

## Impact

`history/layers.py`, the three beings' settings and `deploy/ci/units.json`.
Releasing restarts every being's API, inside and outsides. Existing summaries
are unchanged. Whole-context composition to the model's window stays on #30.
