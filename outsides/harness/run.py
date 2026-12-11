"""Gemel-Lite coding-harness outside: worktrees, independent verification, adversarial review, and action gates."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from outsides.common import ZaumOutsideClient
from .review import ReviewError, render_review_trailers, verify_review_binding
from .runners import HarnessFailedError, Runner
from .worktree import (
    audit_diff_tripwires,
    create_worktree,
    diff_sha256_bytes,
    enforce_allowed_paths,
    git_changed_files,
    git_diff_bytes,
    git_head_sha,
    remove_worktree,
)


@dataclass(frozen=True)
class Workpack:
    workpack_id: str
    repo_dir: Path
    branch: str
    prompt: str
    allowed_paths: tuple[str, ...]
    verify_cmd: tuple[str, ...]
    base_ref: str = "HEAD"


def _run_independent_verify(wt_path: Path, verify_cmd: tuple[str, ...]) -> str:
    proc = subprocess.run(list(verify_cmd), cwd=str(wt_path), capture_output=True, text=True)
    if proc.returncode != 0:
        raise HarnessFailedError(
            f"Independent verification command failed ({proc.returncode}): "
            f"{(proc.stderr or proc.stdout).strip()[:400]}"
        )
    return (proc.stdout or proc.stderr).strip()[:500]


class HarnessOutside:
    """Universal, strictly severable coding-harness outside for ZAUM."""

    def __init__(
        self,
        client: ZaumOutsideClient | None,
        *,
        builder_id: str,
        builder_runner: Runner,
    ):
        self.client = client
        self.builder_id = builder_id
        self.builder_runner = builder_runner

    async def run_build(self, workpack: Workpack) -> dict[str, Any]:
        wt_path = create_worktree(workpack.repo_dir, workpack.branch, base_ref=workpack.base_ref)
        try:
            runner_output = self.builder_runner.run(workpack.prompt, cwd=wt_path)
            changed = git_changed_files(wt_path, base_ref=workpack.base_ref)
            enforce_allowed_paths(changed, workpack.allowed_paths)
            if not changed:
                raise HarnessFailedError("Builder made zero repository changes")

            subprocess.run(["git", "-C", str(wt_path), "add", "--all"], check=True, capture_output=True)
            subprocess.run(
                [
                    "git", "-C", str(wt_path),
                    "-c", "user.name=ZAUM Harness",
                    "-c", "user.email=harness@zaum.local",
                    "commit", "-m", f"workpack({workpack.workpack_id}): {self.builder_id}",
                ],
                check=True,
                capture_output=True,
            )

            verify_out = _run_independent_verify(wt_path, workpack.verify_cmd)
            commit_sha = git_head_sha(wt_path)
            diff_bytes = git_diff_bytes(wt_path, workpack.base_ref, commit_sha)
            diff_sha256 = diff_sha256_bytes(diff_bytes)
            tripwires = audit_diff_tripwires(diff_bytes.decode("utf-8", errors="replace"), changed)

            receipt = {
                "kind": "harness_build",
                "workpack_id": workpack.workpack_id,
                "branch": workpack.branch,
                "builder_id": self.builder_id,
                "commit_sha": commit_sha,
                "diff_sha256": diff_sha256,
                "changed_files": changed,
                "tripwires": tripwires,
                "verify_passed": True,
                "verify_summary": verify_out,
                "runner_summary": runner_output[:500],
            }
            if self.client is not None:
                await self.client.post_dialogue(
                    json.dumps(receipt, sort_keys=True),
                    transaction_id=f"harness-build-{workpack.workpack_id}-{commit_sha[:12]}",
                )
            return receipt
        finally:
            remove_worktree(workpack.repo_dir, wt_path)

    async def run_adversarial_review(
        self,
        workpack: Workpack,
        build_receipt: dict[str, Any],
        *,
        reviewer_id: str,
        reviewer_runner: Runner,
    ) -> dict[str, Any]:
        if reviewer_id == build_receipt["builder_id"]:
            raise ReviewError(f"Self-review is forbidden: reviewer_id == builder_id ({reviewer_id!r})")
        commit_sha = build_receipt["commit_sha"]
        wt_path = create_worktree(workpack.repo_dir, branch=None, base_ref=commit_sha)
        try:
            verify_out = _run_independent_verify(wt_path, workpack.verify_cmd)
            diff_bytes = git_diff_bytes(wt_path, workpack.base_ref, commit_sha)
            diff_sha256 = diff_sha256_bytes(diff_bytes)
            review_prompt = (
                f"Review commit {commit_sha} (diff sha256 {diff_sha256}) for workpack {workpack.workpack_id}.\n"
                f"End your review with:\n{render_review_trailers(commit_sha, diff_sha256, reviewer_id, 'APPROVED')}"
            )
            review_body = reviewer_runner.run(review_prompt, cwd=wt_path)
            trailers = verify_review_binding(
                review_body,
                expected_commit=commit_sha,
                expected_diff_sha256=diff_sha256,
                builder_id=build_receipt["builder_id"],
            )
            receipt = {
                "kind": "harness_review",
                "workpack_id": workpack.workpack_id,
                "commit_sha": trailers.commit,
                "diff_sha256": trailers.diff_sha256,
                "builder_id": build_receipt["builder_id"],
                "reviewer_id": trailers.reviewer_id,
                "verdict": trailers.verdict,
                "verify_summary": verify_out,
                "review_body": review_body,
            }
            if self.client is not None:
                await self.client.post_dialogue(
                    json.dumps(receipt, sort_keys=True),
                    transaction_id=f"harness-rev-{workpack.workpack_id}-{commit_sha[:12]}",
                )
            return receipt
        finally:
            remove_worktree(workpack.repo_dir, wt_path)

    async def propose_push(
        self,
        build_receipt: dict[str, Any],
        review_receipt: dict[str, Any],
        *,
        request_event_id: str,
    ) -> dict[str, Any]:
        if self.client is None:
            raise ValueError("ZaumOutsideClient is required to request an action gate")
        verify_review_binding(
            review_receipt["review_body"],
            expected_commit=build_receipt["commit_sha"],
            expected_diff_sha256=build_receipt["diff_sha256"],
            builder_id=build_receipt["builder_id"],
        )
        return await self.client.request_action(
            request_event_id=request_event_id,
            action="harness.push",
            arguments={
                "workpack_id": build_receipt["workpack_id"],
                "branch": build_receipt["branch"],
                "commit_sha": build_receipt["commit_sha"],
                "diff_sha256": build_receipt["diff_sha256"],
                "reviewer_id": review_receipt["reviewer_id"],
                "tripwires": build_receipt["tripwires"],
            },
        )
