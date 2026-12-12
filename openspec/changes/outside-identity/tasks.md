- [ ] 1 SPIRE on primary-host with an entry for Prime's outside
- [x] 2 JWT-SVID verification and (issuer, subject) mapping in the Zaum API
- [ ] 3 zaumai's Prime outside presents its SVID
- [ ] 4 Turn off signed keys and host-bound tokens for moved outsides
- [x] 5 Tests: registered, expired, unknown issuer, unregistered subject

Task 1 implementation: `deploy/spire/` and `tests/integration_spire.py`.
Production installation remains pending exact-head review. The deploy e2e
step checks test-outside issuance; it does not yet claim API acceptance.

Tasks 2 and 5 are implemented in `api/outside_identity.py` and the API
boundary/migration tests. Release is pending review, migration 005 and
private configuration; deploy e2e will verify the registered test outside
through the live API before its inside turn. Tasks 3–4 remain open.
