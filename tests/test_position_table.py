#!/usr/bin/env python3
"""position_table 回歸測試：固定欄位卡的不變量、機器訊號 vs 人工指派的分界、過期偵測。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from position_table import (  # noqa: E402
    DEFAULT_OUTPUT,
    LogError,
    load_events,
    main,
    render,
    scan,
)

_TAX = {
    "industries": {
        "semi": {"label": "半導體", "segments": ["晶圓代工", "記憶體"]},
        "ai": {"label": "AI 伺服器", "segments": ["散熱"]},
    },
    "segment_roles": {
        "scale_anchor": {"label": "規模錨點型", "criterion": "量體大、成長平緩"},
        "growth_accelerator": {"label": "成長加速型", "criterion": "量體小、成長快"},
    },
    "segment_role_assignments": {"晶圓代工": "scale_anchor", "記憶體": "", "散熱": ""},
    "segment_role_axes": ["規模", "成長率"],
}


def _event(segment, direction="利多", title="某事件", signal="某訊號"):
    return {
        "title": title,
        "taiwan_segments": [segment],
        "impact_direction": direction,
        "next_signal": signal,
    }


class FixedColumnsTests(unittest.TestCase):
    """固定欄位卡的價值全在「每一段都在、欄位一字不差」。"""

    def test_every_segment_appears_exactly_once(self):
        rows = scan([], _TAX, ledger_dir="/nonexistent")["rows"]
        segments = [r["segment"] for r in rows]
        self.assertEqual(segments, ["晶圓代工", "記憶體", "散熱"])
        self.assertEqual(len(segments), len(set(segments)))

    def test_zero_event_segment_still_has_a_row(self):
        """沒有事件的鏈段**不可以**消失——並排比較的前提是列不會少。"""
        rows = scan([_event("晶圓代工")], _TAX, ledger_dir="/nonexistent")["rows"]
        empty = [r for r in rows if r["segment"] == "散熱"][0]
        self.assertEqual(empty["count"], 0)
        self.assertIsNone(empty["latest"])

    def test_unassigned_role_prints_as_unassigned_not_blank(self):
        """空白格會被讀成「沒這回事」，未指派要印得出來。"""
        text = render(scan([], _TAX, ledger_dir="/nonexistent"))
        rows = {
            ln.split("|")[2].strip(): ln
            for ln in text.splitlines()
            if ln.startswith("| 半導體 |") or ln.startswith("| AI 伺服器 |")
        }
        self.assertIn("未指派", rows["記憶體"])
        self.assertIn("規模錨點型", rows["晶圓代工"])


class MachineSignalTests(unittest.TestCase):
    def test_direction_counts_are_per_segment(self):
        events = [_event("晶圓代工", "利多"), _event("晶圓代工", "轉單"), _event("記憶體", "利空")]
        rows = {r["segment"]: r for r in scan(events, _TAX, ledger_dir="/nonexistent")["rows"]}
        self.assertEqual(rows["晶圓代工"]["directions"], {"利多": 1, "轉單": 1})
        self.assertEqual(rows["記憶體"]["directions"], {"利空": 1})

    def test_latest_is_archive_order_last(self):
        events = [_event("晶圓代工", title="舊"), _event("晶圓代工", title="新")]
        rows = {r["segment"]: r for r in scan(events, _TAX, ledger_dir="/nonexistent")["rows"]}
        self.assertEqual(rows["晶圓代工"]["latest"]["title"], "新")

    def test_summary_numbers_are_computed_not_written(self):
        """統計量現算：換一份資料，摘要那幾個數字要跟著變。

        產生器把統計量寫成字串常數是已知的鏈式失效（文件與資料分家之後，兩邊各自
        看起來都正常）。這條測試是那件事的行為版。
        """
        none_text = render(scan([], _TAX, ledger_dir="/nonexistent"))
        some_text = render(scan([_event("晶圓代工")], _TAX, ledger_dir="/nonexistent"))
        self.assertIn("檔案庫事件共 0 筆", none_text)
        self.assertIn("有事件的鏈段 0 段、無事件 3 段", none_text)
        self.assertIn("檔案庫事件共 1 筆", some_text)
        self.assertIn("有事件的鏈段 1 段、無事件 2 段", some_text)
        self.assertIn("已指派角色 1 段、未指派 2 段", some_text)


class CellSafetyTests(unittest.TestCase):
    def test_pipe_in_title_does_not_split_the_cell(self):
        """管線符號會把一格切成兩格，而切開後的表看起來仍然像表。"""
        text = render(scan([_event("晶圓代工", title="A | B")], _TAX, ledger_dir="/nonexistent"))
        self.assertIn("A \\| B", text)

    def test_truncation_is_marked(self):
        """沒有標記的截短會被讀成完整標題。"""
        long_title = "字" * 80
        text = render(scan([_event("晶圓代工", title=long_title)], _TAX, ledger_dir="/nonexistent"))
        self.assertIn("…", text)
        self.assertNotIn(long_title, text)


class LogReadingTests(unittest.TestCase):
    def test_corrupt_line_raises_instead_of_being_skipped(self):
        """跳過壞行印出來的數字，與「本來就只有這幾筆」長得一模一樣。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('{"title":"ok","taiwan_segments":[]}\n{ not json\n')
            with self.assertRaises(LogError):
                load_events(path)

    def test_missing_log_is_empty_not_an_error(self):
        self.assertEqual(load_events("/nonexistent/log.jsonl"), [])


class FreshnessTests(unittest.TestCase):
    def test_committed_file_is_fresh(self):
        """把過期偵測接到 CI 上：本 repo 的 CI 只跑 unittest，所以閘門放在測試裡。

        `docs/POSITION_TABLE.md` 與現在的資料不一致就紅——過期的表與正確的表長得一樣。
        """
        self.assertTrue(os.path.exists(DEFAULT_OUTPUT), f"{DEFAULT_OUTPUT} 不存在")
        with open(DEFAULT_OUTPUT, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), render(), "docs/POSITION_TABLE.md 過期，跑 --write 重新產生")

    def test_check_detects_stale_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.md")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("過期的內容\n")
            self.assertEqual(main(["--check", "--output", path]), 1)

    def test_check_reports_missing_file(self):
        self.assertEqual(main(["--check", "--output", "/nonexistent/out.md"]), 1)

    def test_write_then_check_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.md")
            self.assertEqual(main(["--write", "--output", path]), 0)
            self.assertEqual(main(["--check", "--output", path]), 0)


if __name__ == "__main__":
    unittest.main()


class OrphanSegmentTests(unittest.TestCase):
    """改名或併段會讓封存事件靜默掉出表——表看起來仍然完整，只是少了幾筆。"""

    def test_orphan_segment_is_detected_and_printed(self):
        events = [_event("晶圓代工"), _event("已經不存在的鏈段")]
        data = scan(events, _TAX, ledger_dir="/nonexistent")
        self.assertEqual(data["orphans"], ["已經不存在的鏈段"])
        self.assertIn("已經不存在的鏈段", render(data))

    def test_no_orphans_says_so_explicitly(self):
        """0 個孤兒要印出來，不是留白——留白會被讀成「沒查」。"""
        data = scan([_event("晶圓代工")], _TAX, ledger_dir="/nonexistent")
        self.assertEqual(data["orphans"], [])
        self.assertIn("0 個孤兒", render(data))

    def test_real_archive_has_no_orphans(self):
        """本 repo 的實際檔案庫不可以有孤兒。

        2026-09-22 併段（機櫃與整機整合 → 伺服器 ODM）時就是靠這一項決定**不改名**：
        封存事件裡有帶「伺服器 ODM」的，改名會讓它們掉出表。這條測試是那個決定的閘門。
        """
        self.assertEqual(scan()["orphans"], [])
