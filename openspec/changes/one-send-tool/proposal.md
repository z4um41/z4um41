Approved: Owner, 2026-11-30, chat

# One explicit Matrix send tool

## Why

`reply` and `send_matrix` both send a Matrix message, while closing text
currently sends another message without a communication tool. Owner asked
whether the two tools should be one and said an inside can simply stop.

## What changes

- Remove `reply` from the inside runtime, configurations and test scripts.
  Keep `ask_outside` unchanged. The tools that send are `send_matrix` and
  `ask_outside`; text outside a tool call is sent to no one.
- Keep the complete `send_matrix` definition unchanged, including required
  `room_id`, so existing grants remain valid.
- Keep closing text as the turn's note; send it to no one, including after
  recovery. Continue reading historical work containing delivery steps.
- Describe these facts in context. Incoming messages expose their room,
  event identifiers, plus thread for Matrix dialogue. Store dialogue has
  no threads and its input shape stays unchanged.
- Prove the pair-room exchange through `send_matrix` in deploy e2e.

## Impact

Inside runtime/context, configurations, rehearsal/mock scripts and tests.
No ARCHITECTURE.md edit: Matrix remains the record of communication and
outsides still communicate through their pair room. This supersedes the
closing-text delivery behavior retained by the approved `turn-facts`
change; it does not approve #247–#250 or change their branches.

Owner approved collapsing reply into send_matrix and silent closing text on
2026-11-30. The clarified scope leaves ask_outside unchanged.
