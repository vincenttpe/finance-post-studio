#!/usr/bin/env python3
"""compare_evidence 回歸測試：六種狀態的判定順序與通知邊界。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from compare_evidence import NOTIFY_STATES, compare, main  # noqa: E402


def _rec(**overrides) -> dict:
    base = {
        "source": "official_vendor",
        "status": "OK",
        "source_tier": 1,
        "context_key": "ctx-tw-01",
        "network_profile": {"profile_id": "tw-fixed-01", "region": "TW", "locale": "zh-TW"},
        "content_sha256": "a" * 64,
        "compare_key": ["part_number"],
        "fields": {
            "part_number": {"value_raw": "ABC-123", "value_normalized": "ABC-123"},
            "status": {"value_raw": "Active", "value_normalized": "Active"},
        },
        "evidence": [{"field": "status", "quote": "Product lifecycle: Active"}],
    }
    base.update(overrides)
    return base


class PriorityOrderTest(unittest.TestCase):
    def test_fetch_failure_beats_everything(self):
        a = _rec(status="FETCH_FAILED", failure="HTTP_FORBIDDEN", fields={})
        decision = compare(a, _rec(source="other"))
        self.assertEqual(decision.decision, "FETCH_FAILED")
        self.assertEqual(decision.confidence, 0.0)

    def test_context_change_beats_value_diff(self):
        b = _rec(source="other", context_key="ctx-us-01",
                 fields={"part_number": {"value_normalized": "ABC-123"},
                         "status": {"value_normalized": "Discontinued"}})
        self.assertEqual(compare(_rec(), b).decision, "CONTEXT_CHANGED")

    def test_compare_key_mismatch_is_not_a_value_conflict(self):
        b = _rec(source="other", fields={"part_number": {"value_normalized": "XYZ-999"},
                                         "status": {"value_normalized": "Active"}})
        decision = compare(_rec(), b)
        self.assertEqual(decision.decision, "NEEDS_REVIEW")
        self.assertEqual(decision.differences[0]["field"], "part_number")


class ValueComparisonTest(unittest.TestCase):
    def test_same_source_unchanged_is_match(self):
        self.assertEqual(compare(_rec(), _rec()).decision, "MATCH")

    def test_different_source_agreeing_is_confirmed(self):
        self.assertEqual(compare(_rec(), _rec(source="second_site")).decision, "CONFIRMED")

    def test_value_conflict_is_mismatch(self):
        b = _rec(source="media", source_tier=3,
                 fields={"part_number": {"value_normalized": "ABC-123"},
                         "status": {"value_normalized": "Discontinued"}})
        decision = compare(_rec(), b)
        self.assertEqual(decision.decision, "MISMATCH")
        self.assertEqual(decision.differences[0]["field"], "status")

    def test_tier1_vs_tier1_conflict_goes_to_human(self):
        b = _rec(source="exchange", source_tier=1,
                 fields={"part_number": {"value_normalized": "ABC-123"},
                         "status": {"value_normalized": "Discontinued"}})
        decision = compare(_rec(), b)
        self.assertEqual(decision.decision, "NEEDS_REVIEW")
        self.assertIn("不由模型選邊", decision.reason)


class ConfidenceTest(unittest.TestCase):
    def test_confidence_follows_weaker_source(self):
        b = _rec(source="media", source_tier=3)
        self.assertAlmostEqual(compare(_rec(), b).confidence, 0.4)

    def test_missing_evidence_halves_confidence(self):
        self.assertAlmostEqual(compare(_rec(), _rec(evidence=[])).confidence, 0.5)

    def test_evidence_ids_carry_both_sides(self):
        self.assertEqual(len(compare(_rec(), _rec(source="x")).evidence_ids), 2)


class NotifyBoundaryTest(unittest.TestCase):
    def test_only_two_states_notify(self):
        self.assertEqual(set(NOTIFY_STATES), {"MISMATCH", "NEEDS_REVIEW"})

    def test_fetch_failed_does_not_raise_alarm(self):
        import json as _json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, rec in (("a", _rec(status="FETCH_FAILED", failure="EGRESS_BLOCKED")), ("b", _rec())):
                path = os.path.join(tmp, f"{name}.json")
                with open(path, "w", encoding="utf-8") as fh:
                    _json.dump(rec, fh)
                paths.append(path)
            self.assertEqual(main([paths[0], paths[1], "--json"]), 0)

    def test_mismatch_exits_nonzero(self):
        import json as _json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            b = _rec(source="media", source_tier=3,
                     fields={"part_number": {"value_normalized": "ABC-123"},
                             "status": {"value_normalized": "Discontinued"}})
            paths = []
            for name, rec in (("a", _rec()), ("b", b)):
                path = os.path.join(tmp, f"{name}.json")
                with open(path, "w", encoding="utf-8") as fh:
                    _json.dump(rec, fh)
                paths.append(path)
            self.assertEqual(main(paths), 1)


if __name__ == "__main__":
    unittest.main()
