"""Fail CI if tracked files contain likely API keys, private keys, or credentials."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("twilio_account_sid", re.compile(r"\bAC[0-9a-f]{32}\b")),
    ("github_pat", re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{24,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("us_phone_number", re.compile(r"(?<!\d)(?:\+1(?!(?:555|800|888|877|866|855|844|833|999|000))[2-9]\d{2}(?!555)[2-9]\d{6}|\((?!(?:555|800|888|877|866|855|844|833|999|000))[2-9]\d{2}\)\s*(?!555)[2-9]\d{2}-\d{4})(?!\d)")),
)

SKIP_SUFFIXES = frozenset({
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".mp3",
    ".wav",
    ".zip",
    ".sqlite",
    ".db",
})

ALLOW_MARKER = "hygiene: allow"


def tracked_files() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files"], text=True)
    return [Path(line.strip()) for line in out.splitlines() if line.strip()]


def scan_files(paths: list[Path]) -> list[str]:
    findings: list[str] = []
    for path in paths:
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if ALLOW_MARKER in line:
                continue
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(f"{path}:{lineno}: potential {label}")
    return findings


def main() -> int:
    findings = scan_files(tracked_files())
    if findings:
        print("Public hygiene check FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        print(f"\nRemove the secret/credential or mark an intentional synthetic test fixture with '{ALLOW_MARKER}'.", file=sys.stderr)
        return 1
    print("Public hygiene check OK (0 potential secrets found).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
