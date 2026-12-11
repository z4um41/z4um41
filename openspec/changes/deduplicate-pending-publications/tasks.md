## 1. Implement and verify

- [x] Add durable pending-key aliases and unresolved content lookup.
- [x] Atomically deduplicate unresolved proposals before capacity checks.
- [x] Resolve aliases through the original receipt and refuse changed payloads.
- [x] Verify simultaneous submissions, restart, isolation and unknown outcomes offline.

## 2. Review and release

- [ ] Obtain maker peer review for the exact implementation head.
- [ ] Obtain Owner's release approval before merging.
- [ ] Record deployment separately; broker activation remains its own work.
