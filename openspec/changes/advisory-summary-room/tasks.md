## 1. Implementation
- [x] Add per-side `context_budget_tokens` settings.
- [x] State an advisory allowance to each summary call.
- [x] Refuse invalid budgets before any summary call.
- [x] Map `history/` to the sides that use it in `deploy/ci/units.json`.
- [x] Add regression tests, including an overlong summary stored whole.

## 2. Release
- [ ] Peer review at the exact head.
- [ ] Deploy and compare new summary lengths with earlier ones per being.
