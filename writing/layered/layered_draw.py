"""layered_draw.py - draw rewrites of a text in three random layers (README.md beside it).

For each sentence that is not locked:
  layer 1 picks one of its listed shapes at random (if any are given),
  layer 2 swaps each phrase found in the phrase tree with probability --p2,
  layer 3 swaps each word-in-context found in the word tree with probability --p3
          (a span already changed by layer 2 is left alone).
A tree entry is {"key": [[leaf, leaf], [leaf]]}: a branch is chosen at random, then a leaf in it.

Writes c0 (the text unchanged) and c1..cN, one per seed, and prints for each a facts gate (the numbers and
capitalised names of every sentence are the same as before) and a few rhythm statistics.

  python layered_draw.py TEXT OUTDIR [--shapes S.json] [--phrases phrase_tree.json] [--words word_tree.json]
         [--p2 0.5] [--p3 0.4] [--seeds 4] [--only 3,7] [--lock 1,2] [--keep "S4:result"]

Sentences are numbered over the whole file; paragraphs are split on blank lines. --only redraws just the named
sentences, --lock leaves the named sentences exactly as written, --keep "S4:key" stops one key from being swapped
in one sentence. Nothing here reaches the network.
"""
import argparse
import json
import os
import random
import re
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
SPLIT = re.compile(r"(?<=[.?!])\s+(?=[A-Z])")
NEG = re.compile(r"\b(not|no|never|nor|none|neither|nothing|cannot|n't)\b", re.I)


def load_tree(path):
    if not path or not os.path.exists(path):
        return {}
    t = {}
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    for k, v in raw.items():
        if k.startswith("_"):
            continue
        if isinstance(v, list) and v and all(isinstance(b, list) and b for b in v):
            t[k.lower()] = v
    return t


def pattern(tree):
    if not tree:
        return None
    keys = sorted(tree, key=len, reverse=True)   # longest key first, so a phrase wins over a word inside it
    return re.compile(r"\b(" + "|".join(re.escape(k) for k in keys) + r")\b", re.I)


def facts(s):
    nums = re.findall(r"\d+(?:[.,]\d+)*", s)
    names = re.findall(r"(?<=[a-z,;] )[A-Z][\w\-]+", s)
    return sorted(nums), sorted(set(names))


def fix_article(prefix, leaf):
    """Correct a bare 'a'/'an' that ends prefix to agree with the leaf put after it; nothing else is touched."""
    m = re.search(r"\b([Aa])(n?) $", prefix)
    if not m or not leaf or not leaf[0].islower():
        return prefix
    first = leaf[0]
    if first in "aeio" and not m.group(2):
        return prefix[:m.start()] + m.group(1) + "n "
    if first not in "aeiouh" and m.group(2):
        return prefix[:m.start()] + m.group(1) + " "
    return prefix


def swap(s, n, tree, pat, p, rng, log, tag, guard, keep):
    """Swap matches of pat outside the guarded spans; returns (new sentence, spans of the new leaves)."""
    if not pat:
        return s, []
    buf, spans, pos = "", [], 0
    for m in pat.finditer(s):
        k = m.group(0).lower()
        if any(m.start() < e and m.end() > b for b, e in guard) or ("s%d:%s" % (n, k)) in keep or rng.random() >= p:
            continue
        leaf = rng.choice(rng.choice(tree[k]))
        if m.group(0)[0].isupper() and leaf:
            leaf = leaf[0].upper() + leaf[1:]
        buf = fix_article(buf + s[pos:m.start()], leaf)
        spans.append((len(buf), len(buf) + len(leaf)))
        buf += leaf
        pos = m.end()
        log.append("S%d:%s:%s->%s" % (n, tag, k, leaf))
    return buf + s[pos:], spans


def rhythm(text):
    sents = [x for x in SPLIT.split(" ".join(text.split())) if x]
    L = [len(x.split()) for x in sents]
    run = best = 0
    for x in L:
        run = run + 1 if x < 26 else 0
        best = max(best, run)
    w = max(1, sum(L))
    return {"sents": len(L), "max": max(L) if L else 0, "ge32": sum(x >= 32 for x in L),
            "cv": round(statistics.pstdev(L) / statistics.mean(L), 2) if len(L) > 1 else 0,
            "run_lt26": best, "neg_per_1k": round(1000 * len(NEG.findall(text)) / w, 1),
            "emdash": text.count("—"), "colons": len(re.findall(r"[a-z]: ", text))}


def draw(paras, seed, PH, WD, shapes=None, only=(), lock=(), keep=(), p2=0.5, p3=0.4, unchanged=False):
    """One candidate. Returns (text, swap log, sentence numbers that failed the facts gate)."""
    shapes = shapes or {}
    PPH, PWD = pattern(PH), pattern(WD)
    rng = random.Random(seed)
    log, gate, out, n = [], [], [], 0
    for para in paras:
        new = []
        for s in SPLIT.split(" ".join(para.split())):
            n += 1
            if unchanged or n in lock or (only and n not in only):
                new.append(s)
                continue
            f0 = facts(s)
            if n in shapes:
                s = rng.choice(shapes[n])
                log.append("S%d:shape" % n)
            s, g = swap(s, n, PH, PPH, p2, rng, log, "ph", [], keep)
            s, _ = swap(s, n, WD, PWD, p3, rng, log, "wd", g, keep)
            if facts(s) != f0:
                gate.append(n)
            new.append(s)
        out.append(" ".join(new))
    return "\n\n".join(out) + "\n", log, gate


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("text")
    ap.add_argument("outdir")
    ap.add_argument("--shapes", default="")
    ap.add_argument("--phrases", default=os.path.join(HERE, "phrase_tree.json"))
    ap.add_argument("--words", default=os.path.join(HERE, "word_tree.json"))
    ap.add_argument("--p2", type=float, default=0.5)
    ap.add_argument("--p3", type=float, default=0.4)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--seed0", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--lock", default="")
    ap.add_argument("--keep", default="")
    a = ap.parse_args(argv)

    ints = lambda s: {int(x) for x in s.split(",") if x.strip()}
    PH, WD = load_tree(a.phrases), load_tree(a.words)
    shapes = {}
    if a.shapes:
        with open(a.shapes, encoding="utf-8") as fh:
            shapes = {int(k): v for k, v in json.load(fh).items()}
    keep = {x.strip().lower() for x in a.keep.split(",") if x.strip()}
    with open(a.text, encoding="utf-8") as fh:
        paras = fh.read().strip().split("\n\n")
    os.makedirs(a.outdir, exist_ok=True)
    for c in range(0, a.seeds + 1):
        text, log, gate = draw(paras, a.seed0 + c - 1, PH, WD, shapes, ints(a.only), ints(a.lock), keep,
                               a.p2, a.p3, unchanged=(c == 0))
        with open(os.path.join(a.outdir, "c%d.txt" % c), "w", encoding="utf-8") as fh:
            fh.write(text)
        print("c%d %s | %s | swaps %d%s" % (c, "facts OK" if not gate else "FACT GATE FAIL S" + ",".join(map(str, gate)),
                                           json.dumps(rhythm(text)), len(log),
                                           (": " + "; ".join(log[:12])) if log else ""))


if __name__ == "__main__":
    main()
