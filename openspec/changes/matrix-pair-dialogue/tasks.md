- [x] 1 Application-service registration and virtual users
- [x] 2 `/v1/dialogue` send and event stream
- [ ] 3 Import Prime's Postgres dialogue into its pair room
- [ ] 4 Switch zaumai's Prime outside to the new routes; turn off the Postgres path
- [x] 5 Tests against a disposable homeserver: once-only send, resume, room isolation

Tasks 1–2 and 5: `api/dialogue.py`, `deploy/matrix-pair/` and
`tests/test_api_pair_matrix.py`. The candidate image passes against disposable
Tuwunel 1.9.4. Production AS registration and the e2e pair are release
prerequisites, not yet applied. Deploy e2e adds a pair-transport preflight;
its model turn remains in the person room until the transport cutover.
Tasks 3–4 also carry outside-identity tasks 3–4; Prime stays on its existing
transport until history import and the outside client are reviewed together.

Cutover implementation: `deploy/matrix-pair/import_history.py` imports a frozen,
backed-up source with replay-safe Matrix transaction IDs, ID mappings and derived
summary migration. Prime and e2e configurations select Matrix; the deploy e2e
outside now wakes the actual inside turn and receives its reply through the API.
`deploy/matrix-pair/cutover.md` records production ordering and coordinated rollback.
Tasks 3–4 remain unchecked until import and the separate zaumai client release
pass acceptance. No production import is claimed by the implementation tests.

Semantic continuity: pair setup invites the installation indexer as the sole
allowed third member. The import moves existing private-dialogue chunks to mapped
Matrix IDs in place and retires Prime's Postgres indexing source. Deploy e2e
waits for indexing and checks pair-room search results against Matrix records.
