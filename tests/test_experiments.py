"""Unit tests for orthogonal overlapping experiments."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from api import experiments


def _write_cfg(tmp_path: Path) -> Path:
    cfg = tmp_path / 'experiments.json'
    cfg.write_text(json.dumps({
        'schema_version': 'zaum.experiments/v1',
        'experiments': [
            {
                'id': 'exp_alpha',
                'subsystem': 'face.llm',
                'primary_metric': 'latency_ms',
                'status': 'active',
                'variants': [
                    {'name': 'a1', 'weight': 50, 'config': {'model': 'm1'}},
                    {'name': 'a2', 'weight': 50, 'config': {'model': 'm2'}},
                ],
            },
            {
                'id': 'exp_beta',
                'subsystem': 'face.voice_tts',
                'primary_metric': 'ttfb_ms',
                'status': 'active',
                'variants': [
                    {'name': 'b1', 'weight': 50, 'config': {'tier': 4}},
                    {'name': 'b2', 'weight': 50, 'config': {'tier': 2}},
                ],
            },
        ],
    }), encoding='utf-8')
    return cfg


def test_orthogonal_assignment_and_determinism(tmp_path: Path):
    cfg = _write_cfg(tmp_path)
    first = experiments.assign_all('session-42', config_path=cfg, memory_dir=tmp_path)
    second = experiments.assign_all('session-42', config_path=cfg, memory_dir=tmp_path)
    assert first == second
    assert set(first) == {'exp_alpha', 'exp_beta'}

    # Across many subjects, overlapping experiments mix independently (all 4 pairs appear)
    pairs = set()
    for i in range(200):
        a = experiments.assign_all(f'subj-{i}', config_path=cfg, memory_dir=tmp_path)
        pairs.add((a['exp_alpha']['variant'], a['exp_beta']['variant']))
    assert pairs == {('a1', 'b1'), ('a1', 'b2'), ('a2', 'b1'), ('a2', 'b2')}


def test_record_and_summarize_real_observations(tmp_path: Path):
    cfg = _write_cfg(tmp_path)
    experiments.record_observation(
        'exp_alpha', 'a1', 'face.llm',
        session_id='s1', latency_ms=420, cost_usd=0.0012, input_tokens=1000, output_tokens=80,
        memory_dir=tmp_path,
    )
    experiments.record_observation(
        'exp_alpha', 'a1', 'face.llm',
        session_id='s2', latency_ms=580, cost_usd=0.0018, barge_in=True,
        memory_dir=tmp_path,
    )
    experiments.record_observation(
        'exp_alpha', 'a2', 'face.llm',
        session_id='s3', latency_ms=900, cost_usd=0.0040, error=True, self_correction=True,
        memory_dir=tmp_path,
    )
    experiments.record_observation(
        'exp_beta', 'b1', 'face.voice_tts',
        session_id='s1', latency_ms=250, cost_usd=0.0005,
        memory_dir=tmp_path,
    )

    summary = experiments.summarize_experiments(config_path=cfg, memory_dir=tmp_path)
    assert summary['active_count'] == 2
    assert summary['overall']['n'] == 4
    assert summary['overall']['total_cost_usd'] == pytest.approx(0.0075, abs=1e-6)
    assert summary['per_subsystem']['face.llm']['n'] == 3
    assert summary['per_subsystem']['face.voice_tts']['n'] == 1

    alpha = next(e for e in summary['experiments'] if e['id'] == 'exp_alpha')
    assert alpha['total_observations'] == 3
    a1 = next(v for v in alpha['variants'] if v['name'] == 'a1')
    assert a1['stats']['avg_latency_ms'] == 500.0
    assert a1['stats']['barge_in_rate'] == 0.5
    a2 = next(v for v in alpha['variants'] if v['name'] == 'a2')
    assert a2['stats']['error_rate'] == 1.0
    assert a2['stats']['self_correction_rate'] == 1.0


def test_status_override_excludes_paused_from_assign_all(tmp_path: Path):
    cfg = _write_cfg(tmp_path)
    updated = experiments.set_experiment_status('exp_beta', 'paused', config_path=cfg, memory_dir=tmp_path)
    assert updated['status'] == 'paused'
    assigned = experiments.assign_all('s1', config_path=cfg, memory_dir=tmp_path)
    assert set(assigned) == {'exp_alpha'}
    with pytest.raises(ValueError):
        experiments.set_experiment_status('exp_alpha', 'invalid', config_path=cfg, memory_dir=tmp_path)
    with pytest.raises(KeyError):
        experiments.set_experiment_status('nope', 'paused', config_path=cfg, memory_dir=tmp_path)
