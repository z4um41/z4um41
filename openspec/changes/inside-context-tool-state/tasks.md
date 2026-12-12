## 1. Slots

- [ ] 1.1 Define a slot (what it is and what you can do with it, status, current value with call metadata) and build the context only from slots.
- [ ] 1.2 Matrix slot from Matrix API updates to the inside's DMs and rooms.
- [ ] 1.3 Memory, model, ask_outside and remaining tools as slots.
- [ ] 1.5 Remove installation, origin and owner-statement content from the inside's context.
- [ ] 1.4 Remove the facts block and separate situation and results sections.

- [ ] 1.6 Rewrite tool descriptions as what each tool is and what you can do with it; anything that must hold (caps, grants, who may send) is enforced in code and shown as status.
- [ ] 1.7 Stop reading `ORIGIN_BRIEF.md` and the delivery notes into the context.

- [x] 1.8 Deliver each round's output toward its input; offer "don't reply / end the conversation" in the Matrix slot and have the harness record it and send nothing.

## 2. Tests

- [ ] 2.1 A turn's context contains only slots, one per offered tool.
- [ ] 2.2 A search's slot carries its request metadata and results into the next round.
- [ ] 2.3 A new Matrix message appears as the Matrix slot's value with its metadata.
- [x] 2.4 A reply is posted where the message came from; a no-reply choice is recorded and nothing is posted.
