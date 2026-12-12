"""Real git-worktree tests for the optional Gemel-Lite coding-harness outside."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from outsides.common import ZaumOutsideClient
from outsides.harness import (
    HarnessFailedError,
    HarnessOutside,
    MockRunner,
    ReviewError,
    ScopeViolationError,
    Workpack,
    render_review_trailers,
    scrubbed_env,
)


def _init_repo(repo_dir: Path) -> str:
    def git(*args: str) -> str:
        proc = subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)
        return proc.stdout.strip()

    repo_dir.mkdir(parents=True, exist_ok=True)
    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    (repo_dir / "src").mkdir()
    (repo_dir / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo_dir / "api").mkdir()
    (repo_dir / "api/auth.py").write_text("AUTH = True\n", encoding="utf-8")
    (repo_dir / "tests").mkdir()
    (repo_dir / "tests/test_app.py").write_text("from src.app import VALUE\ndef test_val(): assert VALUE == 1\n", encoding="utf-8")
    git("add", "--all")
    git("commit", "-m", "initial")
    return git("rev-parse", "HEAD")


def test_harness_scrubs_secrets_and_blocks_protected_main(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_leak")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/ssh-agent")
    env = scrubbed_env({"SAFE_VAR": "1"})
    assert "GITHUB_TOKEN" not in env and "SSH_AUTH_SOCK" not in env and env["SAFE_VAR"] == "1"

    repo = tmp_path / "repo"
    base = _init_repo(repo)
    builder = MockRunner(lambda prompt, cwd: "edited")
    harness = HarnessOutside(None, builder_id="claude-personal", builder_runner=builder)
    wp_main = Workpack("wp-main", repo, "main", "touch", ("src/",), (sys.executable, "-c", "pass"), base_ref=base)
    with pytest.raises(ScopeViolationError, match="main"):
        asyncio.run(harness.run_build(wp_main))


def test_harness_enforces_scope_and_catches_builder_verify_failure(tmp_path):
    repo = tmp_path / "repo"
    base = _init_repo(repo)

    # 1. Builder touches out-of-scope api/auth.py -> refused loudly
    def rogue_builder(prompt: str, cwd: Path) -> str:
        (cwd / "api/auth.py").write_text("AUTH = False\n", encoding="utf-8")
        return "i fixed everything!"

    h_rogue = HarnessOutside(None, builder_id="builder-a", builder_runner=MockRunner(rogue_builder))
    wp_scoped = Workpack(
        "wp-scope", repo, "feat/scoped", "edit src", ("src/",),
        (sys.executable, "-c", "from src.app import VALUE; assert VALUE == 2"), base_ref=base,
    )
    with pytest.raises(ScopeViolationError, match="api/auth.py"):
        asyncio.run(h_rogue.run_build(wp_scoped))

    # 2. Builder claims success, but independent verify_cmd fails -> HarnessFailedError
    def broken_builder(prompt: str, cwd: Path) -> str:
        (cwd / "src/app.py").write_text("VALUE = 999\n", encoding="utf-8")
        return "all tests passed!"

    h_broken = HarnessOutside(None, builder_id="builder-a", builder_runner=MockRunner(broken_builder))
    wp_broken = Workpack(
        "wp-broken", repo, "feat/broken", "set value=2", ("src/",),
        (sys.executable, "-c", "from src.app import VALUE; assert VALUE == 2"), base_ref=base,
    )
    with pytest.raises(HarnessFailedError, match="Independent verification command failed"):
        asyncio.run(h_broken.run_build(wp_broken))


def test_harness_tripwires_adversarial_review_and_gated_push(tmp_path):
    repo = tmp_path / "repo"
    base = _init_repo(repo)
    posted_dialogue = []
    gated_requests = []

    def api_handler(request: httpx.Request):
        if request.url.path == "/v1/dialogue":
            posted_dialogue.append(json.loads(request.content))
            return httpx.Response(200, json={"event_id": f"$d-{len(posted_dialogue)}"})
        if request.url.path == "/v1/outside/action-requests":
            body = json.loads(request.content)
            gated_requests.append(body)
            return httpx.Response(200, json={"request_id": "req-push-1", "decision": "pending"})
        raise AssertionError(request.url.path)

    def mixed_builder(prompt: str, cwd: Path) -> str:
        # Touches protected file api/auth.py (allowed here so we inspect tripwires) AND removes an assert in tests/
        (cwd / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
        (cwd / "api/auth.py").write_text("AUTH = True  # audited\n", encoding="utf-8")
        (cwd / "tests/test_app.py").write_text("def test_val():\n    pass\n", encoding="utf-8")
        return "updated value and tests"

    def good_reviewer(prompt: str, cwd: Path) -> str:
        # Extract commit & diff sha from prompt or recompute directly on cwd
        lines = [line for line in prompt.splitlines() if line.startswith(("Reviewed-Commit:", "Reviewed-Diff-SHA256:"))]
        commit = lines[0].split(": ", 1)[1].strip()
        diff_sha = lines[1].split(": ", 1)[1].strip()
        return "Verified independently by execution.\n" + render_review_trailers(commit, diff_sha, "codex-biz", "APPROVED")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(api_handler)) as http:
            client = ZaumOutsideClient("http://zaum-api", token_supplier=lambda: "harness-tok", http=http)
            harness = HarnessOutside(client, builder_id="claude-personal", builder_runner=MockRunner(mixed_builder))
            wp = Workpack(
                "wp-1", repo, "feat/update-val", "update", ("src/", "api/auth.py", "tests/"),
                (sys.executable, "-c", "from src.app import VALUE; assert VALUE == 2"), base_ref=base,
            )
            build_rec = await harness.run_build(wp)
            assert build_rec["tripwires"]["protected_touched"] == ["api/auth.py"]
            assert build_rec["tripwires"]["test_assertions_removed"] == 1

            # Self-review refused
            with pytest.raises(ReviewError, match="Self-review"):
                await harness.run_adversarial_review(
                    wp, build_rec, reviewer_id="claude-personal", reviewer_runner=MockRunner(lambda p, c: "APPROVED")
                )

            # Valid adversarial cross-model review passes and binds exact commit + diff
            rev_rec = await harness.run_adversarial_review(
                wp, build_rec, reviewer_id="codex-biz", reviewer_runner=MockRunner(good_reviewer)
            )
            assert rev_rec["verdict"] == "APPROVED" and rev_rec["reviewer_id"] == "codex-biz"

            # 1-byte commit drift voids review binding immediately
            drifted_build = {**build_rec, "commit_sha": "0" * 40}
            with pytest.raises(ReviewError, match="Review commit"):
                await harness.propose_push(drifted_build, rev_rec, request_event_id="$req-push")

            # Bound push proposal reaches custody gate carrying all tripwires cleanly
            gate = await harness.propose_push(build_rec, rev_rec, request_event_id="$req-push")
            assert gate["decision"] == "pending"
            assert gated_requests[0]["action"] == "harness.push"
            assert gated_requests[0]["arguments"]["tripwires"]["test_assertions_removed"] == 1

    asyncio.run(run())
