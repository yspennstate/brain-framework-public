#!/usr/bin/env python3
"""Summarize the frozen replay matrix, controls, and paired uncertainty.

This script does not tune the scheduler.  It applies the decision rule frozen in
section 11 of ``docs/math/DIFFUSION_PROCESS_SOTA.md`` and reports paired episode-level uncertainty for the
pre-registered central cell (age >= 8 days, 24-hour horizon, K=13).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import statistics
from pathlib import Path

import eval_diffusion_replay as replay

METRICS = ("hit_at_k", "recall_at_k", "mrr")
EPISODE_KEYS = {"hit_at_k": "hit", "recall_at_k": "recall", "mrr": "mrr"}
MATRIX_NAME = re.compile(r"frozen_replay_matrix_age(\d+)_h(\d+)\.json$")
BOOTSTRAP_SEED = 73025
BOOTSTRAP_REPS = 20_000
PERMUTATION_REPS = 50_000


def quantile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("cannot take a quantile of an empty sequence")
    position = (len(ordered) - 1) * probability
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return ordered[low]
    fraction = position - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def paired_uncertainty(
    diffs: list[float],
    bootstrap_reps: int = BOOTSTRAP_REPS,
    permutation_reps: int = PERMUTATION_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> dict:
    if not diffs:
        raise ValueError("paired differences are empty")
    n = len(diffs)
    observed = statistics.fmean(diffs)
    rng = random.Random(seed)
    boot = [
        statistics.fmean(diffs[rng.randrange(n)] for _ in range(n))
        for _ in range(bootstrap_reps)
    ]
    sign_rng = random.Random(seed + 1)
    extreme = 0
    for _ in range(permutation_reps):
        permuted = statistics.fmean(
            value if sign_rng.random() < 0.5 else -value for value in diffs
        )
        if permuted >= observed - 1e-15:
            extreme += 1
    epsilon = 1e-15
    return {
        "episodes": n,
        "mean_delta": observed,
        "median_delta": statistics.median(diffs),
        "positive": sum(value > epsilon for value in diffs),
        "negative": sum(value < -epsilon for value in diffs),
        "ties": sum(abs(value) <= epsilon for value in diffs),
        "paired_bootstrap_95pct": [
            quantile(boot, 0.025),
            quantile(boot, 0.975),
        ],
        "bootstrap_probability_positive": sum(value > 0.0 for value in boot) / len(boot),
        "sign_flip_one_sided_p": (extreme + 1) / (permutation_reps + 1),
        "bootstrap_reps": bootstrap_reps,
        "permutation_reps": permutation_reps,
        "seed": seed,
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_matrix(matrix_dir: Path) -> list[tuple[int, int, Path, dict]]:
    rows = []
    for path in matrix_dir.glob("frozen_replay_matrix_age*_h*.json"):
        match = MATRIX_NAME.match(path.name)
        if not match:
            continue
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        rows.append((int(match.group(1)), int(match.group(2)), path, payload))
    rows.sort(key=lambda row: (row[0], row[1]))
    if len(rows) != 9:
        raise ValueError("expected exactly nine frozen matrix cells, found %d" % len(rows))
    return rows


def summarize_matrix(rows: list[tuple[int, int, Path, dict]]) -> dict:
    relative = {metric: [] for metric in METRICS}
    cells = []
    central = None
    for age, horizon, path, payload in rows:
        rel = payload["candidate_relative_to_old_45d"]
        cells.append(
            {
                "min_age_days": age,
                "horizon_hours": horizon,
                "episodes": payload["episodes"],
                "relative": {metric: rel[metric] for metric in METRICS},
                "sha256": sha256(path),
            }
        )
        for metric in METRICS:
            relative[metric].append(rel[metric])
        if (age, horizon) == (8, 24):
            central = payload
    if central is None:
        raise ValueError("central age8/h24 matrix cell is missing")

    metric_summary = {
        metric: {
            "wins": sum(value > 0.0 for value in values),
            "losses": sum(value < 0.0 for value in values),
            "median_relative": statistics.median(values),
            "min_relative": min(values),
            "max_relative": max(values),
        }
        for metric, values in relative.items()
    }
    age30_no_reversal = all(
        cell["relative"]["mrr"] > 0.0 and cell["relative"]["recall_at_k"] > 0.0
        for cell in cells
        if cell["min_age_days"] == 30
    )
    robust = (
        metric_summary["mrr"]["wins"] >= 7
        and metric_summary["recall_at_k"]["wins"] >= 7
        and all(metric_summary[metric]["median_relative"] > 0.0 for metric in METRICS)
        and age30_no_reversal
    )

    paired = {}
    for metric, episode_key in EPISODE_KEYS.items():
        diffs = [
            checkpoint["two_scale_raw"][episode_key] - checkpoint["old_45d"][episode_key]
            for checkpoint in central["checkpoints"]
        ]
        paired[metric] = paired_uncertainty(diffs)
    return {
        "cells": cells,
        "metrics": metric_summary,
        "age30_no_reversal": age30_no_reversal,
        "frozen_directional_robustness_rule_passed": robust,
        "central_summary": central["summary"],
        "central_candidate_relative_to_old_45d": central[
            "candidate_relative_to_old_45d"
        ],
        "central_paired_uncertainty": paired,
    }


def summarize_controls(payload: dict) -> dict:
    central = payload["central"]["summary"]
    central_delta = {
        metric: central["two_scale_raw"][metric] - central["old_45d"][metric]
        for metric in METRICS
    }
    out = {}
    for label in (
        "central",
        "target_rotation",
        "type_permutation",
        "creation_time_permutation",
    ):
        summary = payload[label]["summary"]
        delta = {
            metric: summary["two_scale_raw"][metric] - summary["old_45d"][metric]
            for metric in METRICS
        }
        out[label] = {
            "episodes": payload[label]["episodes"],
            "old_45d": summary["old_45d"],
            "two_scale_raw": summary["two_scale_raw"],
            "absolute_delta": delta,
            "effect_retention_vs_central": {
                metric: (
                    delta[metric] / central_delta[metric]
                    if abs(central_delta[metric]) > 1e-15 else None
                )
                for metric in METRICS
            },
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix-dir", type=Path, required=True)
    parser.add_argument("--controls", type=Path, required=True)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--corpus-commit", required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()

    matrix = summarize_matrix(load_matrix(args.matrix_dir))
    with args.controls.open(encoding="utf-8") as handle:
        controls_payload = json.load(handle)
    result = {
        "schema": "brain-diffusion-replay-analysis-v1",
        "corpus_commit": args.corpus_commit,
        "trace": {
            "name": args.trace.name,
            "bytes": args.trace.stat().st_size,
            "sha256": sha256(args.trace),
        },
        "matrix": matrix,
        "controls": summarize_controls(controls_payload),
        "interpretation_boundary": (
            "retrospective same-trace evidence; directional robustness and paired "
            "uncertainty do not establish a clean holdout, causality, or drastic improvement"
        ),
    }
    replay.atomic_json(args.json_out, result)
    print(
        "robustness=%s; MRR wins=%d/9 median=%+.2f%%; central paired delta=%+.4f"
        % (
            matrix["frozen_directional_robustness_rule_passed"],
            matrix["metrics"]["mrr"]["wins"],
            100.0 * matrix["metrics"]["mrr"]["median_relative"],
            matrix["central_paired_uncertainty"]["mrr"]["mean_delta"],
        )
    )
    print("wrote %s" % args.json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
