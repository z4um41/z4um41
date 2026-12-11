Approved: Owner, 2026-11-19, chat ("we can run zaumai locally then port to either cloud again later, great idea. all around, esp: - Replace the side channels with the internal dialogue. - Remove the fallbacks and persona text on the outside. yes", answering whether Prime should pair zaumai's outside with zaum's inside)

# Prime's outside is its person's channel

## Why

Owner, 2026-11-18 and 19, in chat: he is the board, and Prime is a founder CEO
with no employees, one complete pair. Its outside half faces its person. Its
inside half faces the system. Today it is the other way round: Prime's inside
joins Owner's Element room, and its outside, `prime-lifecycle`, faces the
lifecycle record, which is system state.

z4um41/zaumai already has an outside that is a person's channel. Its recovered
runtime (`applications/twilio/src/zaum`) talks with a person by browser voice
and typed text, verifies them (an IAP-verified email on the web, Twilio Verify
on the phone), and keeps the conversation in summary windows across calls.
Its phone adapter exists but has no route yet. zaumai's own inside has no
Matrix and is not used here.

## What changes

- Prime's outside is zaumai's outside (its conversation service and
  channels), run on primary-host first, with no cloud dependency; porting it to a
  cloud later changes nothing in this contract.
- Prime's inside is zaum's inside. It leaves Owner's Element room as a
  conversation channel; it talks to its outside over the store dialogue and to
  other insides over Matrix.
- zaumai's one-shot side channels between its sides (outside-directed
  messages, private-message whispers, context updates) are replaced by the
  internal dialogue: one continuous inside↔outside conversation in Prime's
  store, read by both sides, with older history reduced by the same summary
  layers, given to both sides each turn.
- The outside's fallbacks are removed: the fail-open context cache, the
  greeting route fallback to a default model, repair of malformed model output,
  and the no-model deterministic default mode. A failure is recorded and shown.
- The outside's persona and rules text is removed ("You are ZAUM…" seeds and
  hard-coded behaviour instructions).
- This replaces `prime-continuous-life`'s earlier line that the outside acts
  only on its inside's requests. Owner, 2026-11-19, chat: "yes, fix both".
- The lifecycle tools move from `outsides/prime` to Prime's inside;
  `prime-lifecycle` as an outside is retired.
- Prime's outside authenticates to zaum's being API with its own signed key,
  like every outside, and its model calls draw on the envelope.

## Impact

z4um41/zaumai `applications/twilio/src/zaum` (conversation service, live
session, mailbox, context hydration wiring, fallbacks, prompts) and its
primary-host deployment; z4um41/zaum `inside/runtime.py`, `outsides/prime/`,
`beings/prime/*.json`, `deploy/prime-*.service`, `docs/PRIME_BIRTH.md`.
#169 (`render_plan` in the lifecycle outside) is superseded by moving those
tools to the inside.
