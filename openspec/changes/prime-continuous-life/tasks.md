## 1. Triggers

- [ ] 1.1 Remove the outside's lifecycle watch, `lifecycle_watch_s` and its maintenance state.
- [ ] 1.2 Outside wakes on its verified person (scheduled messages included); inside wakes on dialogue and other insides' Matrix messages.

## 2. Refusals and crashes

- [ ] 2.1 Catch funding refusals on both sides; record them and keep running.
- [x] 2.2 Remove `Restart=on-failure` from Prime's units.

## 3. Grants and attribution

- [x] 3.1 Issue Prime's tool grants without expiry by default, keeping expiry as an option; document revocation in `docs/PRIME_BIRTH.md`.
- [ ] 3.2 Prefix tool-admission operations with the being.

## 4. Tests

- [ ] 4.1 With nothing asked or scheduled, Prime makes no admissions or attempts; a scheduled message wakes it.
- [ ] 4.2 With no open envelope, a message is refused, recorded, and the process stays up; after an envelope opens, the next message is served.
- [ ] 4.3 Prime's admissions are named for Prime.
