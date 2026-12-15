#!/usr/bin/env python3
"""SKILL.md 與 `references/` 的相互到達性。

**為什麼要這一支**：從 BSG 那邊搬過來的一個實測發現——新加的一條 MUST
在 12 支 skill 的 prompt 裡**一個字都沒有**，於是生成側效果是 0，
而理由不是「效果小」，是**那條規則從來沒到模型面前**。

FPS 的對應風險是同一個形狀，只是機制不同：這裡沒有會靜默送出空內容的模組層，
規則到不到得了模型，取決於 SKILL.md 有沒有叫它去讀那一份檔。所以驗兩個方向：

  1. `references/` 底下每一份 `.md` 都要在 SKILL.md 被提到——否則它是**孤兒**：
     檔案在、內容寫得再好，模型不會知道要讀它。
     實案：`partner-docset-template.md` 在 `references/` 底下躺著，全 repo 零指向，
     `SKILL_ASSESSMENT_2026-09.md` 第 5 列已經點名過而沒有被執行，
     直到 2026-09-24 才移到 `docs/`。**已知而沒被擋住的東西，看起來跟沒問題一樣。**
  2. SKILL.md 提到的每一個 `references/...` 路徑都要真的存在——**斷鏈是同一件事的
     另一個方向**：叫模型去讀一份不存在的檔，它會照著自己的印象往下寫。

⚠️ **驗得到的是「有沒有被指名」，不是「有沒有被讀」。** SKILL.md 寫著「讀
`references/voice-profile.md`」而模型跳過去，這一支看不出來——那一半是 T0。
不要把這裡的綠燈讀成「規則確實進了 prompt」。
"""

import os
import re
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SKILL = os.path.join(_ROOT, "SKILL.md")
_REFS = os.path.join(_ROOT, "references")

# SKILL.md 裡引用 references 的寫法（反引號包或裸寫都算）。
_REF_PATH = re.compile(r"references/([A-Za-z0-9._-]+\.md)")


def _skill_text() -> str:
    with open(_SKILL, encoding="utf-8") as fh:
        return fh.read()


def _reference_files() -> list[str]:
    return sorted(n for n in os.listdir(_REFS) if n.endswith(".md"))


class ReferenceReachabilityTests(unittest.TestCase):
    def test_reference_dir_is_not_empty(self):
        """樣本是空的時候，下面兩條會**因為沒有東西可驗而全綠**。先擋這個。"""
        self.assertTrue(_reference_files(), "references/ 底下一份 .md 都沒有，測試本身失去意義")
        self.assertIn("references/", _skill_text(), "SKILL.md 一次都沒提到 references/")

    def test_every_reference_file_is_named_in_skill_md(self):
        """孤兒偵測：檔案在 `references/` 底下而 SKILL.md 沒提到它。"""
        text = _skill_text()
        orphans = [name for name in _reference_files() if name not in text]
        self.assertEqual(
            orphans, [],
            f"這幾份在 references/ 底下而 SKILL.md 沒有提到：{'、'.join(orphans)}"
            "——模型不會知道要讀它們。不該隨 skill 散布的就移出 references/，"
            "該讀的就在 SKILL.md 加載入指令",
        )

    def test_every_reference_named_in_skill_md_exists(self):
        """斷鏈偵測：SKILL.md 叫模型去讀一份不存在的檔。"""
        named = sorted(set(_REF_PATH.findall(_skill_text())))
        missing = [n for n in named if not os.path.exists(os.path.join(_REFS, n))]
        self.assertEqual(
            missing, [],
            f"SKILL.md 指向這幾份不存在的檔：{'、'.join(missing)}"
            "——模型讀不到，會照自己的印象往下寫",
        )

    def test_the_numbered_load_list_covers_the_core_rule_files(self):
        """四份核心規則檔要在**編號載入清單**裡，不只是被順口提到一次。

        ⚠️ 清單成員是**人工判定**：哪幾份算核心不是機械事實。這條釘住的是
        「有人決定過」，不是「決定得對」。要改就改這個清單並在 PR 裡說理由。
        """
        core = ("voice-profile.md", "tone-of-voice.md", "post-formats.md", "source-critique.md")
        load_lines = [
            ln for ln in _skill_text().splitlines()
            if re.match(r"^\s*\d+\.\s", ln) and "references/" in ln
        ]
        self.assertTrue(load_lines, "找不到編號載入清單，這條測試就不是在驗東西")
        blob = "\n".join(load_lines)
        for name in core:
            with self.subTest(name=name):
                self.assertIn(name, blob, f"{name} 不在編號載入清單裡")

    def test_each_long_mode_section_names_its_own_format_file(self):
        """模式專用格式檔不在每次必讀的清單裡，所以**模式那一節自己要指名它**。

        `post-formats.md` 於 2026-12 拆成三平台核心＋各模式格式檔，省下每次載入量；
        代價是進了模式而沒讀格式檔就整份失規。只驗「那一節有指名」，同上，不驗有沒有被讀。
        """
        text = _skill_text()
        expect = {
            "### 導讀模式": ("format-digest.md", "format-longform-common.md"),
            "### 週報模式": ("format-weekly.md", "format-longform-common.md"),
            "### 法說會報告模式": ("format-earnings-call.md", "format-longform-common.md"),
        }
        for heading, names in expect.items():
            with self.subTest(heading=heading):
                self.assertIn(heading, text, f"SKILL.md 找不到 {heading} 這一節")
                body = text.split(heading, 1)[1]
                nxt = re.search(r"^#{2,3} ", body, re.MULTILINE)
                section = body[: nxt.start()] if nxt else body
                for name in names:
                    self.assertIn(name, section, f"{heading} 這一節沒有指名 {name}")


class MustBudgetTests(unittest.TestCase):
    """MUST 的數量只准降、不准升。

    2026-12 把 MUST 從 70 個降到 21 個：只留給有程式檢查的規則與產品紅線，其餘改平述句。
    理由是大寫到處都是就不再顯眼。這條棘輪釘住的是**數量**，不是「留下的那些留得對」
    ——哪一條算紅線是人工判定。要加 MUST 就先降一個別的，或在 PR 裡說明理由後調高上限。
    """

    _CEILING = {"SKILL.md": 11, "references": 10}

    def test_must_count_does_not_grow(self):
        counts = {"SKILL.md": _skill_text().count("MUST"), "references": 0}
        for name in _reference_files():
            with open(os.path.join(_REFS, name), encoding="utf-8") as fh:
                counts["references"] += fh.read().count("MUST")
        for key, ceiling in self._CEILING.items():
            with self.subTest(where=key):
                self.assertLessEqual(
                    counts[key], ceiling,
                    f"{key} 的 MUST 有 {counts[key]} 個，上限 {ceiling}",
                )


class RepoLayoutTests(unittest.TestCase):
    def test_no_output_markdown_at_skill_root(self):
        """根目錄是 skill 本體，貼文與報告放 `outputs/`。

        2026-12 前貼文與報告直接寫在根目錄，七份跟著 skill 一起被安裝。
        只擋根目錄的 `.md`：產出物幾乎都是 markdown，而根目錄該有的 markdown 是 SKILL.md、README.md 與 CLAUDE.md。
        """
        allowed = {"SKILL.md", "README.md", "CLAUDE.md"}
        stray = sorted(
            n for n in os.listdir(_ROOT)
            if n.endswith(".md") and n not in allowed and os.path.isfile(os.path.join(_ROOT, n))
        )
        self.assertEqual(
            stray, [],
            f"根目錄多了這幾份 .md：{'、'.join(stray)}——貼文放 outputs/posts/，報告放 outputs/reports/",
        )


if __name__ == "__main__":
    unittest.main()
