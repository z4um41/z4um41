Approved: Owner, 2026-11-28, chat

# End-to-end inside turn test

## Why

A change that moves an inside onto the Zaum API is accepted only when a
real turn works. Owner is not part of that loop. The installation proves it
itself, on every deploy, without a person and without paid inference.

## What changes

- After each primary-host deploy, the deploy job runs one end-to-end turn on the
  deployed code and fails the run when it does not complete.
- The turn uses a disposable test inside, started from the same inside
  code and configuration shape as Prime, in its own Matrix room with a
  test person user. The test person sends one message; the test inside
  takes the work, calls the Zaum API for its model calls and replies in
  the room.
- Model calls route to the existing mock chat host, so the test spends
  no money. Its calls are metered against the installation's envelope
  like any inside's, at zero cost and attributed to the test inside.
- The test checks the reply arrived in Matrix and the ledger records the
  call with the test inside's work reference; it then stops the test
  inside and leaves the records.
- Two Matrix users exist for this on zaum.ai: the test inside and the test
  person. The Zaum API's config names the test inside as an inside.

## Impact

- New: one test script and its deploy step; two Matrix users and one room.
- Zaum API config gains the test inside. No Zaum API code change.
- Prime, its room and its work are untouched.
