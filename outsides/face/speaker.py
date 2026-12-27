"""Passive speaker recognition and same-line multi-speaker change detection.

Pure Python standard library (`audioop`, `array`, `math`) so Face Outside stays
lightweight, zero-extra-dependency, and severable from `api`/`inside`.

Design principles:
  - Voiceprints are compact numeric vectors — raw caller audio is never stored
    inside `speaker_profiles.json`.
  - Voice match is *one passive scaling signal*, never a sole factor for
    high-risk custody or financial actions.
  - Detects when a second person begins speaking on the same phone line by
    clustering utterance voiceprints during the active call.
  - Accepts an optional pluggable `embedder(mulaw_bytes) -> list[float]` so a
    neural speaker model (e.g. ECAPA-TDNN) can drop in without changing callers.
"""
from __future__ import annotations

import array
import audioop
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any, Callable, Sequence

Embedder = Callable[[bytes], list[float]]

# Default thresholds (configurable per deployment).
DEFAULT_MATCH_THRESHOLD = 0.86
DEFAULT_UNCERTAIN_THRESHOLD = 0.72
DEFAULT_CHANGE_THRESHOLD = 0.78


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def _normalize(vec: list[float]) -> list[float]:
    if not vec:
        return vec
    mean = sum(vec) / float(len(vec))
    centered = [x - mean for x in vec]
    norm = math.sqrt(sum(x * x for x in centered))
    if norm == 0.0:
        return [0.0 for _ in vec]
    return [round(x / norm, 6) for x in centered]


def extract_voiceprint(mulaw_bytes: bytes, *, sample_rate: int = 8000) -> list[float]:
    """Extract a compact 18-dim L2-normalized acoustic voiceprint from 8kHz mu-law audio.

    Computes log-energy-weighted band energies across 16 logarithmically spaced
    Goertzel frequencies (120Hz–3600Hz, covering telephone speech fundamentals and
    formants) plus zero-crossing rate and spectral tilt proxies.
    """
    if len(mulaw_bytes) < 640:
        return []
    pcm_raw = audioop.ulaw2lin(mulaw_bytes, 2)
    samples = array.array("h")
    samples.frombytes(pcm_raw)
    if not samples:
        return []

    frame_len = 200  # 25ms @ 8kHz
    # 16 log-spaced telephone speech frequencies (120Hz .. 3400Hz)
    freqs = [120.0 * ((3400.0 / 120.0) ** (i / 15.0)) for i in range(16)]
    coeffs = [2.0 * math.cos(2.0 * math.pi * f / float(sample_rate)) for f in freqs]

    band_sums = [0.0] * 16
    zcr_sum = 0.0
    tilt_sum = 0.0
    active_frames = 0

    for start in range(0, len(samples) - frame_len + 1, frame_len):
        frame = samples[start : start + frame_len]
        # Skip near-silent frames so noise floor doesn't pollute voiceprint.
        energy = sum(s * s for s in frame) / frame_len
        if energy < 2500.0:
            continue
        active_frames += 1

        # Zero-crossing rate proxy
        crossings = sum(1 for i in range(1, frame_len) if (frame[i - 1] >= 0) != (frame[i] >= 0))
        zcr_sum += crossings / float(frame_len)

        # Goertzel magnitude per band
        mags: list[float] = []
        for c in coeffs:
            s1 = 0.0
            s2 = 0.0
            for x in frame:
                xf = x / 32768.0
                s0 = xf + c * s1 - s2
                s2 = s1
                s1 = s0
            power = s1 * s1 + s2 * s2 - c * s1 * s2
            mags.append(math.log1p(max(0.0, power) * 100.0))

        for i, m in enumerate(mags):
            band_sums[i] += m
        low_avg = sum(mags[:5]) / 5.0
        high_avg = sum(mags[10:]) / 6.0
        tilt_sum += low_avg - high_avg

    if active_frames == 0:
        return []

    features = [b / active_frames for b in band_sums]
    features.append((zcr_sum / active_frames) * 10.0)
    features.append(tilt_sum / active_frames)
    return _normalize(features)


@dataclass
class SpeakerCheckResult:
    status: str  # "match" | "uncertain" | "mismatch" | "unenrolled" | "insufficient_audio"
    matched_speaker_id: str | None
    similarity: float
    cluster_id: str
    speaker_changed: bool
    ts: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SpeakerProfileStore:
    """Stores compact speaker centroids (never raw audio) in `speaker_profiles.json`."""

    def __init__(self, memory_dir: str | Path | None = None) -> None:
        self.path = Path(memory_dir) / "speaker_profiles.json" if memory_dir is not None else None

    def load(self) -> dict[str, dict[str, Any]]:
        if self.path is None or not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return dict(data.get("profiles") or {})
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self, profiles: dict[str, dict[str, Any]]) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"schema": "zaum.speakers/v1", "profiles": profiles, "updated_at": _utc_now()}, indent=2) + "\n",
            encoding="utf-8",
        )

    def enroll(self, speaker_id: str, embedding: Sequence[float]) -> dict[str, Any]:
        """Progressively update an enrolled speaker centroid using a running mean."""
        if not embedding:
            raise ValueError("embedding must be non-empty")
        profiles = self.load()
        vec = [float(x) for x in embedding]
        existing = profiles.get(speaker_id)
        if existing and len(existing.get("centroid") or []) == len(vec):
            n = int(existing.get("samples") or 1)
            prev = [float(x) for x in existing["centroid"]]
            merged = _normalize([(prev[i] * n + vec[i]) / float(n + 1) for i in range(len(vec))])
            entry = {"centroid": merged, "samples": n + 1, "updated_at": _utc_now()}
        else:
            entry = {"centroid": _normalize(vec), "samples": 1, "updated_at": _utc_now()}
        profiles[speaker_id] = entry
        self.save(profiles)
        return entry


class CallSpeakerTracker:
    """Tracks speaker identity and same-line speaker switches across one call."""

    def __init__(
        self,
        *,
        memory_dir: str | Path | None = None,
        embedder: Embedder | None = None,
        match_threshold: float = DEFAULT_MATCH_THRESHOLD,
        uncertain_threshold: float = DEFAULT_UNCERTAIN_THRESHOLD,
        change_threshold: float = DEFAULT_CHANGE_THRESHOLD,
    ) -> None:
        self.store = SpeakerProfileStore(memory_dir)
        self.embedder: Embedder = embedder or extract_voiceprint
        self.match_threshold = match_threshold
        self.uncertain_threshold = uncertain_threshold
        self.change_threshold = change_threshold
        self._clusters: list[tuple[str, list[float], int]] = []
        self._last_cluster_id: str | None = None

    def _assign_cluster(self, vec: list[float]) -> tuple[str, bool]:
        best_idx = -1
        best_sim = -1.0
        for i, (_, centroid, _) in enumerate(self._clusters):
            sim = cosine_similarity(vec, centroid)
            if sim > best_sim:
                best_sim = sim
                best_idx = i
        if best_idx >= 0 and best_sim >= self.change_threshold:
            cid, centroid, count = self._clusters[best_idx]
            merged = _normalize([(centroid[j] * count + vec[j]) / float(count + 1) for j in range(len(vec))])
            self._clusters[best_idx] = (cid, merged, count + 1)
            changed = self._last_cluster_id is not None and self._last_cluster_id != cid
            self._last_cluster_id = cid
            return cid, changed
        cid = f"speaker_{len(self._clusters) + 1}"
        self._clusters.append((cid, _normalize(vec), 1))
        changed = self._last_cluster_id is not None and self._last_cluster_id != cid
        self._last_cluster_id = cid
        return cid, changed

    def check_utterance(self, mulaw_bytes: bytes) -> SpeakerCheckResult:
        vec = self.embedder(mulaw_bytes)
        ts = _utc_now()
        if not vec:
            return SpeakerCheckResult(
                status="insufficient_audio",
                matched_speaker_id=None,
                similarity=0.0,
                cluster_id=self._last_cluster_id or "speaker_1",
                speaker_changed=False,
                ts=ts,
            )
        cluster_id, changed = self._assign_cluster(vec)
        profiles = self.store.load()
        if not profiles:
            return SpeakerCheckResult(
                status="unenrolled",
                matched_speaker_id=None,
                similarity=0.0,
                cluster_id=cluster_id,
                speaker_changed=changed,
                ts=ts,
            )
        best_id: str | None = None
        best_sim = -1.0
        for sid, entry in profiles.items():
            centroid = entry.get("centroid") or []
            sim = cosine_similarity(vec, centroid)
            if sim > best_sim:
                best_sim = sim
                best_id = sid
        best_sim = round(max(0.0, best_sim), 4)
        if best_sim >= self.match_threshold:
            status = "match"
        elif best_sim >= self.uncertain_threshold:
            status = "uncertain"
        else:
            status = "mismatch"
            best_id = None
        return SpeakerCheckResult(
            status=status,
            matched_speaker_id=best_id,
            similarity=best_sim,
            cluster_id=cluster_id,
            speaker_changed=changed,
            ts=ts,
        )
