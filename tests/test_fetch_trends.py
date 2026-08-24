#!/usr/bin/env python3
"""fetch_trends 回歸測試：去重、關鍵字過濾、日期解析、互動分數、來源載入。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import fetch_trends as ft  # noqa: E402
from fetch_trends import (  # noqa: E402
    Topic,
    _dedupe,
    _matches_query,
    _parse_pubdate,
    _rank_news,
    load_query_presets,
    load_sources,
    parse_args,
)


def _topic(title: str, **kw) -> Topic:
    return Topic(source=kw.get("source", "X"), title=title, url="u", discussion_url="u", **{k: v for k, v in kw.items() if k != "source"})


class TestMatchesQuery(unittest.TestCase):
    def test_none_query_matches(self):
        self.assertTrue(_matches_query(_topic("Fed holds rates"), None))

    def test_case_insensitive_substring(self):
        self.assertTrue(_matches_query(_topic("Fed Holds Rates"), "fed"))

    def test_no_match(self):
        self.assertFalse(_matches_query(_topic("Oil prices rise"), "gold"))

    def test_hn_exempt_from_title_filter(self):
        # HN 已在 Algolia 伺服器端全文過濾；內文命中但標題不含關鍵字的結果不可被丟掉
        self.assertTrue(_matches_query(_topic("Ask HN: thoughts on rates?", source="HN"), "federal reserve"))


class TestDedupe(unittest.TestCase):
    def test_removes_case_insensitive_dupes_preserve_order(self):
        topics = [_topic("Apple"), _topic("apple"), _topic("Banana")]
        out = _dedupe(topics)
        self.assertEqual([t.title for t in out], ["Apple", "Banana"])

    def test_empty(self):
        self.assertEqual(_dedupe([]), [])


class TestParsePubdate(unittest.TestCase):
    def test_valid_rfc822(self):
        self.assertIsInstance(_parse_pubdate("Fri, 26 Jun 2026 21:07:00 GMT"), float)

    def test_none(self):
        self.assertIsNone(_parse_pubdate(None))

    def test_garbage(self):
        self.assertIsNone(_parse_pubdate("not a date"))


class TestEngagement(unittest.TestCase):
    def test_comments_weighted_double(self):
        self.assertEqual(_topic("x", score=10, num_comments=3).engagement(), 16)


class TestPreset(unittest.TestCase):
    """--preset：多關鍵字 OR 過濾（導讀模式選題用）。"""

    def test_keywords_or_match(self):
        kw = ("Taiwan", "TSMC", "supply chain")
        self.assertTrue(_matches_query(_topic("TSMC raises US investment"), None, kw))
        self.assertTrue(_matches_query(_topic("Asia supply chain shifts"), None, kw))
        self.assertFalse(_matches_query(_topic("Oil prices rise"), None, kw))

    def test_keywords_case_insensitive(self):
        self.assertTrue(_matches_query(_topic("taiwan chipmakers rally"), None, ("Taiwan",)))

    def test_keywords_take_precedence_over_query(self):
        # preset 與 query 互斥由 argparse 擋；函數層 keywords 優先
        self.assertTrue(_matches_query(_topic("TSMC news"), "gold", ("TSMC",)))

    def test_hn_exempt_with_keywords(self):
        self.assertTrue(_matches_query(_topic("Ask HN: chips?", source="HN"), None, ("Taiwan",)))

    def test_load_query_presets_returns_taiwan(self):
        presets = load_query_presets()
        self.assertIn("taiwan-supply-chain", presets)
        self.assertTrue(all(isinstance(k, str) for k in presets["taiwan-supply-chain"]))

    def test_load_query_presets_fallback_on_missing_file(self):
        original = ft.SOURCES_FILE
        try:
            ft.SOURCES_FILE = "/nonexistent/sources.json"
            self.assertEqual(load_query_presets(), {k: tuple(v) for k, v in ft._FALLBACK_QUERY_PRESETS.items()})
        finally:
            ft.SOURCES_FILE = original

    def test_load_query_presets_rejects_empty_string_keyword(self):
        # 空字串 keyword 會讓 OR 過濾退化成「全部通過」，整組拒收改用 fallback
        self._with_sources({"query_presets": {"bad": ["Taiwan", ""]}}, self._assert_fallback_presets)

    def test_load_query_presets_non_dict_toplevel_falls_back(self):
        self._with_sources(["not", "an", "object"], self._assert_fallback_presets)

    def test_load_sources_non_dict_toplevel_falls_back(self):
        def check():
            feeds, subs = load_sources()
            self.assertEqual(feeds, dict(ft._FALLBACK_NEWS_FEEDS))
            self.assertEqual(subs, ft._FALLBACK_SUBREDDITS)

        self._with_sources(["not", "an", "object"], check)

    def test_main_unknown_preset_returns_2(self):
        # 在 collect 之前就返回，不觸網路
        self.assertEqual(ft.main(["--preset", "nonexistent"]), 2)

    def _assert_fallback_presets(self):
        self.assertEqual(
            load_query_presets(),
            {k: tuple(v) for k, v in ft._FALLBACK_QUERY_PRESETS.items()},
        )

    def _with_sources(self, payload, check):
        """把 SOURCES_FILE 指到含 payload 的暫存檔後執行 check。"""
        import json as _json
        import tempfile

        original = ft.SOURCES_FILE
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=True) as fh:
            _json.dump(payload, fh)
            fh.flush()
            try:
                ft.SOURCES_FILE = fh.name
                check()
            finally:
                ft.SOURCES_FILE = original

    def test_preset_and_query_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            parse_args(["--preset", "taiwan-supply-chain", "--query", "Fed"])

    def test_parse_args_accepts_preset(self):
        args = parse_args(["--preset", "taiwan-supply-chain"])
        self.assertEqual(args.preset, "taiwan-supply-chain")


class TestRankNews(unittest.TestCase):
    """新聞排序：按 feed 輪流取（round-robin），高產出 feed 不可淹沒低產出 feed。"""

    @staticmethod
    def _news(source: str, title: str, published: float) -> Topic:
        return Topic(source=source, title=title, url="u", discussion_url="u", kind="news", published=published)

    def test_round_robin_interleaves_sources(self):
        items = [
            self._news("CNBC-Top", "c1", 100.0),
            self._news("CNBC-Top", "c2", 99.0),
            self._news("CNBC-Top", "c3", 98.0),
            self._news("Fed-Press", "f1", 50.0),
            self._news("MarketWatch", "m1", 90.0),
        ]
        ranked = _rank_news(items, top=5)
        # 第一輪先各來源取一筆（依各自最新一筆的時間決定輪替順序），之後才輪第二筆
        self.assertEqual([t.title for t in ranked], ["c1", "m1", "f1", "c2", "c3"])

    def test_top_truncates_after_interleave(self):
        items = [
            self._news("A", "a1", 100.0),
            self._news("A", "a2", 99.0),
            self._news("B", "b1", 90.0),
        ]
        ranked = _rank_news(items, top=2)
        self.assertEqual([t.title for t in ranked], ["a1", "b1"])

    def test_within_source_newest_first(self):
        items = [
            self._news("A", "old", 1.0),
            self._news("A", "new", 2.0),
        ]
        ranked = _rank_news(items, top=2)
        self.assertEqual([t.title for t in ranked], ["new", "old"])

    def test_missing_published_sorts_last(self):
        items = [
            self._news("A", "dated", 10.0),
            Topic(source="A", title="undated", url="u", discussion_url="u", kind="news", published=None),
        ]
        ranked = _rank_news(items, top=2)
        self.assertEqual([t.title for t in ranked], ["dated", "undated"])


class TestLoadSources(unittest.TestCase):
    def test_returns_nonempty(self):
        feeds, subs = load_sources()
        self.assertTrue(feeds and isinstance(feeds, dict))
        self.assertTrue(subs and isinstance(subs, tuple))

    def test_fallback_on_missing_file(self):
        original = ft.SOURCES_FILE
        try:
            ft.SOURCES_FILE = "/nonexistent/sources.json"
            feeds, subs = load_sources()
            self.assertEqual(feeds, dict(ft._FALLBACK_NEWS_FEEDS))
            self.assertEqual(subs, ft._FALLBACK_SUBREDDITS)
        finally:
            ft.SOURCES_FILE = original


if __name__ == "__main__":
    unittest.main()
