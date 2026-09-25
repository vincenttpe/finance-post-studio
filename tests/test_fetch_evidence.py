#!/usr/bin/env python3
"""fetch_evidence 回歸測試：層級推導、擷取失敗判定、引文查核與證據交叉比對。"""

import hashlib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from fetch_evidence import (  # noqa: E402
    DEFAULT_TIER,
    MIN_TEXT_CHARS,
    _CHALLENGE_REJECTED,
    _contains_number,
    _evidence_haystack,
    _load_records,
    load_tier_acks,
    tier_drift,
    Fetched,
    apply_extractors,
    list_source_profiles,
    load_companies,
    load_source_profile,
    load_tier_suffixes,
    looks_like_js_shell,
    build_context_key,
    fields_digest,
    normalize_value,
    build_record,
    classify_failure,
    cross_check_intel,
    cross_check_post,
    derive_tier,
    load_tier_registry,
    save_record,
    verify_quote,
    verify_record,
)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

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


_RICH = (
    b"<html><head>"
    b"<meta name='document-revision' content='Rev. 1.4'>"
    b"<script type=\"application/ld+json\">{\"@type\":\"Product\",\"sku\":\"ABC-123\"}</script>"
    b"</head><body><p>Product lifecycle: Active</p>"
    b"<p>\xe5\xbb\xba\xe8\xad\xb0\xe5\x94\xae\xe5\x83\xb9\xef\xbc\x9aNT$16,800</p>"
    + b"<p>filler</p>" * 60 + b"</body></html>"
)


class NormalizeValueTest(unittest.TestCase):
    def test_currency_and_thousands_separator_collapse(self):
        self.assertEqual(normalize_value("NT$16,800"), "16800")
        self.assertEqual(normalize_value("建議售價：NT$ 16,800 元"), "16800")

    def test_fullwidth_digits_fold(self):
        self.assertEqual(normalize_value("１６，８００"), "16800")

    def test_multi_segment_numbers_are_left_alone(self):
        self.assertEqual(normalize_value("2026-08-24"), "2026-08-24")

    def test_plain_text_only_collapses_whitespace(self):
        self.assertEqual(normalize_value("  Active \n"), "Active")

    def test_negative_sign_survives(self):
        """貪婪前綴會把負號當符號吃掉，-1,250.75 靜靜變成正數。"""
        self.assertEqual(normalize_value("-1,250.75"), "-1250.75")
        self.assertEqual(normalize_value("$-500"), "-500")

    def test_identifiers_are_never_turned_into_numbers(self):
        for identifier in ("ABC-123", "Rev. 1.4", "ABC_9", "Q3-2026"):
            self.assertEqual(normalize_value(identifier), identifier)


class ExtractorTest(unittest.TestCase):
    def test_jsonld_meta_regex_and_near(self):
        fields, findings = apply_extractors(_RICH, "text/html", {
            "part_number": "jsonld:sku",
            "revision": "meta:document-revision",
            "price_twd": "regex:NT\\$([\\d,]+)",
            "status": "near:Product lifecycle",
        })
        self.assertEqual(findings, [])
        self.assertEqual(fields["part_number"]["value_raw"], "ABC-123")
        self.assertEqual(fields["revision"]["value_raw"], "Rev. 1.4")
        self.assertEqual(fields["price_twd"]["value_normalized"], "16800")
        self.assertIn("Product lifecycle", fields["status"]["evidence"])

    def test_missing_field_is_fatal_not_guessed(self):
        fields, findings = apply_extractors(_RICH, "text/html", {"stock": "meta:inventory"})
        self.assertEqual(fields, {})
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND"])

    def test_unknown_extractor_kind_rejected(self):
        _, findings = apply_extractors(_RICH, "text/html", {"x": "css:.price"})
        self.assertEqual([f.code for f in findings], ["BAD_EXTRACTOR"])

    def test_malformed_spec_rejected(self):
        _, findings = apply_extractors(_RICH, "text/html", {"x": "nocolon"})
        self.assertEqual([f.code for f in findings], ["BAD_EXTRACTOR"])


class FieldDigestTest(unittest.TestCase):
    def test_digest_ignores_raw_formatting_differences(self):
        a = {"price": {"value_raw": "NT$16,800", "value_normalized": "16800"}}
        b = {"price": {"value_raw": "16800 元", "value_normalized": "16800"}}
        self.assertEqual(fields_digest(a), fields_digest(b))

    def test_digest_changes_when_value_changes(self):
        a = {"price": {"value_normalized": "16800"}}
        b = {"price": {"value_normalized": "17200"}}
        self.assertNotEqual(fields_digest(a), fields_digest(b))

    def test_page_noise_does_not_move_field_digest(self):
        """整頁雜湊會變、欄位雜湊不該變——這是換掉 content_sha256 當變更訊號的理由。"""
        noisy = _RICH + b"<!-- ad-slot-9f3a timestamp=1756000000 -->"
        spec = {"part_number": "jsonld:sku", "revision": "meta:document-revision"}
        first, _ = apply_extractors(_RICH, "text/html", spec)
        second, _ = apply_extractors(noisy, "text/html", spec)
        self.assertNotEqual(hashlib.sha256(_RICH).hexdigest(), hashlib.sha256(noisy).hexdigest())
        self.assertEqual(fields_digest(first), fields_digest(second))


class ContextKeyTest(unittest.TestCase):
    def test_locale_change_changes_context(self):
        tw = build_context_key({"region": "TW", "locale": "zh-TW", "user_agent": "x", "authenticated": False})
        us = build_context_key({"region": "US", "locale": "en-US", "user_agent": "x", "authenticated": False})
        self.assertNotEqual(tw, us)

    def test_profile_id_alone_does_not_change_context(self):
        """context_key 只看真正影響內容的四項，換個標籤不算換脈絡。"""
        base = {"region": "TW", "locale": "zh-TW", "user_agent": "x", "authenticated": False}
        self.assertEqual(build_context_key(base), build_context_key({**base, "profile_id": "renamed"}))


class ExtractIntegrationTest(unittest.TestCase):
    def test_record_carries_field_digest_and_context(self):
        record, findings = build_record(
            Fetched("https://vendor.example.com/p/ABC-123", "https://vendor.example.com/p/ABC-123",
                    200, _RICH, "text/html"),
            source_id="official_vendor", registry={"vendor.example.com": 1},
            profile={"profile_id": "tw-fixed-01", "region": "TW", "locale": "zh-TW"},
            extract={"part_number": "jsonld:sku", "revision": "meta:document-revision"},
            compare_key=["part_number"],
        )
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["source_tier"], 1)
        self.assertEqual(record["fields"]["part_number"]["value_normalized"], "ABC-123")
        self.assertIn("fields_sha256", record)
        self.assertEqual(record["network_profile"]["region"], "TW")
        self.assertFalse(any(f.severity == "FATAL" for f in findings))

    def test_missing_compare_key_blocks_the_record(self):
        record, findings = build_record(
            Fetched("https://vendor.example.com/p", "https://vendor.example.com/p", 200, _RICH, "text/html"),
            source_id="official_vendor", registry={"vendor.example.com": 1},
            extract={"revision": "meta:document-revision"}, compare_key=["part_number"],
        )
        self.assertEqual(record["status"], "UNVERIFIED")
        self.assertTrue(any(f.code == "MISSING_COMPARE_KEY" for f in findings))


# 依 federalreserve.gov/feeds/press_monetary.xml 的實際結構建模（2026-08-24 抓取的
# 快照）：channel 層只有 title / link / description / language，**沒有 lastBuildDate、
# 也沒有 channel 層的 pubDate**；時間只存在於每個 item。原本的 profile 寫成
# channel/lastBuildDate，第一次真實擷取就 FIELD_NOT_FOUND。
_RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<title>FRB: Press Releases - Monetary Policy</title>
<link>https://www.federalreserve.gov/</link>
<description>Monetary policy press releases</description>
<language>en-us</language>
<item><title>FOMC statement</title><link>https://www.federalreserve.gov/a.htm</link>
<guid>https://www.federalreserve.gov/a.htm</guid><category>Monetary Policy</category>
<pubDate>Mon, 24 Aug 2026 14:00:00 EST</pubDate>
<description>The Federal Reserve issued its statement.</description></item>
<item><title>Older release</title><link>https://www.federalreserve.gov/b.htm</link>
<guid>https://www.federalreserve.gov/b.htm</guid><category>Monetary Policy</category>
<pubDate>Wed, 29 Jul 2026 14:00:00 EST</pubDate>
<description>Earlier statement.</description></item>
</channel></rss>"""


class XmlExtractorTest(unittest.TestCase):
    def test_reaches_first_item_not_channel_title(self):
        """RSS 的第一個 <title> 是頻道標題；regex 會拿錯，XML 解析不會。"""
        fields, findings = apply_extractors(_RSS, "application/xml", {
            "latest_title": "xml:channel/item/title",
            "latest_link": "xml:channel/item/link",
            "latest_pub_date": "xml:channel/item/pubDate",
        })
        self.assertEqual(findings, [])
        self.assertEqual(fields["latest_title"]["value_raw"], "FOMC statement")
        self.assertEqual(fields["latest_link"]["value_raw"], "https://www.federalreserve.gov/a.htm")
        self.assertEqual(fields["latest_pub_date"]["value_raw"], "Mon, 24 Aug 2026 14:00:00 EST")

    def test_channel_level_timestamp_really_is_absent(self):
        """釘住 profile 改動的理由：這個 feed 沒有 channel 層的時間欄位。"""
        _, findings = apply_extractors(_RSS, "application/xml", {
            "a": "xml:channel/lastBuildDate", "b": "xml:channel/pubDate",
        })
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND", "FIELD_NOT_FOUND"])

    def test_date_normalization_leaves_rfc822_alone(self):
        """pubDate 是 RFC 822 字串，正規化不得把它折成數字。"""
        fields, _ = apply_extractors(_RSS, "application/xml", {"d": "xml:channel/item/pubDate"})
        self.assertEqual(fields["d"]["value_normalized"], "Mon, 24 Aug 2026 14:00:00 EST")

    def test_regex_on_the_same_feed_would_grab_the_channel_title(self):
        """釘住換掉 regex 的理由：同一份 feed 用 regex 會拿到頻道標題。"""
        fields, _ = apply_extractors(_RSS, "application/xml",
                                     {"latest_title": "regex:<title>([^<]+)</title>"})
        self.assertEqual(fields["latest_title"]["value_raw"], "FRB: Press Releases - Monetary Policy")

    def test_missing_path_is_reported_not_guessed(self):
        _, findings = apply_extractors(_RSS, "application/xml", {"x": "xml:channel/nope"})
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND"])

    def test_malformed_xml_does_not_raise(self):
        _, findings = apply_extractors(b"<rss><unclosed>", "application/xml", {"x": "xml:a/b"})
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND"])


class SourceProfileLoadingTest(unittest.TestCase):
    def test_shipped_profiles_are_listed(self):
        self.assertIn("fed-press", list_source_profiles())

    def test_fed_press_profile_is_wired_for_xml(self):
        profile = load_source_profile("fed-press")
        self.assertEqual(profile["extract"]["latest_title"], "xml:channel/item/title")
        self.assertEqual(profile["extract"]["latest_pub_date"], "xml:channel/item/pubDate")
        self.assertNotIn("updated_at", profile["extract"])
        self.assertEqual(profile["compare_key"], ["latest_link"])
        self.assertTrue(profile["url"].startswith("https://"))

    def test_unknown_profile_returns_none(self):
        self.assertIsNone(load_source_profile("no-such-profile"))

    def test_first_party_subdomains_inherit_tier_one(self):
        """investor./pr. 子網域要靠父網域登錄拿到第 1 層，不必逐一登錄。"""
        registry = load_tier_registry()
        for name in ("tsmc-monthly-revenue", "tsmc-quarterly", "tsmc-press", "twse-monthly-revenue"):
            profile = load_source_profile(name)
            self.assertIsNotNone(profile, name)
            self.assertEqual(derive_tier(profile["url"], registry)[0], 1, name)

    def test_new_profiles_ship_without_extract_rules(self):
        """紀律：沒看過真實內容就不寫擷取規則，否則是製造假失敗。"""
        for name in ("tsmc-monthly-revenue", "tsmc-quarterly", "tsmc-press",
                     "twse-monthly-revenue", "menlo-llm-market", "aa-claude-opus-5"):
            self.assertNotIn("extract", load_source_profile(name), name)

    def test_every_non_example_profile_has_url_and_network_profile(self):
        for name in list_source_profiles():
            profile = load_source_profile(name)
            if profile.get("example"):
                continue
            self.assertTrue(profile.get("url", "").startswith("https://"), name)
            self.assertIn("region", profile.get("network_profile", {}), name)


class EvidenceRoundTripTest(unittest.TestCase):
    """--verify 必須能回驗每一種擷取器留下的證據。

    這是實跑真實 feed 時才發現的洞：xml/jsonld 原本存「路徑=值」、meta/regex 存原始
    標籤，而回驗一律拿去跟「去標籤後的文字」比，於是完全沒被竄改的紀錄也會報
    QUOTE_NOT_FOUND——假警報比不警報更傷，因為它會訓練人忽略這個訊號。
    """

    def _round_trip(self, body: bytes, content_type: str, extract: dict) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            record, findings = build_record(
                Fetched("https://vendor.example.com/p", "https://vendor.example.com/p",
                        200, body, content_type),
                source_id="vendor", registry={"vendor.example.com": 1}, extract=extract,
            )
            self.assertFalse([f for f in findings if f.severity == "FATAL"], findings)
            self.assertEqual(record["status"], "OK")
            path, _ = save_record(record, body, evidence_dir=os.path.join(tmp, "e"),
                                  snapshot_dir=os.path.join(tmp, "s"))
            return verify_record(path)

    def test_xml_evidence_round_trips(self):
        self.assertEqual(
            self._round_trip(_RSS, "application/xml", {"t": "xml:channel/item/title"}), []
        )

    def test_meta_and_jsonld_and_regex_evidence_round_trip(self):
        self.assertEqual(
            self._round_trip(_RICH, "text/html", {
                "part_number": "jsonld:sku",
                "revision": "meta:document-revision",
                "price": "regex:NT\\$([\\d,]+)",
            }),
            [],
        )

    def test_near_evidence_round_trips(self):
        self.assertEqual(
            self._round_trip(_RICH, "text/html", {"status": "near:Product lifecycle"}), []
        )

    def test_scope_is_recorded_per_evidence_entry(self):
        record, _ = build_record(
            Fetched("https://vendor.example.com/p", "https://vendor.example.com/p",
                    200, _RICH, "text/html"),
            source_id="vendor", registry={"vendor.example.com": 1},
            extract={"part_number": "jsonld:sku", "status": "near:Product lifecycle"},
        )
        scopes = {e["field"]: e["scope"] for e in record["evidence"]}
        self.assertEqual(scopes["part_number"], "markup")
        self.assertEqual(scopes["status"], "text")


class ExtractorEvidenceVerificationTest(unittest.TestCase):
    """擷取器的證據靠「重跑擷取器比值」回驗，不是子字串搜尋。

    子字串搜尋在兩個常見的 XML 情境下都會失敗，而且兩者失敗在不同的面上——
    所以「猜哪個面」永遠有一半會錯：
      - CDATA：值在原始標記裡（可搜），但整段 <![CDATA[...]]> 會被標籤 regex
        吃掉，去標籤文字裡找不到。
      - 實體轉義：ElementTree 還原成 & ，但原始標記裡是 &amp;，兩個面都找不到。
    """

    _CDATA = (b'<?xml version="1.0"?><rss version="2.0"><channel><item>'
              b'<title>Release</title>'
              b'<link><![CDATA[https://www.federalreserve.gov/a.htm]]></link>'
              b'</item></channel></rss>')
    _ENTITY = (b'<?xml version="1.0"?><rss version="2.0"><channel><item>'
               b'<title>Banks &amp; Credit Unions</title>'
               b'</item></channel></rss>')

    def _round_trip(self, body: bytes, extract: dict) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            record, findings = build_record(
                Fetched("https://www.federalreserve.gov/f.xml",
                        "https://www.federalreserve.gov/f.xml", 200, body, "application/xml"),
                source_id="fed", registry={"federalreserve.gov": 1}, extract=extract,
            )
            self.assertFalse([f for f in findings if f.severity == "FATAL"], findings)
            path, _ = save_record(record, body, evidence_dir=os.path.join(tmp, "e"),
                                  snapshot_dir=os.path.join(tmp, "s"))
            return verify_record(path)

    def test_cdata_value_round_trips(self):
        url = "https://www.federalreserve.gov/a.htm"
        # 子字串搜尋在去標籤文字面上找不到——這就是先前假警報的來源。
        self.assertFalse(verify_quote(self._CDATA, url, "application/xml", scope="text"))
        self.assertEqual(self._round_trip(self._CDATA, {"latest_link": "xml:channel/item/link"}), [])

    def test_entity_escaped_value_round_trips(self):
        value = "Banks & Credit Unions"
        # 實體轉義時兩個面都找不到，子字串搜尋在這裡根本無解。
        self.assertFalse(verify_quote(self._ENTITY, value, "application/xml", scope="text"))
        self.assertFalse(verify_quote(self._ENTITY, value, "application/xml", scope="markup"))
        self.assertEqual(self._round_trip(self._ENTITY, {"t": "xml:channel/item/title"}), [])

    def test_changed_value_in_snapshot_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _ = build_record(
                Fetched("https://www.federalreserve.gov/f.xml",
                        "https://www.federalreserve.gov/f.xml", 200, self._CDATA, "application/xml"),
                source_id="fed", registry={"federalreserve.gov": 1},
                extract={"latest_link": "xml:channel/item/link"},
            )
            path, snapshot = save_record(record, self._CDATA, evidence_dir=os.path.join(tmp, "e"),
                                         snapshot_dir=os.path.join(tmp, "s"))
            with open(snapshot, "wb") as fh:
                fh.write(self._CDATA.replace(b"/a.htm", b"/hijacked.htm"))
            codes = {f.code for f in verify_record(path)}
            self.assertIn("HASH_MISMATCH", codes)
            self.assertIn("VALUE_CHANGED", codes)


class JsShellDetectionTest(unittest.TestCase):
    """抓到 200、體積很大，但實質內容還沒渲染——TOO_SHORT 擋不到這種。

    實例：platform.claude.com 的文件頁回 1.16 MB，內文卻是一整排 Loading 佔位，
    文字佔比 0.025。這種紀錄 status 是 OK，最容易被讀成「查證過了」。
    """

    # 真實的殼是「大量標記、極少文字」。早一版的 fixture 塞了六萬個字元的內文，
    # 文字佔比接近 1，當然不會被判為殼——錯的是 fixture 不是啟發式。
    _SHELL = (b"<html><body>"
              + b'<div class="skeleton" data-id="0123456789abcdef" aria-hidden="true"></div>' * 800
              + b"<span>Loading</span>" * 16
              + b"</body></html>")

    def test_large_page_of_placeholders_is_flagged(self):
        self.assertTrue(looks_like_js_shell(self._SHELL, "text/html"))

    def test_text_dense_page_is_not_flagged(self):
        article = b"<html><body><p>" + ("實質內容。" * 8000).encode() + b"</p></body></html>"
        self.assertFalse(looks_like_js_shell(article, "text/html"))

    def test_small_page_never_flagged(self):
        self.assertFalse(looks_like_js_shell(b"<html><body>Loading</body></html>", "text/html"))

    def test_single_loading_mention_is_not_enough(self):
        body = b"<html><body><p>Loading times improved.</p>" + b"<i>" + b"b" * 60_000 + b"</i></body></html>"
        self.assertFalse(looks_like_js_shell(body, "text/html"))


class UnverifiedButFetchedTest(unittest.TestCase):
    def test_fetch_without_any_verified_field_warns(self):
        """抓到不等於查核到。這筆紀錄不授權任何數字，只是一份快照。"""
        body = b"<html><body>" + b"<p>plain</p>" * 80 + b"</body></html>"
        record, findings = build_record(
            Fetched("https://menlovc.com/x", "https://menlovc.com/x", 200, body, "text/html"),
            source_id="menlo", registry=load_tier_registry(),
        )
        self.assertEqual(record["status"], "OK")
        self.assertEqual(record["fields"], {})
        codes = [f.code for f in findings]
        self.assertIn("NO_FIELDS_VERIFIED", codes)
        self.assertFalse([f for f in findings if f.severity == "FATAL"])

    def test_verified_field_clears_the_warning(self):
        body = b"<html><body><p>Anthropic holds 40% of enterprise LLM API spend.</p>" + b"<p>x</p>" * 80 + b"</body></html>"
        _, findings = build_record(
            Fetched("https://menlovc.com/x", "https://menlovc.com/x", 200, body, "text/html"),
            source_id="menlo", registry=load_tier_registry(),
            quotes={"share": "Anthropic holds 40% of enterprise LLM API spend."},
        )
        self.assertNotIn("NO_FIELDS_VERIFIED", [f.code for f in findings])


class JsonExtractorTest(unittest.TestCase):
    """公開資料 API 一支涵蓋全體上市公司，靠選列取出某一家。"""

    _API = ('[{"公司代號":"2330","公司名稱":"台積電","當月營收":"467580548"},'
            '{"公司代號":"2454","公司名稱":"聯發科","當月營收":"61234567"}]').encode()

    def test_select_row_by_key(self):
        fields, findings = apply_extractors(self._API, "application/json", {
            "revenue": "json:[公司代號=2330].當月營收",
            "name": "json:[公司代號=2454].公司名稱",
        })
        self.assertEqual(findings, [])
        self.assertEqual(fields["revenue"]["value_raw"], "467580548")
        self.assertEqual(fields["name"]["value_raw"], "聯發科")

    def test_absent_code_is_reported_not_guessed(self):
        _, findings = apply_extractors(self._API, "application/json",
                                       {"x": "json:[公司代號=9999].當月營收"})
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND"])

    def test_nested_dict_path(self):
        body = b'{"result":{"data":{"value":"42"}}}'
        fields, _ = apply_extractors(body, "application/json", {"v": "json:result.data.value"})
        self.assertEqual(fields["v"]["value_normalized"], "42")

    def test_malformed_json_does_not_raise(self):
        _, findings = apply_extractors(b"{not json", "application/json", {"x": "json:a"})
        self.assertEqual([f.code for f in findings], ["FIELD_NOT_FOUND"])

    def test_json_evidence_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            record, _ = build_record(
                Fetched("https://openapi.twse.com.tw/v1/x", "https://openapi.twse.com.tw/v1/x",
                        200, self._API, "application/json"),
                source_id="twse", registry=load_tier_registry(),
                extract={"revenue": "json:[公司代號=2330].當月營收"},
            )
            self.assertEqual(record["source_tier"], 1)
            path, _ = save_record(record, self._API, evidence_dir=os.path.join(tmp, "e"),
                                  snapshot_dir=os.path.join(tmp, "s"))
            self.assertEqual(verify_record(path), [])


class GovernmentSuffixTierTest(unittest.TestCase):
    """各國官方揭露系統：逐一登錄不可能窮舉，字尾規則補上其餘。"""

    def test_registered_disclosure_systems_are_tier_one(self):
        registry, suffixes = load_tier_registry(), load_tier_suffixes()
        for url in ("https://www.sec.gov/edgar",
                    "https://disclosure2.edinet-fsa.go.jp/",
                    "https://www.cninfo.com.cn/",
                    "https://dart.fss.or.kr/",
                    "https://www.ecb.europa.eu/",
                    "https://www.tpex.org.tw/"):
            self.assertEqual(derive_tier(url, registry, suffixes)[0], 1, url)

    def test_unlisted_government_domain_still_derives_tier_one(self):
        registry, suffixes = load_tier_registry(), load_tier_suffixes()
        tier, why = derive_tier("https://www.mof.go.jp/x", registry, suffixes)
        self.assertEqual(tier, 1)
        self.assertIn("字尾", why)

    def test_explicit_registration_beats_suffix(self):
        """保留個別降級的能力：某個 .gov 子網域若只是公關頁，可單獨降級。"""
        tier, why = derive_tier("https://pr.example.gov/x", {"example.gov": 3}, {".gov": 1})
        self.assertEqual(tier, 3)
        self.assertIn("登錄為第 3 層", why)

    def test_suffix_must_be_anchored_at_the_end(self):
        """.gov 不得匹配 evil-gov.com 這類冒充網域。"""
        self.assertEqual(derive_tier("https://evil-gov.com/x", {}, {".gov": 1})[0], DEFAULT_TIER)
        self.assertEqual(derive_tier("https://gov.attacker.net/x", {}, {".gov": 1})[0], DEFAULT_TIER)

    def test_longest_suffix_wins(self):
        self.assertEqual(derive_tier("https://a.gov.uk/x", {}, {".gov": 3, ".gov.uk": 1})[0], 1)


class CompanyRegistryTest(unittest.TestCase):
    def test_requested_companies_are_registered(self):
        companies = load_companies()
        for code in ("2330", "2303", "2454", "3034", "2379", "3711",
                     "2308", "2357", "2377", "2376", "2353"):
            self.assertIn(code, companies, code)

    def test_segments_come_from_the_taxonomy_enum(self):
        """鏈段必須是 taxonomy 的合法值，否則週報的 taiwan_segments 會被 validate_intel 擋。"""
        from validate_intel import load_taxonomy
        allowed = load_taxonomy()["all_segments"]
        for code, info in load_companies().items():
            for segment in info.get("segments", []):
                self.assertIn(segment, allowed, f"{code} {segment}")

    def test_unmappable_company_is_left_empty_with_a_note(self):
        """宏碁本業無對應鏈段——留空並記註記，不硬塞一個看起來合理的。"""
        acer = load_companies()["2353"]
        self.assertEqual(acer["segments"], [])
        self.assertTrue(acer.get("segment_note"))


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------
# cross_check_post：貼文/報告裡 [evidence:<id>] 綁定的紀錄層查核
# --------------------------------------------------------------------------

_PID = "0123456789abcdef"
_PID3 = "1111111111111111"


def _post_record(rid, *, tier=1, quote="資本開支 676 億元", status="OK", field="capex", extra=None):
    record = {
        "source": "test",
        "url": "https://example.com/ir",
        "source_tier": tier,
        "status": status,
        "content_sha256": rid + "f" * (64 - len(rid)),
    }
    if status == "OK":
        record["fields"] = {}
        record["evidence"] = [{"field": field, "quote": quote, "scope": "text"}]
        if extra:
            record["evidence"].extend(extra)
    else:
        record["failure"] = "HTTP_FORBIDDEN"
    return record


def _post_codes(text, records):
    return {(f.severity, f.code) for f in cross_check_post(text, records)}


class CrossCheckPostTests(unittest.TestCase):
    def test_first_tier_number_in_quote_has_no_fatal(self):
        """弱形態（不帶欄位名）：沒有 FATAL，但會被提醒這是弱形態。"""
        text = f"該季資本開支 676 億元 [evidence:{_PID}]，接近前一年水位。"
        codes = _post_codes(text, [_post_record(_PID)])
        self.assertEqual(codes, {("WARN", "BINDING_NO_FIELD")})

    def test_strong_form_is_completely_clean(self):
        """帶欄位名且該欄位的引文裡有這個數字——這是本介面的完整形態。"""
        text = f"該季資本開支 676 億元 [evidence:{_PID}#capex]，接近前一年水位。"
        self.assertEqual(cross_check_post(text, [_post_record(_PID)]), [])

    def test_strong_form_blocks_same_number_different_subject(self):
        """同一筆來源裡別的欄位剛好有這個數字，不得替本主張背書。

        這是 `docs/SKILL_ASSESSMENT_2026-09.md` 建議案 #1 點名的「同一個數字、不同對象」：
        弱形態會放行（整筆紀錄當 haystack），強形態限定欄位才擋得下來。
        """
        record = _post_record(
            _PID, field="headcount", quote="staff attrition was 40% last year",
            extra=[{"field": "margin", "quote": "gross margin was 51%", "scope": "text"}],
        )
        text_weak = f"毛利率 40% [evidence:{_PID}]。"
        text_strong = f"毛利率 40% [evidence:{_PID}#margin]。"
        self.assertNotIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), _post_codes(text_weak, [record]))
        self.assertIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), _post_codes(text_strong, [record]))

    def test_cjk_scale_downgrade_applies_to_the_strong_form_too(self):
        """**已知缺口**：帶萬/億/兆的數字對不上，即使指定了欄位也只是 WARN。

        理由是單位換算是合法的 FP 來源（`3.2 兆元` vs 紀錄裡的 `3,200,000`），而 FATAL
        的門檻是「近零 FP」。代價是中文財經寫法裡多數大數字落在這個降級分支裡——
        這是刻意的漏抓，不是「查過了沒事」。
        """
        record = _post_record(_PID, field="capex", quote="capex was 3,200,000 million")
        codes = _post_codes(f"資本支出 3.2 兆元 [evidence:{_PID}#capex]。", [record])
        self.assertIn(("WARN", "VALUE_NOT_IN_EVIDENCE"), codes)
        self.assertNotIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), codes)

    def test_unknown_field_name_is_fatal(self):
        """綁到紀錄沒有的欄位——寧可紅，不可以退回整筆比對（那等於偷偷降級成弱形態）。"""
        text = f"該季資本開支 676 億元 [evidence:{_PID}#revenue]。"
        self.assertIn(("FATAL", "FIELD_NOT_IN_EVIDENCE"), _post_codes(text, [_post_record(_PID)]))

    def test_missing_record_is_fatal(self):
        text = f"該季資本開支 676 億元 [evidence:{_PID}]。"
        self.assertIn(("FATAL", "NO_EVIDENCE"), _post_codes(text, []))

    def test_failed_fetch_cannot_back_a_number(self):
        """擷取失敗 ≠ 資料變更：綁到一筆失敗紀錄不得成文。"""
        text = f"該季資本開支 676 億元 [evidence:{_PID}]。"
        records = [_post_record(_PID, status="FETCH_FAILED")]
        self.assertIn(("FATAL", "EVIDENCE_NOT_OK"), _post_codes(text, records))

    def test_number_absent_from_evidence_is_fatal(self):
        text = f"市占率 40% [evidence:{_PID}]。"
        records = [_post_record(_PID, quote="revenue was 1,234 million")]
        self.assertIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), _post_codes(text, records))

    def test_cjk_scale_mismatch_is_only_a_warning(self):
        """帶萬/億/兆的數字對不上，可能只是單位換算——換算不由機器猜，轉人工。"""
        text = f"資本支出 3.2 兆元 [evidence:{_PID}]。"
        records = [_post_record(_PID, quote="capex was 3,200,000 million")]
        codes = _post_codes(text, records)
        self.assertIn(("WARN", "VALUE_NOT_IN_EVIDENCE"), codes)
        self.assertNotIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), codes)

    def test_digit_boundary_blocks_substring_match(self):
        """`40` 不可以命中 `1940`——不然任何數字都能找到「出處」。"""
        text = f"市占率 40% [evidence:{_PID}]。"
        records = [_post_record(_PID, quote="founded in 1940 and still going")]
        self.assertIn(("FATAL", "VALUE_NOT_IN_EVIDENCE"), _post_codes(text, records))

    def test_third_tier_written_as_fact_is_fatal(self):
        text = f"該季資本開支 676 億元 [evidence:{_PID3}]。"
        records = [_post_record(_PID3, tier=3)]
        self.assertIn(("FATAL", "TIER_NOT_FIRST"), _post_codes(text, records))

    def test_third_tier_with_attribution_is_warning(self):
        text = f"某財經媒體報導，該季資本開支 676 億元 [evidence:{_PID3}]。"
        records = [_post_record(_PID3, tier=3)]
        codes = _post_codes(text, records)
        self.assertIn(("WARN", "TIER_NOT_FIRST"), codes)
        self.assertNotIn(("FATAL", "TIER_NOT_FIRST"), codes)

    def test_every_sentence_is_checked_not_only_the_first(self):
        """同一個數字綁同一筆來源出現兩次時，後面那句寫死也要被看見。

        綁定在語法層是去重的（同一個 (值, id) 只留一筆），所以這裡如果只看第一句，
        「先轉述一次、後面直接寫死」會靜靜通過。
        """
        text = (
            f"某財經媒體報導，該季資本開支 676 億元 [evidence:{_PID3}]。\n"
            f"該季資本開支 676 億元 [evidence:{_PID3}]，已經是常態。"
        )
        records = [_post_record(_PID3, tier=3)]
        self.assertIn(("FATAL", "TIER_NOT_FIRST"), _post_codes(text, records))

    def test_unbound_number_is_reported(self):
        text = f"該季資本開支 676 億元 [evidence:{_PID}]，毛利率 51% 沒綁。"
        self.assertIn(("WARN", "NO_BINDING"), _post_codes(text, [_post_record(_PID)]))

    def test_no_numbers_no_findings(self):
        self.assertEqual(cross_check_post("這篇沒有任何具體數字。", []), [])

    def test_teardown_binding_line_is_not_body_text(self):
        """綁定宣告列不是本文——不遮蔽的話，每一筆第三層綁定都會被誤判成寫死。

        2026-09-22 第一次真實使用時踩到：導讀本文那一句有「指出」與「第三層」兩個
        轉述標記、應該只是 WARN，卻因為素材拆解裡的「數字綁定：22% [evidence:…]」
        那一列沒有轉述語而變成 FATAL。
        """
        text = (
            "素材拆解\n"
            f"- 數字綁定：40% [evidence:{_PID3}#capex]\n"
            "\n"
            f"某研究機構指出，該比重約為 40% [evidence:{_PID3}#capex]（第三層）。"
        )
        codes = _post_codes(text, [_post_record(_PID3, tier=3, quote="share was 40% of wafer input")])
        self.assertIn(("WARN", "TIER_NOT_FIRST"), codes)
        self.assertNotIn(("FATAL", "TIER_NOT_FIRST"), codes)

    def test_registered_research_and_ir_domains(self):
        """2026-09-22 人工裁定登錄：研究機構第二層、公司 IR 第一層。

        裸網域就涵蓋子網域（derive_tier 會走父網域取最長匹配），所以
        www.trendforce.com 與 investors.micron.com 不必各登錄一次。
        ⚠️ globenewswire.com 刻意不登錄：那是任何人都能發稿的通訊社網域，
        公司自己的新聞稿要引 micron.com 才拿得到第一層。
        """
        registry, suffixes = load_tier_registry(), load_tier_suffixes()
        for url, tier in (
            ("https://www.trendforce.com/presscenter/news/x.html", 2),
            ("https://trendforce.com/x", 2),
            ("https://investors.micron.com/static-files/x", 1),
            ("https://www.micron.com/about", 1),
            ("https://www.globenewswire.com/news-release/x.html", DEFAULT_TIER),
        ):
            with self.subTest(url=url):
                self.assertEqual(derive_tier(url, registry, suffixes)[0], tier)


class TierClaimBackingTests(unittest.TestCase):
    """拆解宣稱的層級要有紀錄背書——`SKILL.md:158` 的「別靠拆解充數」的執行層。

    ⚠️ 嚴重度刻意是 WARN：誠實揭露（「第一層但擷取工具遭拒、無留存快照」）與心存僥倖
    在文字上分不開，用 FATAL 等於懲罰我們想要的行為。第一版寫 FATAL，當場擋下當天
    最誠實的那一份草稿。也刻意**不**靠認「無留存快照」這類字眼放行——那會變成
    「說對咒語就過」，而措辭是自由文字。
    """

    TEARDOWN = ("素材拆解\n"
                "- 事實候選（可溯源）：某數字\n"
                "- 來源層級：{tier}\n"
                "- 數字綁定：22% [evidence:{rid}#share]\n"
                "\n正文：比重是 22%。非投資建議。\n")

    @staticmethod
    def _record(tier):
        return {"content_sha256": "a" * 64, "status": "OK", "source_tier": tier,
                "url": "https://example.com/x", "fields": {"share": "22%"},
                "evidence": [{"field": "share", "quote": "22%"}]}

    def _codes(self, tier_text, record_tier):
        text = self.TEARDOWN.format(tier=tier_text, rid="a" * 16)
        return {f.code for f in cross_check_post(text, [self._record(record_tier)])}

    def test_claiming_first_tier_without_a_first_tier_record_is_flagged(self):
        self.assertIn("TIER_CLAIM_UNBACKED", self._codes("第一層", 3))

    def test_claiming_first_tier_with_a_first_tier_record_is_clean(self):
        self.assertNotIn("TIER_CLAIM_UNBACKED", self._codes("第一層", 1))

    def test_a_first_tier_record_also_backs_a_second_tier_claim(self):
        """宣稱第二層而手上有第一層，是**更強**不是不符。"""
        self.assertNotIn("TIER_CLAIM_UNBACKED", self._codes("第二層", 1))

    def test_english_tier_claim_is_recognised(self):
        self.assertIn("TIER_CLAIM_UNBACKED", self._codes("first-tier", 3))

    def test_it_is_a_warning_not_a_blocker(self):
        text = self.TEARDOWN.format(tier="第一層", rid="a" * 16)
        hits = [f for f in cross_check_post(text, [self._record(3)])
                if f.code == "TIER_CLAIM_UNBACKED"]
        self.assertEqual([f.severity for f in hits], ["WARN"])

    def test_no_teardown_means_no_claim_to_check(self):
        text = "正文：比重是 22% [evidence:" + "a" * 16 + "#share]。非投資建議。\n"
        self.assertNotIn("TIER_CLAIM_UNBACKED",
                         {f.code for f in cross_check_post(text, [self._record(3)])})

    def test_an_unbound_first_tier_record_does_not_count(self):
        """紀錄存在但沒綁在這篇上，不算背書——否則 `data/evidence/` 裡有一筆第一層，
        之後每一篇都可以自稱第一層。
        """
        text = self.TEARDOWN.format(tier="第一層", rid="a" * 16)
        other = self._record(1)
        other["content_sha256"] = "b" * 64
        codes = {f.code for f in cross_check_post(text, [self._record(3), other])}
        self.assertIn("TIER_CLAIM_UNBACKED", codes)


class TierDriftTests(unittest.TestCase):
    """已存紀錄的層級 vs 現行登錄表。

    紀錄的層級**凍結在抓取當下**，那是刻意的 provenance；抓的是另一件事——
    登錄表後來動了，而「舊紀錄還帶著舊層級」沒有任何東西在提。實案：
    `trendforce.com` 登錄成第二層之前抓的那一筆存著第 3 層，而 `compare_evidence`
    的 `_TIER_CONFIDENCE` 把 3 讀成 0.4、2 讀成 0.7，**兩筆看起來都正常**。
    """

    REGISTRY = {"known.test": 2}

    def _rec(self, tier, *, url="https://www.known.test/a", sha="a"):
        return {"url": url, "final_url": url, "source_tier": tier, "content_sha256": sha * 64}

    def _codes(self, records, acks=None):
        return [f.code for f in tier_drift(records, self.REGISTRY, {}, acks or {})]

    def test_matching_tier_is_silent(self):
        self.assertEqual(self._codes([self._rec(2)]), [])

    def test_drift_without_acknowledgement_is_fatal(self):
        self.assertIn("TIER_DRIFT_UNACKED", self._codes([self._rec(3)]))

    def test_acknowledged_drift_is_clean(self):
        acks = {"a" * 16: {"stored_tier": 3, "current_tier": 2, "reason": "登錄表於抓取後才補上"}}
        self.assertEqual(self._codes([self._rec(3)], acks), [])

    def test_acknowledgement_with_wrong_tiers_is_stale(self):
        """登記表自己會過期：以為登記過了，而事實早就變了。"""
        acks = {"a" * 16: {"stored_tier": 3, "current_tier": 1, "reason": "x"}}
        self.assertIn("TIER_ACK_STALE", self._codes([self._rec(3)], acks))

    def test_placeholder_reason_is_rejected(self):
        acks = {"a" * 16: {"stored_tier": 3, "current_tier": 2, "reason": "待確認"}}
        self.assertIn("TIER_ACK_NO_REASON", self._codes([self._rec(3)], acks))

    def test_empty_reason_is_rejected(self):
        acks = {"a" * 16: {"stored_tier": 3, "current_tier": 2, "reason": "  "}}
        self.assertIn("TIER_ACK_NO_REASON", self._codes([self._rec(3)], acks))

    def test_orphan_acknowledgement_is_reported(self):
        """漂移消失了而登記還留著，會讓人以為還在顧著一件早就不成立的事。"""
        acks = {"f" * 16: {"stored_tier": 3, "current_tier": 2, "reason": "x"}}
        self.assertIn("TIER_ACK_ORPHAN", self._codes([self._rec(2)], acks))

    def test_same_url_with_two_tiers_is_warned(self):
        acks = {"a" * 16: {"stored_tier": 3, "current_tier": 2, "reason": "x"}}
        findings = tier_drift([self._rec(3), self._rec(2, sha="b")], self.REGISTRY, {}, acks)
        split = [f for f in findings if f.code == "SAME_URL_TIER_SPLIT"]
        self.assertEqual([f.severity for f in split], ["WARN"])

    def test_records_without_a_tier_are_skipped_not_guessed(self):
        record = self._rec(2)
        del record["source_tier"]
        self.assertEqual(self._codes([record]), [])

    def test_repo_evidence_store_has_no_unacknowledged_drift(self):
        """真 repo 的閘門。紅了要改登記表或降級登錄，**不是**改已存紀錄。"""
        evidence_dir = os.path.join(_ROOT, "data", "evidence")
        findings = tier_drift(_load_records(evidence_dir), load_tier_registry(), acks=load_tier_acks())
        fatal = [f"{f.code}: {f.message}" for f in findings if f.severity == "FATAL"]
        self.assertEqual(fatal, [], "\n".join(fatal))


class NumberInEvidenceTests(unittest.TestCase):
    """數字比對的兩個洞——都只在英文路徑或「引文與欄位值重複」時出現。

    兩者的後果都是 FATAL（「數字不在引文裡」），也就是**綁對了卻被判成綁錯**，
    而訊息會叫作者去改綁定或改成定性描述。錯的方向比漏報更貴。
    """

    def test_currency_prefixed_value_matches(self):
        """`$23 billion` 是英文的常態寫法；取數字用 match 會在 `$` 就回 None。"""
        hay = _evidence_haystack({
            "evidence": [{"field": "ocf", "quote": "operating cash flow of $23 billion, up 184%"}],
        }, "ocf")
        self.assertTrue(_contains_number(hay, "$23billion"))

    def test_currency_prefix_does_not_defeat_the_digit_boundary(self):
        """對照組：修掉前綴不可以順手把「40 不得命中 1940」那道護欄也弄鬆。"""
        hay = _evidence_haystack({
            "evidence": [{"field": "ocf", "quote": "operating cash flow of $231 billion"}],
        }, "ocf")
        self.assertFalse(_contains_number(hay, "$23billion"))

    def test_quote_and_field_value_are_not_run_together(self):
        """引文與欄位值含同一個數字時，串接後會變 `1990919909`。

        兩個 19909 於是一個前接數字、一個後接數字，前後不接數字那道護欄把
        **確實存在**的數字判成不存在——而那正是綁定該成立的情形。
        """
        hay = _evidence_haystack({
            "evidence": [{
                "field": "atm",
                "quote": "at-the-market program, net of issuance costs 19,909",
                "value": "19,909",
            }],
        }, "atm")
        self.assertTrue(_contains_number(hay, "19909million"))

    def test_boundary_still_rejects_a_longer_number(self):
        """對照組：分隔符不可以把護欄整個讓開。"""
        hay = _evidence_haystack({
            "evidence": [{"field": "x", "quote": "proceeds of 199099"}],
        }, "x")
        self.assertFalse(_contains_number(hay, "19909"))


class ChineseChallengePageTests(unittest.TestCase):
    """中文驗證牆此前會被判成 `status: OK`。

    實案是一個微信公眾號連結：18,165 bytes 的 HTML、抽出來**只有 72 個字**
    （`環境異常 當前環境異常，完成驗證後即可繼續訪問。 去驗證`）。`TOO_SHORT` 擋不住
    （遠超 512 bytes）、`looks_like_js_shell` 也擋不住（需要 ≥50KB）。
    ⚠️ **後果不是少一行提醒**：`cross_check_intel` 只驗 `status == "OK"`，於是
    「這個網址有證據紀錄」對一個我們從來沒讀到的頁面成立。
    """

    def _page(self, text: str) -> bytes:
        # 湊到 512 bytes 以上，否則會先被 TOO_SHORT 擋掉而驗不到這一條
        return ("<html><body><div>" + text + "</div>" + "<span></span>" * 60
                + "</body></html>").encode("utf-8")

    def test_the_real_wechat_wall_is_a_challenge_page(self):
        body = self._page("環境異常 當前環境異常，完成驗證後即可繼續訪問。 去驗證")
        self.assertGreater(len(body), 512)
        self.assertEqual(
            classify_failure(200, "https://mp.weixin.qq.com/s/x", body, "text/html"),
            "CHALLENGE_PAGE",
        )

    def test_simplified_and_traditional_are_both_caught(self):
        for text in ("环境异常，完成验证后即可继续访问", "環境異常，完成驗證後即可繼續訪問"):
            with self.subTest(text=text):
                self.assertEqual(
                    classify_failure(200, "https://x.test/", self._page(text), "text/html"),
                    "CHALLENGE_PAGE",
                )

    def test_legitimate_chinese_prose_is_not_a_challenge_page(self):
        """⚠️ 對照組，而且是量出來的：單獨的「驗證」在語料裡 14 次全是正當用法。

        誤報的代價是把一個好來源整筆標成 FETCH_FAILED，**那比漏判貴**。
        """
        body = self._page(
            "設備、材料企業重點提升客戶驗證效率與批次穩定性；"
            "CONFIRMED 才算交叉驗證通過。已驗證：本文沒有選讀節標記。"
        )
        self.assertIsNone(classify_failure(200, "https://x.test/", body, "text/html"))

    def test_rejected_markers_are_recorded_with_reasons(self):
        """退掉的詞要留理由，而且不可以又出現在啟用清單裡。"""
        from fetch_evidence import _CHALLENGE_MARKERS
        self.assertTrue(_CHALLENGE_REJECTED)
        for term, reason in _CHALLENGE_REJECTED.items():
            with self.subTest(term=term):
                self.assertTrue(reason.strip(), f"{term} 沒有寫理由")
                for form in term.split("／"):
                    self.assertNotIn(form, _CHALLENGE_MARKERS)


class NoTextHeuristicTests(unittest.TestCase):
    """抓到 200、HTML 有料、文字幾乎沒有——驗證牆的補集（不會自己講話的那些）。

    ⚠️ 這一項**只到 WARN**：它是啟發式，誤判的代價（擋掉一個好來源）比漏判大，
    同 `looks_like_js_shell` 的取捨。門檻由 `data/source_health.jsonl` 的 33 筆
    成功探測量出來——真內容的下界是 1,355 字（`federalreserve.gov` 的 profile，
    那一筆有通過查核的引文），最接近門檻的模糊值是 249。
    """

    def _record(self, text: str):
        body = ("<html><body>" + text + "<span></span>" * 60 + "</body></html>").encode("utf-8")
        fetched = Fetched("https://x.test/", "https://x.test/", 200, body, "text/html")
        return build_record(fetched, source_id="s", registry={})

    def test_a_nearly_empty_page_warns(self):
        _, findings = self._record("五個字而已")
        codes = {f.code: f.severity for f in findings}
        self.assertEqual(codes.get("LIKELY_NO_TEXT"), "WARN")

    def test_it_never_becomes_a_failure(self):
        """WARN 不可以升級成 FATAL——那是這條與指紋那條的分界。

        ⚠️ 第一版只斷言 `status == "OK"`，而把嚴重度改成 FATAL 的突變**照樣通過**：
        `build_record` 決定 `status` 的那一行在這幾個 finding 之前，所以升級嚴重度
        不會讓 status 變動——**會產生「status: OK 而帶著一個 FATAL」的紀錄**。
        目前那個位置三個 finding 都是 WARN 所以不是 bug，但這是給下一個人留的陷阱。
        現在同時斷言兩件事，突變才殺得掉。
        """
        record, findings = self._record("五個字而已")
        self.assertEqual(record["status"], "OK")
        self.assertEqual([f.code for f in findings if f.severity == "FATAL"], [])

    def test_real_content_does_not_warn(self):
        _, findings = self._record("內容" * MIN_TEXT_CHARS)
        self.assertNotIn("LIKELY_NO_TEXT", {f.code for f in findings})

    def test_threshold_sits_below_the_measured_floor_of_real_content(self):
        """1,355 是量到的真內容下界（那一筆有通過查核的引文）；門檻必須遠低於它。"""
        self.assertLess(MIN_TEXT_CHARS, 249)
        self.assertGreater(MIN_TEXT_CHARS, 72)
