#!/usr/bin/env python3
"""Same-noise stochastic evaluation of the deployed replay selector.

The deterministic replay evaluator ranks by weight, while ``dream.py`` performs
weighted sampling without replacement.  This module evaluates the actual
Plackett-Luce selection distribution.  Candidate and baseline share every
exponential clock, the discrete analogue of comparing diffusion paths under the
same Brownian noise.

This remains a retrospective same-trace check, not an external holdout.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

import analyze_diffusion_replay as analysis
import diffusion_replay as dr
import eval_diffusion_replay as replay

DEFAULT_DRAWS = 512
DEFAULT_SEED = 73117
METRICS = ("hit_at_k", "recall_at_k", "mrr")
BLOCK_LENGTHS = (4, 8)

try:  # keep the Monte Carlo below interactive work on Windows
    import ctypes

    ctypes.windll.kernel32.SetPriorityClass(
        ctypes.windll.kernel32.GetCurrentProcess(), 0x4000
    )
except Exception:
    pass


def exponential_race_order(
    weights: np.ndarray,
    exponential_noise: np.ndarray,
    k: int,
) -> np.ndarray:
    """Return K Plackett-Luce selections per row under shared Exp(1) clocks."""
    weights = np.asarray(weights, dtype=float)
    noise = np.asarray(exponential_noise, dtype=float)
    if noise.ndim != 2 or noise.shape[1] != weights.shape[0]:
        raise ValueError("noise must have shape (draws, len(weights))")
    if np.any(weights <= 0.0) or not np.all(np.isfinite(weights)):
        raise ValueError("all sampling weights must be positive and finite")
    budget = min(max(int(k), 0), weights.shape[0])
    if budget == 0:
        return np.empty((noise.shape[0], 0), dtype=np.int64)
    clocks = noise / weights[None, :]
    selected = np.argpartition(clocks, budget - 1, axis=1)[:, :budget]
    selected_clocks = np.take_along_axis(clocks, selected, axis=1)
    within = np.argsort(selected_clocks, axis=1)
    return np.take_along_axis(selected, within, axis=1)


def selection_metrics(
    weights: np.ndarray,
    exponential_noise: np.ndarray,
    target_mask: np.ndarray,
    target_count: int,
    k: int,
) -> dict[str, np.ndarray]:
    order = exponential_race_order(weights, exponential_noise, k)
    if order.shape[1] == 0:
        zeros = np.zeros(order.shape[0], dtype=float)
        return {metric: zeros.copy() for metric in METRICS}
    selected_targets = np.asarray(target_mask, dtype=bool)[order]
    hits = selected_targets.any(axis=1)
    hit_count = selected_targets.sum(axis=1)
    first = selected_targets.argmax(axis=1)
    return {
        "hit_at_k": hits.astype(float),
        "recall_at_k": hit_count.astype(float) / max(int(target_count), 1),
        "mrr": np.where(hits, 1.0 / (first + 1.0), 0.0),
    }


def circular_block_uncertainty(
    diffs: list[float],
    block_length: int,
    reps: int = 20_000,
    seed: int = DEFAULT_SEED,
) -> dict:
    """Percentile interval for a serially ordered mean using circular blocks.

    The replay episodes overlap in time, so an iid episode bootstrap understates
    uncertainty when neighboring deltas co-move.  Circular blocks preserve local
    order while avoiding a special treatment of the two series endpoints.
    """
    values = np.asarray(diffs, dtype=float)
    if values.ndim != 1 or values.size == 0:
        raise ValueError("paired differences must be a nonempty vector")
    length = min(max(int(block_length), 1), values.size)
    draws = max(int(reps), 1)
    block_count = int(math.ceil(values.size / length))
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, values.size, size=(draws, block_count))
    offsets = np.arange(length, dtype=np.int64)
    indices = (starts[:, :, None] + offsets[None, None, :]) % values.size
    sampled = values[indices.reshape(draws, -1)[:, : values.size]]
    means = sampled.mean(axis=1)
    lag1 = None
    if values.size >= 3 and values[:-1].std() > 0.0 and values[1:].std() > 0.0:
        lag1 = float(np.corrcoef(values[:-1], values[1:])[0, 1])
    return {
        "episodes": int(values.size),
        "block_length_episodes": length,
        "bootstrap_reps": draws,
        "seed": int(seed),
        "mean_delta": float(values.mean()),
        "paired_block_bootstrap_95pct": [
            float(np.quantile(means, 0.025)),
            float(np.quantile(means, 0.975)),
        ],
        "bootstrap_probability_positive": float((means > 0.0).mean()),
        "lag1_correlation": lag1,
    }


def build_sampling_episodes(
    memories: dict[str, dict],
    events: list[tuple[float, str]],
    step_hours: int,
    horizon_hours: int,
    min_age_days: float,
) -> list[dict]:
    if not events:
        raise ValueError("no retrieval events join the supplied memory history")
    start = events[0][0] + 48 * 3600.0
    end = events[-1][0] - horizon_hours * 3600.0
    step = step_hours * 3600.0
    horizon = horizon_hours * 3600.0
    episodes = []
    cutoff = start
    while cutoff <= end:
        recent_slugs = {
            slug for epoch, slug in events
            if cutoff - 48 * 3600.0 <= epoch < cutoff
        }
        targets = {
            slug for epoch, slug in events
            if cutoff <= epoch < cutoff + horizon
            and memories[slug]["created"] <= cutoff
            and (cutoff - memories[slug]["created"]) / dr.DAY >= min_age_days
        }
        if not targets:
            cutoff += step
            continue
        concern = (
            frozenset().union(*(memories[slug]["tokens"] for slug in recent_slugs))
            if recent_slugs else frozenset()
        )
        candidates = sorted(
            (
                dr.ReplayCandidate(
                    name=slug,
                    age_days=max(0.0, (cutoff - row["created"]) / dr.DAY),
                    memory_type=row["type"],
                    tokens=row["tokens"],
                )
                for slug, row in memories.items()
                if row["created"] <= cutoff
                and (cutoff - row["created"]) / dr.DAY >= min_age_days
                and row["type"] != "transient"
            ),
            key=lambda candidate: candidate.name,
        )
        scored, _diag = dr.score_candidates(candidates, concern)
        raw_by_name = {row.candidate.name: row.raw_weight for row in scored}
        candidate_weights = np.asarray(
            [raw_by_name[candidate.name] for candidate in candidates], dtype=float
        )
        old_weights = np.asarray(
            [
                (
                    math.exp(-max(candidate.age_days or 0.0, 0.0) / 45.0)
                    + replay.OLD_TYPE.get(candidate.memory_type, 0.12)
                )
                * (1.0 + math.log1p(len(candidate.tokens & concern)))
                for candidate in candidates
            ],
            dtype=float,
        )
        episodes.append(
            {
                "cutoff": cutoff,
                "names": [candidate.name for candidate in candidates],
                "targets": targets,
                "target_mask": np.asarray(
                    [candidate.name in targets for candidate in candidates], dtype=bool
                ),
                "old_weights": old_weights,
                "candidate_weights": candidate_weights,
            }
        )
        cutoff += step
    return episodes


def simulate(
    episodes: list[dict],
    draws: int = DEFAULT_DRAWS,
    seed: int = DEFAULT_SEED,
    k: int = 13,
) -> dict:
    if not episodes:
        raise ValueError("sampling episode list is empty")
    rng = np.random.default_rng(seed)
    totals = {
        arm: defaultdict(float) for arm in ("old_45d", "two_scale_raw")
    }
    paired_episode_deltas = {metric: [] for metric in METRICS}
    draw_comparison = {
        metric: {"candidate_better": 0, "old_better": 0, "tie": 0}
        for metric in METRICS
    }
    episode_rows = []
    for episode_index, episode in enumerate(episodes):
        noise = rng.exponential(
            scale=1.0, size=(int(draws), len(episode["names"]))
        )
        old = selection_metrics(
            episode["old_weights"],
            noise,
            episode["target_mask"],
            len(episode["targets"]),
            k,
        )
        candidate = selection_metrics(
            episode["candidate_weights"],
            noise,
            episode["target_mask"],
            len(episode["targets"]),
            k,
        )
        row = {
            "episode_index": episode_index,
            "cutoff": episode["cutoff"],
            "candidates": len(episode["names"]),
            "targets": len(episode["targets"]),
            "old_45d": {},
            "two_scale_raw": {},
        }
        for metric in METRICS:
            old_mean = float(old[metric].mean())
            candidate_mean = float(candidate[metric].mean())
            totals["old_45d"][metric] += old_mean
            totals["two_scale_raw"][metric] += candidate_mean
            paired_episode_deltas[metric].append(candidate_mean - old_mean)
            row["old_45d"][metric] = old_mean
            row["two_scale_raw"][metric] = candidate_mean
            diff = candidate[metric] - old[metric]
            draw_comparison[metric]["candidate_better"] += int((diff > 1e-15).sum())
            draw_comparison[metric]["old_better"] += int((diff < -1e-15).sum())
            draw_comparison[metric]["tie"] += int((np.abs(diff) <= 1e-15).sum())
        episode_rows.append(row)

    n = len(episodes)
    summary = {
        arm: {metric: totals[arm][metric] / n for metric in METRICS}
        for arm in ("old_45d", "two_scale_raw")
    }
    delta = {
        metric: summary["two_scale_raw"][metric] - summary["old_45d"][metric]
        for metric in METRICS
    }
    relative = {
        metric: (
            summary["two_scale_raw"][metric] / summary["old_45d"][metric] - 1.0
            if summary["old_45d"][metric] else None
        )
        for metric in METRICS
    }
    paired = {
        metric: analysis.paired_uncertainty(
            values,
            bootstrap_reps=20_000,
            permutation_reps=50_000,
            seed=seed + 100 + i,
        )
        for i, (metric, values) in enumerate(paired_episode_deltas.items())
    }
    serial = {
        metric: {
            "posthoc_circular_block_%d" % block_length:
                circular_block_uncertainty(
                    values,
                    block_length=block_length,
                    seed=seed + 200 + 10 * i + block_length,
                )
            for block_length in BLOCK_LENGTHS
        }
        for i, (metric, values) in enumerate(paired_episode_deltas.items())
    }
    passed = (
        all(delta[metric] > 0.0 for metric in METRICS)
        and paired["recall_at_k"]["paired_bootstrap_95pct"][0] >= -0.002
    )
    return {
        "schema": "brain-diffusion-same-noise-sampling-v1",
        "limitations": [
            "retrospective same-trace check; temporal constants were calibrated on this trace",
            "historical consciousness tier and exact legacy dream pool are unavailable",
            "old_45d is the old temporal weighting arm, not byte-exact legacy dream jitter",
            "12-hour checkpoints overlap 24-hour target windows; iid episode intervals are descriptive only",
        ],
        "episodes": n,
        "draws_per_episode": int(draws),
        "seed": int(seed),
        "k": int(k),
        "summary": summary,
        "candidate_minus_old_45d": delta,
        "candidate_relative_to_old_45d": relative,
        "paired_episode_uncertainty": paired,
        "serial_dependence_sensitivity": serial,
        "same_noise_draw_comparison": draw_comparison,
        "implementation_check_passed": passed,
        "episodes_detail": episode_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-dir", type=Path, default=replay.MEM_DEFAULT)
    parser.add_argument("--trace", type=Path, default=replay.TRACE_DEFAULT)
    parser.add_argument(
        "--unknown-age-policy",
        choices=("mtime", "exclude", "always_persistent"),
        default="mtime",
        help="explicit sensitivity for memories lacking a parseable birth date",
    )
    parser.add_argument("--step-hours", type=int, default=12)
    parser.add_argument("--horizon-hours", type=int, default=24)
    parser.add_argument("--min-age-days", type=float, default=8.0)
    parser.add_argument("-k", type=int, default=13)
    parser.add_argument("--draws", type=int, default=DEFAULT_DRAWS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    memories = replay.load_memories(args.memory_dir, args.unknown_age_policy)
    events = replay.load_events(args.trace, memories)
    episodes = build_sampling_episodes(
        memories, events, args.step_hours, args.horizon_hours, args.min_age_days
    )
    result = simulate(episodes, args.draws, args.seed, args.k)
    replay.atomic_json(args.json_out, result)
    print(
        "same-noise sampling: %d episodes x %d draws; implementation_check=%s"
        % (result["episodes"], result["draws_per_episode"],
           result["implementation_check_passed"])
    )
    for metric in METRICS:
        block = result["serial_dependence_sensitivity"][metric][
            "posthoc_circular_block_4"
        ]["paired_block_bootstrap_95pct"]
        print(
            "  %-11s old %.5f  candidate %.5f  delta %+.5f  iid95 [%+.5f,%+.5f]"
            "  block4-95 [%+.5f,%+.5f]"
            % (
                metric,
                result["summary"]["old_45d"][metric],
                result["summary"]["two_scale_raw"][metric],
                result["candidate_minus_old_45d"][metric],
                result["paired_episode_uncertainty"][metric][
                    "paired_bootstrap_95pct"
                ][0],
                result["paired_episode_uncertainty"][metric][
                    "paired_bootstrap_95pct"
                ][1],
                block[0],
                block[1],
            )
        )
    print(
        "LIMIT: block intervals are post-hoc serial-dependence sensitivities; "
        "same-trace evidence is not a causal or drastic-improvement claim."
    )
    print("wrote %s" % args.json_out)
    return 0 if result["implementation_check_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
