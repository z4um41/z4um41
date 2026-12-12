Approved: no

## Why

Skywatch's admission run (2026-11-14, works 2016 to 2018) and Owner's DM question
of 2026-11-12 lost answers the same way: the turn an outside answer woke could
not tell which Matrix message the request was made for, and ended privately.

## What Changes

- `ask_outside` records the Matrix messages in the turn's cause (`refs.asked_for`).
- The outside's reply records the inside requests its unit of work took, from the
  queue (`refs.answers`, as stable dialogue turn IDs in the reply's own session),
  not from dialogue order.
- The current-wake index names, under each outside answer, the requests it
  answers and their Matrix sources, and that nothing has been sent there.

## Capabilities

### New Capabilities
- `answer-provenance`: linking an outside answer to the requests and Matrix messages it answers.

### Modified Capabilities

None. `expose-current-wake` keeps its rule that dialogue order alone is not a
claim of acknowledgment; this change adds recorded provenance alongside it.

## Impact

`inside/runtime.py` and `outsides/loop.py`. Restarts the insides and outsides.
Requests and answers made before release carry no provenance and name none.
