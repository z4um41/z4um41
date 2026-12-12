# Optional Gemel-Lite Coding-Harness Being (`outsides/harness/`)

`outsides/harness/` lets hobbyists, LocalAI users, and multi-account builders run coding agents safely against local repositories — with **zero GitHub App ceremony** required.

It combines two core design principles:
- **Zero setup friction**: one optional Compose profile `--profile harness`, no `N+2` App registrations to get started.
- **Hermetic guardrails (inspired by `gemel`)**: hermetic CLI subprocess execution, failed inference ≠ no action, disposable clean worktrees, independent verification outside the LLM, and adversarial cross-model review bound to exact `{commit_sha, diff_sha256}`.

## Quickstart

Start ZAUM with the optional harness profile:

```bash
docker compose --profile harness up -d
```

## Guardrails Enforced in Code

1. **Disposable Worktrees**: Every build and review runs inside a fresh `git worktree`; protected branches (`main`, `master`) are refused (`ScopeViolationError`).
2. **Path Allowlist (`enforce_allowed_paths`)**: Touching any file outside the declared `Workpack.allowed_paths` aborts before commit.
3. **Anti-Sabotage Tripwires (`audit_diff_tripwires`)**: Flags changes to `api/auth.py`, `api/custody.py`, `api/outside_identity.py`, `witness/verify.py`, or `api/db/`, removed `assert` statements under `tests/`, and private-key/token leaks.
4. **Adversarial Review-by-Execution (`run_adversarial_review`)**: A second runner (`reviewer_id != builder_id`) runs `verify_cmd` independently on the exact commit and signs `Reviewed-Commit`, `Reviewed-Diff-SHA256`, `Reviewer-ID`, and `Verdict: APPROVED`.
5. **Exact-Action Gate (`propose_push`)**: Even after adversarial approval, `git push` requires an explicit exact-action gate (`harness.push`) carrying all tripwires for 1-tap approval in `face` or the Owner Console.
