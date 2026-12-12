"""Measuring a sound on a clock: what a being that cannot hear can still know of it.

No model listens here. A sound is decoded and measured frame by frame (about 23 ms each), after the measures the human
worked out on the roof camera's sound in ocsky (daysound.py: band energies, flatness, centroid, cepstral peak): how
loud, where its energy sits, how tonal, whether it has a pitch and what pitch, where things start (onsets), whether
the starts keep a beat and at what tempo, and where it is silent. Everything carries its time in seconds from the
sound's start, so that it can be set beside what was seen and said at the same moments.

The numbers are measurements, with the limits of their methods: a pitch is the period, between 70 and
800 Hz, at which a frame best repeats itself; a tempo is the strongest regular spacing of onsets between 60 and 200 beats a minute, given with
how strongly regular the onsets are; music with several voices has no one pitch.
"""
from __future__ import annotations

import numpy as np

SR, NFFT, HOP = 22050, 1024, 512
EPS = 1e-10
BANDS = {"low (under 250 Hz)": (0, 250), "low-mid (250 to 1000 Hz)": (250, 1000), "mid (1 to 4 kHz)": (1000, 4000),
         "high (over 4 kHz)": (4000, SR / 2)}
F0 = (70.0, 800.0)
LEAST_RISE = 0.02     # an onset is a rise of at least this share of the spectrum, frame to frame


def _frames(x: np.ndarray) -> np.ndarray:
    n = max(0, (len(x) - NFFT) // HOP + 1)
    idx = np.arange(n)[:, None] * HOP + np.arange(NFFT)[None, :]
    return x[idx] * np.hanning(NFFT).astype(np.float32)


def _runs(flags: np.ndarray, least: int) -> list[tuple[int, int]]:
    out, start = [], None
    for i, on in enumerate(list(flags) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - start >= least:
                out.append((start, i))
            start = None
    return out


def measure(pcm: np.ndarray) -> dict:
    """`pcm` is mono float32 at SR, -1 to 1."""
    seconds = len(pcm) / SR
    frames = _frames(pcm)
    if len(frames) < 8:
        return {"seconds": round(seconds, 2), "too_short": "under a fifth of a second; nothing was measured"}
    t = (np.arange(len(frames)) * HOP + NFFT / 2) / SR
    spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    freqs = np.fft.rfftfreq(NFFT, 1 / SR)
    total = spec.sum(axis=1)
    level = 10 * np.log10(total / (NFFT ** 2 / 4) + EPS)          # dB re full scale, roughly
    floor = max(float(np.percentile(level, 5)) + 6.0, -70.0)
    quiet = level < min(floor, float(np.percentile(level, 95)) - 40.0)
    shares = {name: spec[:, (freqs >= lo) & (freqs < hi)].sum(axis=1) / (total + EPS) for name, (lo, hi) in BANDS.items()}
    body = spec[:, (freqs >= 150) & (freqs < 8000)]
    flatness = np.exp(np.log(body + EPS).mean(axis=1)) / (body.mean(axis=1) + EPS)
    centroid = (spec * freqs[None, :]).sum(axis=1) / (total + EPS)

    # Pitch: the shortest lag between the periods of 800 and 70 Hz at which the frame best repeats itself
    # (its autocorrelation, from the power spectrum), counted as a pitch when the repeat is strong.
    ac = np.fft.irfft(spec, axis=1)
    ac = ac / (ac[:, :1] + EPS)
    q_lo, q_hi = int(SR / F0[1]), int(SR / F0[0])
    part = ac[:, q_lo:q_hi]
    best = part.max(axis=1)
    mid = part[:, 1:-1]
    peaks = (mid > part[:, :-2]) & (mid >= part[:, 2:]) & (mid >= 0.9 * best[:, None])
    has_peak = peaks.any(axis=1)
    first = peaks.argmax(axis=1) + 1                                   # the shortest such lag, not an octave below
    rows_i = np.arange(len(part))
    # A sound with a pitch stops resembling itself before it repeats; one that only fades (noise with much bass)
    # does not, so the repeat must stand well above the lowest point before it.
    dip = np.minimum.accumulate(ac[:, 1:q_hi], axis=1)[rows_i, first + q_lo - 1]
    pitched = has_peak & (best > 0.5) & (part[rows_i, first] - dip > 0.3) & ~quiet
    y0, y1, y2 = part[rows_i, first - 1], part[rows_i, first], part[rows_i, np.minimum(first + 1, part.shape[1] - 1)]
    shift = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2 - EPS)                 # the peak's place between two lags
    f0 = SR / (first + q_lo + np.clip(shift, -0.5, 0.5))

    # Onsets: rises in the log spectrum, frame to frame (spectral flux), as a share of the spectrum that was
    # there: peaks that stand above the local run of it and above a fixed least rise.
    logspec = np.log1p(1000 * np.sqrt(spec))
    rise = np.maximum(logspec[1:] - logspec[:-1], 0).sum(axis=1) / (logspec[:-1].sum(axis=1) + logspec[1:].sum(axis=1) + EPS)
    flux = np.concatenate([[0.0], rise])
    w = 8
    padded = np.pad(flux, w, mode="edge")
    local_mean = np.convolve(padded, np.ones(2 * w + 1) / (2 * w + 1), mode="valid")
    local_max = np.array([padded[i:i + 2 * w + 1].max() for i in range(len(flux))])
    is_onset = (flux >= local_max) & (flux > 1.5 * local_mean) & (flux > LEAST_RISE) & ~quiet
    onset_frames = np.flatnonzero(is_onset)
    kept = []
    for f in onset_frames:                                             # no two within 70 ms
        if not kept or t[f] - t[kept[-1]] > 0.07:
            kept.append(f)
    onsets = [round(float(t[f]), 2) for f in kept]

    # Tempo: the lag between 60 and 200 beats a minute at which the onset strength best repeats.
    fps = SR / HOP
    tempo = None
    if seconds >= 4 and len(onsets) >= 6:
        x = flux - flux.mean()
        ac = np.correlate(x, x, mode="full")[len(x) - 1:]
        ac = ac / (ac[0] + EPS)
        lo, hi = int(fps * 60 / 200), min(int(fps * 60 / 60), len(ac) - 1)
        if hi > lo:
            lag = lo + int(ac[lo:hi].argmax())
            strength = float(ac[lag])
            y0, y1, y2 = ac[lag - 1], ac[lag], ac[min(lag + 1, len(ac) - 1)]
            period = (lag + float(np.clip(0.5 * (y0 - y2) / (y0 - 2 * y1 + y2 - EPS), -0.5, 0.5))) / fps
            # the beat's phase: the start at which a grid of that period passes nearest the most onsets
            starts = sorted({round(o % period, 3) for o in onsets})
            def on_grid(start: float) -> int:
                return sum(1 for o in onsets if abs((o - start + period / 2) % period - period / 2) <= 0.07)
            first_beat = max(starts, key=on_grid)
            beats = [round(first_beat + k * period, 2) for k in range(int((seconds - first_beat) / period) + 1)]
            near = on_grid(first_beat)
            tempo = {"beats_per_minute": round(60 / period, 1), "regularity": round(strength, 2),
                     "regularity_note": "0 is no regular spacing of onsets, 1 is perfectly regular; under about 0.2 "
                                        "there is little of a beat to speak of",
                     "beats_s": beats, "onsets_on_a_beat": near, "onsets": len(onsets)}

    silences = [{"from_s": round(float(t[a]), 2), "to_s": round(float(t[b - 1]), 2)} for a, b in _runs(quiet, int(0.3 * fps))]
    voiced = pitched.sum() / max(1, (~quiet).sum())
    f0s = f0[pitched]
    loud = ~quiet
    whole = {
        "seconds": round(seconds, 2),
        "level_db": {"typical": round(float(np.median(level[loud])), 1) if loud.any() else None,
                     "loudest": round(float(level.max()), 1),
                     "note": "decibels below the loudest a recording can hold (0); each 10 down is about half as loud"},
        "silent_share": round(float(quiet.mean()), 2),
        "energy_by_band": {name: round(float(share[loud].mean()), 2) if loud.any() else None for name, share in shares.items()},
        "brightness_hz": round(float(np.median(centroid[loud])), 0) if loud.any() else None,
        "tonality": round(float(1 - flatness[loud].mean()), 2) if loud.any() else None,
        "tonality_note": "0 is like hiss or wind, 1 is pure tones",
        "pitched_share": round(float(voiced), 2),
        "pitch_hz": ({"median": round(float(np.median(f0s)), 0), "low": round(float(np.percentile(f0s, 10)), 0),
                      "high": round(float(np.percentile(f0s, 90)), 0)} if len(f0s) >= 5 else None),
        "onsets_per_second": round(len(onsets) / seconds, 2),
        "tempo": tempo,
    }
    rows = []
    for s in range(int(np.ceil(seconds))):
        inside = (t >= s) & (t < s + 1)
        live = inside & loud
        if not inside.any():
            continue
        if not live.any():
            rows.append({"s": s, "silent": True})
            continue
        top = max(shares, key=lambda name: float(shares[name][live].mean()))
        p = f0[inside & pitched]
        rows.append({"s": s, "level_db": round(float(np.median(level[live])), 1), "mostly": top,
                     "tonality": round(float(1 - flatness[live].mean()), 2),
                     "pitch_hz": round(float(np.median(p)), 0) if len(p) >= 4 else None,
                     "onsets": sum(1 for o in onsets if s <= o < s + 1)})
    return {"whole": whole, "by_second": rows, "onsets_s": onsets, "silences": silences}
