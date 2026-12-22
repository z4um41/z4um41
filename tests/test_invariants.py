"""Repository-wide architectural invariants enforced in CI.

Prevents regressions against fundamental rules:
  1. No arbitrary `[:N]` truncations (N >= 100) added silently to prompts, tool
     results, messages, traces, or core runtime code. Genuine vendor field caps
     or HTTP error-body previews must either use a named constant or carry an
     explicit `# invariant: allow-slice <reason>` comment.
  2. No new bare `except Exception: pass` / `except: pass` silent swallows.
  3. No static secret prefixes (API keys / PATs / AWS keys) committed in source.
"""
from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
CODE_DIRS = ("outsides", "inside", "api", "apis")

# Frozen baseline of existing non-prompt slices (HTTP error previews, vendor field caps).
# Do NOT add new entries here — fix the root cause or annotate `# invariant: allow-slice <reason>`.
BASELINE_SLICES: frozenset[tuple[str, int]] = frozenset({
    ("apis/memory/app.py", 300),
    ("apis/memory/app.py", 2000),
    ("apis/model/app.py", 300),
    ("apis/model/decision.py", 300),
    ("apis/model/decision.py", 500),
    ("apis/model/otel.py", 500),
    ("apis/model/providers.py", 400),
    ("apis/model/providers.py", 500),
    ("inside/context_fit.py", 120),
    ("inside/context_fit.py", 200),
    ("inside/runtime.py", 600),
    ("outsides/face/brain.py", 120),
    ("outsides/face/brain.py", 140),
    ("outsides/face/brain.py", 160),
    ("outsides/face/dossier.py", 500),
    ("outsides/face/dossier.py", 1800),
    ("outsides/face/elevenlabs.py", 200),
    ("outsides/face/elevenlabs.py", 500),
    ("outsides/face/elevenlabs.py", 1000),
    ("outsides/face/site_ingest.py", 160),
    ("outsides/face/site_ingest.py", 500),
    ("outsides/google/http.py", 300),
    ("outsides/harness/run.py", 400),
    ("outsides/harness/run.py", 500),
    ("outsides/harness/runners.py", 400),
    ("outsides/slack/window.py", 120),
})

# Frozen baseline of existing best-effort swallows.
BASELINE_SWALLOWS: frozenset[str] = frozenset({
    "api/custody.py",
    "outsides/common/client.py",
    "outsides/face/app.py",
    "outsides/face/brain.py",
    "outsides/face/elevenlabs.py",
    "outsides/face/site_ingest.py",
    "outsides/slack/app.py",
})

_SECRET_PATTERNS = (
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}")),
    ("github-pat", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}")),
    ("github-fine-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
)


def _iter_python_files():
    for top in CODE_DIRS:
        base = ROOT / top
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            yield path


def test_no_new_arbitrary_slice_truncations():
    """Fail if any new `expr[:N]` (N >= 100) appears without explicit justification."""
    offenders: list[str] = []
    for path in _iter_python_files():
        rel = path.relative_to(ROOT).as_posix()
        src = path.read_text(encoding="utf-8")
        lines = src.splitlines()
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice)):
                continue
            upper = node.slice.upper
            if (
                node.slice.lower is None
                and isinstance(upper, ast.Constant)
                and type(upper.value) is int
                and upper.value >= 100
            ):
                if (rel, upper.value) in BASELINE_SLICES:
                    continue
                line_txt = lines[node.lineno - 1]
                if "invariant: allow-slice" in line_txt:
                    continue
                offenders.append(f"{rel}:{node.lineno} -> [:{upper.value}] | {line_txt.strip()}")
    assert not offenders, (
        "Unexpected arbitrary slice truncation(s) found. Remove the limit, paginate explicitly, "
        "or annotate `# invariant: allow-slice <reason>`:\n" + "\n".join(offenders)
    )


def test_face_prompts_traces_and_tools_never_truncate():
    """Hard invariant: live trace emission and tool results in outsides/face/brain.py never slice."""
    brain_path = ROOT / "outsides" / "face" / "brain.py"
    src = brain_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename="outsides/face/brain.py")
    forbidden_funcs = {"_emit_live_trace", "_call_anthropic", "_recent_messages", "_build_system_prompt"}
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in forbidden_funcs:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Subscript) and isinstance(sub.slice, ast.Slice):
                    up = sub.slice.upper
                    if (
                        sub.slice.lower is None
                        and isinstance(up, ast.Constant)
                        and type(up.value) is int
                        and up.value >= 100
                    ):
                        offenders.append(f"{node.name}:{sub.lineno} -> [:{up.value}]")
    assert not offenders, "Arbitrary truncation inside core Face prompt/trace/tool path:\n" + "\n".join(offenders)


def test_no_new_silent_exception_swallows():
    """Fail if any new broad `except Exception: pass` appears without `# invariant: best-effort`."""
    offenders: list[str] = []
    for path in _iter_python_files():
        rel = path.relative_to(ROOT).as_posix()
        if rel in BASELINE_SWALLOWS:
            continue
        src = path.read_text(encoding="utf-8")
        lines = src.splitlines()
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                is_broad = node.type is None or (
                    isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException")
                )
                if is_broad and "invariant: best-effort" not in lines[node.lineno - 1]:
                    offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "Silent broad exception swallow(s) found. Log/propagate the error or annotate "
        "`# invariant: best-effort <reason>`:\n" + "\n".join(offenders)
    )


def test_no_static_secret_tokens_in_source():
    """Fail if any static API key or personal access token pattern is committed."""
    offenders: list[str] = []
    scan_paths = list(_iter_python_files()) + [ROOT / "README.md"]
    for extra_dir in (ROOT / "deploy", ROOT / ".github"):
        if extra_dir.is_dir():
            for p in sorted(extra_dir.rglob("*")):
                if p.is_file() and p.suffix in (".sh", ".yaml", ".yml", ".tf", ".md", ""):
                    scan_paths.append(p)
    for path in scan_paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(ROOT).as_posix()
        for label, pattern in _SECRET_PATTERNS:
            if pattern.search(text):
                offenders.append(f"{rel}: matched {label}")
    assert not offenders, "Potential static secret(s) detected:\n" + "\n".join(offenders)
