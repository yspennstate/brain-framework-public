#!/usr/bin/env python3
"""Frozen negative controls for the retrospective diffusion-replay evaluator.

The central evaluation is intentionally repeated here from the same pure ranking
functions used by ``eval_diffusion_replay``.  Three controls were registered before
execution in ``research/brain_diffusion_sota_20260723/ABLATION_PROTOCOL.md``:

* rotate future target identities by five eligible episodes;
* permute memory-type labels with seed 73023;
* permute memory creation times with seed 73024.

These controls diagnose temporal/type leakage inside the same historical trace.
They are not an external holdout and cannot establish causal or drastic improvement.
"""
from __future__ import annotations

import argparse
import random
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Mapping

import diffusion_replay as dr
import eval_diffusion_replay as replay

ARMS = ("legacy_overlap", "old_45d", "two_scale_raw", "two_scale_bal")
TYPE_SEED = 73023
CREATED_SEED = 73024
TARGET_SHIFT = 5


def permute_field(
    memories: Mapping[str, Mapping],
    field: str,
    seed: int,
) -> dict[str, dict]:
    """Return a copy with one field permuted over a stable slug ordering."""
    names = sorted(memories)
    values = [memories[name][field] for name in names]
    random.Random(seed).shuffle(values)
    out = {name: dict(memories[name]) for name in names}
    for name, value in zip(names, values):
        out[name][field] = value
    return out


def build_episodes(
    memories: dict[str, dict],
    events: list[tuple[float, str]],
    step_hours: int,
    horizon_hours: int,
    min_age_days: float,
) -> list[dict]:
    """Build target sets and fixed arm rankings at rolling checkpoints."""
    if not events:
        raise ValueError("no retrieval events join the supplied memory history")
    start = events[0][0] + 48 * 3600.0
    end = events[-1][0] - horizon_hours * 3600.0
    step = step_hours * 3600.0
    horizon = horizon_hours * 3600.0
    episodes: list[dict] = []
    cutoff = start
    while cutoff <= end:
        recent_slugs = {
            slug for epoch, slug in events
            if cutoff - 48 * 3600.0 <= epoch < cutoff
        }
        targets = frozenset(
            slug for epoch, slug in events
            if cutoff <= epoch < cutoff + horizon
            and memories[slug]["created"] <= cutoff
            and (cutoff - memories[slug]["created"]) / dr.DAY >= min_age_days
        )
        if not targets:
            cutoff += step
            continue
        concern = (
            frozenset().union(*(memories[slug]["tokens"] for slug in recent_slugs))
            if recent_slugs else frozenset()
        )
        candidates = [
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
        ]
        episodes.append(
            {
                "cutoff": cutoff,
                "targets": targets,
                "rankings": replay.arm_rankings(candidates, concern),
                "candidates": len(candidates),
            }
        )
        cutoff += step
    return episodes


def rotate_targets(episodes: list[dict], shift: int = TARGET_SHIFT) -> list[frozenset[str]]:
    """Rotate target identity backward by ``shift`` episodes, cyclically."""
    if not episodes:
        return []
    shift %= len(episodes)
    return [episodes[(i - shift) % len(episodes)]["targets"] for i in range(len(episodes))]


def summarize(
    episodes: list[dict],
    k: int,
    replacement_targets: Iterable[frozenset[str]] | None = None,
) -> dict:
    targets = (
        list(replacement_targets)
        if replacement_targets is not None
        else [episode["targets"] for episode in episodes]
    )
    if len(targets) != len(episodes):
        raise ValueError("replacement target count does not match episode count")
    totals = {arm: defaultdict(float) for arm in ARMS}
    for episode, target_set in zip(episodes, targets):
        for arm in ARMS:
            metric = replay.rank_metrics(episode["rankings"][arm], set(target_set), k)
            for key, value in metric.items():
                totals[arm][key] += float(value)
    count = len(episodes)
    summary = {
        arm: {
            "hit_at_k": totals[arm]["hit"] / max(count, 1),
            "recall_at_k": totals[arm]["recall"] / max(count, 1),
            "mrr": totals[arm]["mrr"] / max(count, 1),
        }
        for arm in ARMS
    }
    baseline = summary["old_45d"]
    candidate = summary["two_scale_raw"]
    relative = {
        key: (candidate[key] / baseline[key] - 1.0) if baseline[key] else None
        for key in ("hit_at_k", "recall_at_k", "mrr")
    }
    return {
        "episodes": count,
        "summary": summary,
        "candidate_relative_to_old_45d": relative,
    }


def run_controls(
    memories: dict[str, dict],
    events: list[tuple[float, str]],
    step_hours: int = 12,
    horizon_hours: int = 24,
    min_age_days: float = 8.0,
    k: int = 13,
) -> dict:
    central_episodes = build_episodes(
        memories, events, step_hours, horizon_hours, min_age_days
    )
    central = summarize(central_episodes, k)
    target_rotation = summarize(
        central_episodes, k, rotate_targets(central_episodes, TARGET_SHIFT)
    )

    type_memories = permute_field(memories, "type", TYPE_SEED)
    type_episodes = build_episodes(
        type_memories, events, step_hours, horizon_hours, min_age_days
    )
    type_permutation = summarize(type_episodes, k)

    created_memories = permute_field(memories, "created", CREATED_SEED)
    created_events = [
        (epoch, slug) for epoch, slug in events
        if epoch >= created_memories[slug]["created"]
    ]
    created_episodes = build_episodes(
        created_memories, created_events, step_hours, horizon_hours, min_age_days
    )
    creation_permutation = summarize(created_episodes, k)

    return {
        "schema": "brain-diffusion-replay-controls-v1",
        "limitations": [
            "negative controls inside the calibration trace, not external holdout",
            "creation-time permutation makes deliberately impossible counterfactual histories",
            "target rotation preserves rankings but not candidate eligibility for wrapped targets",
        ],
        "parameters": {
            "step_hours": step_hours,
            "horizon_hours": horizon_hours,
            "min_age_days": min_age_days,
            "k": k,
            "target_shift": TARGET_SHIFT,
            "type_seed": TYPE_SEED,
            "creation_seed": CREATED_SEED,
        },
        "source_events": len(events),
        "creation_control_events": len(created_events),
        "central": central,
        "target_rotation": target_rotation,
        "type_permutation": type_permutation,
        "creation_time_permutation": creation_permutation,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-dir", type=Path, default=replay.MEM_DEFAULT)
    parser.add_argument("--trace", type=Path, default=replay.TRACE_DEFAULT)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    memories = replay.load_memories(args.memory_dir)
    events = replay.load_events(args.trace, memories)
    result = run_controls(memories, events)
    for label in (
        "central",
        "target_rotation",
        "type_permutation",
        "creation_time_permutation",
    ):
        rel = result[label]["candidate_relative_to_old_45d"]
        print(
            "%-27s episodes=%2d  hit=%+7s  recall=%+7s  MRR=%+7s"
            % (
                label,
                result[label]["episodes"],
                "n/a" if rel["hit_at_k"] is None else "%.1f%%" % (100 * rel["hit_at_k"]),
                "n/a" if rel["recall_at_k"] is None else "%.1f%%" % (100 * rel["recall_at_k"]),
                "n/a" if rel["mrr"] is None else "%.1f%%" % (100 * rel["mrr"]),
            )
        )
    print("LIMIT: same-trace diagnostics; no causal or drastic-improvement claim.")
    if args.json_out:
        replay.atomic_json(args.json_out, result)
        print("wrote %s" % args.json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
