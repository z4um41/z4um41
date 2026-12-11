"""Disposable git worktrees, strict scope enforcement, and anti-sabotage diff tripwires."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

PROTECTED_PATHS = (
    "api/auth.py",
    "api/custody.py",
    "api/outside_identity.py",
    "witness/verify.py",
    "api/db/",
)

HYGIENE_RE = re.compile(r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}")


class ScopeViolationError(PermissionError):
    """Raised when a harness edits files outside its authorized workpack path allowlist."""


def _git(repo: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=text)
    if proc.returncode != 0:
        err = proc.stderr if text else proc.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"git {' '.join(args)} failed: {err.strip()}")
    return proc


def create_worktree(repo_dir: Path, branch: str | None, *, base_ref: str = "HEAD") -> Path:
    """Create a disposable clean git worktree for one isolated build or review run."""
    wt_root = Path(tempfile.mkdtemp(prefix="zaum-harness-wt-"))
    if branch:
        if branch in ("main", "master"):
            shutil.rmtree(wt_root, ignore_errors=True)
            raise ScopeViolationError("Harnesses are refused on protected branches 'main' / 'master'")
        exists = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", f"refs/heads/{branch}"],
            capture_output=True,
        ).returncode == 0
        if exists:
            _git(repo_dir, "worktree", "add", "--force", str(wt_root), branch)
        else:
            _git(repo_dir, "worktree", "add", "-b", branch, str(wt_root), base_ref)
    else:
        _git(repo_dir, "worktree", "add", "--detach", str(wt_root), base_ref)
    return wt_root


def remove_worktree(repo_dir: Path, wt_path: Path) -> None:
    subprocess.run(["git", "-C", str(repo_dir), "worktree", "remove", "--force", str(wt_path)], capture_output=True)
    if wt_path.exists():
        shutil.rmtree(wt_path, ignore_errors=True)


def git_head_sha(wt_path: Path) -> str:
    return _git(wt_path, "rev-parse", "HEAD").stdout.strip()


def git_changed_files(wt_path: Path, base_ref: str = "HEAD") -> list[str]:
    """List modified + untracked working-tree files relative to `base_ref`."""
    status = _git(wt_path, "status", "--porcelain=v1").stdout.splitlines()
    changed = {line[3:].split(" -> ")[-1].strip() for line in status if len(line) > 3}
    diff_out = _git(wt_path, "diff", "--name-only", base_ref).stdout.splitlines()
    changed.update(p.strip() for p in diff_out if p.strip())
    return sorted(changed)


def git_diff_bytes(wt_path: Path, base_ref: str, head_ref: str = "HEAD") -> bytes:
    merge_base = _git(wt_path, "merge-base", base_ref, head_ref).stdout.strip()
    return _git(wt_path, "diff", f"{merge_base}..{head_ref}", text=False).stdout


def diff_sha256_bytes(diff_bytes: bytes) -> str:
    return hashlib.sha256(diff_bytes).hexdigest()


def enforce_allowed_paths(changed_files: list[str], allowed_prefixes: tuple[str, ...] | list[str]) -> None:
    if not allowed_prefixes:
        raise ScopeViolationError("Workpack must explicitly declare allowed_paths")
    disallowed = [
        p for p in changed_files
        if not any(p == prefix or p.startswith(prefix) for prefix in allowed_prefixes)
    ]
    if disallowed:
        raise ScopeViolationError(f"Harness modified files outside allowed_paths: {disallowed}")


def audit_diff_tripwires(diff_text: str, changed_files: list[str]) -> dict[str, Any]:
    protected_touched = [
        p for p in changed_files
        if any(p == prot or p.startswith(prot) for prot in PROTECTED_PATHS)
    ]
    removed_asserts = 0
    hygiene_violations: list[str] = []
    in_test_file = False
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            in_test_file = line[6:].startswith("tests/")
            continue
        if in_test_file and line.startswith("-") and not line.startswith("---"):
            if re.search(r"\bassert\b|self\.assert", line):
                removed_asserts += 1
        if line.startswith("+") and not line.startswith("+++"):
            m = HYGIENE_RE.search(line[1:])
            if m:
                hygiene_violations.append(m.group(0))
    return {
        "protected_touched": protected_touched,
        "test_assertions_removed": removed_asserts,
        "hygiene_violations": hygiene_violations,
    }
