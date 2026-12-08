import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layered_draw as ld  # noqa: E402

PH = {"in the other direction": [["in the reverse direction"], ["in the opposite direction"]],
      "the rest of the paper is organized as follows": [["the paper is laid out as follows"]]}
WD = {"for the sake of completeness": [["for completeness"]], "useful": [["important"]],
      "large": [["extensive"]], "result": [["outcome"]]}
TEXT = ["The bound holds in the other direction. For the sake of completeness we prove it for 3 cases.",
        "This is a useful step. The rest of the paper is organized as follows."]


class TestDraw(unittest.TestCase):
    def test_unchanged_candidate_is_the_input(self):
        text, log, gate = ld.draw(TEXT, 1, PH, WD, unchanged=True)
        self.assertEqual(text, "\n\n".join(TEXT) + "\n")
        self.assertEqual(log, [])

    def test_same_seed_same_draw(self):
        a = ld.draw(TEXT, 7, PH, WD, p2=1, p3=1)
        b = ld.draw(TEXT, 7, PH, WD, p2=1, p3=1)
        self.assertEqual(a, b)

    def test_swaps_happen_and_facts_hold(self):
        text, log, gate = ld.draw(TEXT, 2, PH, WD, p2=1, p3=1)
        self.assertNotIn("other direction", text)
        self.assertIn("For completeness", text)
        self.assertEqual(gate, [])

    def test_lock_only_keep(self):
        text, _, _ = ld.draw(TEXT, 3, PH, WD, lock={1}, p2=1, p3=1)
        self.assertIn("in the other direction", text)
        text, _, _ = ld.draw(TEXT, 3, PH, WD, only={3}, p2=1, p3=1)
        self.assertIn("in the other direction", text)
        self.assertIn("important step", text)
        text, _, _ = ld.draw(TEXT, 3, PH, WD, keep={"s3:useful"}, p2=1, p3=1)
        self.assertIn("useful step", text)

    def test_gate_trips_on_a_changed_number(self):
        text, _, gate = ld.draw(["We check 3 cases."], 1, {}, {}, shapes={1: ["We check 4 cases."]})
        self.assertEqual(gate, [1])

    def test_article_follows_the_leaf_only(self):
        self.assertEqual(ld.draw(["It is a useful step."], 1, {}, WD, p3=1)[0].strip(), "It is an important step.")
        self.assertEqual(ld.draw(["It was an large set."], 1, {}, WD, p3=1)[0].strip(), "It was an extensive set.")
        # text away from a swap is never rewritten
        for s in ["Take a one-parameter family and a useful step.", "Write an n-point function as a result.",
                  "For a in A the result holds."]:
            out = ld.draw([s], 1, {}, WD, p3=1)[0].strip()
            self.assertTrue(out.startswith(s.split(" useful")[0].split(" result")[0]), out)

    def test_phrase_span_is_not_reswapped_by_words(self):
        ph = {"a large result": [["a big finding"]]}
        text, log, _ = ld.draw(["We found a large result."], 1, ph, WD, p2=1, p3=1)
        self.assertEqual(text.strip(), "We found a big finding.")
        self.assertEqual(len(log), 1)

    def test_command_line_writes_candidates(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "t.txt")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write("\n\n".join(TEXT))
            r = subprocess.run([sys.executable, os.path.join(here, "layered_draw.py"), src, os.path.join(d, "out"),
                                "--seeds", "2"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(sorted(os.listdir(os.path.join(d, "out"))), ["c0.txt", "c1.txt", "c2.txt"])
            self.assertTrue(all("facts OK" in line for line in r.stdout.splitlines()), r.stdout)


if __name__ == "__main__":
    unittest.main()
