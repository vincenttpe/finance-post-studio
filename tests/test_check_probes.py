#!/usr/bin/env python3
"""check_probes 回歸測試：追問 backlog 的觸發關鍵字比對。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from check_probes import load_backlog, match_probes  # noqa: E402


def _probe(**kw) -> dict:
    base = {
        "id": "t-01",
        "question": "人力供給",
        "status": "pending",
        "trigger_keywords": ["labor shortage", "hiring", "缺工"],
    }
    base.update(kw)
    return base


class TestMatchProbes(unittest.TestCase):
    def test_title_hit_case_insensitive(self):
        hits = match_probes([_probe()], ["TSMC Arizona Hiring spree begins"])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0]["id"], "t-01")
        self.assertEqual(hits[0][1], ["TSMC Arizona Hiring spree begins"])

    def test_chinese_keyword_hit(self):
        hits = match_probes([_probe()], ["半導體廠缺工問題擴大"])
        self.assertEqual(len(hits), 1)

    def test_no_hit(self):
        self.assertEqual(match_probes([_probe()], ["Oil prices rise"]), [])

    def test_non_pending_probe_skipped(self):
        # 已展開/已退役的題不再比對
        self.assertEqual(match_probes([_probe(status="expanded")], ["hiring news"]), [])
        self.assertEqual(match_probes([_probe(status="retired")], ["hiring news"]), [])

    def test_multiple_titles_collected_per_probe(self):
        titles = ["Hiring freeze lifted", "Chip labor shortage worsens", "unrelated"]
        hits = match_probes([_probe()], titles)
        self.assertEqual(len(hits[0][1]), 2)

    def test_empty_keywords_never_match(self):
        self.assertEqual(match_probes([_probe(trigger_keywords=[])], ["any title"]), [])


class TestLoadBacklog(unittest.TestCase):
    def test_load_jsonl_skips_blank_lines(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            fh.write(json.dumps(_probe(), ensure_ascii=False) + "\n\n")
            fh.write(json.dumps(_probe(id="t-02"), ensure_ascii=False) + "\n")
            path = fh.name
        try:
            probes = load_backlog(path)
            self.assertEqual([p["id"] for p in probes], ["t-01", "t-02"])
        finally:
            os.unlink(path)

    def test_missing_file_returns_empty(self):
        self.assertEqual(load_backlog("/nonexistent/backlog.jsonl"), [])


if __name__ == "__main__":
    unittest.main()


class TestEmptyTitlesIsNotAllClear(unittest.TestCase):
    """抓不到標題時回 3，不可回 0——「沒掃到」和「掃過了沒命中」是兩件事。"""

    def _backlog(self) -> str:
        fh = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
        fh.write(json.dumps(_probe(), ensure_ascii=False) + "\n")
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def _run_with_titles(self, titles: list[str], blocked: dict[str, str]) -> int:
        import check_probes as cp
        import fetch_trends as ft

        saved_fetch, saved_blocked = cp._fetch_titles, dict(ft.BLOCKED_HOSTS)
        cp._fetch_titles = lambda timeout: list(titles)
        ft.BLOCKED_HOSTS.clear()
        ft.BLOCKED_HOSTS.update(blocked)
        try:
            return cp.main(["--backlog", self._backlog()])
        finally:
            cp._fetch_titles = saved_fetch
            ft.BLOCKED_HOSTS.clear()
            ft.BLOCKED_HOSTS.update(saved_blocked)

    def test_policy_blocked_returns_3(self):
        self.assertEqual(self._run_with_titles([], {"www.cnbc.com": "CONNECT 403"}), 3)

    def test_empty_without_block_also_returns_3(self):
        self.assertEqual(self._run_with_titles([], {}), 3)

    def test_titles_present_no_hit_still_returns_0(self):
        self.assertEqual(self._run_with_titles(["Unrelated headline"], {}), 0)

    def test_titles_present_with_hit_returns_2(self):
        self.assertEqual(self._run_with_titles(["Global labor shortage deepens"], {}), 2)
