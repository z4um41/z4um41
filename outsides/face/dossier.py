"""Living Owner Dossier, grounded self-knowledge from repo docs, safe repo reader, and GitHub issue filing."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]

DOSSIER_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "Owner's name"),
    ("preferred_address", "How they like to be addressed"),
    ("location_timezone", "City / timezone"),
    ("role_and_work", "What they work on or build"),
    ("current_goals", "Active priorities & projects"),
    ("key_people", "Important people & collaborators"),
    ("communication_style", "Preferred reply style, length, and voice pace"),
    ("preferences_and_boundaries", "Standing preferences, boundaries, or dislikes"),
)
VALID_FIELD_KEYS: frozenset[str] = frozenset(k for k, _ in DOSSIER_FIELDS)
VALID_STATUSES: frozenset[str] = frozenset({"unknown", "inferred", "confirmed"})

_BLOCKED_REPO_PARTS = frozenset({
    ".git", ".env", ".zaum-data", "credentials", ".venv", "__pycache__", "node_modules",
})
_BLOCKED_REPO_SUFFIXES = (".key", ".pem", ".p12", ".jks", ".tfstate", ".tfvars")

_DOSSIER_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("name", "confirmed", re.compile(r"\b(?:my name is)\s+([A-Za-z][A-Za-z .'-]{0,40})", re.IGNORECASE)),
    ("preferred_address", "confirmed", re.compile(r"\b(?:call me|you can call me)\s+([A-Za-z][A-Za-z .'-]{0,32})", re.IGNORECASE)),
    ("location_timezone", "inferred", re.compile(r"\b(?:i live in|i(?:'m| am) based in|i(?:'m| am) in)\s+([A-Za-z][A-Za-z0-9 ,.-]{2,60})", re.IGNORECASE)),
    ("role_and_work", "inferred", re.compile(r"\b(?:i work as|i(?:'m| am) a|my job is)\s+([^.!?\n]{3,90})", re.IGNORECASE)),
    ("current_goals", "inferred", re.compile(r"\b(?:i(?:'m| am) working on|my goal is|i(?:'m| am) trying to)\s+([^.!?\n]{3,110})", re.IGNORECASE)),
    ("communication_style", "confirmed", re.compile(r"\b(?:keep (?:your )?(?:replies|answers) |i prefer (?:short|brief|detailed|concise))([^.!?\n]{0,80})", re.IGNORECASE)),
)


def _blank_dossier() -> dict[str, dict[str, Any]]:
    return {
        key: {
            "label": label,
            "value": "",
            "status": "unknown",
            "source": "",
            "updated_at": None,
            "candidate_value": "",
        }
        for key, label in DOSSIER_FIELDS
    }


class OwnerDossierStore:
    """Persistent Living Owner Dossier with trust-but-verify confirmation semantics."""

    def __init__(self, memory_dir: Path | None = None) -> None:
        self.memory_dir = Path(memory_dir) if memory_dir is not None else None
        self._path = (self.memory_dir / "owner_dossier.json") if self.memory_dir is not None else None
        self.fields: dict[str, dict[str, Any]] = _blank_dossier()
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        merged = _blank_dossier()
        for key, default_entry in merged.items():
            saved = raw.get(key)
            if isinstance(saved, dict):
                status = str(saved.get("status") or "unknown")
                if status not in VALID_STATUSES:
                    status = "unknown"
                default_entry["value"] = str(saved.get("value") or "")
                default_entry["status"] = status
                default_entry["source"] = str(saved.get("source") or "")
                default_entry["updated_at"] = saved.get("updated_at")
                default_entry["candidate_value"] = str(saved.get("candidate_value") or "")
        self.fields = merged

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self.fields, indent=2), encoding="utf-8")

    def reset(self) -> None:
        self.fields = _blank_dossier()
        if self._path is not None and self._path.is_file():
            try:
                self._path.unlink()
            except OSError:
                pass

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return json.loads(json.dumps(self.fields))

    def update_field(
        self,
        field_key: str,
        value: str,
        *,
        status: str = "inferred",
        source: str = "conversation",
    ) -> dict[str, Any]:
        key = field_key.strip().lower()
        if key not in VALID_FIELD_KEYS:
            raise ValueError(f"Unknown dossier field '{field_key}'. Valid fields: {sorted(VALID_FIELD_KEYS)}")
        clean_status = status.strip().lower()
        if clean_status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Expected one of {sorted(VALID_STATUSES)}")
        clean_val = value.strip(" ,.;:!?\"'")
        if not clean_val:
            raise ValueError("Dossier value must be non-empty")

        entry = self.fields[key]
        now_iso = datetime.now(timezone.utc).isoformat()

        # Trust-but-verify guard: never silently overwrite a confirmed fact with a mere inference.
        if entry["status"] == "confirmed" and clean_status == "inferred":
            if entry["value"].lower() != clean_val.lower():
                entry["candidate_value"] = clean_val
                entry["updated_at"] = now_iso
                self._save()
                return {
                    "field": key,
                    "action": "held_for_confirmation",
                    "confirmed_value": entry["value"],
                    "candidate_value": clean_val,
                }
            return {"field": key, "action": "unchanged", "value": entry["value"], "status": "confirmed"}

        entry["value"] = clean_val
        entry["status"] = clean_status
        entry["source"] = source
        entry["updated_at"] = now_iso
        if clean_status == "confirmed":
            entry["candidate_value"] = ""
        self._save()
        return {"field": key, "action": "updated", "value": clean_val, "status": clean_status}

    def ingest_from_utterance(self, text: str) -> list[dict[str, Any]]:
        """Extract conservative updates from a user utterance without overwriting confirmed fields."""
        updates: list[dict[str, Any]] = []
        for field_key, default_status, pattern in _DOSSIER_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            val = match.group(1).strip(" ,.;:!?\"'")
            if len(val) < 2:
                continue
            # Avoid noisy STT fragments on short common words
            if field_key in ("name", "preferred_address") and val.lower() in {"a", "the", "not", "just", "here", "there"}:
                continue
            updates.append(
                self.update_field(field_key, val, status=default_status, source="utterance")
            )
        return updates

    def unknown_onboarding_fields(self) -> list[str]:
        priority = ("name", "preferred_address", "role_and_work", "current_goals", "communication_style")
        return [k for k in priority if self.fields[k]["status"] == "unknown"]

    def render_prompt_section(self) -> str:
        lines = [
            "Living Owner Dossier (portrait of the person you serve):",
        ]
        for key, label in DOSSIER_FIELDS:
            entry = self.fields[key]
            status = entry["status"]
            val = entry["value"]
            if status == "unknown" or not val:
                lines.append(f"- {key} ({label}): [unknown]")
            elif entry.get("candidate_value"):
                lines.append(
                    f"- {key} ({label}): {val} [confirmed; unverified candidate: {entry['candidate_value']!r}]"
                )
            else:
                lines.append(f"- {key} ({label}): {val} [{status}]")

        missing = self.unknown_onboarding_fields()
        lines.append(
            "Dossier & Onboarding Guidelines:\n"
            "- Always keep this portrait accurate and up to date as you learn about your owner.\n"
            "- Trust, but verify (never gullible): treat [inferred] entries or noisy speech transcripts tentatively until confirmed; "
            "if a new detail contradicts a [confirmed] entry, ask gently before changing it.\n"
            "- Never be nosy, intrusive, or annoying: never run a questionnaire or fire multiple personal questions in a row. "
            "When key fields are [unknown] ("
            + (", ".join(missing) if missing else "all core fields known")
            + "), weave at most ONE light, natural question only when it genuinely fits the flow — and drop it immediately if they focus on a task."
        )
        return "\n".join(lines)


def load_self_knowledge(
    repo_root: Path | None = None,
    *,
    side_role: str = "Face Outside",
    pair_name: str = "prime",
    env: Mapping[str, str] | None = None,
) -> str:
    """Load grounded system facts directly from the deployment's README and pair definition files."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    src_env = env if env is not None else os.environ

    sections: list[str] = [
        f"Active Side & Pair Identity:\n"
        f"- You are the **{side_role}** handling this live interactive round for the **{pair_name}** pair.\n"
        f"- Your role is distinct from the slower background **Inside** reasoning loop: you handle live voice/text "
        f"conversation, keep the Living Owner Dossier accurate, and only claim tools/connectors that are actually wired below."
    ]

    readme_path = root / "README.md"
    if readme_path.is_file():
        try:
            readme_text = readme_path.read_text(encoding="utf-8").strip()
            if len(readme_text) > 1800:
                readme_text = readme_text[:1800].rsplit("\n", 1)[0] + "\n..."
            sections.append(f"System Overview (from deployment README.md):\n{readme_text}")
        except OSError:
            pass

    pair_dir = root / "beings" / pair_name
    if pair_dir.is_dir():
        pair_snippets: list[str] = []
        for p in sorted(pair_dir.glob("*.json"))[:2]:
            try:
                raw = p.read_text(encoding="utf-8").strip()
                if len(raw) > 500:
                    raw = raw[:500] + "..."
                pair_snippets.append(f"{p.name}: {raw}")
            except OSError:
                pass
        if pair_snippets:
            sections.append(f"Pair Definition ({pair_name}):\n" + "\n".join(pair_snippets))

    gh_repo = (src_env.get("APP_GITHUB_REPO") or src_env.get("GITHUB_ISSUES_REPO") or "").strip()
    gh_app_ready = bool(
        (src_env.get("GITHUB_APP_ID") or "").strip()
        and (src_env.get("GITHUB_APP_INSTALLATION_ID") or "").strip()
        and (
            (src_env.get("GITHUB_APP_PRIVATE_KEY") or "").strip()
            or (src_env.get("GITHUB_APP_PRIVATE_KEY_FILE") or "").strip()
        )
    )
    gh_token = (src_env.get("GITHUB_ISSUES_TOKEN") or src_env.get("GITHUB_TOKEN") or "").strip()
    capabilities = [
        "- Persistent Living Owner Dossier & conversation memory",
        "- Read-only access to this deployment's own open-source repository files (`read_repo_file`)",
    ]
    if gh_repo and (gh_app_ready or gh_token):
        auth_kind = "GitHub App ephemeral token" if gh_app_ready else "configured token"
        capabilities.append(f"- GitHub issue creation enabled for `{gh_repo}` via {auth_kind} (`create_github_issue`)")
    else:
        capabilities.append("- GitHub issue creation: not yet configured on this deployment (configure GitHub App or token + target repo)")
    sections.append("Active Capabilities (be honest; never claim tools not listed here):\n" + "\n".join(capabilities))
    return "\n\n".join(sections)


def read_repo_file(
    rel_path: str,
    *,
    repo_root: Path | None = None,
    max_chars: int = 4000,
) -> dict[str, Any]:
    """Safely read a non-secret file from this deployment's own repository."""
    root = (Path(repo_root) if repo_root is not None else REPO_ROOT).resolve()
    cleaned = rel_path.strip().lstrip("/")
    if not cleaned:
        raise ValueError("Path must be non-empty (e.g. 'README.md')")
    target = (root / cleaned).resolve()
    try:
        rel = target.relative_to(root)
    except ValueError:
        raise ValueError("Path escapes repository root") from None

    for part in rel.parts:
        low = part.lower()
        if low in _BLOCKED_REPO_PARTS or "secret" in low or low.startswith(".env"):
            raise ValueError(f"Access to sensitive path '{rel}' is blocked")
    if target.suffix.lower() in _BLOCKED_REPO_SUFFIXES:
        raise ValueError(f"Access to sensitive file type '{target.suffix}' is blocked")
    if not target.is_file():
        raise FileNotFoundError(f"Repository file not found: {rel}")

    text = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    return {
        "path": str(rel),
        "content": text[:max_chars],
        "truncated": truncated,
        "total_chars": len(text),
    }


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def build_github_app_jwt(app_id: str, private_key_pem: str, *, now: int | None = None) -> str:
    """Build a short-lived (9 min) RS256 JWT for GitHub App authentication."""
    ts = int(now if now is not None else time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url(
        json.dumps({"iat": ts - 60, "exp": ts + 540, "iss": str(app_id).strip()}, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    pem_bytes = private_key_pem.replace("\\n", "\n").encode("utf-8")
    key = serialization.load_pem_private_key(pem_bytes, password=None)
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64url(sig)}"


async def mint_github_app_token(
    *,
    app_id: str,
    installation_id: str,
    private_key_pem: str,
    permissions: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Exchange a GitHub App RS256 JWT for a 1-hour scoped installation access token."""
    app_jwt = build_github_app_jwt(app_id, private_key_pem)
    url = f"https://api.github.com/app/installations/{str(installation_id).strip()}/access_tokens"
    headers = {
        "Authorization": f"Bearer {app_jwt}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    body: dict[str, Any] = {"permissions": dict(permissions or {"issues": "write"})}
    async with httpx.AsyncClient(transport=transport, timeout=15.0) as client:
        resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
    tok = str(data.get("token") or "").strip()
    if not tok:
        raise ValueError("GitHub App installation token exchange returned no token")
    return tok


async def _resolve_github_token(
    *,
    explicit_token: str | None,
    env: Mapping[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    if explicit_token and explicit_token.strip():
        return explicit_token.strip()
    app_id = (env.get("GITHUB_APP_ID") or "").strip()
    install_id = (env.get("GITHUB_APP_INSTALLATION_ID") or "").strip()
    pem = (env.get("GITHUB_APP_PRIVATE_KEY") or "").strip()
    if not pem:
        pem_file = (env.get("GITHUB_APP_PRIVATE_KEY_FILE") or "").strip()
        if pem_file and Path(pem_file).is_file():
            pem = Path(pem_file).read_text(encoding="utf-8").strip()
    if app_id and install_id and pem:
        return await mint_github_app_token(
            app_id=app_id,
            installation_id=install_id,
            private_key_pem=pem,
            transport=transport,
        )
    fallback = (env.get("GITHUB_ISSUES_TOKEN") or env.get("GITHUB_TOKEN") or "").strip()
    if fallback:
        return fallback
    raise ValueError(
        "GitHub authentication is not configured (set GITHUB_APP_ID + GITHUB_APP_INSTALLATION_ID + GITHUB_APP_PRIVATE_KEY, or GITHUB_ISSUES_TOKEN)"
    )


async def create_github_issue(
    title: str,
    body: str,
    *,
    labels: list[str] | None = None,
    repo: str | None = None,
    token: str | None = None,
    env: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """File a GitHub issue on the configured repository (GitHub App ephemeral token preferred)."""
    src = env if env is not None else os.environ
    target_repo = (repo or src.get("APP_GITHUB_REPO") or src.get("GITHUB_ISSUES_REPO") or "").strip()
    if not target_repo or "/" not in target_repo:
        raise ValueError("GitHub target repository is not configured (set APP_GITHUB_REPO=owner/repo)")
    auth_token = await _resolve_github_token(explicit_token=token, env=src, transport=transport)
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Issue title must be non-empty")

    url = f"https://api.github.com/repos/{target_repo}/issues"
    payload: dict[str, Any] = {"title": clean_title, "body": body.strip()}
    if labels:
        payload["labels"] = [str(lb).strip() for lb in labels if str(lb).strip()]

    headers = {
        "Authorization": f"Bearer {auth_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    async with httpx.AsyncClient(transport=transport, timeout=15.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    return {
        "number": data.get("number"),
        "html_url": data.get("html_url"),
        "title": data.get("title"),
        "repo": target_repo,
    }
