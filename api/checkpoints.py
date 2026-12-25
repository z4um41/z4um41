"""Lightweight Checkpoints & Rewind (save-state & branch) for ZAUM onboarding and dev trials.

Saves and restores the mutable lived state of an installation across:
  1. Local files: `/data/face_memory/`, `/data/inside_state/`, `/data/google_outside/`
  2. Matrix epoch/watermark cursors: `{being: {room, last_event_id}}` (never mutating Synapse DAGs)
  3. Optional Postgres sovereignty kit snapshot (`sovereignty_kit.json`)

The `3d` witness (`/data/witness/`) stays strictly append-only and is NEVER rewound.
Saving or restoring records a new witnessed event (`checkpoint_saved` / `checkpoint_restored`)
so prior branch histories remain intact, private, and selectively provable.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from witness.store import WitnessStore

LABEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
STATE_SUBDIRS = ("face_memory", "inside_state", "google_outside")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_label(label: str) -> str:
    clean = (label or "").strip()
    if not LABEL_RE.match(clean):
        raise ValueError("Checkpoint label must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
    return clean


def _checkpoints_root(data_dir: Path) -> Path:
    root = data_dir / "checkpoints"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _read_matrix_watermarks(data_dir: Path) -> dict[str, dict[str, Any]]:
    state_dir = data_dir / "inside_state"
    watermarks: dict[str, dict[str, Any]] = {}
    if not state_dir.is_dir():
        return watermarks
    for path in sorted(state_dir.glob("*.json")):
        if path.stem.endswith("_outside"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            watermarks[path.stem] = {
                "room": data.get("room"),
                "last_event_id": data.get("last_event_id") or (data.get("world") or {}).get("cursor"),
            }
    return watermarks


def _record_witness(
    witness_store: WitnessStore | None,
    *,
    kind: str,
    label: str,
    actor: str,
    detail: dict[str, Any],
) -> str | None:
    if witness_store is None:
        return None
    rid = f"ckpt-{label}-{uuid.uuid4().hex[:8]}"
    rec = {
        "id": rid,
        "kind": kind,
        "record_id": rid,
        "label": label,
        "actor": actor,
        "occurred_at": _utc_now(),
        **detail,
    }
    commit, _ = witness_store.commit_tick([rec])
    return str(commit.get("commit_hash") or "") or None


def save_checkpoint(
    data_dir: str | Path,
    label: str,
    *,
    note: str = "",
    actor: str = "owner",
    witness_store: WitnessStore | None = None,
    sovereignty_kit: dict[str, Any] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Snapshot local mutable state, Matrix watermarks, and optional sovereignty kit."""
    base = Path(data_dir)
    clean_label = _validate_label(label)
    dest = _checkpoints_root(base) / clean_label
    if dest.exists():
        if not overwrite:
            raise FileExistsError(f"Checkpoint '{clean_label}' already exists")
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    for sub in STATE_SUBDIRS:
        src = base / sub
        if src.is_dir():
            shutil.copytree(src, dest / sub)
            copied.append(sub)

    if sovereignty_kit is not None:
        (dest / "sovereignty_kit.json").write_text(
            json.dumps(sovereignty_kit, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    watermarks = _read_matrix_watermarks(base)
    commit_hash = _record_witness(
        witness_store,
        kind="checkpoint_saved",
        label=clean_label,
        actor=actor,
        detail={"dirs": copied, "has_sovereignty_kit": sovereignty_kit is not None, "watermarks": watermarks},
    )
    meta = {
        "label": clean_label,
        "created_at": _utc_now(),
        "actor": actor,
        "note": note,
        "dirs": copied,
        "has_sovereignty_kit": sovereignty_kit is not None,
        "watermarks": watermarks,
        "witness_commit_hash": commit_hash,
    }
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def list_checkpoints(data_dir: str | Path) -> list[dict[str, Any]]:
    """Return saved checkpoint metadata sorted newest-first."""
    base = Path(data_dir)
    root = base / "checkpoints"
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for child in root.iterdir():
        meta_path = child / "meta.json"
        if child.is_dir() and meta_path.is_file():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    items.append(data)
            except (OSError, json.JSONDecodeError):
                continue
    return sorted(items, key=lambda m: str(m.get("created_at") or ""), reverse=True)


def restore_checkpoint(
    data_dir: str | Path,
    label: str,
    *,
    actor: str = "owner",
    stash_current: bool = True,
    witness_store: WitnessStore | None = None,
) -> dict[str, Any]:
    """Rewind local mutable state to `label`, auto-stashing current state first so no branch is lost."""
    base = Path(data_dir)
    clean_label = _validate_label(label)
    src_root = _checkpoints_root(base) / clean_label
    meta_path = src_root / "meta.json"
    if not src_root.is_dir() or not meta_path.is_file():
        raise FileNotFoundError(f"Checkpoint '{clean_label}' not found")

    stashed_label: str | None = None
    if stash_current:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stashed_label = f"auto-before-{clean_label}-{stamp}"
        save_checkpoint(
            base,
            stashed_label,
            note=f"Automatic stash before restoring '{clean_label}'",
            actor=actor,
            witness_store=witness_store,
            overwrite=True,
        )

    restored: list[str] = []
    for sub in STATE_SUBDIRS:
        snap_dir = src_root / sub
        live_dir = base / sub
        if snap_dir.is_dir():
            if live_dir.exists():
                shutil.rmtree(live_dir)
            shutil.copytree(snap_dir, live_dir)
            restored.append(sub)

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    commit_hash = _record_witness(
        witness_store,
        kind="checkpoint_restored",
        label=clean_label,
        actor=actor,
        detail={"restored_dirs": restored, "stashed_as": stashed_label, "watermarks": meta.get("watermarks")},
    )
    return {
        "restored": clean_label,
        "restored_dirs": restored,
        "stashed_as": stashed_label,
        "watermarks": meta.get("watermarks") or {},
        "witness_commit_hash": commit_hash,
    }
