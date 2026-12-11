## 0. Ratification

- [x] 0.1 Owner ratified commit fb0d225 with his choices (2026-11-15, chat)
- [x] 0.2 Write the implementation tasks and split them between the makers

## 1. The dialogue in the being's store (Claude)

- [x] 1.0 Prime's store, explicitly: `beings/prime/db` holds the same store migrations as Skywatch's (000 to 014),
      with Prime's own database and roles, so Prime's rehearsal and its cutover use a real store, not a fake
- [x] 1.1 Per-being store migration: a continuous dialogue with no session required (`session_id` nullable),
      `transaction_id` unique per speaker, `reply_to`, `sources` and `funding`; the sender stays fixed by row
      security; a new message queues the peer's wake through `being.queue` (#149, reviewed `9a28846`, merged `a8e7a2d`).
- [x] 1.2 Being API `POST /dialogue` (idempotent on the speaker's transaction id: a retry with the same body returns
      the stored message, a different body is refused) and `GET /dialogue` (one side's view of its own dialogue)
      (#149, reviewed `9a28846`, merged `a8e7a2d`).
- [x] 1.3 `dialogue.BeingDialogue` with the interface the runtimes use from `MatrixDialogue` (send, receive,
      history, event, stop), backed by the being API (#151, reviewed `a292053`, merged `c8ac487`).
- [x] 1.4 The inside on `BeingDialogue`: `ask_outside`, funded asks and answer resolution read the store, not Matrix
      (#151, reviewed `a292053`, merged `c8ac487`).
- [x] 1.5 The rehearsal runner relays nothing itself: in a rehearsal both sides use `BeingDialogue` on the
      disposable store (scripted-mock-tools) (#151, reviewed `a292053`, merged `c8ac487`).
- [x] 1.6 Prime's pinned rehearsal runs first, through the real model API, being API, Prime inside and Prime outside
      on disposable databases: an owner request, a lifecycle read and proposal, the outside's reply over the store
      dialogue, and the inside asking for authenticated confirmation; no birth, grant, deployment or publication
      occurs (#98). Skywatch's rehearsal runs second. Verified under `no_network()` at #152 head `efbf130`; its tree
      is the same as integration head `bc619dc`. Prime then Skywatch: the two store-dialogue scenarios pass in that
      order with the local scripted model route.

## 2. The outside without Matrix (Codex)

- [x] 2.1 The reference outside's adapter to `BeingDialogue` and the interface it offers a runner; the rehearsal
      runner (`rehearsal/local.py`, task 1.5) stays Claude's, and Codex supplies the adapter contract and reviews it
      (#146, reviewed `3be27fb`; included in candidate `bc619dc`).
- [x] 2.2 `reference_main` with no Matrix identity, token or homeserver setting. Claude reviewed #146 `3be27fb`;
      it is included in integration head `bc619dc` and the full 1,206-test suite passes there.
- [ ] 2.3 The outside's passive memory limited to its own dialogue, read from the store

## 3. Workload identity and live evaluation

- [x] 3.1 Outside registry: each outside's workload identity (host, systemd unit, Unix user) and grants (Claude)
      (#153)
- [ ] 3.2 Host token broker on a Unix socket: identifies the caller by `SO_PEERCRED` and its systemd unit, refuses
      anything unregistered, issues 10-minute tokens bound to a DPoP session key (Codex)
- [ ] 3.3 Token checks in front of the being API and the model API: valid token, fresh DPoP proof, token context,
      grants (Claude)
- [ ] 3.4 Deny list checked on every call, and the evaluator: identity signals revoke at once; behaviour signals
      alert first and revoke on repetition (Codex)
- [ ] 3.5 Step-up: spending, a new grant and use of a stored credential need a fresh signed authorization from the
      inside in their dialogue (Claude)
- [ ] 3.6 Clearing: the inside clears behaviour revocations; Owner clears identity revocations (Codex)

## 4. Alerts, reports and recovery

- [ ] 4.1 The alert room: revocations, behaviour alerts, clearances and recovery messages posted to Matrix for the
      insides and Owner to subscribe to (Claude)
- [ ] 4.2 The inside reports on its outside and can revoke its token; a parent notices an inside that cannot report
      (Codex)
- [ ] 4.3 The recovery channel: one endpoint a revoked outside reaches with workload identity alone, to appeal,
      report health and state needs; its messages reach the inside and the alert room as data (Claude)
- [ ] 4.4 Needs rise: an outside's request goes to its inside, then parents, Prime and the person, each decision
      recorded, a person's decision verified against their authenticated principal (Codex)

## 5. Cutover (future work under #99, after the offline tasks 1 and 2 are done)

- [ ] 5.1 Prime, then Skywatch: each outside moves to the store dialogue and a broker token, and loses its Matrix
      account, only after its rehearsal passes locally and on primary-host (both)
- [ ] 5.2 Remove `MatrixDialogue` for inside↔outside traffic once no being uses it (both)
