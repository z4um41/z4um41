Approved: no

## Why

Skywatch #47 remains open after #49. On 2026-11-14, natural turns
2072–2075 requested nearly identical outside reports on unrelated shared-room
messages. Turn 2077 correctly omitted reply, but wrote its report as a private
note instead of calling send_matrix. Roughly 75k tokens of input/history were
present in sampled calls. These observations establish behavior, not its cause.

## What Changes

Append a factual current-wake index after the existing input history. Identify
source events, the trailing inside requests with no subsequent outside answer,
and the distinction between private assistant text and explicit delivery.
Correct the prompt's stale claim that every tool is always available.

This is a testable context-presentation change, not a deterministic relevance
filter, duplicate suppression, automatic publication, or proof of better model
behavior. #30 remains responsible for whole-context budgets.

## Impact

Shared inside runtime and prompt; all insides restart on deployment. No database
migration, schedules, permissions, model routing, or outside actions change.
