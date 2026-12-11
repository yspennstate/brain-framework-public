import random
import unittest

import diffusion_replay as dr


def item(name, age, kind="project", tokens=(), salience=50.0, charge=0.0, orphan=False):
    return dr.ReplayCandidate(
        name=name,
        age_days=age,
        memory_type=kind,
        tokens=frozenset(tokens),
        salience=salience,
        charge=charge,
        orphan=orphan,
    )


class DiffusionReplayTests(unittest.TestCase):
    def test_two_scale_head_decays_to_type_plateau(self):
        self.assertGreater(dr.temporal_need(0, "project"), dr.temporal_need(3, "project"))
        self.assertGreater(dr.temporal_need(3, "project"), dr.temporal_need(30, "project"))
        self.assertAlmostEqual(
            dr.temporal_need(300, "project"),
            dr.PLATEAU_RATE["project"],
            places=9,
        )

    def test_persistent_feedback_rate_matches_measured_ratio(self):
        ratio = dr.temporal_need(300, "feedback") / dr.temporal_need(300, "project")
        self.assertGreater(ratio, 12.0)
        self.assertLess(ratio, 14.0)

    def test_unknown_birth_is_persistent_not_recent(self):
        self.assertEqual(dr.age_band(None), "persistent")
        self.assertEqual(dr.temporal_need(None, "reference"), dr.PLATEAU_RATE["reference"])

    def test_min_snr_cap_reduces_only_overweight_bands(self):
        rows = [item(f"e{i}", 0.1) for i in range(30)]
        rows += [item(f"m{i}", 10.0) for i in range(3)]
        rows += [item(f"p{i}", 60.0, "feedback") for i in range(3)]
        _scored, diag = dr.score_candidates(rows, ())
        self.assertLess(diag["band_scale"]["episodic"], 1.0)
        self.assertEqual(diag["band_scale"]["transition"], 1.0)
        self.assertEqual(diag["band_scale"]["persistent"], 1.0)

    def test_selection_is_deterministic_and_covers_each_band(self):
        rows = [
            item("e1", 0.5),
            item("e2", 1.0),
            item("m1", 8.0),
            item("m2", 20.0),
            item("p1", 60.0, "feedback"),
            item("p2", None, "reference"),
        ]
        a, da = dr.select_replay(rows, (), 4, random.Random(17), balance_bands=True)
        b, db = dr.select_replay(rows, (), 4, random.Random(17), balance_bands=True)
        self.assertEqual([x.name for x in a], [x.name for x in b])
        self.assertEqual(da["selected_names"], db["selected_names"])
        self.assertTrue(all(da["selected_bands"][band] >= 1 for band in dr.BANDS))

    def test_raw_ablation_is_available_after_band_cap_refutation(self):
        rows = [item(f"e{i}", 0.1) for i in range(20)] + [item("p", 60, "feedback")]
        _selected, diag = dr.select_replay(
            rows, (), 2, random.Random(3), ensure_band_coverage=False, balance_bands=False
        )
        self.assertFalse(diag["balance_bands"])

    def test_no_duplicates_and_budget_is_bounded(self):
        rows = [item("same", 1), item("same", 40), item("other", 10)]
        selected, diag = dr.select_replay(rows, (), 20, random.Random(1))
        self.assertEqual(len(selected), 2)
        self.assertEqual(len({x.name for x in selected}), 2)
        self.assertEqual(diag["selected"], 2)

    def test_adapter_excludes_transient_and_preserves_orphan(self):
        memories = {
            "a.md": {"birth_epoch": 100.0, "toks": {"alpha"}, "transient": False},
            "b.md": {"birth_epoch": None, "toks": {"beta"}, "transient": True},
        }
        salience = {"a.md": {"type": "feedback", "salience": 90, "charge": 0.5}}
        rows = dr.from_memory_rows(["a.md", "b.md"], memories, salience, 100.0 + dr.DAY, ["a.md"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].age_days, 1.0)
        self.assertTrue(rows[0].orphan)


if __name__ == "__main__":
    unittest.main()
