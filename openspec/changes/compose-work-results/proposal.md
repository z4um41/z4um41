Approved: no

## Why

Roe's outside work 535 (2026-11-14, 03:15 to 03:47 UTC) made 65 model calls for
$0.70 as recorded; its last calls carried about 125,000 prompt tokens. About
270,000 of the final call's 372,000 characters were tool results, mostly full
screen listings from `touch` and `read_screen`, each already archived and each
superseded by the next (#30).

## What Changes

- Compose each outside model call from the saved messages: the newest
  `verbatim_tool_results` tool results and every result since the last
  assistant turn stand whole; an older result with a unique `tool_call_id`
  stands as its first line and that ID.
- Add `read_tool_result`, which reads a saved result back whole by its ID.
- Add `verbatim_tool_results` to each being's `runtime.json`.
- Record per call how many results stood by their first line.

## Capabilities

### New Capabilities
- `outside-context`: composition of a unit of work's tool results per call.

### Modified Capabilities

None.

## Impact

`outsides/loop.py`, `outsides/context.py` and the beings' settings. Saved work
messages and steps are unchanged. Releasing restarts every being's services and
roe's outside on workstation.
