Approved: Owner, 2026-12-04, build plan PR #273

# Index the inside’s self room

Before stage 2 can recall every joined conversation, the inside invites the installation memory indexer to its self room using its own token. Startup waits up to `notebook.join_timeout_s`; missing invitation power reports the room’s power state and stops. Unexpected members or invitations stop startup. The scheduling membership check permits the indexer.

Prime receives an inside-only memory grant for its existing self room. No tool definition changes. No operator uses an inside token. Test invitations, repeated startup, timeout, insufficient power and membership changes; deploy acceptance checks the indexer has joined and the test inside can access the room through the memory API.
