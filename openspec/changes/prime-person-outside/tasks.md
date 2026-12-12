## 1. Outside (z4um41/zaumai)

- [x] 1.1 Run the recovered runtime on primary-host as Prime's outside, signed to zaum's being API with its own key.
- [x] 1.2 Replace outside-directed messages, private-message whispers and context updates with the store dialogue.
- [x] 1.3 Give the outside the dialogue's summary layers each turn.
- [ ] 1.4 Remove the fail-open context cache, greeting route fallback, output repair and deterministic default mode.
- [ ] 1.5 Remove persona and rules text from the outside's prompts.
- [x] 1.6 Fund the outside's model calls from the envelope.

## 2. Inside (z4um41/zaum)

- [ ] 2.1 Move the lifecycle tools into Prime's inside; retire `prime-lifecycle`.
- [ ] 2.2 Remove Owner's Element room from the inside's conversation rooms; keep Matrix for other insides.
- [ ] 2.3 Update `beings/prime/*.json`, units and `docs/PRIME_BIRTH.md`.

## 3. Tests

- [ ] 3.1 A person's message reaches the inside only as the outside's dialogue message, and the inside's reply returns through the outside.
- [ ] 3.2 Both sides' contexts carry the same dialogue, summarized by the same layers.
- [ ] 3.3 A failed context read or model refusal on the outside is recorded and shown, with no fallback.

Evidence and remaining gaps: [2026-11-26 audit](audit-2026-11-26.md).
