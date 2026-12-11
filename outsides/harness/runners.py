"""Hermetic CLI & local coding-agent runners (never shell strings; empty/nonzero is failure)."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

SCRUBBED_ENV_KEYS = (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "SSH_AUTH_SOCK",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
)

DEFAULT_ARGV: dict[str, list[str]] = {
    "claude-code": [
        "claude", "-p", "--output-format", "text",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
    ],
    "codex": ["codex", "exec", "--skip-git-repo-check", "-"],
    "agy": ["agy", "run", "-"],
    "local": ["ollama", "run", "{model}"],
}


class HarnessFailedError(RuntimeError):
    """Raised when a harness exits nonzero or produces empty output."""


class Runner(Protocol):
    name: str

    def run(self, prompt: str, *, cwd: Path) -> str:
        ...


def scrubbed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV_KEYS}
    if extra:
        env.update(extra)
    return env


@dataclass
class SubprocessRunner:
    name: str
    argv: list[str]
    timeout_s: float = 900.0
    extra_env: dict[str, str] | None = None

    def run(self, prompt: str, *, cwd: Path) -> str:
        proc = subprocess.run(
            self.argv,
            input=prompt,
            cwd=str(cwd),
            env=scrubbed_env(self.extra_env),
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
        )
        if proc.returncode != 0:
            raise HarnessFailedError(f"Harness {self.name} exited {proc.returncode}: {proc.stderr.strip()[:400]}")
        out = proc.stdout.strip()
        if not out:
            raise HarnessFailedError(f"Harness {self.name} produced empty output")
        return out


class MockRunner:
    """Deterministic runner for zero-key offline testing."""

    def __init__(self, handler: Callable[[str, Path], str], *, name: str = "mock"):
        self.name = name
        self.handler = handler

    def run(self, prompt: str, *, cwd: Path) -> str:
        out = self.handler(prompt, cwd)
        if not isinstance(out, str) or not out.strip():
            raise HarnessFailedError(f"Harness {self.name} produced empty output")
        return out


def build_runner(
    name: str,
    *,
    model: str = "qwen2.5:7b",
    argv_override: list[str] | None = None,
    mock_handler: Callable[[str, Path], str] | None = None,
) -> Runner:
    if name == "mock":
        if mock_handler is None:
            raise ValueError("MockRunner requires mock_handler")
        return MockRunner(mock_handler, name="mock")
    template = argv_override or DEFAULT_ARGV.get(name)
    if template is None:
        raise KeyError(f"Unknown harness runner {name!r}; expected one of {sorted([*DEFAULT_ARGV, 'mock'])}")
    argv = [part.format(model=model) for part in template]
    return SubprocessRunner(name=name, argv=argv)
