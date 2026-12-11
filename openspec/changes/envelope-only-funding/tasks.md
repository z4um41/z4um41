## 1. Funding

- [x] 1.1 Remove `budget_usd` and `expires_in_s` from `ask_outside` and stop creating request allowances.
- [x] 1.2 Reserve and settle every funded attempt against the open envelope only; refuse when no envelope is open.
- [x] 1.3 Keep each attempt's record naming being, side, work item and causing request.
- [x] 1.4 Update `docs/REQUEST_FUNDING.md` and the reference outsides' funding facade.

## 2. Tests

- [x] 2.1 An ask with no budget reaches the outside and its model call is reserved against the envelope.
- [x] 2.2 An exhausted or stopped envelope refuses the next attempt before any provider call.
- [x] 2.3 Attempt records attribute spend to side and request.
