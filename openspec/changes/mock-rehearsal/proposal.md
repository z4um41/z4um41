Approved: Owner, 2026-11-15, chat

## Why

Owner tops up paid inference only after seeing each agent work end to end on mock
inference. Then agents start one at a time.

## What Changes

- A mock chat host on primary-host answers like a model but never calls out (#135).
  Its answers are text only, labelled as mock, and never call a tool.
- A rehearsal points one agent's chat and summary routes at the mock host under
  a $0 installation limit, so every call still passes the real route, size,
  allowance and limit checks, recorded at $0.
- Owner watches the rehearsal: the agent's turns, its Matrix messages and its
  recorded calls. If it passes, he funds it; that agent goes back to its real
  routes under a small priced limit; then the next agent rehearses.
- Order: Skywatch, then the model doctor, then roe, which acts on TikTok and the
  phone, last.

## Capabilities

### New Capabilities
- `mock-rehearsal`: proving an agent end to end before paid inference.

### Modified Capabilities

None.

## Impact

`services/mock_chat`, `tools/mock_rehearsal.py` and `chat_hosts.mock`, all merged
in #135 before this workflow existed. Approving this change confirms them.
