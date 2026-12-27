"""Orthogonal overlapping experiments for ZAUM subsystems.

Implements independent salt-based assignment (`sha256(f"{exp_id}:{subject_id}")`)
so multiple experiments can run simultaneously across subsystems without
correlating variant assignments. Observations are appended to JSONL for
continuous per-subsystem and overall system cost/performance analysis.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / 'beings' / 'experiments.json'
VALID_STATUSES = frozenset({'active', 'paused', 'concluded'})


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _experiments_file(memory_dir: str | Path | None = None) -> Path:
    base = Path(memory_dir or os.environ.get('ZAUM_FACE_MEMORY_DIR', '/data/face_memory'))
    return base / 'experiments.jsonl'


def _state_file(memory_dir: str | Path | None = None) -> Path:
    base = Path(memory_dir or os.environ.get('ZAUM_FACE_MEMORY_DIR', '/data/face_memory'))
    return base / 'experiments_state.json'


def load_experiments(
    config_path: str | Path | None = None,
    memory_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Load declarative experiment specs and apply persisted status overrides."""
    path = Path(config_path or os.environ.get('ZAUM_EXPERIMENTS_CONFIG') or DEFAULT_CONFIG_PATH)
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding='utf-8'))
    exps = list(raw.get('experiments') or [])
    overrides: dict[str, str] = {}
    sfile = _state_file(memory_dir)
    if sfile.is_file():
        try:
            overrides = json.loads(sfile.read_text(encoding='utf-8')).get('status_overrides') or {}
        except (OSError, json.JSONDecodeError):
            overrides = {}
    out: list[dict[str, Any]] = []
    for exp in exps:
        item = dict(exp)
        eid = str(item.get('id') or '')
        if eid in overrides and overrides[eid] in VALID_STATUSES:
            item['status'] = overrides[eid]
        out.append(item)
    return out


def set_experiment_status(
    experiment_id: str,
    status: str,
    *,
    config_path: str | Path | None = None,
    memory_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Persist a status override (`active` | `paused` | `concluded`) for an experiment."""
    clean_status = status.strip().lower()
    if clean_status not in VALID_STATUSES:
        raise ValueError(f'status must be one of {sorted(VALID_STATUSES)}')
    exps = load_experiments(config_path=config_path, memory_dir=memory_dir)
    target = next((e for e in exps if e.get('id') == experiment_id), None)
    if target is None:
        raise KeyError(f'unknown experiment: {experiment_id}')
    sfile = _state_file(memory_dir)
    sfile.parent.mkdir(parents=True, exist_ok=True)
    current: dict[str, Any] = {}
    if sfile.is_file():
        try:
            current = json.loads(sfile.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            current = {}
    overrides = dict(current.get('status_overrides') or {})
    overrides[experiment_id] = clean_status
    sfile.write_text(
        json.dumps({'status_overrides': overrides, 'updated_at': _utc_now()}, indent=2) + '\n',
        encoding='utf-8',
    )
    updated = dict(target)
    updated['status'] = clean_status
    return updated


def assign_variant(experiment: dict[str, Any], subject_id: str) -> dict[str, Any]:
    """Orthogonally assign one variant using `sha256(f"{exp_id}:{subject_id}")`."""
    variants = list(experiment.get('variants') or [])
    if not variants:
        raise ValueError(f"experiment {experiment.get('id')!r} has no variants")
    total_weight = sum(max(0.0, float(v.get('weight', 1))) for v in variants)
    if total_weight <= 0:
        raise ValueError(f"experiment {experiment.get('id')!r} has zero total weight")
    salt = f"{experiment.get('id', '')}:{subject_id}".encode('utf-8')
    digest = hashlib.sha256(salt).digest()
    bucket = (int.from_bytes(digest[:8], 'big') / float(1 << 64)) * total_weight
    cursor = 0.0
    for variant in variants:
        cursor += max(0.0, float(variant.get('weight', 1)))
        if bucket < cursor:
            return variant
    return variants[-1]


def assign_all(
    subject_id: str,
    *,
    config_path: str | Path | None = None,
    memory_dir: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return orthogonal variant assignments for every currently active experiment."""
    assignments: dict[str, dict[str, Any]] = {}
    for exp in load_experiments(config_path=config_path, memory_dir=memory_dir):
        if exp.get('status') != 'active':
            continue
        eid = str(exp['id'])
        variant = assign_variant(exp, subject_id)
        assignments[eid] = {
            'subsystem': exp.get('subsystem'),
            'variant': variant['name'],
            'config': variant.get('config') or {},
        }
    return assignments


def record_observation(
    experiment_id: str,
    variant: str,
    subsystem: str,
    *,
    session_id: str = '',
    latency_ms: float | None = None,
    cost_usd: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    barge_in: bool = False,
    self_correction: bool = False,
    error: bool = False,
    metadata: dict[str, Any] | None = None,
    memory_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Append one real observation record to `experiments.jsonl`."""
    rec: dict[str, Any] = {
        'ts': _utc_now(),
        'experiment_id': experiment_id,
        'variant': variant,
        'subsystem': subsystem,
        'session_id': session_id,
        'latency_ms': round(float(latency_ms), 2) if latency_ms is not None else None,
        'cost_usd': round(float(cost_usd), 8) if cost_usd is not None else None,
        'input_tokens': int(input_tokens) if input_tokens is not None else None,
        'output_tokens': int(output_tokens) if output_tokens is not None else None,
        'barge_in': bool(barge_in),
        'self_correction': bool(self_correction),
        'error': bool(error),
        'metadata': metadata or {},
    }
    path = _experiments_file(memory_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(rec, separators=(',', ':')) + '\n')
    return rec


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 2)


def _bucket_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            'n': 0,
            'avg_latency_ms': None,
            'p50_latency_ms': None,
            'p95_latency_ms': None,
            'total_cost_usd': 0.0,
            'avg_cost_usd': None,
            'error_rate': 0.0,
            'barge_in_rate': 0.0,
            'self_correction_rate': 0.0,
        }
    latencies = sorted(float(r['latency_ms']) for r in rows if r.get('latency_ms') is not None)
    costs = [float(r['cost_usd']) for r in rows if r.get('cost_usd') is not None]
    errors = sum(1 for r in rows if r.get('error'))
    barges = sum(1 for r in rows if r.get('barge_in'))
    corrs = sum(1 for r in rows if r.get('self_correction'))
    total_cost = round(sum(costs), 6)
    return {
        'n': n,
        'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else None,
        'p50_latency_ms': _percentile(latencies, 50),
        'p95_latency_ms': _percentile(latencies, 95),
        'total_cost_usd': total_cost,
        'avg_cost_usd': round(sum(costs) / len(costs), 6) if costs else None,
        'error_rate': round(errors / n, 4),
        'barge_in_rate': round(barges / n, 4),
        'self_correction_rate': round(corrs / n, 4),
    }


def summarize_experiments(
    *,
    config_path: str | Path | None = None,
    memory_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Return experiment definitions joined with real per-variant and overall metrics."""
    exps = load_experiments(config_path=config_path, memory_dir=memory_dir)
    path = _experiments_file(memory_dir)
    rows: list[dict[str, Any]] = []
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    by_exp_var: dict[tuple[str, str], list[dict[str, Any]]] = {}
    by_sub: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = (str(row.get('experiment_id') or ''), str(row.get('variant') or ''))
        by_exp_var.setdefault(key, []).append(row)
        sub = str(row.get('subsystem') or 'unknown')
        by_sub.setdefault(sub, []).append(row)

    enriched: list[dict[str, Any]] = []
    for exp in exps:
        eid = str(exp.get('id') or '')
        exp_rows = [r for r in rows if str(r.get('experiment_id') or '') == eid]
        variants_out = []
        declared_names = set()
        for var in exp.get('variants') or []:
            vname = str(var.get('name') or '')
            declared_names.add(vname)
            v_rows = by_exp_var.get((eid, vname), [])
            variants_out.append({
                'name': vname,
                'weight': var.get('weight', 1),
                'config': var.get('config') or {},
                'stats': _bucket_stats(v_rows),
            })
        for (row_eid, row_vname), v_rows in sorted(by_exp_var.items()):
            if row_eid == eid and row_vname not in declared_names:
                variants_out.append({
                    'name': row_vname,
                    'weight': 0,
                    'config': {},
                    'observed': True,
                    'stats': _bucket_stats(v_rows),
                })
        enriched.append({
            **exp,
            'total_observations': len(exp_rows),
            'variants': variants_out,
        })

    return {
        'overall': _bucket_stats(rows),
        'per_subsystem': {sub: _bucket_stats(sub_rows) for sub, sub_rows in sorted(by_sub.items())},
        'experiments': enriched,
        'active_count': sum(1 for e in enriched if e.get('status') == 'active'),
        'observations_path': str(path),
    }
