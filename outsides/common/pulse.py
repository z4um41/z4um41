"""Uniform Pulse schema and global situational awareness renderer.

Every being's `inside` and `outside` writes one Pulse JSON to `/data/inside_state/`:
  - `<being>.json` (inside)
  - `<being>_outside.json` (outside)

A Pulse separates four distinct clocks so beings understand themselves and their user *in time*:
  1. `loop`: mechanical liveness (`cadence_s`, `last_tick_at`, `next_tick_at`, `ticks`)
  2. `world`: freshness of reality (`last_sync_at`, `last_event_at`, `cursor`, `lag_s`)
  3. `attention`: surprise & waking (`last_wake_at`, `reports_since_wake`, `held_count`, `recent_surprise`)
  4. `user`: lived human time (`timezone`, `last_interaction_at`, `next_event_at`)

Plus `error` (`last_error`, `consecutive_errors`) so staleness and failures stay visible
without flooding upstream rooms. Pure standard library so outsides remain severable.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None = None) -> str:
    moment = dt if dt is not None else utc_now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def human_age(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    sec = max(0, int(seconds))
    if sec < 60:
        return f"{sec}s ago"
    if sec < 3600:
        return f"{sec // 60}m ago"
    if sec < 86400:
        return f"{sec // 3600}h {(sec % 3600) // 60}m ago"
    return f"{sec // 86400}d {(sec % 86400) // 3600}h ago"


def make_pulse(
    *,
    being: str,
    side: str,
    status: str,
    cadence_s: float,
    ticks: int,
    started_at: str,
    host: str | None = None,
    last_tick_at: str | None = None,
    last_sync_at: str | None = None,
    last_event_at: str | None = None,
    cursor: str | None = None,
    summary: str | None = None,
    last_wake_at: str | None = None,
    reports_since_wake: int = 0,
    held_count: int = 0,
    recent_surprise: float | None = None,
    open_wakes: int = 0,
    rules_version: int | None = None,
    user_timezone: str | None = None,
    last_user_interaction_at: str | None = None,
    next_event_at: str | None = None,
    last_error: str | None = None,
    consecutive_errors: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    ts = now if now is not None else utc_now()
    tick_dt = _parse_iso(last_tick_at) or ts
    next_tick_dt = tick_dt + timedelta(seconds=max(1.0, float(cadence_s)))
    sync_dt = _parse_iso(last_sync_at)
    lag_s = round(max(0.0, (ts - sync_dt).total_seconds()), 1) if sync_dt is not None else None
    return {
        "schema": "zaum.pulse/v1",
        "being": being,
        "side": side,
        "host": host or os.environ.get("ZAUM_DOMAIN") or "local",
        "loop": {
            "status": status,
            "cadence_s": float(cadence_s),
            "started_at": started_at,
            "last_tick_at": iso_utc(tick_dt),
            "next_tick_at": iso_utc(next_tick_dt),
            "ticks": int(ticks),
        },
        "world": {
            "last_sync_at": last_sync_at,
            "last_event_at": last_event_at,
            "cursor": cursor,
            "lag_s": lag_s,
            "summary": summary,
        },
        "attention": {
            "last_wake_at": last_wake_at,
            "reports_since_wake": int(reports_since_wake),
            "held_count": int(held_count),
            "recent_surprise": recent_surprise,
            "open_wakes": int(open_wakes),
            "rules_version": rules_version,
        },
        "user": {
            "timezone": user_timezone,
            "last_interaction_at": last_user_interaction_at,
            "next_event_at": next_event_at,
        },
        "error": {
            "last_error": last_error,
            "consecutive_errors": int(consecutive_errors),
        },
    }


def save_pulse_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def normalize_pulse(raw: Mapping[str, Any], *, stem: str = "") -> dict[str, Any]:
    """Read either `zaum.pulse/v1` or legacy flat heartbeat JSON into a uniform shape."""
    if raw.get("schema") == "zaum.pulse/v1":
        return dict(raw)
    being = str(raw.get("being") or stem.replace("_outside", "") or "unknown")
    side = str(raw.get("side") or ("outside" if stem.endswith("_outside") else "inside"))
    return {
        "schema": "zaum.pulse/v1",
        "being": being,
        "side": side,
        "host": os.environ.get("ZAUM_DOMAIN") or "local",
        "loop": {
            "status": str(raw.get("status") or "unknown"),
            "cadence_s": raw.get("cadence_s"),
            "started_at": raw.get("started_at"),
            "last_tick_at": raw.get("last_tick_at"),
            "next_tick_at": None,
            "ticks": int(raw.get("ticks") or 0),
        },
        "world": {
            "last_sync_at": raw.get("last_tick_at"),
            "last_event_at": None,
            "cursor": raw.get("last_event_id"),
            "lag_s": None,
            "summary": raw.get("account") or raw.get("room"),
        },
        "attention": {
            "last_wake_at": None,
            "reports_since_wake": int(raw.get("events_seen") or 0),
            "held_count": 0,
            "recent_surprise": None,
            "open_wakes": 0,
            "rules_version": None,
        },
        "user": {
            "timezone": None,
            "last_interaction_at": None,
            "next_event_at": None,
        },
        "error": {
            "last_error": raw.get("last_error"),
            "consecutive_errors": 1 if raw.get("last_error") else 0,
        },
    }


def load_recent_reports(
    state_dir: Path | str | None = None,
    *,
    from_being: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Read the newest compact `being_report` entries written to `reports_feed.jsonl`."""
    directory = Path(state_dir or os.environ.get("ZAUM_INSIDE_STATE_DIR") or "/data/inside_state")
    feed_path = directory / "reports_feed.jsonl"
    if not feed_path.is_file():
        return []
    items: list[dict[str, Any]] = []
    try:
        lines = [ln for ln in feed_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return []
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        if from_being and entry.get("from_being") != from_being:
            continue
        items.append(entry)
        if len(items) >= max(1, int(limit)):
            break
    return items


def load_pulses(state_dir: Path | str | None = None) -> list[dict[str, Any]]:
    directory = Path(state_dir or os.environ.get("ZAUM_INSIDE_STATE_DIR") or "/data/inside_state")
    if not directory.is_dir():
        return []
    pulses: list[dict[str, Any]] = []
    for p in sorted(directory.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            pulses.append(normalize_pulse(data, stem=p.stem))
    return pulses


_README_CACHE: dict[str, tuple[float, str]] = {}


def load_readme_overview(readme_path: Path | str | None = None) -> str:
    """Load the architecture overview from README.md up to `## Quickstart`.

    Uses a structural Markdown heading boundary (no arbitrary character slicing)
    and caches by file mtime so edits stay live without extra disk I/O.
    """
    candidates = (
        [Path(readme_path)]
        if readme_path is not None
        else [
            Path(os.environ["ZAUM_README_PATH"]) if os.environ.get("ZAUM_README_PATH") else Path("README.md"),
            Path("/app/README.md"),
            Path(__file__).resolve().parents[2] / "README.md",
        ]
    )
    target = next((p for p in candidates if p.is_file()), None)
    if target is None:
        return ""
    try:
        mtime = target.stat().st_mtime
        key = str(target.resolve())
        cached = _README_CACHE.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        lines: list[str] = []
        for line in target.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("## Quickstart"):
                break
            lines.append(line)
        text = "\n".join(lines).strip()
        _README_CACHE[key] = (mtime, text)
        return text
    except OSError:
        return ""


def render_situational_awareness(
    *,
    being: str,
    side: str,
    user_timezone: str = "America/Los_Angeles",
    host: str | None = None,
    state_dir: Path | str | None = None,
    now: datetime | None = None,
    witness_summary: str | None = None,
    include_readme: bool = True,
    readme_path: Path | str | None = None,
    promised_outcomes: list[str] | None = None,
) -> str:
    """Render the compact global situational awareness briefing included in every prompt."""
    ts = now if now is not None else utc_now()
    try:
        tz = ZoneInfo(user_timezone)
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")
        user_timezone = "UTC"
    local_str = ts.astimezone(tz).strftime("%a %b %-d, %Y %I:%M %p %Z")
    where = host or os.environ.get("ZAUM_DOMAIN") or "local"

    lines: list[str] = []
    if include_readme:
        overview = load_readme_overview(readme_path)
        if overview:
            lines.append("### System Overview (from `README.md`)")
            lines.append(overview)
            lines.append("")

    lines.extend([
        "### Situational Awareness (Global Pulse)",
        f"- **User time:** {local_str} (`{user_timezone}`)",
        f"- **You are:** `{being}` (`{side}` side) on `{where}`",
        "- **Full beings vs. direct tools:** Full beings authenticate as the user and must submit validation/auth receipts via `zaum-api` (`POST /v1/witness/receipts`) into `3d`. Anonymous public reads may be called directly as tools.",
    ])
    if side == "inside":
        lines.append(
            "- **Inside self-inquiry:** You may inspect sibling pulses, query memory, review pending proposals, "
            "and verify your own witnessed history against `3d` via `pinch_self` anytime."
        )
    if promised_outcomes:
        lines.append("- **Outcomes from prior frame:**")
        for item in promised_outcomes:
            lines.append(f"  - {item}")

    pulses = load_pulses(state_dir)
    if pulses:
        lines.append("- **Live system map:**")
        for pulse in pulses:
            label = f"{pulse.get('being')}-{pulse.get('side')}"
            loop = pulse.get("loop") or {}
            world = pulse.get("world") or {}
            attn = pulse.get("attention") or {}
            err = pulse.get("error") or {}
            status = loop.get("status", "unknown")
            tick_dt = _parse_iso(loop.get("last_tick_at"))
            tick_age = human_age((ts - tick_dt).total_seconds()) if tick_dt else "never"
            parts = [f"status={status}", f"tick={tick_age}"]
            lag_s = world.get("lag_s")
            if isinstance(lag_s, (int, float)):
                parts.append(f"sync_lag={int(lag_s)}s")
            if world.get("summary"):
                summary_clean = re.sub(
                    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                    "[redacted-email]",
                    str(world["summary"]),
                )
                parts.append(f"src={summary_clean}")
            if attn.get("reports_since_wake"):
                parts.append(f"reports={attn['reports_since_wake']}")
            if err.get("last_error"):
                parts.append(f"err={err['last_error']}")
            lines.append(f"  - `{label}`: " + ", ".join(parts))
    else:
        lines.append("- **Live system map:** no sibling pulses readable from this container.")

    witness_line = witness_summary or (
        "`3d` (the witness) records salted SHA-256 hashes of auth, custody, and action events into an "
        "Ed25519-signed Merkle chain anchored via OpenTimestamps (Bitcoin). "
        "Call `pinch_self` anytime to cryptographically verify your own stored history."
    )
    lines.append(f"- **Reality anchor (`3d`):** {witness_line}")
    cal = render_prediction_calibration(os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))
    if cal:
        lines.append(f"- **Prediction calibration:** {cal}")
    return "\n".join(lines)


def render_prediction_calibration(memory_dir: str | Path | None = None) -> str:
    """Summarize rolling prediction count, hit rate, and mean Brier error from `predictions.jsonl`."""
    if memory_dir is None:
        return ""
    path = Path(memory_dir) / "predictions.jsonl"
    if not path.is_file():
        return ""
    total = 0
    scored = 0
    hits = 0
    briers: list[float] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            total += 1
            out = row.get("outcome")
            if isinstance(out, dict):
                scored += 1
                if out.get("caller_hit"):
                    hits += 1
                b = out.get("brier_error")
                if isinstance(b, (int, float)):
                    briers.append(float(b))
    except (OSError, json.JSONDecodeError):
        return ""
    if total == 0:
        return ""
    if scored == 0:
        return f"n={total}, scored=0 (awaiting outcome labels)"
    hit_pct = round((hits / scored) * 100.0, 1)
    mean_brier = round(sum(briers) / len(briers), 4) if briers else 0.0
    return f"n={total}, scored={scored}, hit_rate={hit_pct}%, mean_brier={mean_brier}"
