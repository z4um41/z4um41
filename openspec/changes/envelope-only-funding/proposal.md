Approved: Owner, 2026-11-18, chat ("nothing should be restricting funding right now we should only be worried about instrumentation and restricting it at the top level as I've been doing my monitoring as we go being intentional, retaining control by observation we do not leave things to Chance. We do not guess.")

# The envelope is the only funding limit

## Why

During the #99 trial, Prime's inside chose a $0.01 request below the outside's
$0.064 one-attempt bound, and the outside refused the work before any model
call. #166 proposed showing the inside that bound. Owner's direction replaces
it: nothing below the envelope he sets restricts funding. He keeps control by
watching every call and by setting and stopping the envelope.

## What changes

- `ask_outside` no longer takes `budget_usd` or `expires_in_s`, and the inside
  no longer creates a request allowance per ask.
- Standing and request allowances stop capping spend. Every funded attempt is
  still quoted, reserved and settled, against the open envelope only.
- Every attempt's record still names its being, side, work item and the inside
  request that caused it, so spend stays attributable per side and per request.
- The envelope's caps (dollars, attempts, tool executions, end time) and the
  owner's stop are the only funding limits. With no open envelope, no funded
  call is made.
- Hourly tool-call limits are not funding and do not change here.
- #166 (`inside-request-budget-quote`) is withdrawn.

## Impact

`inside/runtime.py` (`ask_outside`), `request_funding`, `dialogue.py`,
`apis/model/allowances.py`, `apis/model/envelope.py`, the reference outsides'
funding facade, and `docs/REQUEST_FUNDING.md`.
