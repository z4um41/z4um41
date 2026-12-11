- [x] 1 Disposable Synapse on Postgres for the pair, birth and child integration runs.
- [x] 2 Birth hands the parent room over after another member has joined.
- [x] 3 Child registration completes Synapse's token flow.
- [x] 4 Pair, dialogue, birth and child integration tests pass on Synapse and Postgres.
- [x] 5 Synapse on the host's Postgres beside the running server: `deploy/matrix-server/install.py`
      (database and role, generated secrets, service registration, limits, administrator, the
      installation's existing child registration token).
- [x] 6 Live backup: the nightly Postgres backup dumps every database, so `matrix` is included.
- [x] 7 Starting accounts and rooms on the empty server: `deploy/matrix-server/accounts.py` (indexer, first
      inside, owner, the inside's self room and its room with the owner).
- [ ] 7a Boot unit and acceptance setup name the new server.
- [ ] 8 Archive each old store, then cut the running installation over.
- [ ] 9 Synapse and Postgres in the installation's compose file, secrets generated on first start.

Tasks 7 to 9 are later changes. The running installation still uses the old server.
