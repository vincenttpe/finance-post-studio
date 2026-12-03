#!/usr/bin/env python3
"""position_table 回歸測試：固定欄位卡的不變量、機器訊號 vs 人工指派的分界、過期偵測。"""

import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from position_table import (  # noqa: E402
    DEFAULT_OUTPUT,
    LogError,
    _date_state,
    _latest,
    load_events,
    main,
    render,
    scan,
    scan_companies,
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


def _event(segment, direction="利多", title="某事件", signal="某訊號", **extra):
    event = {
        "title": title,
        "taiwan_segments": [segment],
        "impact_direction": direction,
        "next_signal": signal,
    }
    event.update(extra)
    return event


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


class DateAxisTests(unittest.TestCase):
    """時間軸的價值全在「最近一筆真的是最近」。排錯了印出來一模一樣。"""

    def test_three_date_states_are_not_collapsed(self):
        """缺鍵、壞值、合法各是一種狀態。併成「沒有日期」會讓「填錯」看起來像「還沒填」。"""
        self.assertEqual(_date_state({})[0], "absent")
        self.assertEqual(_date_state({"event_date": "2026-13-99"})[0], "bad")
        self.assertEqual(_date_state({"event_date": "2026-07-17"})[0], "ok")

    def test_latest_uses_date_not_archive_order(self):
        """入庫序最後一筆可以是時間上最早的那一筆——這就是加日期欄的全部理由。"""
        events = [
            _event("晶圓代工", title="七月", event_date="2026-07-17"),
            _event("晶圓代工", title="八月", event_date="2026-08-20"),
            _event("晶圓代工", title="六月（最後入庫）", event_date="2026-06-01"),
        ]
        latest, basis = _latest(events)
        self.assertEqual(latest["title"], "八月")
        self.assertEqual(basis, "日期")

    def test_one_undated_event_drops_the_whole_segment_to_archive_order(self):
        """**混排不做**：排一半日期一半入庫序得出的「最近」，與真的最近長得一模一樣。"""
        events = [
            _event("晶圓代工", title="八月", event_date="2026-08-20"),
            _event("晶圓代工", title="沒有日期（最後入庫）"),
        ]
        latest, basis = _latest(events)
        self.assertEqual(basis, "入庫序")
        self.assertEqual(latest["title"], "沒有日期（最後入庫）")

    def test_basis_is_printed_in_the_table(self):
        """依據不印出來，讀表的人就無從知道那一格憑什麼。"""
        dated = render(scan([_event("晶圓代工", event_date="2026-08-20")], _TAX, ledger_dir="/x"))
        self.assertIn("（日期）", dated)
        undated = render(scan([_event("晶圓代工")], _TAX, ledger_dir="/x"))
        self.assertIn("（入庫序）", undated)

    def test_state_counts_are_reported_separately(self):
        events = [
            _event("晶圓代工", event_date="2026-08-20"),
            _event("記憶體"),
            _event("散熱", event_date="2026-02-30"),
        ]
        data = scan(events, _TAX, ledger_dir="/x")
        self.assertEqual((data["dated"], data["date_absent"], data["date_bad"]), (1, 1, 1))


class CompanyLineTests(unittest.TestCase):
    """公司線是 format-earnings-call.md 追蹤日誌體要的單位；`companies` 欄之前做不出來。"""

    def test_pre_schema_and_no_subject_are_counted_separately(self):
        """缺鍵＝沒人查過；空陣列＝查過而沒有公司主體。併成一個數字就分不開了。"""
        events = [
            _event("晶圓代工"),                        # 加欄位前入庫
            _event("記憶體", companies=[]),            # 查過，總體數據沒有公司主體
            _event("散熱", companies=["某公司"]),
        ]
        out = scan_companies(events)
        self.assertEqual(out["pre_schema"], 1)
        self.assertEqual(out["no_subject"], 1)
        self.assertEqual([r["company"] for r in out["rows"]], ["某公司"])

    def test_company_row_aggregates_across_segments(self):
        events = [
            _event("晶圓代工", companies=["某公司"], event_date="2026-01-01"),
            _event("記憶體", companies=["某公司"], title="新的", event_date="2026-05-05"),
        ]
        row = scan_companies(events)["rows"][0]
        self.assertEqual(row["count"], 2)
        self.assertEqual(row["segments"], ["晶圓代工", "記憶體"])
        self.assertEqual(row["latest"]["title"], "新的")

    def test_spelling_drift_is_flagged(self):
        """大小寫／全半形／空白折疊後相同＝很可能被拆成兩條線。"""
        events = [
            _event("晶圓代工", companies=["TSMC"]),
            _event("記憶體", companies=["ｔｓｍｃ"]),
            _event("散熱", companies=["TSMC "]),
        ]
        hints = scan_companies(events)["alias_hints"]
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0], ["TSMC", "TSMC ", "ｔｓｍｃ"])

    def test_cross_language_names_are_a_named_gap_not_a_detection(self):
        """⚠️ 折疊折不掉「台積電 vs TSMC」。這條把那個缺口釘住，免得 0 組被讀成沒有重複。"""
        events = [
            _event("晶圓代工", companies=["台積電"]),
            _event("記憶體", companies=["TSMC"]),
        ]
        out = scan_companies(events)
        self.assertEqual(out["alias_hints"], [])
        self.assertEqual(len(out["rows"]), 2)
        self.assertIn("台積電 vs TSMC", render(scan(events, _TAX, ledger_dir="/x")))

    def test_zero_company_lines_explains_why_rather_than_printing_nothing(self):
        """空的一節會被讀成「這個功能壞了」。要印出 0 是怎麼來的。"""
        text = render(scan([_event("晶圓代工")], _TAX, ledger_dir="/x"))
        self.assertIn("還沒有任何一條公司線", text)
        self.assertIn("不代填", text)


class SectionNumberingTests(unittest.TestCase):
    """節號是產生器裡手寫的字串，而**過期的節號與正確的長得一模一樣**。

    這兩件事在本 PR 之前的兩次改版裡都真的發生過（插了一節之後，表尾寫著「第五節只列
    檔案」而檔案已經搬到第六節）。所以把節號的形狀交給機器看。
    """

    _HEADING = re.compile(r"^## ([一二三四五六七八九十]+)、")
    _REFERENCE = re.compile(r"第([一二三四五六七八九十]+)節")
    _CN = "一二三四五六七八九十"

    def _text(self):
        return render(scan([_event("晶圓代工", event_date="2026-08-20")], _TAX, ledger_dir="/x"))

    def test_headings_are_sequential_and_unique(self):
        found = [m.group(1) for m in map(self._HEADING.match, self._text().splitlines()) if m]
        self.assertEqual(found, list(self._CN[: len(found)]), "節號跳號、重複或順序不對")

    def test_every_referenced_section_exists(self):
        """指向不存在的節是查得出來的那一半；**指向錯的節查不出來**（要讀語意）。

        所以這條只擋前者，後者是已知缺口——不要把它讀成「節號都對過了」。
        """
        text = self._text()
        headings = {m.group(1) for m in map(self._HEADING.match, text.splitlines()) if m}
        referenced = {m.group(1) for m in self._REFERENCE.finditer(text)}
        self.assertTrue(headings, "一節都沒有，測試本身壞了")
        self.assertEqual(referenced - headings, set(), "有引述指向不存在的節")
