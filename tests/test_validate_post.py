#!/usr/bin/env python3
"""validate_post 回歸測試：FATAL（emoji/箭頭/標點）擋、WARN/INFO 提示不擋。"""

import contextlib
import io
import os
import pathlib
import sys
import tempfile
import unittest
from typing import ClassVar

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from validate_post import (  # noqa: E402
    _QUANT,
    cut_at_meta,
    _QUANT_UNIT_REJECTED,
    _REMEDIES,
    analyze,
    has_any,
    main,
    normalize_quant,
    scan_bindings,
    strip_bindings,
)


def _codes(text, **kw):
    return {f.code for f in analyze(text, **kw)}


def _has_fatal(text, **kw):
    return any(f.severity == "FATAL" for f in analyze(text, **kw))


def _run_main(text, *flags):
    """把 text 寫成暫存檔跑 main()，吞掉 stderr；回傳 exit code。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "draft.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        with contextlib.redirect_stderr(io.StringIO()):
            return main([path, *flags])


def _run_main_capturing(text, _err):
    """跑 main() 但**不**吞 stderr（呼叫端已用 redirect_stderr 接住）。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "draft.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return main([path])


CLEAN = "市場一週大起大落，最難分辨的是訊號還是雜訊。（個人觀察，非投資建議）"


class TestFatal(unittest.TestCase):
    def test_emoji_is_fatal(self):
        self.assertIn("EMOJI", _codes("今天大漲 🚀，很開心"))
        self.assertTrue(_has_fatal("今天大漲 🚀"))

    def test_arrow_is_fatal(self):
        self.assertIn("ARROW", _codes("事件→數據→脈絡"))

    def test_arrow_not_double_counted_as_emoji(self):
        findings = analyze("事件→數據")
        arrow = [f for f in findings if f.code == "ARROW"]
        emoji = [f for f in findings if f.code == "EMOJI"]
        self.assertEqual(len(arrow), 1)
        self.assertEqual(len(emoji), 0)

    def test_halfwidth_punct_is_fatal(self):
        self.assertIn("PUNCT", _codes("他說,你好"))

    def test_clean_text_no_fatal(self):
        self.assertFalse(_has_fatal(CLEAN))


class TestWarn(unittest.TestCase):
    def test_hype_word_warns(self):
        self.assertIn("HYPE", _codes("這檔必漲，快上車"))

    def test_missing_disclaimer_warns(self):
        self.assertIn("NO_DISCLAIMER", _codes("市場今天大跌。"))

    def test_disclaimer_present_no_warn(self):
        self.assertNotIn("NO_DISCLAIMER", _codes(CLEAN))

    def test_disclaimer_variant_recognized(self):
        # 真實貼文用過的合法變體，不應誤報缺免責
        text = "以上只是個人在資訊洪流裡的一點自省，不構成投資或任何判斷建議。"
        self.assertNotIn("NO_DISCLAIMER", _codes(text))

    def test_bundle_disclaimer_checked_per_platform(self):
        # 只有 LinkedIn 版有免責 → Facebook / Threads 各報一筆 NO_DISCLAIMER
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文\n\n"
            "## Threads 版\n內文\n"
        )
        findings = [f for f in analyze(text, bundle=True) if f.code == "NO_DISCLAIMER"]
        self.assertEqual(len(findings), 2)
        messages = "".join(f.message for f in findings)
        self.assertIn("Facebook", messages)
        self.assertIn("Threads", messages)
        self.assertNotIn("LinkedIn", messages)

    def test_bundle_disclaimer_in_every_platform_no_warn(self):
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文（個人觀察）\n\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
        self.assertNotIn("NO_DISCLAIMER", _codes(text, bundle=True))

    def test_bundle_without_headings_falls_back_to_whole_text(self):
        # 沒有平台標題時退回全文檢查（MISSING_PLATFORM 另行提示缺標題）
        self.assertNotIn("NO_DISCLAIMER", _codes("LinkedIn Facebook Threads（非投資建議）", bundle=True))
        self.assertIn("NO_DISCLAIMER", _codes("LinkedIn Facebook Threads 內文", bundle=True))

    def test_bundle_hashtag_line_not_treated_as_heading(self):
        # 內文的 #Threads hashtag 行不得被誤認為新區段標題（會覆蓋真區段）
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文（個人觀察）\n\n"
            "## Threads 版\n內文（非投資建議）\n#Threads #科技\n"
        )
        self.assertNotIn("NO_DISCLAIMER", _codes(text, bundle=True))

    def test_bundle_duplicate_heading_keeps_first_section(self):
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文（個人觀察）\n\n"
            "## Threads 版\n內文（非投資建議）\n\n"
            "## Threads 版\n沒有免責的重複區段\n"
        )
        self.assertNotIn("NO_DISCLAIMER", _codes(text, bundle=True))

    def test_bundle_single_hash_line_stays_in_section(self):
        # 起訖同錨「## 」：單井號行當內文，不切段
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n# Facebook 備註行\n\n"
            "## Facebook 版\n內文（個人觀察）\n\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
        self.assertNotIn("NO_DISCLAIMER", _codes(text, bundle=True))

    def test_bundle_threads_len_survives_hashtag_line(self):
        # 區段被 hashtag 行汙染時不得漏掉超長 Threads 檢查
        long_block = "字" * 501
        text = (
            "## LinkedIn 版\nx（非投資建議）\n\n"
            "## Facebook 版\nx（個人觀察）\n\n"
            f"## Threads 版\n{long_block}（非投資建議）\n\n#Threads\n"
        )
        self.assertIn("THREADS_LEN", _codes(text, bundle=True))

    def test_bundle_missing_platform_warns(self):
        codes = _codes("## LinkedIn\n內文（非投資建議）", bundle=True)
        self.assertIn("MISSING_PLATFORM", codes)

    def test_bundle_all_platforms_ok(self):
        text = "LinkedIn ... Facebook ... Threads ...（非投資建議）"
        self.assertNotIn("MISSING_PLATFORM", _codes(text, bundle=True))


class TestSelfCheckExempt(unittest.TestCase):
    def test_self_check_line_emoji_not_fatal(self):
        # 輸出模板規定自我檢查行帶 ✅，整行豁免、不得誤判 EMOJI FATAL
        text = CLEAN + "\n自我檢查：✅ 零 emoji/箭頭 · ✅ 語氣對齊"
        self.assertFalse(_has_fatal(text))

    def test_emoji_outside_self_check_still_fatal(self):
        text = "今天大漲 ✅ 開心\n自我檢查：✅ 零 emoji"
        self.assertTrue(_has_fatal(text))


class TestQuoteAndBulletWarn(unittest.TestCase):
    def test_halfwidth_quote_adjacent_chinese_warns_not_fatal(self):
        findings = analyze('他說"市場瘋了"（非投資建議）')
        quote = [f for f in findings if f.code == "PUNCT_QUOTE"]
        self.assertTrue(quote)
        self.assertTrue(all(f.severity == "WARN" for f in quote))
        self.assertFalse(any(f.severity == "FATAL" for f in findings))

    def test_bullet_line_warns(self):
        self.assertIn("BULLET", _codes("重點如下\n- 第一點\n- 第二點\n（非投資建議）"))

    def test_separator_and_heading_not_bullet(self):
        codes = _codes("## LinkedIn 版\n內文（非投資建議）\n---\n結尾")
        self.assertNotIn("BULLET", codes)

    def test_teardown_block_bullets_exempt(self):
        # SKILL 規定的素材拆解四行條列屬 meta，不應每次都誤報 BULLET
        text = (
            "素材拆解\n"
            "- 事實候選（可溯源）：BLS 6 月進口物價年增 7.1%\n"
            "- 觀點區（轉述處理）：某分析師認為緩衝正在鬆動\n"
            "- 來源層級：第一層（BLS 原始發布）\n"
            "- 不採用的情緒敘事：標題把單月漲幅讀成價格新高\n\n"
            "## LinkedIn 版\n內文（非投資建議）\n"
        )
        self.assertNotIn("BULLET", _codes(text, bundle=True))

    def test_teardown_exemption_does_not_hide_body_bullets(self):
        # 豁免只限素材拆解區塊；貼文主體真出現條列仍要抓
        text = (
            "素材拆解\n"
            "- 事實候選：某數字\n\n"
            "## LinkedIn 版\n重點如下\n- 主體條列一\n- 主體條列二\n（非投資建議）\n"
        )
        self.assertIn("BULLET", _codes(text, bundle=True))

    def test_teardown_rejected_narrative_not_hype(self):
        # 拆解裡複述被排除的喊單字眼（示範用途），豁免後不應誤中 HYPE
        text = (
            "素材拆解\n"
            "- 不採用的情緒敘事：某標題喊「這檔必漲、快上車」\n\n"
            "## LinkedIn 版\n內文（非投資建議）\n"
        )
        self.assertNotIn("HYPE", _codes(text, bundle=True))


class TestSourceTierWarn(unittest.TestCase):
    def test_curation_without_tier_warns(self):
        # 出現導讀選讀節標記卻無來源層級標註 → NO_TIER
        text = "## 本期選讀\n第一則是油價，昨日 Brent 上漲。（非投資建議）"
        self.assertIn("NO_TIER", _codes(text))

    def test_curation_with_tier_no_warn(self):
        text = "## 本期選讀\n第一則是油價（第三層報導），另一則是 BLS 數據（第一層）。（非投資建議）"
        self.assertNotIn("NO_TIER", _codes(text))

    def test_non_curation_text_no_tier_check(self):
        # 一般社群貼文（無選讀節標記）不觸發來源層級檢查，避免誤報
        self.assertNotIn("NO_TIER", _codes(CLEAN))

    def test_teardown_tier_alone_does_not_satisfy(self):
        # 選讀節在，本文未標層級，僅素材拆解提到「第一層」——遮蔽後仍應報 NO_TIER
        text = (
            "素材拆解\n"
            "- 來源層級：第一層（BLS 原始發布）\n\n"
            "## 本期選讀\n第一則是油價，昨日上漲。（非投資建議）"
        )
        self.assertIn("NO_TIER", _codes(text))


class TestInfo(unittest.TestCase):
    def test_cta_keyword_is_info_not_fatal(self):
        findings = analyze("有人喊買進，有人喊賣出。（非投資建議）")
        codes = {f.code for f in findings}
        self.assertIn("CTA", codes)
        self.assertFalse(any(f.severity == "FATAL" for f in findings))

    def test_hashtag_over_limit_is_info(self):
        text = "內文 #市場 #投資 #總經（非投資建議）"
        findings = analyze(text)
        self.assertIn("HASHTAG", {f.code for f in findings})

    def test_markdown_heading_not_counted_as_hashtag(self):
        self.assertNotIn("HASHTAG", _codes("## LinkedIn 版\n## Facebook 版\n## Threads 版\n（非投資建議）"))

    def test_threads_block_over_500_is_info(self):
        long_block = "字" * 501
        text = f"## LinkedIn 版\nx\n## Facebook 版\nx\n## Threads 版\n{long_block}\n（非投資建議）"
        findings = analyze(text, bundle=True)
        self.assertIn("THREADS_LEN", {f.code for f in findings})

    def test_threads_serial_blocks_each_within_limit_ok(self):
        blocks = ("字" * 400) + "\n\n" + ("字" * 400)
        text = f"## LinkedIn 版\nx\n## Facebook 版\nx\n## Threads 版\n{blocks}\n\n（非投資建議）"
        self.assertNotIn("THREADS_LEN", _codes(text, bundle=True))


class TestMissingPlatformIsFatal(unittest.TestCase):
    """三平台齊全是 bundle 模式的硬規則——缺版本必須擋下出刊，不是提示而已。"""

    ONLY_LINKEDIN = "## LinkedIn 版\n內文（非投資建議）\n"

    def test_bundle_missing_platform_is_fatal(self):
        findings = [f for f in analyze(self.ONLY_LINKEDIN, bundle=True) if f.code == "MISSING_PLATFORM"]
        self.assertEqual(len(findings), 2)  # Facebook / Threads 各一
        self.assertTrue(all(f.severity == "FATAL" for f in findings))
        messages = "".join(f.message for f in findings)
        self.assertIn("Facebook", messages)
        self.assertIn("Threads", messages)

    def test_bundle_missing_platform_makes_main_return_1(self):
        self.assertEqual(_run_main(self.ONLY_LINKEDIN, "--bundle"), 1)

    def test_non_bundle_mode_does_not_check_platforms(self):
        # 對照：單篇模式只驗一個平台的稿子是正常用法，不得因此報 MISSING_PLATFORM
        self.assertNotIn("MISSING_PLATFORM", _codes(self.ONLY_LINKEDIN))
        self.assertEqual(_run_main(self.ONLY_LINKEDIN), 0)


class TestTeardownExemptionIsIntentional(unittest.TestCase):
    """素材拆解區塊對 **FATAL 三碼**的豁免是刻意的——把這件事釘成斷言。

    為什麼需要這一組：`_mask_teardown` 會把「素材拆解」標題後的連續條列行整行
    換成空白，於是 EMOJI / ARROW / PUNCT 這三個**唯一會讓 exit code 變 1**
    的檢查在該區塊內完全不報。SKILL.md 步驟 6 已寫明豁免包含 FATAL
    （拆解要複述原始素材，原文帶 emoji、箭頭是常態），所以這是設計不是漏洞。

    但在此之前，既有反向測試只涵蓋 BULLET 與 HYPE 兩個 WARN 級碼。後果是
    **兩種退化都不會有任何測試變紅**：把遮蔽範圍不小心擴大，或把 FATAL 檢查
    移到遮蔽之前。下一個讀到這段程式的人也分不出「豁免 FATAL」是刻意還是 bug。

    鑑別力已逐一實測（2026-09-01，四種改壞法各跑一次）：

    | 改壞法 | 轉紅的測試 |
    |--------|-----------|
    | `_mask_teardown` 開頭 `return text`（完全不遮蔽） | 第 1 條 |
    | 遮蔽範圍從「連續條列行」放寬成「吃到下一個 `## ` 為止」 | 第 4 條 |
    | FATAL 掃描改看未遮蔽全文 | 第 1 條 |
    | EMOJI FATAL 掃描整段移除 | 第 2、3、4 條 |

    最後一列說明第 2 條（對照組）為什麼不可省：第 1 條斷言的是**碼不存在**，
    所以把偵測器整個刪掉它照樣綠。對照組是唯一能證明「第 1 條的綠來自遮蔽、
    不是來自漏抓」的東西。
    """

    # emoji + 箭頭 + 鄰接中文的半形逗號，三個 FATAL 碼各一
    DIRTY = "- 事實候選：某公司營收年增 24% \U0001F680 我們一起衝 \u2192 目標價上看 1500,追高買進"

    def _bundle(self, head):
        return (
            f"{head}\n{self.DIRTY}\n- 來源層級：第一層\n\n"
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文（非投資建議）\n\n"
            "## Threads 版\n內文（非投資建議）\n"
        )

    def test_fatal_codes_are_exempt_inside_teardown(self):
        # 刻意豁免：三個 FATAL 碼都不報，且 main() 放行
        text = self._bundle("素材拆解")
        codes = _codes(text, bundle=True)
        for code in ("EMOJI", "ARROW", "PUNCT"):
            self.assertNotIn(code, codes)
        self.assertFalse(_has_fatal(text, bundle=True))
        self.assertEqual(_run_main(text, "--bundle"), 0)

    def test_same_content_outside_teardown_is_fatal(self):
        # 對照組：證明偵測器本身是好的——上一條的 exit 0 來自遮蔽，不是漏抓。
        # 少了這條，把三個 FATAL 檢查整段刪掉也會讓上一條保持綠。
        text = self._bundle("其他標題")
        codes = _codes(text, bundle=True)
        for code in ("EMOJI", "ARROW", "PUNCT"):
            self.assertIn(code, codes)
        self.assertEqual(_run_main(text, "--bundle"), 1)

    def test_exemption_does_not_reach_post_body(self):
        # 豁免不得外溢到貼文主體的散文
        text = (
            "素材拆解\n- 來源層級：第一層\n\n"
            "## LinkedIn 版\n今天大漲 \U0001F680 目標 \u2192 1500（非投資建議）\n\n"
            "## Facebook 版\n內文（非投資建議）\n\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
        codes = _codes(text, bundle=True)
        self.assertIn("EMOJI", codes)
        self.assertIn("ARROW", codes)
        self.assertEqual(_run_main(text, "--bundle"), 1)

    def test_exemption_stops_at_first_non_bullet_line(self):
        # 遮蔽只吃標題後**連續**的條列行；空行中斷後的條列不再豁免。
        # 這條釘住範圍邊界——遮蔽若改成掃到下一個標題，這裡會紅。
        text = (
            "素材拆解\n- 來源層級：第一層\n\n"
            f"{self.DIRTY}\n\n"
            "## LinkedIn 版\n內文（非投資建議）\n\n"
            "## Facebook 版\n內文（非投資建議）\n\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
        codes = _codes(text, bundle=True)
        self.assertIn("EMOJI", codes)
        self.assertIn("BULLET", codes)
        self.assertEqual(_run_main(text, "--bundle"), 1)


class TestNumberWithoutSourceWarn(unittest.TestCase):
    """寫了具體數字卻沒交代出處 → WARN NUM_NO_SOURCE。

    為什麼加這條（docs/QUALITY_GATES_AUDIT.md F3）：SKILL.md 步驟 2 與導讀步驟 1
    的「數字 MUST 追到第一層」是全 repo 最高風險的規則——編造行情數字是本 skill
    唯一會造成真實傷害的失效——在此之前卻是純 T0（零 code 防線）。既有的 NO_TIER
    只在偵測到「本期選讀」等**策展標記**時才觸發，一般貼文直接寫死漲跌幅時完全不查。

    本條**不驗證數字為真**（需外部查證，無法碼化），只驗「有數字就要有出處」
    這個可機械化的**必要條件**。

    取捨：FN 優於 FP。這是 advisory，誤報會稀釋訊號等於沒有——所以正則只認
    「數值 + 金融單位」，裸數字一律放過。下面兩組探針把這個取捨釘成斷言。
    """

    TAIL = "\n\n## LinkedIn 版\n內文（非投資建議）\n"

    # 不得誤報：年份、月日、股票代號、序數、則數、版本號、時間、網址
    NON_QUANT: ClassVar[list[str]] = [
        "2026 年的市場和 2008 年不一樣",
        "7 月 24 日的那份報告",
        "台積電 2330 又創新高",
        "第 3 次遇到這種情況",
        "Threads 第 2 則接龍",
        "選 3 則互相成脈絡的事件",
        "版本 v1.2.0 的規定",
        "12:30 開盤前的盤勢",
        "見 https://example.com/2330/report 的說明",
    ]
    # 必須報：漲跌幅、小數、點位、金額、倍數、全形百分比、百分點
    QUANT: ClassVar[list[str]] = [
        "營收年增 24%",
        "通膨 7.1% 高於預期",
        "指數來到 18,500 點",
        "市值蒸發 3 兆元",
        "本益比 35 倍",
        "毛利率 53％",
        "升息 2 個百分點",
    ]

    def test_non_quantitative_numbers_do_not_warn(self):
        for sentence in self.NON_QUANT:
            with self.subTest(sentence=sentence):
                self.assertNotIn("NUM_NO_SOURCE", _codes(sentence + self.TAIL))

    def test_quantitative_numbers_without_source_warn(self):
        for sentence in self.QUANT:
            with self.subTest(sentence=sentence):
                self.assertIn("NUM_NO_SOURCE", _codes(sentence + self.TAIL))

    def test_attribution_suppresses_the_warning(self):
        # 有交代出處就不報——本條驗的是必要條件，不是數字本身
        for marker in ("財報", "根據", "官方", "第一層", "資料來源"):
            with self.subTest(marker=marker):
                text = f"{marker}顯示營收年增 24%{self.TAIL}"
                self.assertNotIn("NUM_NO_SOURCE", _codes(text))

    def test_warning_does_not_block_delivery(self):
        # WARN 不是 FATAL：不得影響 exit code（誤報的代價必須是可忽略的）
        text = "營收年增 24%" + self.TAIL
        self.assertIn("NUM_NO_SOURCE", _codes(text))
        self.assertFalse(_has_fatal(text))
        self.assertEqual(_run_main(text), 0)

    def test_numbers_inside_teardown_are_not_counted(self):
        # 素材拆解是 meta，其數字已被遮蔽——本條驗的是貼文本文有沒有裸數字。
        # 少了這條，遮蔽與本檢查的先後順序被調換也不會有人發現。
        text = (
            "素材拆解\n- 事實候選：某公司營收年增 24%\n"
            "- 不採用的情緒敘事：標題把單月漲幅讀成新高\n" + self.TAIL
        )
        self.assertNotIn("NUM_NO_SOURCE", _codes(text))

    def test_message_lists_the_offending_figures(self):
        # 訊息要能讓人直接看到是哪幾個數字，否則長文裡無從找起
        findings = [f for f in analyze("營收年增 24%，指數 18,500 點" + self.TAIL)
                    if f.code == "NUM_NO_SOURCE"]
        self.assertEqual(len(findings), 1)
        self.assertIn("24%", findings[0].message)
        self.assertIn("18,500 點", findings[0].message)


class CjkMultiplierQuantityTests(unittest.TestCase):
    """阿拉伯數字＋中文倍量詞（`41,456 百萬美元`）——2026-09-25 補的那個洞。

    補之前 `_QUANT` 的 CJK 單位清單只有 `億｜兆｜萬`，`百萬` 不在裡面，於是
    `41,456 百萬美元` 連「這裡有一個數量」都認不出來：**既不算綁定（不會被查核），
    也不算未綁（`NUM_UNBOUND` 不亮）**。實測全庫 25 處這種寫法，25 處全部看不到，
    而一篇純中文的貼文因此會拿到一個**空的** OK。
    """

    def test_new_multipliers_are_recognised(self) -> None:
        for text, expect in (
            ("41,456 百萬美元", "41,456 百萬"),
            ("422 百萬美元", "422 百萬"),
            ("3 千萬美元", "3 千萬"),
            ("250 百億美元", "250 百億"),
            ("7 千億美元", "7 千億"),
        ):
            with self.subTest(text=text):
                m = _QUANT.search(text)
                self.assertIsNotNone(m, f"{text} 認不出來")
                self.assertEqual(m.group(), expect)

    def test_wan_yi_beats_wan_because_they_share_a_prefix(self) -> None:
        """⚠️ `萬億` MUST 排在 `萬` 前面，否則值會被**截短**而不是漏掉。

        補之前 `1 萬億美元` 被認成 `1 萬`——那不是漏認，是認錯：截短後的值拿去比
        引文，會產生一個看起來很正常的 FATAL。這是**唯一**一個順序敏感的新單位
        （其餘四個與既有單位沒有共同前綴，第二個字就分開了）。
        """
        self.assertEqual(_QUANT.search("1 萬億美元").group(), "1 萬億")

    def test_existing_single_char_units_still_work(self) -> None:
        for text, expect in (
            ("1,500 萬", "1,500 萬"),
            ("6,640 億美元", "6,640 億"),
            ("18 兆", "18 兆"),
            ("5%", "5%"),
            ("850MW", "850MW"),
            ("四百二十億美元", "四百二十億美元"),
        ):
            with self.subTest(text=text):
                self.assertEqual(_QUANT.search(text).group(), expect)

    def test_bare_multiplier_word_is_not_a_quantity(self) -> None:
        """位量詞單獨出現不構成數量——沒有數字就不該命中。"""
        for text in ("百萬人的故事", "談千億市場這件事", "萬億這個詞"):
            with self.subTest(text=text):
                self.assertIsNone(_QUANT.search(text))

    def test_normalize_strips_thousands_separator(self) -> None:
        self.assertEqual(normalize_quant("41,456 百萬"), "41456百萬")

    def test_bound_cjk_amount_is_now_actually_checked(self) -> None:
        """端到端：中文倍量詞寫法的綁定會真的被送去比對，不再被跳過。

        這是這個洞真正的後果——不是少一行提醒，是 `--check-post` 的 OK 可能是空的。
        """
        text = (
            "## LinkedIn 版（中文）\n\n"
            "營收 41,456 百萬美元 [evidence:0123456789abcdef#revenue]。\n"
        )
        scan = scan_bindings(text)
        self.assertEqual([b.record_id for b in scan.bindings], ["0123456789abcdef"])
        self.assertEqual(scan.bindings[0].field, "revenue")


class LinkedInLengthTests(unittest.TestCase):
    """LinkedIn 單篇上限。2026-09-26 之前**一條都沒有**——只有 Threads 單則 500。

    那天一篇英文版 3,086 字元交了出去（上限 3,000），`validate_post` 全綠，是人工抓到的。
    """

    TEARDOWN = (
        "素材拆解\n- 事實候選：無\n- 觀點區：無\n- 來源層級：無\n"
        "- 不採用：無\n- 數字綁定：無\n- 語言備註：無\n\n自我檢查：零 emoji\n"
    )

    def _post(self, body: str) -> str:
        return f"## LinkedIn 版（英文）\n\n{body}\n\n{self.TEARDOWN}"

    def test_over_limit_is_fatal(self) -> None:
        f = [x for x in analyze(self._post("a" * 3001)) if x.code == "LINKEDIN_LEN"]
        self.assertEqual([x.severity for x in f], ["FATAL"])
        self.assertIn("3001", f[0].message)

    def test_at_limit_passes(self) -> None:
        """邊界是「超過才紅」，剛好等於上限要放行。"""
        self.assertNotIn("LINKEDIN_LEN", _codes(self._post("a" * 3000)))

    def test_teardown_is_not_counted(self) -> None:
        """⚠️ 量原始區段會把拆解算進去，**那會讓每一篇都假紅**。

        `heading_sections` 止於下一個 `## ` 或 `---`，而拆解是一行裸標題，兩者都不符，
        所以最後一個平台區段會把整份拆解吞進來。這一條釘住長度是先砍 meta 才量的。
        """
        body = "a" * 2900
        long_teardown = self.TEARDOWN + "\n" + "註解 " * 200
        self.assertNotIn("LINKEDIN_LEN", _codes(f"## LinkedIn 版（英文）\n\n{body}\n\n{long_teardown}"))

    def test_bindings_are_not_counted(self) -> None:
        """綁定標記貼出去之前會被剝掉，算進長度是假紅。"""
        body = "a" * 2980 + " [evidence:0123456789abcdef#x]"
        self.assertNotIn("LINKEDIN_LEN", _codes(self._post(body)))

    def test_both_language_sections_are_measured(self) -> None:
        """⚠️ 中英各一版**都含 "LinkedIn"**，`_platform_sections` 同平台只留先出現的那一個。

        走那條路會讓第二版完全不被量到，而漏量與通過長得一模一樣。
        """
        text = (
            "## LinkedIn 版（中文）\n\n短的。\n\n"
            "## LinkedIn 版（英文）\n\n" + "a" * 3200 + "\n\n" + self.TEARDOWN
        )
        f = [x for x in analyze(text) if x.code == "LINKEDIN_LEN"]
        self.assertEqual(len(f), 1)
        self.assertIn("英文", f[0].message)

    def test_non_linkedin_section_is_not_measured(self) -> None:
        text = "## Threads 版\n\n" + "a" * 3200 + "\n\n" + self.TEARDOWN
        self.assertNotIn("LINKEDIN_LEN", _codes(text))

    def test_helpers_are_shared_with_publish_copy(self) -> None:
        """剝綁定與砍 meta 只能有一份實作（EFM-026）——`publish_copy` 指向這裡。"""
        import publish_copy as pc
        self.assertIs(pc.strip_bindings, strip_bindings)
        self.assertIs(pc._cut_at_meta, cut_at_meta)


if __name__ == "__main__":
    unittest.main()


class TestRemedies(unittest.TestCase):
    """訊息說「哪裡錯」不夠，要說「怎麼修」。

    為什麼這組存在（docs/QUALITY_GATES_AUDIT.md，回饋訊號品質）：
    `[FATAL] PUNCT: 半形標點 ','` 告訴你哪裡錯，卻沒說正解是跑
    `normalize_punctuation.py`——而 SKILL.md 步驟 5 **明文禁止手改標點**
    （「呈現給使用者的是腳本輸出、不是自己手打的版本」）。
    只報「有個半形逗號」會把人推向那個被禁止的做法：訊號把人帶錯方向，
    比沒有訊號更糟。
    """

    def test_every_emitted_code_has_a_remedy(self):
        """新增檢查碼 MUST 同時給修法——這條是完整性棘輪。

        從 **原始碼** 抽出所有 `Finding(<severity>, <code>` 的字面量，而不是
        從測試觀察到的碼推回去（那會循環論證：沒被測到的碼也不會被這裡抓到）。
        """
        import re
        src = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "scripts", "validate_post.py",
        )
        with open(src, encoding="utf-8") as fh:
            text = fh.read()
        emitted = set(re.findall(r'Finding\(\s*"[A-Z]+"\s*,\s*"([A-Z_]+)"', text))
        self.assertTrue(emitted, "沒抽到任何碼——正則與原始碼形態脫節了")
        missing = sorted(emitted - set(_REMEDIES))
        self.assertEqual(missing, [], f"這些碼沒有對應修法：{missing}")

    def test_output_carries_the_remedy_for_a_hit_code(self):
        text = "市場今天很熱,但值得想一想。（非投資建議）"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            main_rc = _run_main_capturing(text, err)
        self.assertEqual(main_rc, 1)
        out = err.getvalue()
        self.assertIn("下一步：", out)
        self.assertIn("normalize_punctuation.py", out)

    def test_only_hit_codes_are_listed(self):
        # 對照組：全部碼都印出來也會讓上一條通過，但那是雜訊不是訊號
        text = "市場今天很熱,但值得想一想。（非投資建議）"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _run_main_capturing(text, err)
        out = err.getvalue()
        self.assertNotIn("MISSING_PLATFORM:", out)
        self.assertNotIn("THREADS_LEN:", out)

    def test_clean_draft_prints_no_next_steps(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _run_main_capturing(CLEAN, err)
        self.assertNotIn("下一步：", err.getvalue())


# --------------------------------------------------------------------------
# 證據綁定（[evidence:<id>]）——語法層
# --------------------------------------------------------------------------

_ID = "0123456789abcdef"
_ID2 = "fedcba9876543210"

_BOUND_BY_TEARDOWN = f"""素材拆解
- 事實候選（可溯源）：該季資本開支上升。
- 觀點區（轉述處理）：分析師認為投放會延續。
- 來源層級：第一層
- 不採用的情緒敘事：「資本支出失控」這個標題框架。
- 數字綁定：676 億元 [evidence:{_ID}]

該季資本開支 676 億元，幾乎等於前一個完整年度的水位。

非投資建議。
"""

_BOUND_INLINE = f"""該季資本開支 676 億元 [evidence:{_ID}]，毛利率落在 51%-53% [evidence:{_ID2}]。

非投資建議。
"""


class BindingSyntaxTests(unittest.TestCase):
    def test_teardown_binding_counts_as_source(self):
        """綁定列裡宣告的數字，不該再被 NUM_NO_SOURCE 追著要出處。"""
        self.assertNotIn("NUM_NO_SOURCE", _codes(_BOUND_BY_TEARDOWN))
        self.assertNotIn("NUM_UNBOUND", _codes(_BOUND_BY_TEARDOWN))

    def test_binding_line_does_not_trigger_bullet_or_fatal(self):
        """綁定列仍在被遮蔽的拆解區塊裡：不得因此多出 BULLET，也不得有 FATAL。"""
        self.assertNotIn("BULLET", _codes(_BOUND_BY_TEARDOWN))
        self.assertFalse(_has_fatal(_BOUND_BY_TEARDOWN))

    def test_marker_itself_is_not_fatal(self):
        """`[evidence:<id>]` 的字元不可以踩到 emoji/箭頭/標點殘留。

        標記裡的半形冒號兩側都是 ASCII，所以不算「鄰接中文的半形標點」。
        這一條釘住的是介面本身能不能寫在正文裡。
        """
        self.assertFalse(_has_fatal(_BOUND_INLINE))

    def test_inline_marker_covers_every_number_before_it(self):
        """一個來源兩個數字（`51%-53%`）是正常寫法，不該要求各自帶標記。"""
        scan = scan_bindings(_BOUND_INLINE)
        self.assertEqual(scan.unbound, ())
        self.assertEqual({b.value for b in scan.bindings}, {"676億", "51%", "53%"})

    def test_unbound_number_reported_only_once_bindings_exist(self):
        """已經在綁了，剩下的數字要被點名——而且只收到 NUM_UNBOUND 一個訊息。"""
        text = _BOUND_INLINE.replace("非投資建議。", "另外市占率約 4%。\n\n非投資建議。")
        codes = _codes(text)
        self.assertIn("NUM_UNBOUND", codes)
        self.assertNotIn("NUM_NO_SOURCE", codes)

    def test_no_binding_at_all_keeps_old_warning(self):
        """一篇都沒綁的，維持原本的 NUM_NO_SOURCE，不額外報 NUM_UNBOUND。"""
        codes = _codes("該季資本開支 676 億元，值得注意。\n\n非投資建議。\n")
        self.assertIn("NUM_NO_SOURCE", codes)
        self.assertNotIn("NUM_UNBOUND", codes)

    def test_bad_marker_is_not_a_binding(self):
        """id 不是 16 位小寫 hex 就不算綁定——寧可報未綁，不可以認一個假 id。"""
        for bad in ("[evidence:XYZ]", "[evidence:0123456789abcde]", "[evidence:0123456789ABCDEF]"):
            with self.subTest(bad=bad):
                scan = scan_bindings(f"資本開支 676 億元 {bad}。")
                self.assertEqual(scan.bindings, ())
                self.assertEqual(scan.unbound, ("676 億",))

    def test_normalize_quant_is_writing_only(self):
        """正規化只處理寫法（全形、千分位、空白），**不做單位換算**。"""
        self.assertEqual(normalize_quant("16,800 元"), normalize_quant("16800元"))
        self.assertEqual(normalize_quant("５１％"), "51%")
        self.assertNotEqual(normalize_quant("1.68 萬元"), normalize_quant("16800元"))

    def test_remedy_exists_for_new_code(self):
        self.assertIn("NUM_UNBOUND", _REMEDIES)


class EnglishCoverageTests(unittest.TestCase):
    """本 skill 會出英文版（LinkedIn），偵測器只認中文等於對英文輸出全盲。"""

    def test_english_disclaimer_is_recognised(self):
        text = "Memory prices rose sharply this quarter. This is not investment advice.\n"
        self.assertNotIn("NO_DISCLAIMER", _codes(text, bundle=False))

    def test_disclaimer_match_is_case_insensitive(self):
        """句首會大寫——`Not investment advice.` 與小寫是同一件事。"""
        self.assertNotIn("NO_DISCLAIMER", _codes("Prices rose. Not investment advice.\n"))

    def test_english_attribution_suppresses_num_no_source(self):
        text = "According to TrendForce, the share reached 22% this year. Not investment advice.\n"
        self.assertNotIn("NUM_NO_SOURCE", _codes(text))

    def test_chinese_disclaimer_still_works(self):
        self.assertNotIn("NO_DISCLAIMER", _codes("記憶體價格上升。非投資建議。\n"))

    def test_english_hype_is_detected(self):
        """這個缺口在 2026-09-22 補上了（原測試斷言的是「還沒做」）。

        擴充前先量誤判率——量法與結果記在 `scripts/validate_post.py` 的 `_HYPE_EN`
        註解與 `_EN_REJECTED`，下面幾條測試是那次量測的結論。
        """
        self.assertIn("HYPE", _codes("This trade offers guaranteed returns. Not investment advice.\n"))

    def test_english_hype_matches_plural_form(self):
        """`\b` 之下 `guaranteed return` 咬不到 `guaranteed returns`，而後者才是自然講法。

        ⚠️ 每一條**只放一個**目標詞。第一版把三個形態寫在同兩句話裡，於是撇號與連字號
        那兩條是靠句子裡**另一個**詞過的——**變異測試把它們全部關掉，測試照樣綠**。
        """
        self.assertIn("HYPE", _codes("This one offers guaranteed returns.\n"))

    def test_english_hype_matches_curly_apostrophe(self):
        """`can't` 經過編輯器或平台常變成 `can’t`。**換了一個撇號的喊單句看起來一模一樣。**"""
        self.assertIn("HYPE", _codes("You simply can\u2019t lose on this one.\n"))
        self.assertIn("HYPE", _codes("You simply can't lose on this one.\n"))

    def test_english_hype_treats_space_and_hyphen_as_the_same(self):
        self.assertIn("HYPE", _codes("It is a total no brainer.\n"))
        self.assertIn("HYPE", _codes("It is a total no-brainer.\n"))

    def test_english_cta_is_detected_at_info(self):
        findings = analyze("The price target implies more upside. Not investment advice.\n")
        cta = [f for f in findings if f.code == "CTA"]
        self.assertTrue(cta)
        self.assertEqual({f.severity for f in cta}, {"INFO"})

    def test_english_hype_and_cta_keep_their_severities(self):
        """嚴重度是這兩個碼的全部差別：HYPE 判 writer 本人語氣（WARN），CTA 交人判（INFO）。

        英文那一半降級或升級都不會讓「有沒有偵測到」的測試變紅，所以另外釘住。
        """
        hype = [f for f in analyze("This one offers guaranteed returns.\n") if f.code == "HYPE"]
        self.assertEqual({f.severity for f in hype}, {"WARN"})
        cta = [f for f in analyze("We would accumulate on weakness.\n") if f.code == "CTA"]
        self.assertEqual({f.severity for f in cta}, {"INFO"})


class EnglishFalsePositiveTests(unittest.TestCase):
    """收哪些英文詞是**量出來的**。這些句子是量測時命中候選詞的合法分析句。

    每一條都對應 `_EN_REJECTED` 裡的一筆——退掉的詞不寫下來，下一個人會「順手補上」，
    而補上之後這些誤報要再被發現一次。
    """

    LEGIT = (
        "Buy-side research houses have documented the shift toward debt issuance.",
        "The company said it would sell its stake in the joint venture.",
        "Sell-through at the channel level remains the cleaner read.",
        "Enterprise server demand has not deferred over the long run.",
        "Short-term contract prices and long-term supply agreements diverged.",
        "All in all, the transmission chain should be discounted.",
        "The all-in cost of a wafer converted to HBM is higher than it looks.",
        "Moonshot AI releases open-weight Kimi K3; chip sector implications follow.",
        "On the conventional side, buyers pay out of operating cash flow.",
        "That is not a free lunch; it is a volatility trade.",
    )

    def test_no_hype_on_legitimate_analysis_sentences(self):
        """HYPE 是 WARN 且判的是 writer 本人語氣，在合法句上**必須零命中**。"""
        for sentence in self.LEGIT:
            with self.subTest(sentence=sentence):
                self.assertNotIn("HYPE", _codes(sentence + " Not investment advice.\n"))

    def test_word_boundary_stops_an_enabled_term_from_biting_a_longer_word(self):
        """中文那套（`text.find`）照搬到英文就會咬進別的字。

        實測起點是 `buy` 在一篇真實英文貼文裡命中 3 次、全部是 `buyers`。⚠️ 但用 `buy`
        當這條的樣本**驗不到東西**——它是被退掉的詞，本來就不在清單裡，拿掉詞界也不會
        有人咬到 `Buyers`（第一版就是這樣綠的）。所以改用**啟用中**的 `accumulate`：
        `Accumulated depreciation` 是正常的會計用語，詞界是它不被咬的唯一原因。
        """
        self.assertNotIn("CTA", _codes("Accumulated depreciation rose as the older fabs aged.\n"))
        self.assertNotIn("CTA", _codes("Buyers pay out of operating cash flow.\n"))

    def test_leading_word_boundary_matters_on_its_own(self):
        """**前後兩個詞界各擋一種穿法，要分開驗。**

        上一條（`Accumulated`）只靠**後**詞界就過了，所以把**前**詞界拿掉它照樣綠——
        變異測試量出來的。真正只有前詞界擋得住的是這句：`ago long-term` 裡面有
        `go long`，而 `two years ago long-term rates fell` 是完全正常的一句話。
        """
        self.assertNotIn("CTA", _codes("Two years ago long-term rates fell.\n"))

    def test_rejected_terms_are_recorded_with_reasons(self):
        """退掉的詞要留下理由，而且不可以又出現在啟用清單裡。"""
        from validate_post import _CTA_EN, _EN_REJECTED, _HYPE_EN

        self.assertTrue(_EN_REJECTED)
        for term, reason in _EN_REJECTED.items():
            with self.subTest(term=term):
                self.assertTrue(reason.strip(), f"{term} 沒有寫理由")
                self.assertNotIn(term, _HYPE_EN)
                self.assertNotIn(term, _CTA_EN)

    def test_real_repo_english_corpus_produces_no_hype(self):
        """拿 repo 裡真實的英文語料當回歸樣本——證據引文與事件檔案庫。

        量測當時就是這批語料撈出 `moonshot`（Moonshot AI 是公司名，檔案庫裡有 2 筆）。
        """
        import json
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        blobs = [p.read_text(encoding="utf-8") for p in (root / "data" / "evidence").glob("*.json")]
        blobs.append((root / "data" / "intel_log.jsonl").read_text(encoding="utf-8"))
        self.assertTrue(blobs, "語料不見了，這條測試就不是在驗東西")
        for blob in blobs:
            # 以純文字掃描即可；這裡只關心喊單詞有沒有咬到真實語料
            self.assertNotIn("HYPE", _codes(json.dumps(blob, ensure_ascii=False)))


class RemedyCoverageTests(unittest.TestCase):
    """`_REMEDIES` 是「哪裡錯」之外的「怎麼修」，每個碼都該有一條。

    順便把 `docs/QUALITY_GATES_AUDIT.md` 那一列釘住：它宣稱的碼清單是**現況**，
    而手寫的清單會過期——本列已經停在 12 碼而實際 14 碼過一次，**過期的清單與
    正確的長得一模一樣**。
    """

    def test_every_emitted_code_has_a_remedy(self):
        """能被 analyze() 印出來的碼都要有下一步；沒有的話訊息只說得出哪裡錯。"""
        import re as _re

        source = (
            pathlib.Path(__file__).resolve().parent.parent / "scripts" / "validate_post.py"
        ).read_text(encoding="utf-8")
        emitted = set(_re.findall(r'Finding\(\s*"(?:FATAL|WARN|INFO)",\s*"([A-Z_]+)"', source))
        self.assertTrue(emitted, "一個碼都沒抓到，這條測試就不是在驗東西")
        self.assertEqual(emitted - set(_REMEDIES), set(), "這些碼沒有登記 _REMEDIES")

    def test_audit_doc_lists_the_current_codes(self):
        doc = (
            pathlib.Path(__file__).resolve().parent.parent / "docs" / "QUALITY_GATES_AUDIT.md"
        ).read_text(encoding="utf-8")
        row = [ln for ln in doc.splitlines() if ln.startswith("| 涵蓋的檢查碼 |")]
        self.assertEqual(len(row), 1, "找不到（或找到多個）涵蓋的檢查碼那一列")
        for code in _REMEDIES:
            self.assertIn(code, row[0], f"稽核文件那一列少了 {code}")
        self.assertIn(f"{len(_REMEDIES)}/{len(_REMEDIES)}", row[0], "宣稱的碼數與實際不符")


class EnglishNumberUnitTests(unittest.TestCase):
    """英文的數字寫法。⚠️ 這個洞與漢字數字那個**不同級**：漢字數字要刻意寫才踩到，
    `$4.2 billion` 與 `59.5 percent` 是英文的**默認寫法**，所以每次都踩。
    """

    NATURAL = (
        "Capex rose to $420 million this quarter.",
        "Capex rose to $4.2 billion this quarter.",
        "Capex rose to $4.2bn this quarter.",
        "The input price is US$0.042 per million tokens.",
        "Gross margin reached 59.5 percent.",
        "The gap widened by 15 percentage points.",
        "Shipments hit 1.2 million units.",
        "The spread moved 25 bps.",
    )

    def test_natural_english_quantities_need_a_source(self):
        for sentence in self.NATURAL:
            with self.subTest(sentence=sentence):
                self.assertIn("NUM_NO_SOURCE", _codes(sentence + " Not investment advice.\n"))

    def test_percent_sign_followed_by_punctuation_still_matches(self):
        """⚠️ 詞界的陷阱：`%` 兩邊都不是文字字元，所以**強制** `\\b` 會讓 `59.5%.`
        變成抓不到。單位因此分成符號組與字母組，只有字母組加詞界。
        （第一版試圖寫 `\\b?` —— 零寬斷言不能加量詞，直接 `re.error`。）
        """
        self.assertIn("NUM_NO_SOURCE", _codes("Margin was 59.5%. Not investment advice.\n"))
        self.assertIn("NUM_NO_SOURCE", _codes("毛利率 59.5%。非投資建議。\n"))

    def test_bare_numbers_are_still_not_quantities(self):
        """原本刻意的取捨沒有被放寬：裸數字多半是年份、月份、則數。"""
        for sentence in ("In 2026 the third reading was published.",
                         "Point 3 of the filing.",
                         "二〇二六年第 3 則。"):
            with self.subTest(sentence=sentence):
                self.assertNotIn("NUM_NO_SOURCE", _codes(sentence + " 非投資建議。\n"))

    def test_word_boundary_stops_million_from_matching_millionaire(self):
        """⚠️ 這條測試第一版**過得不明不白**：樣本句寫的是 `millionaire`，而它含有 `ir`，
        於是 `_ATTRIBUTION` 裡的 `IR` 把 NUM_NO_SOURCE 整條壓掉——拿掉數字單位的詞界，
        測試照樣綠。變異測試撈出來的。樣本改成不含 `ir` 的字。
        """
        self.assertNotIn("NUM_NO_SOURCE", _codes("A 1.2 millionth of a second. 非投資建議。\n"))


class AttributionNeedleBoundaryTests(unittest.TestCase):
    """`_ATTRIBUTION`／`_DISCLAIMERS` 的拉丁 needle 要走詞界，中日韓走子字串。

    ⚠️ **這是一個由改善引入的迴歸**：為了認英文免責語而把比對改成小寫化之後，
    `IR`（投資人關係）從「只咬字面大寫的 IR」變成通配符，咬進 `first`／`third`／
    `their`／`requires`／`direction`／`environment`。後果是**英文文本只要出現那幾個
    字，`NUM_NO_SOURCE` 就整條失效**——而那些字在英文財經寫作裡避不開。
    """

    COMMON = ("millionaire", "first", "third", "their", "requires", "direction",
              "environment", "circuit", "airline", "chair", "spiral")

    def test_two_letter_needle_does_not_match_inside_words(self):
        from validate_post import _ATTRIBUTION

        for word in self.COMMON:
            with self.subTest(word=word):
                self.assertFalse(has_any(word, _ATTRIBUTION), f"{word!r} 不該算成出處標註")

    def test_standalone_ir_is_still_recognised(self):
        from validate_post import _ATTRIBUTION

        self.assertTrue(has_any("Taken from the company IR page.", _ATTRIBUTION))

    def test_numbers_without_a_source_are_flagged_in_ordinary_english(self):
        """迴歸的實際後果：這三句寫了數字、零出處，修好前全部不報。"""
        for sentence in ("Capex rose to $4.2 billion in their first quarter.",
                         "Margin reached 59.5 percent, the third consecutive gain.",
                         "Shipments hit 1.2 million units, which requires more capacity."):
            with self.subTest(sentence=sentence):
                self.assertIn("NUM_NO_SOURCE", _codes(sentence + " Not investment advice.\n"))

    def test_real_attribution_still_suppresses_it(self):
        self.assertNotIn("NUM_NO_SOURCE", _codes(
            "According to the filing, capex rose to $4.2 billion in their first quarter."
            " Not investment advice.\n"))

    def test_cjk_needles_still_match_as_substrings(self):
        """中日韓不能走詞界（`\\b` 在 CJK 之間不成立），所以按字元種類分流。"""
        from validate_post import _ATTRIBUTION, _DISCLAIMERS

        self.assertTrue(has_any("根據研究機構統計，毛利率上升。", _ATTRIBUTION))
        self.assertTrue(has_any("以上為個人觀察，非投資建議。", _DISCLAIMERS))


class EnglishMetaBlockTests(unittest.TestCase):
    """英文稿的 meta 區塊（自我檢查行、素材拆解）也要被遮蔽。

    ⚠️ 其中 HYPE 那一條是**迴歸測試**：英文喊單偵測上線（2026-09-22）之後、英文遮蔽
    補上之前，英文拆解裡「不採用的情緒敘事」複述喊單字眼會誤報。加了偵測而沒加遮蔽，
    等於把一個誤報親手裝上去。
    """

    EN_TEARDOWN = (
        "Source teardown\n"
        "- Verifiable facts: HBM share of DRAM wafer input.\n"
        "- Rejected framings: the guaranteed returns pitch is excluded.\n"
        "- Number bindings: 22% [evidence:8d27735d47f68e4d#hbm_wafer_share_2026]\n"
        "\n"
        "## LinkedIn 版\n"
        "The share was 22%. Not investment advice.\n"
        "\n"
        "Self-check: ✅ no emoji · ✅ disclosure at the end\n"
    )

    def test_english_self_check_line_is_masked(self):
        """**這一格是 FATAL**：不遮蔽的話英文稿會被自己的輸出模板擋下來，
        而擋下來的理由與「這篇真的放了 emoji」長得一模一樣。
        """
        self.assertNotIn("EMOJI", _codes(self.EN_TEARDOWN))

    def test_english_teardown_is_not_body_text(self):
        codes = _codes(self.EN_TEARDOWN)
        self.assertNotIn("BULLET", codes)
        self.assertNotIn("HYPE", codes)

    def test_english_binding_declaration_is_parsed(self):
        """英文宣告列解析不到時，正文那個數字會被報成未綁——而它明明綁好了。
        「叫人去綁一個已經綁好的數字」這種訊息會讓人不再相信這個碼。
        """
        scan = scan_bindings(self.EN_TEARDOWN)
        self.assertEqual([(b.value, b.record_id) for b in scan.bindings],
                         [("22%", "8d27735d47f68e4d")])
        self.assertEqual(list(scan.unbound), [])

    def test_a_bulleted_block_without_any_teardown_label_is_not_exempt(self):
        """⚠️ 這一項擋的是「標題字串偶然撞到」，**不是刻意繞過**——見程式註解。"""
        text = "Source teardown\n- just some bullets\n- and more\n\n## LinkedIn 版\n內文。非投資建議。\n"
        self.assertIn("BULLET", _codes(text))

    def test_chinese_meta_blocks_still_work(self):
        text = ("素材拆解\n- 不採用的情緒敘事：某標題喊「這檔必漲、快上車」\n\n"
                "## LinkedIn 版\n內文（非投資建議）\n自我檢查：✅ 零 emoji\n")
        codes = _codes(text)
        self.assertNotIn("HYPE", codes)
        self.assertNotIn("EMOJI", codes)


class EnglishTierMarkerTests(unittest.TestCase):
    """英文導讀的選讀標記與層級 token。"""

    def test_english_digest_without_tier_labels_is_flagged(self):
        text = "In this issue\n\nFirst, memory prices rose. Not investment advice.\n"
        self.assertIn("NO_TIER", _codes(text))

    def test_capitalised_english_tier_token_counts(self):
        """⚠️ **加了別名而沒改比對方式，看起來跟補好了一模一樣。**

        `In this issue` 句首大寫，對 `"in this issue" in text` 是 False，所以兩邊都要走
        小寫化比對的 `has_any`，不能用裸 `in`。
        """
        text = ("In this issue\n\nFirst, prices rose (Second-tier source). "
                "Not investment advice.\n")
        self.assertNotIn("NO_TIER", _codes(text))

    def test_chinese_digest_still_flagged(self):
        self.assertIn("NO_TIER", _codes("本期選讀\n\n第一則，記憶體漲價。非投資建議。\n"))


class CjkNumeralTests(unittest.TestCase):
    """漢字數字是「有數字就要有出處」這條規則的**正字法大小的後門**。

    ⚠️ 繞過的樣子與通過一模一樣：同一組數字寫成阿拉伯數字被擋，寫成漢字全綠。
    收哪些字是量出來的——樣本是 repo 裡 16 份中文散文（78,590 字元）＋對抗樣本。
    """

    QUANTITIES = ("毛利率逾八成", "季增幅都在七成上下", "一天蒸發兩兆市值",
                  "資本支出四百二十億美元", "升息至百分之三點七五",
                  "營收三千萬元", "獲利翻兩倍")
    PROSE = ("萬億兆的數字對不上", "中性一點", "差異只在兩點", "列多一點",
             "保守了一點", "一成不變的規則", "萬一出錯", "十分重要",
             "三思而後行", "第三層來源", "四個象限", "一脈相承",
             "十二比零全票通過", "二〇二六年第三季")

    def test_cjk_quantities_need_a_source(self):
        for phrase in self.QUANTITIES:
            with self.subTest(phrase=phrase):
                self.assertIn("NUM_NO_SOURCE", _codes(phrase + "。非投資建議。\n"))

    def test_ordinary_chinese_prose_is_not_a_quantity(self):
        """這些全是 repo 裡真實存在的句子或常見成語。誤報會讓人忽略這個碼。"""
        for phrase in self.PROSE:
            with self.subTest(phrase=phrase):
                self.assertNotIn("NUM_NO_SOURCE", _codes(phrase + "。非投資建議。\n"))

    def test_scale_characters_alone_are_not_a_number(self):
        """`萬億兆` 全是位數字——命中的是 `QUALITY_GATES_AUDIT.md` 討論單位本身那一句。
        所以數字串**必須含至少一個真數字**。
        """
        from validate_post import _QUANT

        self.assertEqual([m.group() for m in _QUANT.finditer("帶萬億兆的數字")], [])
        self.assertEqual([m.group() for m in _QUANT.finditer("蒸發兩兆")], ["兩兆"])

    def test_dian_is_deliberately_excluded(self):
        """`點` 退掉是量出來的：8 次命中全是誤報。這條釘住那個決定。"""
        from validate_post import _CJK_UNITS

        self.assertNotIn("點", _CJK_UNITS.replace("個百分點", ""))


class TeardownShapeTests(unittest.TestCase):
    """拆解是這份輸出裡**唯一被刻意排除在檢查之外**的區塊。

    ⚠️ 實測：整段缺席 exit 0；寫「來源層級：我說是第一層就是第一層」也 exit 0。
    `SKILL.md:158` 寫著「別靠拆解充數」，而那是一句叮嚀，沒有任何東西在看。
    """

    FULL = ("素材拆解\n"
            "- 事實候選（可溯源）：某數字\n"
            "- 觀點區（轉述處理）：某說法\n"
            "- 來源層級：第三層\n"
            "- 不採用的情緒敘事：某框架\n"
            "- 數字綁定：無\n"
            "\n## LinkedIn 版\n內文。非投資建議。\n")

    def test_complete_teardown_is_clean(self):
        self.assertNotIn("TEARDOWN_INCOMPLETE", _codes(self.FULL))

    def test_missing_rows_are_named(self):
        text = self.FULL.replace("- 觀點區（轉述處理）：某說法\n", "").replace("- 數字綁定：無\n", "")
        findings = [f for f in analyze(text) if f.code == "TEARDOWN_INCOMPLETE"]
        self.assertEqual(len(findings), 1)
        self.assertIn("觀點區", findings[0].message)
        self.assertIn("數字綁定", findings[0].message)

    def test_absent_teardown_is_deliberately_not_flagged(self):
        """⚠️ **缺席不報是刻意的**：`SKILL.md:118` 明文允許「驗證檔放三版內文即可」，
        要求拆解會讓**文件寫的工作流**每次都紅，而每次都紅的閘門會退化成沒人看的雜訊。
        缺席那件事人讀輸出就看得見；欄位空洞看不見。
        """
        self.assertNotIn("TEARDOWN_INCOMPLETE", _codes("內文。非投資建議。\n"))

    def test_english_teardown_rows_count(self):
        text = ("Source teardown\n"
                "- Verifiable facts: a number\n"
                "- Opinion (attributed): a claim\n"
                "- Source tier: third-tier\n"
                "- Rejected framings: a frame\n"
                "- Number bindings: none\n"
                "\n## LinkedIn 版\nBody. Not investment advice.\n")
        self.assertNotIn("TEARDOWN_INCOMPLETE", _codes(text))


class PowerUnitQuantityTests(unittest.TestCase):
    """電力與能源單位（2026-09-25 加）。

    **為什麼要它**：資料中心的交付量寫成 `850MW`，而在此之前 `_QUANT` 不認這個形狀，
    於是那個數字既不進 `NUM_NO_SOURCE` 也綁不上證據——`scan_bindings` 對它視而不見，
    **而 `[evidence:…]` 標記照樣印在稿子上，看起來像已查核**。實案：09-25 那篇貼文。
    """

    def test_megawatt_without_space_is_a_quantity(self):
        self.assertEqual([m.group() for m in _QUANT.finditer("單季交付 850MW 容量")], ["850MW"])

    def test_energy_forms_are_matched_whole(self):
        """`MWh` 要整串命中，不可以只吃到 `MW` 而把 `h` 丟在外面。

        ⚠️ 這條**驗不出交替的順序**：把長形排到短形後面，本條照樣通過（突變實測
        NOT KILLED）——因為交替會回溯。它釘住的是「整串命中」這個結果本身。
        """
        self.assertEqual([m.group() for m in _QUANT.finditer("120 MWh")], ["120 MWh"])
        self.assertEqual([m.group() for m in _QUANT.finditer("850MWh")], ["850MWh"])

    def test_gigawatt_and_kilowatt(self):
        self.assertEqual([m.group() for m in _QUANT.finditer("5 GW 與 1.5 kWh")], ["5 GW", "1.5 kWh"])

    def test_taiwan_ticker_is_not_a_power_figure(self):
        """`TW` 退掉的理由：`2330 TW` 是台股代號寫法，不是 2330 兆瓦。

        ⚠️ 這條是**對照組**——它保護的是一個本庫目前 0 次命中的形狀，所以沒有量測
        背書，只有結構上的可預見性。收 `TW` 的人會讓這條轉紅。
        """
        self.assertIsNone(_QUANT.search("2330 TW"))

    def test_bare_watt_is_not_a_quantity(self):
        """單字母＋IGNORECASE 會把 `5 w` 都算進來。"""
        self.assertIsNone(_QUANT.search("5 w"))

    def test_megawatt_binds_to_an_evidence_record(self):
        """端到端：認得是數量之後，`[evidence:<id>#欄位]` 才解析得到它。"""
        text = "單季交付 850MW 容量 [evidence:" + "a" * 16 + "#dc_capacity_added]。\n"
        got = {(b.value, b.field) for b in scan_bindings(text).bindings}
        self.assertIn(("850MW", "dc_capacity_added"), got)

    def test_rejected_units_are_recorded_with_reasons(self):
        """退掉的單位要留理由，而且不可以又出現在啟用的樣式裡。"""
        self.assertTrue(_QUANT_UNIT_REJECTED)
        for unit, reason in _QUANT_UNIT_REJECTED.items():
            with self.subTest(unit=unit):
                self.assertTrue(reason.strip(), f"{unit} 沒有寫理由")
                self.assertIsNone(_QUANT.search(f"2330 {unit}"))
