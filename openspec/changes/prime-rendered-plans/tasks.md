## Tasks

- [ ] Add `render_plan(being, kind)` to Prime's outside tools. It reads the
  committed `beings/<being>/inside.json` and `outside.json` and returns
  `being_plan(...)`, its SHA-256 and the SHA-256 of each file read. A missing
  or invalid config is a tool error, never a guessed plan.
- [ ] Change `propose_plan` to take `plan_sha256`, and record the plan rendered
  under that SHA-256 earlier in the same work. An unknown SHA-256 is refused.
- [ ] Count `render_plan` as `lifecycle_read` for allowances and envelopes.
- [ ] Deterministic tests: render matches `being_plan` byte for byte; free-form
  plan JSON is not accepted; a stale or unknown SHA-256 is refused; no
  provider calls.
- [ ] Commit Skywatch's store-dialogue inside and outside configs through
  review before the next #99 window, so `render_plan("skywatch", "rebirth")`
  has inputs.
