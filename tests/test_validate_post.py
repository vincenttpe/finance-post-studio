#!/usr/bin/env python3
"""validate_post 回歸測試：FATAL（emoji/箭頭/標點）擋、WARN/INFO 提示不擋。"""

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from validate_post import analyze, main  # noqa: E402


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
        # 原本寫成沒有標題的散文（"LinkedIn ... Facebook ... Threads ..."），
        # 那是照舊版全文子字串比對寫的；齊全只認區段標題，故改為三個真標題。
        text = (
            "## LinkedIn 版\n內文（非投資建議）\n"
            "## Facebook 版\n內文（非投資建議）\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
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

    def test_prose_mention_does_not_satisfy_platform_check(self):
        """回歸：檔頭散文提到平台名，不得當成該平台有版本。

        舊版用全文子字串比對，「本次未產 Threads 版」這句話本身就餵飽了檢查，
        於是缺版本靜默通過（實際出刊時踩到過）。齊全只能認區段標題。
        """
        text = (
            "（依指定只產兩版，本次未產 Threads 版，輸出守門以逐版單檔驗證為準。）\n"
            "## LinkedIn 版\n內文（非投資建議）\n"
            "## Facebook 版\n內文（非投資建議）\n"
        )
        findings = [f for f in analyze(text, bundle=True) if f.code == "MISSING_PLATFORM"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, "FATAL")
        self.assertIn("Threads", findings[0].message)
        self.assertEqual(_run_main(text, "--bundle"), 1)

    def test_platform_names_without_headings_all_missing(self):
        # 三個平台名都只出現在散文裡，三個版本就都算缺
        findings = [
            f for f in analyze("LinkedIn Facebook Threads（非投資建議）", bundle=True)
            if f.code == "MISSING_PLATFORM"
        ]
        self.assertEqual(len(findings), 3)

    def test_heading_with_platform_name_counts_once_per_platform(self):
        # 對照：真的有三個區段標題時不得誤報（即使別處也提到平台名）
        text = (
            "本批三平台齊出，LinkedIn 與 Facebook 走分析體。\n"
            "## LinkedIn 版\n內文（非投資建議）\n"
            "## Facebook 版\n內文（非投資建議）\n"
            "## Threads 版\n內文（非投資建議）\n"
        )
        self.assertNotIn("MISSING_PLATFORM", _codes(text, bundle=True))
        self.assertEqual(_run_main(text, "--bundle"), 0)


if __name__ == "__main__":
    unittest.main()
