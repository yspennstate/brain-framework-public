#!/usr/bin/env python3
"""Retrospective mechanism check for the two-scale replay scheduler.

At rolling historical checkpoints, rank memories available at that time and ask
whether the ranking anticipates the distinct memories deliberately recalled in the
next 24 hours.  Inputs are the real retrieval trace and real memory metadata.

This is deliberately *not* called a clean holdout: the 1.3-day and plateau constants
were estimated from the same 26-day trace, and the historical consciousness tier is
not reconstructible.  The live legacy arm is therefore represented by its stated
priority (concern-token overlap with jitter averaged out), not a bit-for-bit agenda
replay.  The result can support or refute the mechanism, but cannot by itself satisfy
the pre-registered "drastic improvement" gate.

Arms:
  legacy_overlap  expected legacy concern-overlap ordering;
  old_45d         old single-scale temporal kernel + the same concern gain;
  two_scale_raw   measured two-scale hazard + the same concern gain;
  two_scale_bal   Min-SNR-style band-mass cap, retained as a measured ablation.

The proposed selector is ``two_scale_raw``.  The band cap was a frozen hypothesis,
but the age>=8d mechanism run showed it was dominated by the raw schedule on all
three ranking metrics, so it is not promoted.

Read-only unless --json-out is supplied.  JSON output is atomically replaced.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import diffusion_replay as dr

HOME = Path.home()


def _memory_dir_default() -> Path:
    """The memory folder the brain itself reads: $BRAIN_MEM_DIR, else spread_recall's."""
    env = os.environ.get("BRAIN_MEM_DIR", "").strip()
    if env:
        return Path(env)
    try:
        import spread_recall
        return Path(spread_recall.MEM)
    except Exception:
        return HOME / ".claude" / "memory"


MEM_DEFAULT = _memory_dir_default()
TRACE_DEFAULT = HOME / ".claude" / "dreaming" / "retrievals.tsv"
WORD = re.compile(r"[a-z][a-z0-9_]{2,}", re.I)
FM_DESC = re.compile(r"^description:\s*(.+)$", re.M)
FM_CREATED = re.compile(r"^created:\s*(\d{4}-\d{2}-\d{2})", re.M)
FM_TYPE = re.compile(r"^[ \t]*type:[ \t]*(\w+)", re.M)
SLUG_DATE = re.compile(r"_(20\d{2})_(\d{2})_(\d{2})(?:_|$)")
SLUG_DATE_COMPACT = re.compile(r"_(20\d{2})(\d{2})(\d{2})(?:_|$)")
STOP = frozenset(
    "the a an and or of to in for on with is are was were be this that it its as at by "
    "from into over per not no new one two use used using via etc when then than but our "
    "we you your all any each more most some such only same now".split()
)
OLD_TYPE = {"user": 0.90, "feedback": 0.90, "reference": 0.40,
            "project": 0.12, "transient": 0.03}


def parse_day(value: str) -> float | None:
    try:
        return time.mktime(time.strptime(value, "%Y-%m-%d"))
    except (ValueError, TypeError):
        return None


def memory_type(name: str, text: str) -> str:
    match = FM_TYPE.search(text[:4000])
    if match:
        return match.group(1).lower()
    low = name.lower()
    for prefix, kind in (("feedback_", "feedback"), ("user_", "user"),
                         ("reference_", "reference"), ("transient_", "transient"),
                         ("session_", "transient")):
        if low.startswith(prefix):
            return kind
    return "project"


def load_memories(
    mem_dir: Path,
    unknown_age_policy: str = "mtime",
) -> dict[str, dict]:
    if unknown_age_policy not in {"mtime", "exclude", "always_persistent"}:
        raise ValueError("unknown_age_policy must be mtime, exclude, or always_persistent")
    rows: dict[str, dict] = {}
    for path in mem_dir.glob("*.md"):
        if path.name in {"MEMORY.md", "INDEX_ARCHIVE.md"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        slug = path.stem
        created = None
        match = FM_CREATED.search(text[:4000])
        if match:
            created = parse_day(match.group(1))
            created_source = "frontmatter"
        if created is None:
            match = SLUG_DATE.search(slug) or SLUG_DATE_COMPACT.search(slug)
            if match:
                created = parse_day("-".join(match.groups()))
                created_source = "slug"
        if created is None:
            if unknown_age_policy == "exclude":
                continue
            created_source = "unknown_" + unknown_age_policy
            created = (
                0.0
                if unknown_age_policy == "always_persistent"
                else path.stat().st_mtime
            )
        desc = FM_DESC.search(text[:4000])
        lexical = slug + " " + (desc.group(1) if desc else "")
        tokens = frozenset(
            token.lower() for token in WORD.findall(lexical)
            if token.lower() not in STOP
        )
        rows[slug] = {
            "created": float(created),
            "created_source": created_source,
            "type": memory_type(slug, text),
            "tokens": tokens,
        }
    return rows


def load_events(trace: Path, memories: dict[str, dict]) -> list[tuple[float, str]]:
    events: list[tuple[float, str]] = []
    if not trace.exists():
        raise SystemExit("no retrieval trace at %s: build one with dreaming/build_retrieval_trace.py, "
                         "or name another with --trace" % trace)
    with trace.open(encoding="utf-8", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            slug = (row.get("slug") or "").strip()
            if slug not in memories:
                continue
            try:
                epoch = float(row.get("epoch") or "")
            except ValueError:
                continue
            if epoch >= memories[slug]["created"]:
                events.append((epoch, slug))
    return sorted(events)


def rank_metrics(ranking: list[str], targets: set[str], k: int) -> dict:
    positions = [i for i, slug in enumerate(ranking) if slug in targets]
    best = min(positions) if positions else None
    top = set(ranking[:k])
    return {
        "hit": bool(targets & top),
        "recall": len(targets & top) / max(len(targets), 1),
        "mrr": 0.0 if best is None else 1.0 / (best + 1),
    }


def arm_rankings(candidates: list[dr.ReplayCandidate], concern: frozenset[str]) -> dict[str, list[str]]:
    def common(candidate: dr.ReplayCandidate) -> float:
        return 1.0 + math.log1p(len(candidate.tokens & concern))

    legacy = sorted(
        candidates,
        key=lambda c: (len(c.tokens & concern), c.name),
        reverse=True,
    )
    old = sorted(
        candidates,
        key=lambda c: (
            (math.exp(-max(c.age_days or 0.0, 0.0) / 45.0)
             + OLD_TYPE.get(c.memory_type, 0.12)) * common(c),
            c.name,
        ),
        reverse=True,
    )
    scored, _diag = dr.score_candidates(candidates, concern)
    raw = sorted(scored, key=lambda row: (row.raw_weight, row.candidate.name), reverse=True)
    balanced = sorted(
        scored,
        key=lambda row: (row.balanced_weight, row.candidate.name),
        reverse=True,
    )
    return {
        "legacy_overlap": [c.name for c in legacy],
        "old_45d": [c.name for c in old],
        "two_scale_raw": [r.candidate.name for r in raw],
        "two_scale_bal": [r.candidate.name for r in balanced],
    }


def evaluate(memories: dict[str, dict], events: list[tuple[float, str]],
             step_hours: int, horizon_hours: int, k: int, min_age_days: float) -> dict:
    if not events:
        raise ValueError("no retrieval events join the current memory corpus")
    start = events[0][0] + 48 * 3600.0
    end = events[-1][0] - horizon_hours * 3600.0
    step = step_hours * 3600.0
    horizon = horizon_hours * 3600.0
    arms = ("legacy_overlap", "old_45d", "two_scale_raw", "two_scale_bal")
    totals = {arm: defaultdict(float) for arm in arms}
    episodes = 0
    checkpoints = []
    cutoff = start
    while cutoff <= end:
        recent_slugs = {slug for epoch, slug in events if cutoff - 48 * 3600.0 <= epoch < cutoff}
        targets = {
            slug for epoch, slug in events
            if cutoff <= epoch < cutoff + horizon
            and memories[slug]["created"] <= cutoff
            and (cutoff - memories[slug]["created"]) / dr.DAY >= min_age_days
        }
        if not targets:
            cutoff += step
            continue
        concern = frozenset().union(*(memories[s]["tokens"] for s in recent_slugs)) if recent_slugs else frozenset()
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
        rankings = arm_rankings(candidates, concern)
        episode_row = {"cutoff": cutoff, "targets": len(targets), "candidates": len(candidates)}
        for arm in arms:
            metric = rank_metrics(rankings[arm], targets, k)
            for key, value in metric.items():
                totals[arm][key] += float(value)
            episode_row[arm] = metric
        checkpoints.append(episode_row)
        episodes += 1
        cutoff += step

    summary = {}
    for arm in arms:
        summary[arm] = {
            "hit_at_k": totals[arm]["hit"] / max(episodes, 1),
            "recall_at_k": totals[arm]["recall"] / max(episodes, 1),
            "mrr": totals[arm]["mrr"] / max(episodes, 1),
        }
    baseline = summary["old_45d"]
    candidate = summary["two_scale_raw"]
    delta = {
        key: candidate[key] - baseline[key]
        for key in ("hit_at_k", "recall_at_k", "mrr")
    }
    relative = {
        key: (candidate[key] / baseline[key] - 1.0) if baseline[key] > 0.0 else None
        for key in ("hit_at_k", "recall_at_k", "mrr")
    }
    return {
        "schema": "brain-diffusion-replay-eval-v1",
        "limitations": [
            "retrospective mechanism check; temporal constants were estimated from this trace",
            "historical consciousness tier is unavailable; all non-transient memories are ranked",
            "legacy_overlap averages out the legacy jitter and is not a byte-for-byte agenda replay",
            "retrieval behavior is downstream of the existing brain and is not independent relevance judgment",
        ],
        "episodes": episodes,
        "step_hours": step_hours,
        "horizon_hours": horizon_hours,
        "min_age_days": min_age_days,
        "k": k,
        "events": len(events),
        "memories": len(memories),
        "creation_sources": dict(
            sorted(
                (
                    source,
                    sum(row.get("created_source") == source for row in memories.values()),
                )
                for source in {row.get("created_source") for row in memories.values()}
            )
        ),
        "summary": summary,
        "candidate_minus_old_45d": delta,
        "candidate_relative_to_old_45d": relative,
        "checkpoints": checkpoints,
    }


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-dir", type=Path, default=MEM_DEFAULT)
    parser.add_argument("--trace", type=Path, default=TRACE_DEFAULT)
    parser.add_argument(
        "--unknown-age-policy",
        choices=("mtime", "exclude", "always_persistent"),
        default="mtime",
        help="explicit sensitivity for memories lacking a parseable birth date",
    )
    parser.add_argument("--step-hours", type=int, default=12)
    parser.add_argument("--horizon-hours", type=int, default=24)
    parser.add_argument("--min-age-days", type=float, default=8.0,
                        help="exclude the recent-consolidation set already owned by dream section A")
    parser.add_argument("-k", type=int, default=13)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    memories = load_memories(args.memory_dir, args.unknown_age_policy)
    events = load_events(args.trace, memories)
    result = evaluate(memories, events, args.step_hours, args.horizon_hours, args.k,
                      args.min_age_days)
    print("retrospective replay mechanism check: %d episodes, %d events, %d memories"
          % (result["episodes"], result["events"], result["memories"]))
    print("  %-18s %8s %10s %8s" % ("arm", "hit@k", "recall@k", "MRR"))
    for arm, row in result["summary"].items():
        print("  %-18s %8.3f %10.4f %8.4f"
              % (arm, row["hit_at_k"], row["recall_at_k"], row["mrr"]))
    rel = result["candidate_relative_to_old_45d"]
    print("  candidate vs old_45d relative: hit %s  recall %s  MRR %s"
          % tuple("n/a" if rel[key] is None else "%+.1f%%" % (100.0 * rel[key])
                  for key in ("hit_at_k", "recall_at_k", "mrr")))
    print("  LIMIT: retrospective/non-independent; this cannot satisfy the drastic gate alone.")
    if args.json_out:
        atomic_json(args.json_out, result)
        print("  wrote %s" % args.json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
