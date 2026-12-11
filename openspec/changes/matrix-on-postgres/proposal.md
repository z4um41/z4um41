Approved: Owner, 2026-12-04, build plan PR #273

# Run Matrix on Postgres

Owner, 2026-12-04 (plan section 8): "we can and should just run both dbs on
the same instance for cloud and local deployments" and "yeah migrate to
postgres for matrix". Tuwunel stores Matrix in RocksDB and cannot use
Postgres, so the homeserver becomes Synapse.

This change makes ZAUM's Matrix code work on Synapse and proves it. It moves
no installation.

- The disposable server for the Matrix integration runs is Synapse on
  Postgres, with images pinned by digest.
- At a birth the room's creator stays in the parent room until the child has
  joined and claims it; the creator then hands the room over and leaves.
  Synapse refuses every join to a room nobody is in. Nothing waits on a timer
  for another process. Owner, 2026-12-05: "there should be no waits trying to
  predict the time some process they depend on but don't control might take".
- A child's registration completes the token stage and, where the server
  asks for it, the empty stage that follows.
- Tests that depended on Tuwunel's answers accept what the Matrix
  specification allows.

No migration, grant, tool or API route changes. Tuwunel still passes the same
tests' logic; nothing here removes it from the running installation.
