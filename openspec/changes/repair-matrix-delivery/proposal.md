Approved: no

## Why

Skywatch attempted reply on private wakeups 82 times in a day without delivering
messages. Two daily jobs posted reminder labels instead of waking it privately.

## What Changes

- Offer reply only when the turn has a Matrix source event; retain explicit sends.
- Preserve rejection of stale invalid reply calls and record the actual tool list.
- Prepare a guarded, separately approved repair of two Skywatch reminder schedules.

## Capabilities

### New Capabilities
- `matrix-delivery`: tool availability and explicit destinations for private wakeups.

### Modified Capabilities

None.

## Impact

Shared inside runtime, regression tests and an operator data repair. Shared code
release restarts all three insides. No implicit DM routing or automatic publication.
