#!/usr/bin/env python3
"""publish_copy 回歸測試：貼出去的字必須等於驗過的字。

樣本一律**自己造**，不拿 repo 現況當樣本——現況會變，而「測試跟著現況一起錯」
與「測試通過」長得一樣。
"""

import contextlib
import io
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import validate_post as vp  # noqa: E402
from publish_copy import (  # noqa: E402
    main,
    publishable_sections,
    section_label,
    strip_bindings,
)

_TEARDOWN = """素材拆解
- 事實候選：拆解裡這句話絕對不可以被貼出去
- 觀點區：這是判讀不是事實
- 來源層級：第一層一份
- 不採用：某個空方觀點
- 數字綁定：無
- 語言備註：中譯轉述

自我檢查：零 emoji／零箭頭／零條列
"""


def _post(zh_body: str, en_body: str = "英文段落。", teardown: str = _TEARDOWN) -> str:
    return (
        "（本次 register：B 分析體）\n\n"
        "## LinkedIn 版（中文）\n\n"
        f"{zh_body}\n\n"
        "## LinkedIn 版（英文）\n\n"
        f"{en_body}\n\n"
        f"{teardown}"
    )


def _run(text: str, *args, evidence_dir: str = "") -> tuple[int, str, str]:
    with tempfile.TemporaryDirectory() as td:
        src = pathlib.Path(td) / "post-test.md"
        src.write_text(text, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        argv = [str(src), *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()


class StripTests(unittest.TestCase):
    def test_marker_and_its_leading_space_go_together(self) -> None:
        """剝完要是「同一列。」不是「同一列 。」"""
        body = "營收載於同一列 [evidence:0123456789abcdef#revenue]。"
        self.assertEqual(strip_bindings(body), "營收載於同一列。")

    def test_strong_form_with_field_is_stripped(self) -> None:
        self.assertEqual(strip_bindings("甲 [evidence:0123456789abcdef#a] 乙"), "甲 乙")

    def test_nothing_else_is_touched(self) -> None:
        """不 reflow、不折行、不換標點——任何「美化」都會讓輸出與驗過的文字分家。"""
        body = "第一行。\n\n  第二行有前導空白。\n第三行\n\n\n第四行（連續空行）。"
        self.assertEqual(strip_bindings(body), body.strip())

    def test_uses_the_same_marker_pattern_as_the_scanner(self) -> None:
        """剝除與掃描綁定共用 `validate_post._MARKER`，不在這裡另寫一條正則。"""
        self.assertIn(vp._MARKER.pattern.replace("\\[", "[")[1:5], "evidence")
        self.assertEqual(strip_bindings("x [evidence:ZZZZ]"), "x [evidence:ZZZZ]")


class SectionTests(unittest.TestCase):
    def test_both_linkedin_sections_are_returned(self) -> None:
        """中文與英文都含 "LinkedIn"，在平台視角下是重複、在發佈視角下是兩則。"""
        got = publishable_sections(_post("中文段落。"))
        self.assertEqual([h for h, _ in got], ["LinkedIn 版（中文）", "LinkedIn 版（英文）"])

    def test_teardown_is_never_published(self) -> None:
        """⚠️ 這是 2026-09-25 真的踩到的那個：拆選是裸標題，`heading_sections` 不會止步。"""
        got = dict(publishable_sections(_post("中文段落。")))
        self.assertNotIn("拆解裡這句話絕對不可以被貼出去", got["LinkedIn 版（英文）"])
        self.assertNotIn("素材拆解", got["LinkedIn 版（英文）"])

    def test_self_check_is_never_published(self) -> None:
        got = dict(publishable_sections(_post("中文段落。")))
        self.assertNotIn("自我檢查", got["LinkedIn 版（英文）"])

    def test_self_check_alone_also_cuts(self) -> None:
        """沒有拆解、只有自我檢查的貼文也要切乾淨。"""
        got = dict(publishable_sections(_post("中文段落。", teardown="自我檢查：零 emoji\n")))
        self.assertNotIn("自我檢查", got["LinkedIn 版（英文）"])

    def test_identical_headings_are_both_returned(self) -> None:
        """同一個標題出現兩次，兩則都要各自成立。

        `_platform_sections` 刻意「同平台以先出現者為準」，而發佈視角不能沿用那個
        去重——一篇有兩則同標題（改稿並列、或接龍）的貼文會**靜靜少掉一則**，
        而少印一則跟正常結束長得一樣。
        """
        text = (
            "## LinkedIn 版（中文）\n\n第一則。\n\n"
            "## LinkedIn 版（中文）\n\n第二則。\n\n" + _TEARDOWN
        )
        bodies = [b for _, b in publishable_sections(text)]
        self.assertEqual(bodies, ["第一則。", "第二則。"])

    def test_non_platform_heading_is_not_published(self) -> None:
        text = _post("中文段落。") + "\n## 附註\n\n這一節不是貼文。\n"
        self.assertNotIn("附註", [h for h, _ in publishable_sections(text)])


class GateTests(unittest.TestCase):
    def test_refuses_when_source_binding_does_not_resolve(self) -> None:
        """⚠️ 可貼上的副本只能從驗過的正本產生。

        數字刻意寫成 `41,456 million`——`百萬美元` 那個寫法 `_QUANT` 認不出來，
        用它寫這條測試會得到 exit 0 而看起來像「第 1 關沒在運作」。見下一條。
        """
        code, _, err = _run(_post("Revenue of 41,456 million [evidence:0123456789abcdef#revenue]."))
        self.assertEqual(code, 1)
        self.assertIn("拒絕產出", err)

    def test_known_gap_cjk_multiplier_is_invisible_to_gate_one(self) -> None:
        """⚠️ **第 1 關只看得到 `validate_post._QUANT` 認得的數字寫法。**

        `41,456 百萬美元` 一個字都認不出來（`百萬` 不在單位清單裡），所以它既不算
        綁定、也不算未綁——一篇純中文、金額全寫成「N 百萬美元」的貼文，
        `--check-post` 會回報 OK 而**一個數字都沒驗**。實測全庫 25 處這種寫法，
        25 處全部看不到。

        這一條把現況釘住。**它紅掉代表洞被補了**（`_QUANT` 認得 CJK 倍量詞了），
        那時要一併改掉 `publish_copy` docstring 裡的這段警告與本測試。
        """
        body = "營收 41,456 百萬美元 [evidence:0123456789abcdef#revenue]。"
        self.assertIsNone(vp._QUANT.search(body), "`_QUANT` 開始認得 CJK 倍量詞了")
        code, _, _ = _run(_post(body))
        self.assertEqual(code, 0, "綁定指向不存在的紀錄，卻因為數字看不見而放行")

    def test_refuses_when_stripped_body_has_fatal(self) -> None:
        code, _, err = _run(_post("中文段落 \U0001f680 。"))
        self.assertEqual(code, 1)
        self.assertIn("拒絕產出", err)

    def test_refuses_when_section_is_empty_after_strip(self) -> None:
        code, _, err = _run(_post("[evidence:0123456789abcdef]"))
        self.assertEqual(code, 1)
        self.assertIn("空", err)

    def test_missing_section_is_not_silent_zero(self) -> None:
        """找不到區段回 3——印 0 個字讀起來跟「這一節是空的」一樣。"""
        code, out, err = _run(_post("中文段落。"), "--section", "德文")
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("沒有東西可產出", err)

    def test_no_platform_section_is_exit_3(self) -> None:
        code, _, err = _run("## 附註\n\n沒有平台區段。\n")
        self.assertEqual(code, 3)
        self.assertIn("沒有東西可產出", err)

    def test_missing_file_is_exit_3(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["/nonexistent/post.md"]), 3)


class OutputTests(unittest.TestCase):
    def test_clean_post_prints_and_exits_zero(self) -> None:
        code, out, _ = _run(_post("中文段落，沒有任何數字。"))
        self.assertEqual(code, 0)
        self.assertIn("中文段落，沒有任何數字。", out)

    def test_written_file_matches_the_printed_body(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "post-test.md"
            src.write_text(_post("中文段落。"), encoding="utf-8")
            outdir = pathlib.Path(td) / "out"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(src), "--out", str(outdir)]), 0)
            written = sorted(p.read_text(encoding="utf-8").rstrip("\n") for p in outdir.iterdir())
            expected = sorted(b for _, b in publishable_sections(src.read_text(encoding="utf-8")))
            self.assertEqual(written, expected)

    def test_list_does_not_print_the_body(self) -> None:
        code, out, _ = _run(_post("中文段落有一句很好認的話。"), "--list")
        self.assertEqual(code, 0)
        self.assertNotIn("很好認的話", out)
        self.assertIn("LinkedIn 版（中文）", out)


class LabelTests(unittest.TestCase):
    def test_unsafe_chars_become_dashes_not_deleted(self) -> None:
        """刪掉會讓「26:1-32」變成「261-32」，看起來像另一處經節。"""
        self.assertIn("-", section_label("LinkedIn 26:1-32"))
        self.assertNotIn("261-32", section_label("LinkedIn 26:1-32"))

    def test_label_is_filename_safe(self) -> None:
        for ch in '<>:"/\\|?*':
            self.assertNotIn(ch, section_label(f"LinkedIn {ch} 版"))


class RefactorTests(unittest.TestCase):
    """`heading_sections` 抽出來之後，`_platform_sections` 的行為不可以變。"""

    def test_platform_sections_still_dedups_by_platform(self) -> None:
        got = vp._platform_sections(_post("中文段落。"))
        self.assertEqual(set(got), {"LinkedIn"})
        self.assertIn("中文段落。", got["LinkedIn"])
        self.assertNotIn("英文段落。", got["LinkedIn"])

    def test_platform_sections_still_stops_at_hr(self) -> None:
        text = "## LinkedIn\n\n本文。\n\n---\n\n這在分隔線之後。\n"
        self.assertNotIn("分隔線之後", vp._platform_sections(text)["LinkedIn"])

    def test_hashtag_line_is_not_a_heading(self) -> None:
        text = "## LinkedIn\n\n本文。\n#Threads\n還是本文。\n"
        self.assertIn("還是本文", vp._platform_sections(text)["LinkedIn"])


if __name__ == "__main__":
    unittest.main()
