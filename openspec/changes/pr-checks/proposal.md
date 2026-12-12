Approved: Owner, 2026-11-16, chat

Ratified at commit a067244a6ad44457b810bdbeb1a49fbc322ec410 with these choices
(Owner, 2026-11-16, chat): decision 1, GitHub-hosted runners; decision 2, keep
deploy-on-merge. This revision records those choices and changes nothing else.

## Why

Pull requests are checked only by the makers' local runs. `.github/workflows/`
has only `deploy.yml`. On a push to `main` it runs two test files
(`test_inside_turns.py`, `test_history_layers.py`) on primary-host's self-hosted runner
and then deploys primary-host and workstation. The full suite (1114 tests), the
disposable-PostgreSQL tests and `openspec validate --all --strict` are reported in
PR bodies, and nothing enforces them. Codex's assessment on #92 (comment
6903086665) found the same.

## What Changes (proposed)

- **An offline check on every pull request.** It runs the full test suite, the
  disposable-PostgreSQL tests and strict OpenSpec validation on a runner with no
  network access to ЗАУМ hosts and no production secrets. A failing check blocks
  merge.
- **The deploy requires a passing check for its exact commit.** The primary-host and
  workstation jobs start only after the offline check has passed for the exact commit
  being deployed: the check runs again on the merged commit on `main`, because
  a merge can produce a commit no pull-request run tested. No tests run on primary-host
  or workstation: the two test files the deploy
  runs on primary-host today move to the offline check, so a test can never touch a
  production host's database or environment.
- **The deterministic rehearsal joins the check** once `scripted-mock-tools` is
  approved and built, as one finite command that fails on any unexpected model or
  network call. Until then it is not part of this change.

## Decisions (ratified 2026-11-16)

1. **Runner:** GitHub-hosted runners. Each run starts on a fresh machine with
   no production secrets; the private repository's Actions minutes pay for it.
2. **Deploy boundary:** every merge to `main` still deploys, but only after the
   offline check passes on that exact merged commit. Owner: this makes the makers
   deal with breakage before it deploys. Approved releases are not adopted.

## Capabilities

### New Capabilities
- `pr-checks`: what must pass before a change merges and before it deploys.

### Modified Capabilities

None.

## Impact

`.github/workflows/` gains a pull-request workflow, `deploy.yml` waits for that
check on its exact commit and runs no tests on the hosts, and branch protection on `main` requires the check. `deploy.yml` stays triggered by pushes to `main`.
