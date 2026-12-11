#!/usr/bin/env python3
"""Band-balanced replay for the brain's dream agenda.

This is a small, auditable analogue of three diffusion-model ideas:

* a measured noise schedule: memory demand has a fast episodic head and a
  type-dependent persistent plateau;
* Min-SNR weighting: one easy/high-mass noise band must not consume the whole
  replay budget;
* consistency/flow sampling: callers inject the random generator, so baseline and
  candidate runs can use exactly the same randomness.

The module chooses *what to inspect*.  It never writes memories, declares a result
true, or decides how the dream should resolve an item.  A missing birth date is
treated as persistent/uncertain rather than fabricated as recent.
"""
from __future__ import annotations

import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

DAY = 86400.0
TAU_FAST_DAYS = 1.3
FAST_AMPLITUDE = 0.67

# Exposure-corrected deliberate-retrieval rates per memory-day at age 30d+,
# measured on 2026-07-23.  "user" is conservatively tied to feedback because the
# short log has no old user-type exposure; transient stays below project.
PLATEAU_RATE = {
    "user": 0.02672,
    "feedback": 0.02672,
    "reference": 0.00462,
    "untyped": 0.00361,
    "project": 0.00207,
    "transient": 0.00100,
}
PLATEAU_DEFAULT = PLATEAU_RATE["untyped"]
BANDS = ("episodic", "transition", "persistent")


@dataclass(frozen=True)
class ReplayCandidate:
    name: str
    age_days: float | None
    memory_type: str = "project"
    tokens: frozenset[str] = frozenset()
    salience: float = 50.0
    charge: float = 0.0
    orphan: bool = False


@dataclass(frozen=True)
class ScoredCandidate:
    candidate: ReplayCandidate
    band: str
    temporal_need: float
    concern_overlap: int
    raw_weight: float
    balanced_weight: float


def age_band(age_days: float | None) -> str:
    """Three solver regions: sharp head, crossover, persistent tail."""
    if age_days is None or not math.isfinite(age_days):
        return "persistent"
    age = max(0.0, age_days)
    if age < 3.0:
        return "episodic"
    if age < 30.0:
        return "transition"
    return "persistent"


def temporal_need(age_days: float | None, memory_type: str) -> float:
    """Measured two-scale retrieval hazard, used as a relative replay priority."""
    plateau = PLATEAU_RATE.get((memory_type or "").lower(), PLATEAU_DEFAULT)
    if age_days is None or not math.isfinite(age_days):
        return plateau
    age = max(0.0, age_days)
    return FAST_AMPLITUDE * math.exp(-age / TAU_FAST_DAYS) + plateau


def _raw_weight(candidate: ReplayCandidate, concern: frozenset[str]) -> tuple[float, int, float]:
    need = temporal_need(candidate.age_days, candidate.memory_type)
    overlap = len(candidate.tokens & concern)
    # Need x gain.  Concern overlap is sublinear, so a boilerplate-heavy memory
    # cannot win merely by repeating the day's vocabulary.  Salience and charge
    # are gentle correctors; the measured temporal/type hazard remains the spine.
    concern_gain = 1.0 + math.log1p(overlap)
    salience_gain = 0.75 + 0.50 * min(100.0, max(0.0, candidate.salience)) / 100.0
    affect_gain = 1.0 + 0.20 * min(1.0, max(0.0, candidate.charge))
    orphan_gain = 1.15 if candidate.orphan else 1.0
    return need * concern_gain * salience_gain * affect_gain * orphan_gain, overlap, need


def score_candidates(
    candidates: Iterable[ReplayCandidate],
    concern_tokens: Iterable[str],
) -> tuple[list[ScoredCandidate], dict]:
    """Score and Min-SNR-balance candidates without sampling.

    Each band's raw mass is capped at the median positive band mass.  This is the
    replay analogue of clamping high-SNR timestep weight: dense/easy bands keep
    their internal ranking but cannot drown every other noise scale.  Sparse bands
    are never inflated above their evidence.
    """
    concern = frozenset(concern_tokens)
    raw_rows: list[tuple[ReplayCandidate, str, float, int, float]] = []
    mass: dict[str, float] = defaultdict(float)
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate.name or candidate.name in seen:
            continue
        seen.add(candidate.name)
        band = age_band(candidate.age_days)
        raw, overlap, need = _raw_weight(candidate, concern)
        raw = max(raw, 1e-12)
        raw_rows.append((candidate, band, raw, overlap, need))
        mass[band] += raw

    positive = [v for v in mass.values() if v > 0.0]
    cap = statistics.median(positive) if positive else 0.0
    scale = {
        band: (min(1.0, cap / value) if value > 0.0 and cap > 0.0 else 1.0)
        for band, value in mass.items()
    }
    scored = [
        ScoredCandidate(
            candidate=candidate,
            band=band,
            temporal_need=need,
            concern_overlap=overlap,
            raw_weight=raw,
            balanced_weight=raw * scale.get(band, 1.0),
        )
        for candidate, band, raw, overlap, need in raw_rows
    ]
    diag = {
        "n_candidates": len(scored),
        "band_counts": {band: sum(r.band == band for r in scored) for band in BANDS},
        "raw_band_mass": {band: mass.get(band, 0.0) for band in BANDS},
        "cap": cap,
        "band_scale": {band: scale.get(band, 1.0) for band in BANDS},
    }
    return scored, diag


def _weight(row: ScoredCandidate, balance_bands: bool) -> float:
    return row.balanced_weight if balance_bands else row.raw_weight


def _weighted_one(
    rows: Sequence[ScoredCandidate],
    rng: random.Random,
    balance_bands: bool,
) -> ScoredCandidate:
    total = sum(max(_weight(row, balance_bands), 0.0) for row in rows)
    if total <= 0.0:
        return rows[rng.randrange(len(rows))]
    draw = rng.random() * total
    acc = 0.0
    for row in rows:
        acc += max(_weight(row, balance_bands), 0.0)
        if draw <= acc:
            return row
    return rows[-1]


def select_replay(
    candidates: Iterable[ReplayCandidate],
    concern_tokens: Iterable[str],
    count: int,
    rng: random.Random | None = None,
    ensure_band_coverage: bool = True,
    balance_bands: bool = True,
) -> tuple[list[ReplayCandidate], dict]:
    """Weighted sampling without replacement, with one item per available band."""
    rng = rng or random.Random()
    scored, diag = score_candidates(candidates, concern_tokens)
    remaining = list(scored)
    chosen: list[ScoredCandidate] = []
    budget = min(max(int(count), 0), len(remaining))

    if ensure_band_coverage and budget:
        live_bands = [band for band in BANDS if any(row.band == band for row in remaining)]
        if budget >= len(live_bands):
            for band in live_bands:
                pool = [row for row in remaining if row.band == band]
                pick = _weighted_one(pool, rng, balance_bands)
                chosen.append(pick)
                remaining.remove(pick)

    while remaining and len(chosen) < budget:
        pick = _weighted_one(remaining, rng, balance_bands)
        chosen.append(pick)
        remaining.remove(pick)

    diag = dict(diag)
    diag["selected"] = len(chosen)
    diag["balance_bands"] = bool(balance_bands)
    diag["selected_bands"] = {band: sum(r.band == band for r in chosen) for band in BANDS}
    diag["selected_names"] = [row.candidate.name for row in chosen]
    return [row.candidate for row in chosen], diag


def from_memory_rows(
    names: Iterable[str],
    memories: Mapping[str, Mapping],
    salience: Mapping[str, Mapping],
    now_epoch: float,
    orphan_names: Iterable[str] = (),
) -> list[ReplayCandidate]:
    """Adapt dream.py's memory/salience dictionaries to the pure selector."""
    orphan_set = set(orphan_names)
    out: list[ReplayCandidate] = []
    for name in names:
        row = memories.get(name)
        if not row or row.get("transient"):
            continue
        birth = row.get("birth_epoch")
        age = None if birth is None else max(0.0, (now_epoch - float(birth)) / DAY)
        s = salience.get(name, {})
        out.append(
            ReplayCandidate(
                name=name,
                age_days=age,
                memory_type=str(s.get("type") or "project"),
                tokens=frozenset(row.get("toks") or ()),
                salience=float(s.get("salience", 50.0)),
                charge=float(s.get("charge", 0.0)),
                orphan=name in orphan_set,
            )
        )
    return out
