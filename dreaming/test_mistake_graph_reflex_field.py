"""Controls for mistake_graph.py reading the "Reflex:" field of a dated prose correction (11 Dec 2026).

A correction written as "- <date> <what happened>. Rule: <what to do>. Reflex: <id>." names the reflex that
covers it at its end. The parser kept only the lead sentence of the wrong and of the rule, so that id was never
seen and the correction read uncovered even after its reflex was compiled. Reads no live state.

    python test_mistake_graph_reflex_field.py
"""
import importlib.util
import os
import sys

DR = os.path.dirname(os.path.abspath(__file__))
FAILS = []

TEXT = """# Corrections

- 2026-12-09 push not gated on the secret scan: I ran the diff scan and git push in one command joined by a
  semicolon; the scan reported 2 hits and the push went ahead. Rule: the push runs only if the scan exits clean
  (scan && push). Reflex: push_only_after_a_clean_scan.
- 2026-12-09 blocking question while work remained: I asked a question that blocked work while the rebuild could
  run first. Rule: finish and stage every independent unit before any blocking ask. Reflex: none yet. Source [[x]]
- 2026-12-08 waited out a cooldown: I idled fifteen minutes for a cooldown that only applied to one client and
  never checked the other routes. Rule: diagnose what is actually blocked before waiting.
- **2026-08-12 (a bold one)** -> wrong: an old mistake. Lesson: do the check first. Reflex: push_only_after_a_clean_scan.
"""


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  " + detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def main():
    spec = importlib.util.spec_from_file_location("mg_live", os.path.join(DR, "mistake_graph.py"))
    mg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mg)
    recs, _ = mg.parse_corrections({"push_only_after_a_clean_scan"}, raw=TEXT)
    by = {r["header"][:24]: r for r in recs}
    push = next((r for r in recs if r["wrong"].startswith("I ran the diff scan")), None)
    ask = next((r for r in recs if r["wrong"].startswith("I asked a question")), None)
    wait = next((r for r in recs if r["wrong"].startswith("I idled")), None)
    bold = next((r for r in recs if r["wrong"].startswith("an old mistake")), None)
    check("1 four records parsed", len(recs) == 4, str(sorted(by)))
    check("2 a prose entry naming a compiled reflex in its Reflex field is covered",
          bool(push) and push["covered"] and push["named_reflexes"] == ["push_only_after_a_clean_scan"], str(push))
    check("3 'Reflex: none yet' is uncovered and says none", bool(ask) and not ask["covered"] and ask["says_none"],
          str(ask))
    check("4 an entry with no Reflex field is uncovered", bool(wait) and not wait["covered"], str(wait))
    check("5 the bold form is unchanged and still covered", bool(bold) and bold["covered"], str(bold))
    check("6 the rule stays the lesson", bool(push) and push["lesson"].startswith("the push runs only if"),
          str(push and push["lesson"]))
    print("FAIL" if FAILS else "PASS", "- 6 controls, %d failed" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
