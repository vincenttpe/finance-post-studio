#!/usr/bin/env python3
"""normalize_punctuation 回歸測試：保留數字/URL/股票代號，轉中文鄰接標點。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from normalize_punctuation import find_advisory_residual, find_residual, normalize  # noqa: E402


class TestNormalize(unittest.TestCase):
    def test_chinese_adjacent_comma_to_fullwidth(self):
        self.assertEqual(normalize("他說,你好"), "他說，你好")

    def test_colon_adjacent_chinese(self):
        self.assertEqual(normalize("結論:很好"), "結論：很好")

    def test_decimal_between_digits_preserved(self):
        # 5.6 兩側皆數字 → 保留；逗號右鄰中文 → 轉全形
        self.assertEqual(normalize("漲了5.6,很多"), "漲了5.6，很多")

    def test_thousands_separator_preserved(self):
        self.assertEqual(normalize("成交1,000股"), "成交1,000股")

    def test_time_colon_preserved(self):
        self.assertEqual(normalize("12:30開盤"), "12:30開盤")

    def test_url_internal_punct_preserved(self):
        text = "詳見 https://example.com/p?a=1&b=2 這裡"
        self.assertEqual(normalize(text), text)

    def test_stock_code_preserved(self):
        # NVDA 本體不動；右鄰「跌」是中文 → 逗號轉全形
        self.assertEqual(normalize("NVDA,跌了"), "NVDA，跌了")

    def test_us_abbreviation_dot_preserved(self):
        self.assertEqual(normalize("U.S. 市場"), "U.S. 市場")

    def test_ellipsis_after_chinese(self):
        self.assertEqual(normalize("還在學..."), "還在學……")

    def test_existing_fullwidth_ellipsis_idempotent(self):
        self.assertEqual(normalize("自由……"), "自由……")

    def test_paren_adjacent_chinese(self):
        self.assertEqual(normalize("(非投資建議)"), "（非投資建議）")

    def test_idempotent(self):
        once = normalize("他說,你好5.6,很多...")
        self.assertEqual(normalize(once), once)

    def test_find_residual_flags_halfwidth(self):
        self.assertTrue(find_residual("他說,你好"))

    def test_find_residual_clean(self):
        self.assertEqual(find_residual("他說，你好5.6 與 1,000"), [])

    def test_find_residual_index_relative_to_original_after_ellipsis(self):
        # 回歸：殘留標點前有省略號時，回報索引須指向「原始」字串的該標點
        text = "還在學...,你好"
        hits = find_residual(text)
        self.assertEqual([ch for _, ch in hits], [","])
        idx, ch = hits[0]
        self.assertEqual(text[idx], ch)

    def test_find_residual_skips_ellipsis_run(self):
        # 2 個以上連續句點視為刪節號候選，不列殘留
        self.assertEqual(find_residual("還在學..."), [])


class TestAdvisoryResidual(unittest.TestCase):
    def test_halfwidth_quote_adjacent_chinese_flagged(self):
        hits = find_advisory_residual('他說"市場瘋了"')
        self.assertEqual([ch for _, ch in hits], ['"', '"'])

    def test_english_apostrophe_not_flagged(self):
        self.assertEqual(find_advisory_residual("don't panic"), [])

    def test_hyphen_between_chinese_flagged(self):
        hits = find_advisory_residual("利率-通膨")
        self.assertEqual([ch for _, ch in hits], ["-"])

    def test_hyphen_in_ascii_term_not_flagged(self):
        # GPT-5、AI-驅動：至少一側英數 → 不 flag，避免誤報
        self.assertEqual(find_advisory_residual("GPT-5 出來了"), [])
        self.assertEqual(find_advisory_residual("AI-驅動的市場"), [])

    def test_normalize_leaves_quotes_untouched(self):
        # 引號配對需人判，normalize 刻意不自動轉
        text = '他說"市場瘋了"'
        self.assertEqual(normalize(text), text)


if __name__ == "__main__":
    unittest.main()
