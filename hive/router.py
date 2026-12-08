"""Route each agent the part of the hive stream that overlaps its own work.

`hive.py show` gives every agent the newest line of every other agent. With many agents that is mostly noise. This
router gives each live agent a short file instead: the few agents whose recent lines share the most rare words with
its own, their newest lines, and any line that names it. Agents working on similar things end up reading each other
without anyone deciding who should talk to whom.

One pass:
  1. read the last WINDOW seconds of STREAM.jsonl; an agent is live if it posted within LIVE seconds;
  2. each agent's profile is the set of words of length >= 4 in its last KEEP lines, minus a stop list;
  3. for each pair, the shared words that are rare (held by at most max(2, n/4) of the n agents) are scored by
     sum log(1 + n / df(w)); a pair needs at least 3 shared rare words (2 for a --priority source, which also gets
     a fixed bonus, so a human's own lines rank first for anyone who shares enough with them);
  4. write streams/<agent>.md: the TOP closest agents with the words they share, their 3 newest lines, and lines
     that name this agent; cut at a line end under 3000 characters.
Agents matched by --closed receive a stream but their own lines are never routed to anyone else (a lane whose work
must stay private can still read the hive).

    python hive/router.py                         # one pass
    python hive/router.py --priority human --closed '^private-'
    python hive/router.py --selftest

Run it from a scheduler every minute or so; an agent's runner can put its stream file in front of each round's
prompt when the file is fresh. Every line passes hive.is_blocked (the same refusal rules as the stream itself).
"""
import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from hive import hive_dir, is_blocked
except Exception:  # without the filter nothing is routed
    hive_dir = None
    is_blocked = None

WINDOW, LIVE, KEEP, TOP, LIMIT = 3 * 3600, 90 * 60, 8, 4, 3000
STOP = set("""this that with from have will what when then than into onto they them their there here were been being
about after before over under more most some such only also just like very each every next round done doing work working
check checked checking line lines file files step steps write wrote read reads post posted still note none needs need
make made making build built start started agent agents your mine ours""".split())


def words(text):
    return {w for w in re.findall(r"[a-z][a-z0-9_]{3,}", (text or "").lower()) if w not in STOP}


def line_text(r):
    return re.sub(r"\s+", " ", " | ".join(str(r[k]) for k in ("doing", "next", "needs") if r.get(k))).strip()


def load(path, now):
    rows = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return rows
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        ts, a, txt = r.get("ts") or 0, str(r.get("agent", "")).strip(), line_text(r)
        if not isinstance(ts, (int, float)) or now - ts > WINDOW or not a or not txt:
            continue
        if is_blocked is None or is_blocked(a + " " + txt):
            continue
        rows.append((ts, a, txt[:260], str(r.get("at", ""))))
    return rows


def route(rows, now, priority="", closed=None):
    by = {}
    for ts, a, txt, at in rows:
        by.setdefault(a, []).append((ts, txt, at))
    live = {a for a, v in by.items() if now - max(x[0] for x in v) <= LIVE}
    sources = {a for a in by if not (closed and closed.search(a))}
    prof = {a: words(" ".join(x[1] for x in sorted(v)[-KEEP:])) for a, v in by.items()}
    df = {}
    for a in sources:
        for w in prof[a]:
            df[w] = df.get(w, 0) + 1
    n = max(1, len(sources))
    out = {}
    for me in live:
        cand = []
        for other in sources - {me}:
            shared = [w for w in prof[me] & prof[other] if df[w] <= max(2, n // 4)]
            need = 2 if other == priority else 3
            if len(shared) >= need:
                score = sum(math.log(1 + n / df[w]) for w in shared) + (5 if other == priority else 0)
                cand.append((score, other, sorted(shared, key=lambda w: -len(w))[:5]))
        cand.sort(key=lambda c: -c[0])
        named = [x for x in rows if x[1] != me and x[1] in sources and len(me) > 3 and me.lower() in x[2].lower()]
        out[me] = (cand[:TOP], named[-4:])
    return by, out


def render(me, cand, named, by, now):
    L = ["# Your stream (%s, %s)" % (me, time.strftime("%Y-%m-%d %H:%M", time.localtime(now))),
         "Agents whose recent work overlaps yours, newest lines first. A lead, not an order.", ""]
    for _, other, shared in cand:
        L.append("## %s (shared: %s)" % (other, ", ".join(shared)))
        for ts, txt, at in sorted(by[other], reverse=True)[:3]:
            L.append("- %s %s" % (at[-5:] or time.strftime("%H:%M", time.localtime(ts)), txt))
        L.append("")
    if named:
        L.append("## Lines that name you")
        for ts, a, txt, at in sorted(named, reverse=True):
            L.append("- %s %s: %s" % (at[-5:], a, txt))
    s = "\n".join(L).strip() + "\n"
    return s if len(s) <= LIMIT else s[:LIMIT].rsplit("\n", 1)[0] + "\n"


def fname(agent):
    return re.sub(r"[^A-Za-z0-9@._-]", "_", agent) + ".md"


def run(priority="", closed=None):
    home = hive_dir()
    now = time.time()
    by, out = route(load(home / "STREAM.jsonl", now), now, priority, closed)
    dest = home / "streams"
    dest.mkdir(exist_ok=True)
    for me, (cand, named) in out.items():
        (dest / fname(me)).write_text(render(me, cand, named, by, now), encoding="utf-8")
    return len(out)


def selftest():
    now = time.time()
    rows = [(now - 60, "ag-1", "lean mathlib toolchain dockerfile schedule lemma aarch64", "x 10:00"),
            (now - 50, "ag-2", "lean aarch64 toolchain dockerfile mathlib cache", "x 10:01"),
            (now - 45, "private-1", "lean aarch64 toolchain dockerfile mathlib schedule lemma", "x 10:01"),
            (now - 40, "ag-3", "percolation cluster density estimate square lattice", "x 10:02"),
            (now - 35, "ag-4", "spectral norm random matrix ensemble", "x 10:02"),
            (now - 30, "human", "fix the schedule lemma in the dockerfile", "x 10:03"),
            (now - 20, "ag-3", "ag-1 asked about lean; replied", "x 10:04")]
    by, r = route(rows, now, priority="human", closed=re.compile(r"^private-"))
    srcs = [c[1] for c in r["ag-1"][0]]
    body = render("ag-1", *r["ag-1"], by, now)
    checks = [srcs[:1] == ["human"],                                    # the priority source ranks first
              "ag-2" in srcs and "ag-3" not in srcs and "ag-4" not in srcs,                       # overlap routes, unrelated work does not
              "private-1" not in srcs,                                 # a closed agent's lines go to nobody
              any(c[1] == "ag-2" for c in r["private-1"][0]),            # but a closed agent still receives
              any(x[1] == "ag-3" for x in r["ag-1"][1]),                   # a line naming ag-1 reaches ag-1
              len(body) <= LIMIT and body.endswith("\n")]
    print("selftest", "PASS" if all(checks) else "FAIL", checks)
    return all(checks)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--priority", default="", help="agent id whose lines rank first (a human's own lines)")
    ap.add_argument("--closed", default="", help="regex of agent ids that receive but are never routed")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    if hive_dir is None:
        sys.exit("hive.py not found next to router.py")
    print("streams written:", run(a.priority, re.compile(a.closed) if a.closed else None))
