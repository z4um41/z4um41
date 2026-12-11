Approved: Owner, 2026-11-18, chat ("A running Prime should spend most of its life idle. -- when it has no children, I suppose, and with no standard cadence beyond trigger by query from person : user via id verified interface - yes.", answering whether to specify that Prime runs continuously with the envelope as the only control over spending)

# Prime wakes on its person's demand

## Why

Each #99 trial window needed hand-run steps: renew expiring tool grants,
reopen allowances, start units, stop them again. When envelope 11 ended, the
outside's background lifecycle watch was refused, the process exited 1, and
`Restart=on-failure` restarted it 632 times in 108 minutes (#99, comment
7001902842). Those were places where the code did not match how a running
Prime should live: woken by its person, or on a cadence set by its person's
demand, with the envelope Owner sets as the one control over spending.

## What changes

- Prime wakes when its verified person sends it a message, or on a cadence set
  as a result of that person's demand: a scheduled message, which arrives like
  any other message. Under `prime-person-outside` (#173) the outside receives
  the person and the inside wakes on its outside's dialogue and on other
  insides' Matrix messages. Prime has no built-in
  cadence; the outside's hourly lifecycle watch is removed. Correction from
  Owner, 2026-11-18: "Prime runs continuously -- no not necessarily. Could be
  woken up periodically, that's not continuously I mean it just depends on
  what it's cadence is set to by result of demand from its person."
- The outside acts on its person's messages directly; the inside acts on its
  outside's dialogue and other insides' Matrix messages. Owner, 2026-11-19, chat,
  answering whether #173's person-to-outside channel replaces the earlier
  "outside acts only on inside requests" line: "yes, fix both".
- A funding refusal is a recorded fact, not a crash: with no open envelope,
  or one that cannot cover the next attempt, the side records the refusal,
  says so where the request came from when it can do so without a funded call,
  and keeps waiting for its next wake. Opening an envelope lets it work again
  with no other step.
- A crash stops the unit. Prime's units do not restart themselves.
- Prime's tool grants carry no expiry by default. An expiry stays available
  when someone sets one deliberately; revocation is the everyday control.
- Every tool admission and attempt names its being: operations are prefixed
  with the being, not `skywatch-tool-`.
- Out of scope: Prime's life once it has children. Owner's direction for it
  (2026-11-18, chat): "As soon as prime has \"child agents\" or specialized agents
  (your basic mcp connections in groups with cadences placed in front of an or
  in stream of agentic (with memory systems) loop - is subscribed to some
  outside info stream - then you can do that as needed/desired able to maintain
  always hierarchically controlled by one human". Cadences and stream
  subscriptions belong to children, under Prime, under one human; that change
  is written when Prime gets its first child.

## Impact

`outsides/prime/main.py`, `outsides/prime/runner.py`, `outsides/prime/tools.py`,
`outsides/planes/tool_admission.py`, `inside/runtime.py`,
`deploy/prime-inside.service`, `deploy/prime-lifecycle.service`,
`beings/prime/outside.json`, `docs/PRIME_BIRTH.md`.
