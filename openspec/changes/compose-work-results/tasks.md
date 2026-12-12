## 1. Implementation
- [x] Compose outside calls with the newest tool results whole.
- [x] Fold by unique `tool_call_id`; add `read_tool_result`.
- [x] Never fold results the model has not yet seen.
- [x] Add the `verbatim_tool_results` setting; refuse invalid values at start.
- [x] Record how many results stood by their first line per call.
- [x] Add regression tests.

## 2. Release
- [ ] Peer review at the exact head.
- [ ] Compare roe's outside prompt tokens per call before and after.
