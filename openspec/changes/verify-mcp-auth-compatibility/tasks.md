## Fixture
- [x] Inspect and pin the maintained SDK demo and isolate runtime dependencies.
- [x] Verify metadata discovery, PKCE, authenticated initialize and wrong audience.
- [x] Verify Codex login, saved-token use and local logout with disposable storage.
- [x] Verify Claude login, authenticated health and local logout with isolated storage.
- [x] Preserve cleanup and explicitly report the distinction from server revocation.
- [ ] Obtain peer review of the reproducible fixture and credential isolation.
- [x] Verify installation from the committed lock in a fresh environment.

## Remaining authentication work (#54)
- [x] Test SDK revocation routes, existing-session refusal and expired-token admission with synthetic in-memory state.
- [ ] Test installed-client expiry/refresh and production-issuer revocation propagation.
- [ ] Select and verify real principal enrollment separately from delegated MCP access.
- [ ] Implement attachment generations and recoverable dialogue.
- [ ] Complete a bounded authorized live dialogue before Prime activation.
