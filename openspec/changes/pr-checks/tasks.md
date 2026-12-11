## 0. Approval

- [x] 0.1 Owner approved commit a067244 with his choices (2026-11-16, chat)
- [x] 0.2 Write the implementation tasks for the approved text

## 1. Offline check

- [ ] 1.1 Add a pull-request workflow on a GitHub-hosted runner that runs the full
      suite, the disposable-PostgreSQL tests and `openspec validate --all --strict`,
      with no secrets and outbound network blocked during tests
- [ ] 1.2 Prove the network block: a test that opens a socket from a subprocess fails
- [ ] 1.3 Run the same check on every push to `main`

## 2. Deploy gate

- [ ] 2.1 Make the primary-host and workstation jobs in `deploy.yml` wait for the offline check
      on the exact pushed commit, and start neither on failure
- [ ] 2.2 Remove the two test files the deploy runs on primary-host
- [ ] 2.3 Require the offline check on `main` in branch protection
