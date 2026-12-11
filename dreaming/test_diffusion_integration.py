import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:  # numpy is optional for the brain; these tests exercise the numpy paths
    np = None


def setUpModule():
    if np is None:
        raise unittest.SkipTest("numpy is not installed")

import analyze_diffusion_replay as replay_analysis
import brain
import eval_diffusion_controls as replay_controls
import eval_diffusion_replay as replay_eval
import eval_diffusion_sampling as replay_sampling
import salience


class SemanticCorrectorIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.idx = {"a": 0, "b": 1, "c": 2}
        self.mat = np.array(
            [
                [1.0, 0.0],
                [0.0, 1.0],
                [math.sqrt(0.5), math.sqrt(0.5)],
            ],
            dtype=np.float64,
        )
        self.embeddings = (self.idx, self.mat, 0.0)

    def _current(self, _embeddings, _memory_dir, slug):
        return slug in self.idx

    def test_strength_weighted_centroid_and_finite_evidence_diagnostics(self):
        diag = {}
        with (
            mock.patch.object(brain.sr, "_load_embeddings", return_value=self.embeddings),
            mock.patch.object(
                brain.sr.embedding_artifact,
                "embedding_row_current",
                side_effect=self._current,
            ),
            mock.patch.dict(os.environ, {"BRAIN_SEM_CENTROID": "0"}),
        ):
            scores = brain._semantic_scores({"a": 10.0, "b": 1.0}, diag)

        self.assertGreater(scores["a"], scores["b"])
        self.assertEqual(diag["n_seeds"], 2)
        self.assertEqual(diag["n_live"], 2)
        self.assertAlmostEqual(diag["b_hat"], math.sqrt(101.0))
        self.assertAlmostEqual(diag["n_eff"], 121.0 / 101.0)

    def test_rollback_restores_equal_weight_centroid(self):
        with (
            mock.patch.object(brain.sr, "_load_embeddings", return_value=self.embeddings),
            mock.patch.object(
                brain.sr.embedding_artifact,
                "embedding_row_current",
                side_effect=self._current,
            ),
            mock.patch.dict(os.environ, {"BRAIN_SEM_CENTROID": "1"}),
        ):
            scores = brain._semantic_scores({"a": 10.0, "b": 1.0})

        self.assertAlmostEqual(scores["a"], scores["b"], places=12)


class RecencyKernelIntegrationTests(unittest.TestCase):
    def test_default_kernel_uses_measured_fast_head_and_type_plateau(self):
        with mock.patch.dict(os.environ, {"BRAIN_RECENCY_V1": "0"}):
            tau, persistence, default = salience._kernel()

        self.assertEqual(tau, 1.3)
        self.assertEqual(persistence["feedback"], 0.90)
        self.assertEqual(persistence["project"], 0.07)
        self.assertEqual(default, 0.12)

    def test_rollback_restores_prechange_kernel_exactly(self):
        with mock.patch.dict(os.environ, {"BRAIN_RECENCY_V1": "1"}):
            tau, persistence, default = salience._kernel()

        self.assertEqual(tau, 45.0)
        self.assertEqual(persistence, salience.TYPE_PERSIST_V1)
        self.assertEqual(default, salience.TYPE_PERSIST_V1_DEFAULT)


class ReplayMetadataParsingTests(unittest.TestCase):
    def test_unindented_type_frontmatter_is_parsed(self):
        text = "---\nname: opaque\n type_would_not_be_a_prefix: true\ntype: feedback\n---\n"
        self.assertEqual(replay_eval.memory_type("opaque_slug", text), "feedback")

    def test_indented_type_frontmatter_is_parsed(self):
        text = "---\nmetadata:\n  type: reference\n---\n"
        self.assertEqual(replay_eval.memory_type("opaque_slug", text), "reference")

    def test_unknown_age_policy_is_explicit(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "opaque.md").write_text(
                "---\ndescription: no date\n---\n", encoding="utf-8"
            )
            self.assertEqual(replay_eval.load_memories(root, "exclude"), {})
            persistent = replay_eval.load_memories(root, "always_persistent")
            self.assertEqual(persistent["opaque"]["created"], 0.0)
            self.assertEqual(
                persistent["opaque"]["created_source"],
                "unknown_always_persistent",
            )
            mtime = replay_eval.load_memories(root, "mtime")
            self.assertGreater(mtime["opaque"]["created"], 0.0)
            self.assertEqual(mtime["opaque"]["created_source"], "unknown_mtime")

    def test_compact_slug_date_is_not_treated_as_unknown(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "finding_20260721.md").write_text(
                "---\ndescription: compact slug date\n---\n", encoding="utf-8"
            )
            memories = replay_eval.load_memories(root, "exclude")
            self.assertIn("finding_20260721", memories)
            self.assertEqual(memories["finding_20260721"]["created_source"], "slug")

    def test_control_permutation_is_deterministic_and_non_mutating(self):
        memories = {
            "a": {"type": "feedback", "created": 1.0},
            "b": {"type": "project", "created": 2.0},
            "c": {"type": "reference", "created": 3.0},
        }
        first = replay_controls.permute_field(memories, "type", 73023)
        second = replay_controls.permute_field(memories, "type", 73023)
        self.assertEqual(first, second)
        self.assertCountEqual(
            [row["type"] for row in first.values()],
            [row["type"] for row in memories.values()],
        )
        self.assertEqual(memories["a"]["type"], "feedback")

    def test_target_rotation_is_exactly_five_episodes_backward(self):
        episodes = [{"targets": frozenset({str(i)})} for i in range(7)]
        rotated = replay_controls.rotate_targets(episodes, 5)
        self.assertEqual(rotated[5], frozenset({"0"}))
        self.assertEqual(rotated[0], frozenset({"2"}))

    def test_paired_uncertainty_reports_exact_direction_counts(self):
        result = replay_analysis.paired_uncertainty(
            [0.1, 0.2, 0.0, -0.1],
            bootstrap_reps=100,
            permutation_reps=100,
            seed=17,
        )
        self.assertEqual(result["positive"], 2)
        self.assertEqual(result["negative"], 1)
        self.assertEqual(result["ties"], 1)
        self.assertAlmostEqual(result["mean_delta"], 0.05)

    def test_quantile_interpolates_endpoints_and_middle(self):
        self.assertEqual(replay_analysis.quantile([1.0, 2.0, 3.0], 0.0), 1.0)
        self.assertEqual(replay_analysis.quantile([1.0, 2.0, 3.0], 0.5), 2.0)
        self.assertEqual(replay_analysis.quantile([1.0, 2.0, 3.0], 1.0), 3.0)

    def test_exponential_race_uses_shared_noise_and_weight(self):
        noise = np.array([[1.0, 1.0, 1.0], [3.0, 1.0, 2.0]])
        order = replay_sampling.exponential_race_order(
            np.array([4.0, 1.0, 1.0]), noise, 2
        )
        self.assertEqual(order[0].tolist(), [0, 1])
        self.assertEqual(order[1].tolist(), [0, 1])

    def test_sampling_metrics_preserve_target_denominator(self):
        noise = np.array([[1.0, 1.0, 1.0]])
        metrics = replay_sampling.selection_metrics(
            np.array([4.0, 1.0, 1.0]),
            noise,
            np.array([True, False, False]),
            target_count=2,
            k=2,
        )
        self.assertEqual(metrics["hit_at_k"].tolist(), [1.0])
        self.assertEqual(metrics["recall_at_k"].tolist(), [0.5])
        self.assertEqual(metrics["mrr"].tolist(), [1.0])

    def test_circular_block_uncertainty_preserves_constant_series(self):
        result = replay_sampling.circular_block_uncertainty(
            [0.25] * 8, block_length=4, reps=100, seed=19
        )
        self.assertEqual(result["block_length_episodes"], 4)
        self.assertEqual(result["paired_block_bootstrap_95pct"], [0.25, 0.25])
        self.assertEqual(result["bootstrap_probability_positive"], 1.0)
        self.assertIsNone(result["lag1_correlation"])


if __name__ == "__main__":
    unittest.main()
