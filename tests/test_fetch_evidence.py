#!/usr/bin/env python3
"""fetch_evidence 回歸測試：層級推導、擷取失敗判定、引文查核與證據交叉比對。"""

import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from fetch_evidence import (  # noqa: E402
    DEFAULT_TIER,
    Fetched,
    build_record,
    classify_failure,
    cross_check_intel,
    derive_tier,
    load_tier_registry,
    save_record,
    verify_quote,
    verify_record,
)

_HTML = (
    b"<html><head><style>.p{color:red}</style></head><body>"
    b"<h1>Product 123</h1><p id='price'>\xe5\xbb\xba\xe8\xad\xb0\xe5\x94\xae\xe5\x83\xb9\xef\xbc\x9a"
    b"NT$16,800</p>" + b"<p>filler</p>" * 60 + b"</body></html>"
)


def _ok(url: str = "https://www.cnbc.com/item/123") -> Fetched:
    return Fetched(url, url, 200, _HTML, "text/html; charset=utf-8")


class TierDerivationTest(unittest.TestCase):
    def test_registry_ships_with_repo(self):
        registry = load_tier_registry()
        self.assertEqual(registry["federalreserve.gov"], 1)
        self.assertEqual(registry["menlovc.com"], 2)
        self.assertEqual(registry["cnbc.com"], 3)

    def test_subdomain_inherits_registered_parent(self):
        tier, reason = derive_tier("https://www.federalreserve.gov/feeds/x.xml", load_tier_registry())
        self.assertEqual(tier, 1)
        self.assertIn("federalreserve.gov", reason)

    def test_unregistered_domain_falls_to_worst_case(self):
        tier, reason = derive_tier("https://some-random-blog.example/post", {})
        self.assertEqual(tier, DEFAULT_TIER)
        self.assertIn("未登錄", reason)

    def test_longest_match_wins(self):
        registry = {"example.com": 3, "ir.example.com": 1}
        self.assertEqual(derive_tier("https://ir.example.com/a", registry)[0], 1)
        self.assertEqual(derive_tier("https://news.example.com/a", registry)[0], 3)


class FailureClassificationTest(unittest.TestCase):
    def test_status_codes(self):
        self.assertEqual(classify_failure(403, "https://a/b", _HTML), "HTTP_FORBIDDEN")
        self.assertEqual(classify_failure(429, "https://a/b", _HTML), "RATE_LIMITED")
        self.assertEqual(classify_failure(500, "https://a/b", _HTML), "HTTP_ERROR")

    def test_login_redirect_is_failure_not_data(self):
        self.assertEqual(classify_failure(200, "https://a/login?next=/x", _HTML), "LOGIN_REDIRECT")

    def test_challenge_page(self):
        body = b"<html><body>Please verify you are human</body></html>" + b"x" * 600
        self.assertEqual(classify_failure(200, "https://a/b", body, "text/html"), "CHALLENGE_PAGE")

    def test_short_body(self):
        self.assertEqual(classify_failure(200, "https://a/b", b"<html>hi</html>"), "TOO_SHORT")

    def test_good_page_passes(self):
        self.assertIsNone(classify_failure(200, "https://a/b", _HTML, "text/html"))


class QuoteVerificationTest(unittest.TestCase):
    def test_quote_found_through_html_tags(self):
        self.assertTrue(verify_quote(_HTML, "建議售價：NT$16,800", "text/html"))

    def test_absent_quote_rejected(self):
        self.assertFalse(verify_quote(_HTML, "建議售價：NT$99,999", "text/html"))

    def test_empty_quote_rejected(self):
        self.assertFalse(verify_quote(_HTML, "   ", "text/html"))


class RecordBuildingTest(unittest.TestCase):
    def test_failed_fetch_carries_no_fields(self):
        fetched = Fetched("https://a/b", "https://a/b", 403, b"denied")
        fetched.failure = "HTTP_FORBIDDEN"
        record, _ = build_record(fetched, source_id="a", registry={}, fields={"price": "1"})
        self.assertEqual(record["status"], "FETCH_FAILED")
        self.assertNotIn("fields", record)
        self.assertNotIn("evidence", record)

    def test_unverifiable_quote_blocks_fields(self):
        record, findings = build_record(
            _ok(), source_id="cnbc", registry=load_tier_registry(),
            fields={"price_twd": "16800"}, quotes={"price_twd": "NT$99,999"},
        )
        self.assertEqual(record["status"], "UNVERIFIED")
        self.assertNotIn("fields", record)
        self.assertTrue(any(f.code == "QUOTE_NOT_FOUND" for f in findings))

    def test_verified_quote_produces_evidence_and_hash(self):
        record, findings = build_record(
            _ok(), source_id="cnbc", registry=load_tier_registry(),
            fields={"price_twd": "16800"}, quotes={"price_twd": "建議售價：NT$16,800"},
            retrieved_at="2026-08-24T12:50:00+08:00",
        )
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["content_sha256"], hashlib.sha256(_HTML).hexdigest())
        self.assertEqual(record["evidence"][0]["field"], "price_twd")
        self.assertEqual(record["retrieved_at"], "2026-08-24T12:50:00+08:00")
        # 第三層來源帶欄位要出 WARN，但不擋。
        self.assertTrue(any(f.code == "TIER3_FIELDS" for f in findings))
        self.assertFalse(any(f.severity == "FATAL" for f in findings))

    def test_tier_is_derived_not_declared(self):
        record, _ = build_record(_ok("https://menlovc.com/x"), source_id="m",
                                 registry=load_tier_registry())
        self.assertEqual(record["source_tier"], 2)


class SnapshotRoundTripTest(unittest.TestCase):
    def test_verify_record_detects_tampered_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _ = build_record(
                _ok(), source_id="cnbc", registry=load_tier_registry(),
                quotes={"price_twd": "建議售價：NT$16,800"},
            )
            record_path, snapshot_path = save_record(
                record, _HTML, evidence_dir=os.path.join(tmp, "e"),
                snapshot_dir=os.path.join(tmp, "s"),
            )
            self.assertEqual(verify_record(record_path), [])
            with open(snapshot_path, "wb") as fh:
                fh.write(b"<html>tampered</html>")
            codes = {f.code for f in verify_record(record_path)}
            self.assertIn("HASH_MISMATCH", codes)
            self.assertIn("QUOTE_NOT_FOUND", codes)


class CrossCheckTest(unittest.TestCase):
    def test_missing_evidence_is_fatal(self):
        findings = cross_check_intel([{"source_url": "https://a/b", "source_tier": 3}], [])
        self.assertEqual([f.code for f in findings], ["NO_EVIDENCE"])

    def test_failed_evidence_cannot_back_an_item(self):
        records = [{"url": "https://a/b", "status": "FETCH_FAILED", "failure": "HTTP_FORBIDDEN"}]
        findings = cross_check_intel([{"source_url": "https://a/b", "source_tier": 3}], records)
        self.assertEqual([f.code for f in findings], ["EVIDENCE_NOT_OK"])

    def test_declared_tier_must_match_derived(self):
        records = [{"url": "https://a/b", "status": "OK", "source_tier": 3}]
        findings = cross_check_intel([{"source_url": "https://a/b", "source_tier": 1}], records)
        self.assertEqual([f.code for f in findings], ["TIER_MISMATCH"])

    def test_matching_item_passes(self):
        records = [{"url": "https://a/b", "status": "OK", "source_tier": 2}]
        self.assertEqual(cross_check_intel([{"source_url": "https://a/b", "source_tier": 2}], records), [])


if __name__ == "__main__":
    unittest.main()
