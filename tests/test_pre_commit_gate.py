#!/usr/bin/env python3
"""pre_commit_gate 回歸測試：只驗新增行、schema 先於證據、擋下無證據的封存。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from pre_commit_gate import _added_from_diff, gate, parse_added_items  # noqa: E402

_URL = "https://www.cnbc.com/2026/08/17/example.html"


def _item(**overrides) -> dict:
    base = {
        "title": "Example event",
        "source_url": _URL,
        "source_tier": 3,
        "event_date": "2026-08-17",
        "companies": ["Example Corp"],
        "event_type": "capex",
        "regions": ["US", "TW"],
        "industries": ["semiconductor"],
        "taiwan_segments": ["晶圓代工"],
        "impact_direction": "轉單",
        "facts": "可溯源事實。",
        "so_what": "共同脈絡。",
        "views": "某分析師認為。",
        "investment_angle": "鏈段層級的受惠結構。",
        "collaboration_angle": "切入點與夥伴類型。",
        "next_signal": "下一個追蹤訊號。",
    }
    base.update(overrides)
    return base


class FixtureContractTest(unittest.TestCase):
    """本檔的 `_item()` 與 `validate_intel.REQUIRED_FIELDS` 必須同步。

    這份 fixture 是第二份寫死必填欄位的地方（另一份在 `test_validate_intel.py`）。
    加欄位時漏改這一份，本檔所有測試會一起紅在 `MISSING_FIELD` 上——訊息指向 fixture
    而不是被測的行為，查起來會繞一圈。這條測試讓那件事一句話講完。
    """

    def test_fixture_covers_every_required_field(self):
        from validate_intel import REQUIRED_FIELDS

        self.assertEqual(set(_item()), set(REQUIRED_FIELDS))


def _evidence_dir(tmp: str, **overrides) -> str:
    record = {"url": _URL, "status": "OK", "source_tier": 3, "content_sha256": "b" * 64}
    record.update(overrides)
    path = os.path.join(tmp, "evidence")
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "rec.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh)
    return path


class DiffParsingTest(unittest.TestCase):
    def test_only_added_lines_survive(self):
        diff = "--- a/x\n+++ b/x\n@@ -0,0 +1 @@\n+kept\n-dropped\n context\n"
        self.assertEqual(_added_from_diff(diff), ["kept"])

    def test_plus_plus_plus_header_not_mistaken_for_content(self):
        self.assertEqual(_added_from_diff("+++ b/data/intel_log.jsonl\n+real\n"), ["real"])


class JsonlParsingTest(unittest.TestCase):
    def test_valid_lines_parse(self):
        items, findings = parse_added_items([json.dumps(_item()), ""])
        self.assertEqual(len(items), 1)
        self.assertEqual(findings, [])

    def test_broken_line_is_fatal_not_skipped(self):
        items, findings = parse_added_items(["{not json"])
        self.assertEqual(items, [])
        self.assertEqual([f.code for f in findings], ["BAD_JSONL"])

    def test_non_object_line_rejected(self):
        _, findings = parse_added_items(["[1, 2]"])
        self.assertEqual([f.code for f in findings], ["BAD_JSONL"])


class GateTest(unittest.TestCase):
    def test_schema_failure_short_circuits_before_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = gate([_item(event_type="not_in_taxonomy")], evidence_dir=_evidence_dir(tmp))
            codes = {f.code for f in findings}
            self.assertIn("BAD_ENUM", codes)
            self.assertNotIn("NO_EVIDENCE", codes)

    def test_valid_item_without_evidence_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = gate([_item()], evidence_dir=os.path.join(tmp, "empty"))
            self.assertIn("NO_EVIDENCE", {f.code for f in findings})

    def test_failed_evidence_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _evidence_dir(tmp, status="FETCH_FAILED", failure="EGRESS_BLOCKED")
            self.assertIn("EVIDENCE_NOT_OK", {f.code for f in gate([_item()], evidence_dir=path)})

    def test_tier_lie_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = gate([_item(source_tier=1)], evidence_dir=_evidence_dir(tmp))
            self.assertIn("TIER_MISMATCH", {f.code for f in findings})

    def test_valid_item_with_matching_evidence_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = gate([_item()], evidence_dir=_evidence_dir(tmp))
            self.assertFalse([f for f in findings if f.severity == "FATAL"])


if __name__ == "__main__":
    unittest.main()
