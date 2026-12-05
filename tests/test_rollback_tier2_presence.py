"""Red tests for snapshot rollback and the local Tier-2 model contract."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class RollbackTests(unittest.TestCase):
    def test_policy_snapshot_manager_validates_swaps_and_rolls_back(self):
        from yuguard import policy_compiler
        self.assertTrue(hasattr(policy_compiler, "PolicySnapshotManager"))
        from yuguard.policy_compiler import PolicySnapshotManager, load_policy
        initial = load_policy(ROOT / "config" / "policy.toml")
        manager = PolicySnapshotManager(initial)
        self.assertFalse(manager.rollback())
        with tempfile.TemporaryDirectory() as directory:
            candidate_path = Path(directory) / "policy.toml"
            source = (ROOT / "config" / "policy.toml").read_text(encoding="utf-8")
            candidate_path.write_text(source.replace('policy_version = "1.0.0"', 'policy_version = "1.0.1"'), encoding="utf-8")
            candidate = load_policy(candidate_path)
            self.assertTrue(manager.activate(candidate))
            self.assertEqual(manager.active.policy_hash, candidate.policy_hash)
            self.assertTrue(manager.rollback())
            self.assertEqual(manager.active.policy_hash, initial.policy_hash)
            self.assertFalse(manager.activate(replace(candidate, policy_hash="0" * 64)))
            self.assertEqual(manager.active.policy_hash, initial.policy_hash)

    def test_rollback_reverifies_previous_snapshot_hash(self):
        from yuguard import policy_compiler
        self.assertTrue(hasattr(policy_compiler, "PolicySnapshotManager"))
        from yuguard.policy_compiler import PolicySnapshotManager, load_policy
        original = load_policy(ROOT / "config" / "policy.toml")
        manager = PolicySnapshotManager(original)
        manager._previous_valid_snapshot = replace(original, policy_hash="f" * 64)
        self.assertFalse(manager.rollback())
        self.assertEqual(manager.active.policy_hash, original.policy_hash)


class Tier2Tests(unittest.TestCase):
    def test_missing_and_corrupt_artifacts_fail_closed(self):
        spec = importlib.util.find_spec("yuguard.tier2")
        self.assertIsNotNone(spec)
        from yuguard.tier2 import Tier2LinearFallback
        with tempfile.TemporaryDirectory() as directory:
            missing = Tier2LinearFallback(Path(directory) / "missing.json")
            result = missing.evaluate("redacted safe text")
            self.assertEqual(result.decision, "REVIEW")
            self.assertEqual(result.tier_triggered, "FAIL_CLOSED")
            self.assertEqual(result.reason, "tier2_unavailable")
            corrupt_path = Path(directory) / "corrupt.json"
            corrupt_path.write_text("{not-json", encoding="utf-8")
            corrupt = Tier2LinearFallback(corrupt_path).evaluate("redacted safe text")
            self.assertEqual(corrupt.decision, "REVIEW")
            self.assertEqual(corrupt.tier_triggered, "FAIL_CLOSED")

    def test_hash_mismatch_and_uncertain_band_fail_closed_to_review(self):
        self.assertIsNotNone(importlib.util.find_spec("yuguard.tier2"))
        from yuguard.tier2 import Tier2LinearFallback
        with tempfile.TemporaryDirectory() as directory:
            model_path = Path(directory) / "model.json"
            artifact = {"schema_version": 1, "algorithm": "tfidf-char-3-5-l2-logistic",
                        "thresholds": {"allow_below": 0.35, "review_at_or_above": 0.70},
                        "vocabulary": [], "idf": [], "weights": [], "bias": 0.0}
            artifact["model_hash"] = "0" * 64
            model_path.write_text(json.dumps(artifact), encoding="utf-8")
            mismatch = Tier2LinearFallback(model_path).evaluate("redacted text")
            self.assertEqual(mismatch.tier_triggered, "FAIL_CLOSED")
            self.assertEqual(mismatch.reason, "tier2_unavailable")

            artifact.pop("model_hash")
            body = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            artifact["model_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
            model_path.write_text(json.dumps(artifact), encoding="utf-8")
            uncertain = Tier2LinearFallback(model_path).evaluate("redacted text")
            self.assertAlmostEqual(uncertain.score, 0.5)
            self.assertEqual(uncertain.decision, "REVIEW")
            self.assertEqual(uncertain.tier_triggered, "UNCERTAIN")

    def test_low_and_high_scores_follow_advisory_thresholds(self):
        self.assertIsNotNone(importlib.util.find_spec("yuguard.tier2"))
        from yuguard.tier2 import Tier2LinearFallback
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.json"
            for bias, expected in ((-2.0, "ALLOW"), (2.0, "REVIEW")):
                artifact = {"schema_version": 1, "algorithm": "tfidf-char-3-5-l2-logistic",
                            "thresholds": {"allow_below": 0.35, "review_at_or_above": 0.70},
                            "vocabulary": [], "idf": [], "weights": [], "bias": bias}
                body = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                artifact["model_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
                path.write_text(json.dumps(artifact), encoding="utf-8")
                result = Tier2LinearFallback(path).evaluate("redacted turn")
                self.assertEqual(result.decision, expected)
                if expected == "REVIEW":
                    self.assertEqual(result.tier_triggered, "HIGH_SCORE")
                else:
                    self.assertEqual(result.tier_triggered, "SCORED")

    def test_model_snapshot_reload_and_rollback_revalidate_hash(self):
        from yuguard.tier2 import Tier2LinearFallback

        def write_model(path: Path, bias: float) -> str:
            artifact = {"schema_version": 1, "algorithm": "tfidf-char-3-5-l2-logistic",
                        "thresholds": {"allow_below": 0.35, "review_at_or_above": 0.70},
                        "vocabulary": [], "idf": [], "weights": [], "bias": bias}
            body = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            artifact["model_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
            path.write_text(json.dumps(artifact), encoding="utf-8")
            return artifact["model_hash"]

        with tempfile.TemporaryDirectory() as directory:
            first_path = Path(directory) / "first.json"
            second_path = Path(directory) / "second.json"
            first_hash = write_model(first_path, -2.0)
            second_hash = write_model(second_path, 2.0)
            model = Tier2LinearFallback(first_path)
            self.assertEqual(model.model_hash, first_hash)
            self.assertTrue(model.reload(second_path))
            self.assertEqual(model.model_hash, second_hash)
            self.assertTrue(model.rollback())
            self.assertEqual(model.model_hash, first_hash)
            self.assertTrue(model.rollback())
            self.assertEqual(model.model_hash, second_hash)
            model._previous_valid_snapshot = replace(model._previous_valid_snapshot, model_hash="f" * 64)
            self.assertFalse(model.rollback())
            self.assertEqual(model.model_hash, second_hash)

    def test_synthetic_heldout_scores_rank_risk_above_allow_and_fail_closed_uncertainty(self):
        from importlib.util import module_from_spec, spec_from_file_location
        from yuguard.tier2 import Tier2LinearFallback

        trainer_spec = spec_from_file_location("tier2_trainer", ROOT / "tools" / "train_tier2.py")
        self.assertIsNotNone(trainer_spec)
        trainer = module_from_spec(trainer_spec)
        trainer_spec.loader.exec_module(trainer)
        eval_spec = spec_from_file_location("synthetic_eval", ROOT / "data" / "gen_eval.py")
        self.assertIsNotNone(eval_spec)
        eval_module = module_from_spec(eval_spec)
        eval_spec.loader.exec_module(eval_module)
        artifact = trainer.train(trainer.load_rows())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trained.json"
            path.write_text(json.dumps(artifact), encoding="utf-8")
            # This test exercises ranking, not the latency guard; use a
            # generous budget so a GC pause cannot turn a valid score into a
            # fail-closed REVIEW on a loaded CI machine.
            model = Tier2LinearFallback(path, timeout_ms=1000.0)
            scores_by_label: dict[str, list[float]] = {}
            results = []
            for row in eval_module.generate():
                result = model.evaluate(row["text"])
                self.assertIsNotNone(result.score)
                scores_by_label.setdefault(str(row["label"]), []).append(float(result.score))
                results.append(result)
            allow_scores = scores_by_label["ALLOW"]
            risk_scores = [score for label, scores in scores_by_label.items() if label != "ALLOW" for score in scores]
            self.assertLess(sum(allow_scores) / len(allow_scores), sum(risk_scores) / len(risk_scores))
            allow_results = [result for row, result in zip(eval_module.generate(), results)
                             if row["label"] == "ALLOW"]
            risk_results = [result for row, result in zip(eval_module.generate(), results)
                            if row["label"] != "ALLOW"]
            self.assertTrue(all(result.score is not None and result.tier_triggered != "FAIL_CLOSED"
                                for result in results))
            allow_mean = sum(float(result.score) for result in allow_results) / len(allow_results)
            risk_mean = sum(float(result.score) for result in risk_results) / len(risk_results)
            self.assertGreater(risk_mean, allow_mean)

    def test_timeout_fails_closed(self):
        self.assertIsNotNone(importlib.util.find_spec("yuguard.tier2"))
        from yuguard.tier2 import Tier2LinearFallback
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.json"
            artifact = {"schema_version": 1, "algorithm": "tfidf-char-3-5-l2-logistic",
                        "thresholds": {"allow_below": 0.35, "review_at_or_above": 0.70},
                        "vocabulary": [], "idf": [], "weights": [], "bias": -2.0}
            body = json.dumps(artifact, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            artifact["model_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
            path.write_text(json.dumps(artifact), encoding="utf-8")
            result = Tier2LinearFallback(path, timeout_ms=0).evaluate("redacted turn")
            self.assertEqual(result.decision, "REVIEW")
            self.assertEqual(result.tier_triggered, "FAIL_CLOSED")
            self.assertEqual(result.reason, "tier2_unavailable")


if __name__ == "__main__":
    unittest.main()
