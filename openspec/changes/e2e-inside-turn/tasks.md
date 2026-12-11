## 1. Setup
- [x] 1.1 Create the test inside and test person Matrix users and their room
- [x] 1.2 Add the test inside to the Zaum API config and route its model calls to the mock chat host

## 2. Test
- [x] 2.1 Test script: start the test inside, send one message, wait for the reply, check the ledger, stop the inside
- [x] 2.2 Run it as a step after the primary-host deploy; fail the run on failure

Evidence: `tools/e2e/LIVE_EVIDENCE.md`. The post-deploy workflow takes effect when this implementation merges.
