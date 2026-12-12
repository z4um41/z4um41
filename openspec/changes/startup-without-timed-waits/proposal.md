Approved: no

# Startup without timed waits

## Why

Owner, 2026-12-05: "there should be no waits trying to predict the time some
process they depend on but don't control might take". `README.md` states it as
a rule: nothing waits on a timer for a process it does not control.
`matrix-on-postgres` applied the rule to birth: the creator hands the parent
room over when the child claims it.

Three waits of that kind remain in the tree. Two come from changes approved
before the rule, so two records of the owner's intent disagree:

- `inside/notebook.py` `start`: polls the notebook's membership once a second
  for up to `notebook.join_timeout_s` (60 in the shipped configs) until the
  indexer joins, then stops startup. Specified by `inside-notebook`
  (approved 2026-12-02).
- `inside/self_room.py` `start`: the same poll and timeout for the self room.
  Specified by `self-room-indexer` (approved 2026-12-04).
- `provisioner/lifecycle.py` `reconcile`: sleeps one second after
  `docker compose up` and then reads whether the child's container runs.

## The decision asked for

Which holds for the indexer join: the bounded wait the two changes specify,
or the 2026-12-05 rule. Nothing is built on either until the owner answers.

## What changes if the rule holds

- An inside invites the indexer and starts. It does not wait for the join.
- The indexer's join arrives as a Matrix event. Until it arrives, the
  inside's context states that the room is not indexed; recall from that
  room returns that fact, not an empty result.
- Unexpected membership or a missing invitation still stops startup at once.
- `notebook.join_timeout_s` leaves the configs. A config that still carries
  it refuses startup.
- Child reconciliation reads the container state Docker reports for the
  start it requested, with no fixed sleep.

## Check

- An inside starts while the indexer is stopped, takes a turn, and its
  context names the unindexed room. The indexer starts, joins, and the next
  context no longer names it. No test or code path sleeps for the join.
- A child whose container exits at start fails reconciliation with no sleep
  in the path.

## Impact

`inside/notebook.py`, `inside/self_room.py`, `inside/context.py`,
`provisioner/lifecycle.py`, `beings/*/inside.json`, their tests, and
`deploy/notebook/README.md` and `deploy/self-room-indexer/README.md`.
Supersedes the wait in `inside-notebook` and `self-room-indexer`; their other
requirements stand. No migration or grant change.
