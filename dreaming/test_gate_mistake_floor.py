"""test_gate_mistake_floor.py - the regression gate's mistake-class row on a small and a large brain.

The 8% floor was measured on a brain with about 2,300 mistake-class entries (severity >= 0.5 in
mistake_weights.tsv). A brain with a few dozen read 5% and failed every night while its table was rebuilt
nightly. The row now scales the floor to the table, and still fails a dead faculty and a stale table.

    python test_gate_mistake_floor.py [--old]

 M1 small brain, fresh table, 11 entries, 3 of 60 prompts on a mistake: PASS (the old row failed it)
 M2 small brain, fresh table, 11 entries, no mistake fire in 60 prompts: FAIL (a dead faculty)
 M3 large brain, 2,285 entries, 3 of 60 prompts (5%): FAIL, as before
 M4 large brain, 2,285 entries, 8 of 60 prompts (13%): PASS, as before
 M5 a table not rebuilt for 10 days: FAIL on a small and on a large brain, whatever the rate
 M6 no table at all: FAIL
 M7 a table with no mistake-class entry (a new brain): PASS, with a line that says there is nothing to surface
With --old the row as it was before (PASS iff rate >= 8%) is checked on the same cases; it fails M1, M5b and M7.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def old_row(n_strong, age, exists, mistakes, n):
    rate = mistakes / float(n)
    return ("PASS" if rate >= 0.08 else "FAIL"), ""


def main():
    if "--old" in sys.argv[1:]:
        row = old_row
    else:
        import brain_regression_gate as g
        row = g.mistake_row
    cases = [
        ("M1 small brain, healthy", (11, 1.0, True, 3, 60), "PASS"),
        ("M2 small brain, no mistake fire", (11, 1.0, True, 0, 60), "FAIL"),
        ("M3 large brain, 5%", (2285, 1.0, True, 3, 60), "FAIL"),
        ("M4 large brain, 13%", (2285, 1.0, True, 8, 60), "PASS"),
        ("M5a stale table, small brain", (11, 10.0, True, 3, 60), "FAIL"),
        ("M5b stale table, large brain", (2285, 10.0, True, 8, 60), "FAIL"),
        ("M6 no table", (0, None, False, 0, 60), "FAIL"),
        ("M7 empty table", (0, 1.0, True, 0, 60), "PASS"),
    ]
    failed = 0
    for name, args, want in cases:
        got, detail = row(*args)
        ok = got == want
        failed += not ok
        print("%s %s: %s %s" % ("PASS" if ok else "FAIL", name, got, detail))
    print("FAIL" if failed else "PASS", "- %d controls, %d failed" % (len(cases), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        print(__doc__)
        raise SystemExit(0)
    sys.exit(main())
