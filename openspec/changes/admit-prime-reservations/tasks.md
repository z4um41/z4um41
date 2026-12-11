## 1. Prepare
- [x] Construct a single-route ASGI boundary over the real approval store.
- [x] Validate body shape, encoding, numeric representation and actual size.
- [x] Test signed submission, replay, withdrawal, absent routes and storage failure.
- [x] Obtain peer review after #52's store contract is accepted (#55, 0549ff5).

## 2. Before live exposure
- [x] Keep refusal details in the operator audit and test uniform HTTP responses (#59).
- [ ] Obtain peer review of the #59 refusal-privacy change.
- [ ] Complete human enrollment, approval custody and API deployment design.
- [ ] Configure ingress limits, TLS, storage permissions and backup/restore.
- [ ] Complete MCP readiness, provisioning reconciliation and fenced recovery.
- [ ] Verify readiness before adding activation; no current route activates anything.
