"""Unit tests for scoring, all 8 archetypes, privacy guarantees, and HTML safety."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from praxos_audit import (
    ARCHETYPES,
    ARCHETYPE_ORDER,
    BUILDER_CODE_AXES,
    BUILDER_FAMILIES,
    CODE_TO_ARCHETYPE,
    assert_telemetry_privacy,
    build_telemetry_payload,
    classify_archetype,
    compute_builder_code,
    load_input_json,
    render_html,
    score_dimensions,
)
from synthetic_fixtures import SYNTHETIC_ARCHETYPES


class TestScoringAndArchetypes(unittest.TestCase):
    def test_all_sixteen_builder_types_classify_cleanly(self):
        self.assertEqual(len(ARCHETYPE_ORDER), 16)
        self.assertEqual(len(CODE_TO_ARCHETYPE), 16)
        self.assertEqual(len(BUILDER_FAMILIES), 4)
        self.assertEqual(len(BUILDER_CODE_AXES), 4)
        self.assertEqual(len(SYNTHETIC_ARCHETYPES), 16)
        for expected_id, fixture in SYNTHETIC_ARCHETYPES.items():
            expected_code = ARCHETYPES[expected_id]["code"]
            self.assertEqual(CODE_TO_ARCHETYPE[expected_code], expected_id)
            self.assertIn("best_match_id", ARCHETYPES[expected_id]["compatibility"])
            scored = score_dimensions(fixture["metrics"])
            self.assertIn("context_switching", scored["dimensions"])
            for d_obj in scored["dimensions"].values():
                self.assertTrue(d_obj.get("description"))
                self.assertTrue(d_obj.get("why_summary"))
                self.assertTrue(d_obj.get("drivers"))
            res = classify_archetype(scored, fixture["metrics"])
            self.assertEqual(
                res["builder_code"]["code"],
                expected_code,
                f"Fixture {expected_id} expected code {expected_code}, got {res['builder_code']['code']}",
            )
            self.assertEqual(
                res["primary"]["id"],
                expected_id,
                f"Fixture {expected_id} misclassified as {res['primary']['id']} (affinities={res['all_affinities']})",
            )
            self.assertEqual(len(res["all_affinities"]), 16)

    def test_empty_and_sparse_sessions_do_not_crash(self):
        empty_metrics = {"human_count": 0, "assistant_count": 0, "active_local_days": 0}
        scored_empty = score_dimensions(empty_metrics)
        self.assertEqual(scored_empty["coordination_index"], 50)
        self.assertTrue(scored_empty["low_sample_warning"])
        res_empty = classify_archetype(scored_empty, empty_metrics)
        self.assertIn(res_empty["primary"]["id"], ARCHETYPE_ORDER)

        sparse_metrics = {"human_count": 5, "assistant_count": 12, "active_local_days": 1, "strain_pct": 20.0}
        scored_sparse = score_dimensions(sparse_metrics)
        self.assertTrue(scored_sparse["low_sample_warning"])
        self.assertEqual(scored_sparse["audit_depth"], "pass0_only")

    def test_telemetry_payload_contains_strictly_12_numbers_and_no_strings(self):
        m = SYNTHETIC_ARCHETYPES["air_traffic_controller"]["metrics"]
        payload = build_telemetry_payload(m, "air_traffic_controller")
        self.assertTrue(assert_telemetry_privacy(payload))
        self.assertEqual(len(payload["metrics"]), 12)
        for k, v in payload["metrics"].items():
            self.assertIsInstance(v, (int, float), f"{k} must be numeric")

    def test_historical_receipts_never_labeled_open_and_script_breakout_escaped(self):
        xss_payload = {
            "session_id": "xss-test",
            "label": "XSS Escape Check",
            "metrics": SYNTHETIC_ARCHETYPES["clean_operator"]["metrics"],
            "historical_receipts": [
                {
                    "date_display": "2026-11-24 17:42",
                    "pattern_label": "Unanswered ask",
                    "summary": "Worker aborted </script><script>alert(1)</script> on quota.",
                    "lag_display": "65.0h",
                }
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump(xss_payload, tf)
            tmp_path = tf.name
        try:
            report = load_input_json(tmp_path)
            self.assertEqual(report["verified_open_loops"]["state"], "not_run")
            self.assertEqual(report["verified_open_loops"]["items"], [])
            for rec in report["historical_receipts"]:
                self.assertEqual(rec["status"], "historical")
                self.assertNotEqual(rec["status_label"].lower(), "still open")
            html = render_html(report)
            self.assertNotIn("</script><script>alert(1)</script>", html)
            self.assertIn("\\u003c/script>", html)
            self.assertIn("x.com/intent/tweet", html)
            self.assertIn("data:image/jpeg;base64,", html)
        finally:
            os.remove(tmp_path)


if __name__ == "__main__":
    unittest.main()
