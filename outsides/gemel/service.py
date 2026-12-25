"""Live daemon runner for the dedicated `gemel` outside.

Authenticates to `zaum-api` as `spiffe://<trust_domain>/outside/gemel`, mints
short-lived GitHub App installation tokens on demand (zero static tokens on disk),
polls open GitHub issues on `APP_GITHUB_REPO`, drafts a scoped triage & proposed
change using repo context, posts a durable report into the `gemel` Matrix pair room,
optionally posts one idempotent triage comment on the issue, and writes a live
`zaum.pulse/v1` heartbeat to `/data/inside_state/gemel_outside.json`.

All tunables (cadence, timeouts, pagination, output token limits, models, retries)
are loaded explicitly from `beings/gemel/runtime.json` via `runtime_config.being("gemel")`.

Usage:
  python -m outsides.gemel
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import httpx

import runtime_config
from outsides.common import ZaumAPIError, ZaumOutsideClient
from outsides.common.pulse import make_pulse, save_pulse_atomic
from outsides.face.dossier import mint_github_app_token
from outsides.google.service import build_outside_client

log = logging.getLogger("zaum.outsides.gemel")

GITHUB_API = "https://api.github.com"
TRIAGE_MARKER = "<!-- zaum-gemel-triage:v1 -->"
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

_REQUIRED_KEYS = (
    "tick_s",
    "min_tick_s",
    "llm_timeout_s",
    "github_timeout_s",
    "github_issues_per_page",
    "github_comments_per_page",
    "max_output_tokens",
    "models",
    "witness_receipt_retries",
    "witness_receipt_retry_delay_s",
)


def load_gemel_config() -> dict[str, Any]:
    """Load and fail-loud validate `beings/gemel/runtime.json`."""
    cfg = runtime_config.being("gemel")
    missing = [k for k in _REQUIRED_KEYS if k not in cfg]
    if missing:
        raise ValueError(f"beings/gemel/runtime.json missing required keys: {missing}")
    tokens = cfg["max_output_tokens"]
    if not isinstance(tokens, dict) or type(tokens.get("triage")) is not int or tokens["triage"] <= 0:
        raise ValueError("beings/gemel/runtime.json max_output_tokens.triage must be a positive int")
    models = cfg["models"]
    if not isinstance(models, dict) or not models.get("anthropic") or not models.get("openai"):
        raise ValueError("beings/gemel/runtime.json models must configure anthropic and openai")
    return cfg


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else dict(default)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("failed reading %s: %s", path, exc)
        return dict(default)


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _extract_repo_hints(title: str, body: str) -> list[str]:
    text = f"{title}\n{body}".lower()
    candidates: list[str] = []
    if "readme" in text:
        candidates.append("README.md")
    if "architecture" in text:
        candidates.append("docs/ARCHITECTURE.md")
    return candidates


async def _draft_triage(
    *,
    repo: str,
    issue: dict[str, Any],
    repo_context: dict[str, str],
    can_write_code: bool,
    config: Mapping[str, Any],
    env: Mapping[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Draft a concise, actionable triage & proposed change for one issue."""
    number = issue.get("number")
    title = str(issue.get("title") or "").strip()
    body = str(issue.get("body") or "").strip()
    mode_note = (
        "Repo write permissions (`contents: write`, `pull_requests: write`) are enabled."
        if can_write_code
        else "Current GitHub App scope is `issues: write`, `contents: read` (triage & draft mode; no direct branch push yet)."
    )
    ctx_parts: list[str] = []
    for path, content in repo_context.items():
        ctx_parts.append(f"### File: `{path}`\n{content}")
    ctx_block = "\n\n".join(ctx_parts) if ctx_parts else "(No specific files preloaded.)"

    system = (
        "You are Gemel, ZAUM's coding being. Triage one GitHub issue concisely and concretely. "
        "Include: (1) Summary of the issue, (2) Exact files to change, (3) A clear, copy-paste-ready "
        "proposed change (or diff sketch / opening text), and (4) Verification step. "
        "Never invent facts not present in the issue or provided files. Keep it tight and readable."
    )
    prompt = (
        f"Repository: `{repo}`\n"
        f"Issue #{number}: {title}\n\n"
        f"Issue body:\n{body}\n\n"
        f"Capability note: {mode_note}\n\n"
        f"Context:\n{ctx_block}\n"
    )

    anthropic_key = (env.get("ANTHROPIC_API_KEY") or "").strip()
    openai_key = (env.get("OPENAI_API_KEY") or "").strip()
    llm_timeout_s = float(config["llm_timeout_s"])
    max_tokens_env = (env.get("ZAUM_GEMEL_MAX_OUTPUT_TOKENS") or "").strip()
    max_tokens = int(max_tokens_env) if max_tokens_env else int(config["max_output_tokens"]["triage"])
    if max_tokens <= 0:
        raise ValueError("max_output_tokens.triage must be a positive integer")
    models = config["models"]

    async with httpx.AsyncClient(transport=transport, timeout=llm_timeout_s) as client:
        if anthropic_key:
            model = (env.get("ZAUM_GEMEL_MODEL") or str(models["anthropic"])).strip()
            resp = await client.post(
                ANTHROPIC_MESSAGES_URL,
                headers={
                    "x-api-key": anthropic_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "system": system,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            blocks = (resp.json() or {}).get("content") or []
            text = "\n".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text").strip()
            if text:
                return text
        if openai_key:
            model = (env.get("ZAUM_GEMEL_MODEL") or str(models["openai"])).strip()
            resp = await client.post(
                OPENAI_CHAT_URL,
                headers={"Authorization": f"Bearer {openai_key}", "content-type": "application/json"},
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            resp.raise_for_status()
            choices = (resp.json() or {}).get("choices") or []
            if choices:
                text = str(((choices[0].get("message") or {}).get("content")) or "").strip()
                if text:
                    return text

    hints = ", ".join(f"`{p}`" for p in repo_context) or "repository files referenced in the issue"
    return (
        f"**Triage summary:** Received issue #{number} (*{title}*).\n\n"
        f"**Files to update:** {hints}\n\n"
        f"**Mode:** {mode_note}\n\n"
        "**Next step:** Grant `contents: write` and `pull_requests: write` to the GitHub App "
        "for automated branch/PR creation, or apply the proposed change described in the issue."
    )


class GemelOutsideService:
    """Persistent issue-triage and harness-reporting service for `gemel`."""

    def __init__(
        self,
        client: ZaumOutsideClient | None,
        *,
        repo: str,
        app_id: str,
        installation_id: str,
        private_key_pem: str,
        state_path: Path,
        cursor_path: Path,
        config: Mapping[str, Any] | None = None,
        tick_s: float | None = None,
        comment_issues: bool = False,
        env: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.client = client
        self.config: dict[str, Any] = dict(config) if config is not None else load_gemel_config()
        self.repo = repo.strip()
        self.app_id = app_id.strip()
        self.installation_id = installation_id.strip()
        self.private_key_pem = private_key_pem.strip()
        self.state_path = state_path
        self.cursor_path = cursor_path
        min_tick = float(self.config["min_tick_s"])
        configured_tick = float(self.config["tick_s"]) if tick_s is None else float(tick_s)
        self.tick_s = max(min_tick, configured_tick)
        self.github_timeout_s = float(self.config["github_timeout_s"])
        self.issues_per_page = int(self.config["github_issues_per_page"])
        self.comments_per_page = int(self.config["github_comments_per_page"])
        self.receipt_retries = int(self.config["witness_receipt_retries"])
        self.receipt_retry_delay_s = float(self.config["witness_receipt_retry_delay_s"])
        self.comment_issues = comment_issues
        self.env = env if env is not None else os.environ
        self.transport = transport

        cursor = _load_json(cursor_path, {"seen_issues": {}})
        seen = cursor.get("seen_issues")
        self.seen_issues: dict[str, str] = dict(seen) if isinstance(seen, dict) else {}
        self._last_token_at: str | None = None
        self._last_receipt_at: str | None = None
        self._permissions: dict[str, str] = {}

        self.state: dict[str, Any] = {
            "being": "gemel",
            "side": "outside",
            "status": "starting",
            "started_at": _utc_now(),
            "last_tick_at": None,
            "ticks": 0,
            "repo": self.repo or None,
            "issues_triaged": len(self.seen_issues),
            "comments_posted": 0,
            "open_issues": 0,
            "mode": "triage_and_draft",
            "config_source": "beings/gemel/runtime.json",
            "last_error": None,
            "consecutive_errors": 0,
        }

    def _save_cursor(self) -> None:
        _save_json_atomic(self.cursor_path, {"seen_issues": self.seen_issues})

    def _write_pulse(self) -> dict[str, Any]:
        pulse = make_pulse(
            being="gemel",
            side="outside",
            status=str(self.state.get("status") or "unknown"),
            cadence_s=self.tick_s,
            ticks=int(self.state.get("ticks") or 0),
            started_at=str(self.state.get("started_at") or _utc_now()),
            last_tick_at=self.state.get("last_tick_at"),
            last_sync_at=self.state.get("last_sync_at"),
            last_event_at=self.state.get("last_event_at"),
            summary=f"{self.repo} ({self.state.get('mode')})" if self.repo else "unconfigured",
            reports_since_wake=int(self.state.get("issues_triaged") or 0),
            last_error=self.state.get("last_error"),
            consecutive_errors=int(self.state.get("consecutive_errors") or 0),
        )
        merged = {**self.state, **pulse}
        save_pulse_atomic(self.state_path, merged)
        return merged

    async def _record_auth_receipt(self, now_iso: str) -> None:
        if self.client is None or not hasattr(self.client, "record_witness_receipt") or self._last_receipt_at is not None:
            return
        attempts = max(1, self.receipt_retries)
        for attempt in range(1, attempts + 1):
            try:
                await self.client.record_witness_receipt(
                    kind="auth_validation",
                    outcome="ok",
                    provider="github",
                    detail=f"GitHub App installation token minted for {self.repo}",
                    occurred_at=now_iso,
                )
                self._last_receipt_at = now_iso
                return
            except Exception as exc:
                if attempt < attempts:
                    await asyncio.sleep(self.receipt_retry_delay_s)
                else:
                    log.warning(
                        "failed recording github auth receipt after %d attempts: %s",
                        attempts,
                        type(exc).__name__,
                    )

    async def _mint_token(self, now_iso: str) -> tuple[str, dict[str, str]]:
        # Mint read/write issue token; request contents/PR write only if the installation grants them.
        token = await mint_github_app_token(
            app_id=self.app_id,
            installation_id=self.installation_id,
            private_key_pem=self.private_key_pem,
            permissions={"issues": "write", "contents": "read", "metadata": "read"},
            transport=self.transport,
        )
        perms: dict[str, str] = {"issues": "write", "contents": "read", "metadata": "read"}
        self._last_token_at = now_iso
        await self._record_auth_receipt(now_iso)
        return token, perms

    async def _fetch_open_issues(self, token: str) -> list[dict[str, Any]]:
        url = f"{GITHUB_API}/repos/{self.repo}/issues"
        async with httpx.AsyncClient(transport=self.transport, timeout=self.github_timeout_s) as http:
            resp = await http.get(
                url,
                headers=_github_headers(token),
                params={
                    "state": "open",
                    "per_page": str(self.issues_per_page),
                    "sort": "updated",
                    "direction": "desc",
                },
            )
            resp.raise_for_status()
            items = resp.json() or []
        return [it for it in items if isinstance(it, dict) and "pull_request" not in it]

    async def _fetch_repo_file(self, token: str, path: str) -> str | None:
        url = f"{GITHUB_API}/repos/{self.repo}/contents/{path}"
        async with httpx.AsyncClient(transport=self.transport, timeout=self.github_timeout_s) as http:
            resp = await http.get(
                url,
                headers={**_github_headers(token), "Accept": "application/vnd.github.raw+json"},
            )
            if resp.status_code != 200:
                return None
            return resp.text

    async def _has_existing_triage_comment(self, token: str, issue_number: int) -> bool:
        url = f"{GITHUB_API}/repos/{self.repo}/issues/{issue_number}/comments"
        async with httpx.AsyncClient(transport=self.transport, timeout=self.github_timeout_s) as http:
            resp = await http.get(
                url,
                headers=_github_headers(token),
                params={"per_page": str(self.comments_per_page)},
            )
            if resp.status_code != 200:
                return False
            for c in resp.json() or []:
                if TRIAGE_MARKER in str((c or {}).get("body") or ""):
                    return True
        return False

    async def _post_issue_comment(self, token: str, issue_number: int, body: str) -> str:
        url = f"{GITHUB_API}/repos/{self.repo}/issues/{issue_number}/comments"
        full_body = f"{TRIAGE_MARKER}\n{body}"
        async with httpx.AsyncClient(transport=self.transport, timeout=self.github_timeout_s) as http:
            resp = await http.post(url, headers=_github_headers(token), json={"body": full_body})
            resp.raise_for_status()
            return str((resp.json() or {}).get("html_url") or "")

    async def tick(self) -> dict[str, Any]:
        now_iso = _utc_now()
        self.state["last_tick_at"] = now_iso
        self.state["ticks"] = int(self.state.get("ticks") or 0) + 1
        if not (self.repo and self.app_id and self.installation_id and self.private_key_pem):
            self.state["status"] = "waiting_for_credential"
            self.state["last_error"] = None
            return self._write_pulse()

        try:
            token, perms = await self._mint_token(now_iso)
            self._permissions = perms
            can_write_code = perms.get("contents") == "write" and perms.get("pull_requests") == "write"
            self.state["mode"] = "pr_builder" if can_write_code else "triage_and_draft"

            issues = await self._fetch_open_issues(token)
            self.state["open_issues"] = len(issues)
            new_events: list[dict[str, Any]] = []

            for issue in issues:
                num = issue.get("number")
                updated_at = str(issue.get("updated_at") or "")
                key = str(num)
                if num is None or self.seen_issues.get(key) == updated_at:
                    continue
                title = str(issue.get("title") or "").strip()
                body = str(issue.get("body") or "").strip()
                repo_ctx: dict[str, str] = {}
                for path in _extract_repo_hints(title, body):
                    text = await self._fetch_repo_file(token, path)
                    if text:
                        repo_ctx[path] = text

                triage = await _draft_triage(
                    repo=self.repo,
                    issue=issue,
                    repo_context=repo_ctx,
                    can_write_code=can_write_code,
                    config=self.config,
                    env=self.env,
                    transport=self.transport,
                )

                comment_url = ""
                if self.comment_issues:
                    already = await self._has_existing_triage_comment(token, int(num))
                    if not already:
                        comment_body = (
                            "### Gemel triage & proposed change\n\n"
                            f"{triage}\n\n"
                            "_Posted by `gemel` (triage mode — grant `contents: write` + "
                            "`pull_requests: write` to enable automated draft PRs)._"
                        )
                        comment_url = await self._post_issue_comment(token, int(num), comment_body)
                        self.state["comments_posted"] = int(self.state.get("comments_posted") or 0) + 1

                self.seen_issues[key] = updated_at
                self._save_cursor()
                new_events.append({
                    "kind": "gemel_issue_triage",
                    "id": f"issue-{num}",
                    "repo": self.repo,
                    "subject": f"#{num}: {title}",
                    "summary": triage,
                    "link": comment_url or str(issue.get("html_url") or ""),
                    "date": now_iso,
                })

            if new_events and self.client is not None:
                txn = f"gemel-issues-{len(self.seen_issues)}-{int(datetime.now(timezone.utc).timestamp())}"
                await self.client.post_dialogue(
                    json.dumps({"events": new_events}, ensure_ascii=False),
                    transaction_id=txn,
                )
            if new_events:
                self.state["last_event_at"] = now_iso

            self.state["issues_triaged"] = len(self.seen_issues)
            self.state["last_sync_at"] = now_iso
            self.state["status"] = "awake"
            self.state["last_error"] = None
            self.state["consecutive_errors"] = 0
        except ZaumAPIError as exc:
            self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
            if exc.status in (401, 403):
                self.state["status"] = "waiting_for_registration"
            else:
                self.state["status"] = "error"
            self.state["last_error"] = f"{exc.status}: {exc.code}"
            log.warning("gemel-outside API error: %s", exc)
        except Exception as exc:
            self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
            self.state["status"] = "error"
            self.state["last_error"] = type(exc).__name__
            log.warning("gemel-outside tick failed (%s): %s", type(exc).__name__, exc)

        return self._write_pulse()

    async def run_forever(self) -> None:
        log.info("gemel-outside starting (repo=%s, tick_s=%.1f, comment_issues=%s)", self.repo, self.tick_s, self.comment_issues)
        while True:
            await self.tick()
            await asyncio.sleep(self.tick_s)


async def _amain(args: argparse.Namespace) -> None:
    cfg = load_gemel_config()
    data_dir = Path(os.environ.get("ZAUM_GEMEL_STATE_DIR", "/data/gemel_outside"))
    data_dir.mkdir(parents=True, exist_ok=True)
    client = build_outside_client(being="gemel")
    pem = os.environ.get("GITHUB_APP_PRIVATE_KEY", "").strip()
    if not pem:
        pem_file = os.environ.get("GITHUB_APP_PRIVATE_KEY_FILE", "").strip()
        if pem_file and Path(pem_file).is_file():
            pem = Path(pem_file).read_text(encoding="utf-8").strip()

    state_path = Path(os.environ.get("ZAUM_INSIDE_STATE_DIR", "/data/inside_state")) / "gemel_outside.json"
    svc = GemelOutsideService(
        client,
        repo=os.environ.get("APP_GITHUB_REPO", ""),
        app_id=os.environ.get("GITHUB_APP_ID", ""),
        installation_id=os.environ.get("GITHUB_APP_INSTALLATION_ID", ""),
        private_key_pem=pem,
        state_path=state_path,
        cursor_path=data_dir / "state.json",
        config=cfg,
        tick_s=args.tick_s,
        comment_issues=os.environ.get("ZAUM_GEMEL_COMMENT_ISSUES", "1").strip().lower() in ("1", "true", "yes"),
    )
    try:
        if args.once:
            res = await svc.tick()
            print(json.dumps(res, ensure_ascii=False))
        else:
            await svc.run_forever()
    finally:
        await client.close()
        await client._http.aclose()


def main() -> None:
    cfg = load_gemel_config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Run the dedicated Gemel outside daemon.")
    parser.add_argument("--tick-s", type=float, default=float(os.environ.get("ZAUM_GEMEL_TICK_S", str(cfg["tick_s"]))))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
