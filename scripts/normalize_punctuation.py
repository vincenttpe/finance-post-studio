#!/usr/bin/env python3
"""把鄰接中文的半形標點強制轉全形（確定性後處理）。

為什麼用 code：全形標點是確定性轉換，不該賭 LLM 每次生成都遵從。
草稿產出後一律過這支腳本，把不穩定的 LLM 行為收斂成穩定的程式規則。

核心規則：一個半形標點，只有當它「緊鄰至少一個中文字元」時才轉全形。
這樣能正確處理：
  - 「GPT-5.6，同一週」→ 逗號右鄰「同」是中文 → 轉全形；「5.6」的點兩側都是數字 → 保留。
  - 「1,000 億」→ 逗號兩側都是數字（千分位）→ 保留半形。
  - 「12:30 開始」→ 冒號兩側數字（時間）→ 保留半形。
  - URL（http://x.com?a=1）全是 ASCII 鄰居 → 保留半形。
  - 「（非投資建議）」「他說：」→ 鄰接中文 → 轉全形。

用法：
    python3 normalize_punctuation.py < draft.txt          # stdin → stdout
    python3 normalize_punctuation.py draft.txt            # 檔案 → stdout
    python3 normalize_punctuation.py --check < draft.txt  # 只檢查，殘留則 exit 1
"""

from __future__ import annotations

import argparse
import re
import sys

# 緊鄰即轉的單字元對照（句號另外處理，避免吃到刪節號）。
SIMPLE_MAP = {
    ",": "，",
    ";": "；",
    ":": "：",
    "?": "？",
    "!": "！",
    "(": "（",
    ")": "）",
}

# 視為「中文／全形」的字元範圍：CJK 漢字、擴展 A、假名、CJK 標點、全形區。
_CJK_RANGES = (
    (0x3000, 0x303F),  # CJK 標點（、。「」…）
    (0x3040, 0x30FF),  # 假名
    (0x3400, 0x4DBF),  # 擴展 A
    (0x4E00, 0x9FFF),  # 統一漢字
    (0xF900, 0xFAFF),  # 相容漢字
    (0xFF00, 0xFFEF),  # 全形區（，？（）等）
)

_CJK_CLASS = "".join(rf"\u{lo:04x}-\u{hi:04x}" for lo, hi in _CJK_RANGES)
_ELLIPSIS_BEFORE = re.compile(rf"(?<=[{_CJK_CLASS}])\.{{2,}}")
_ELLIPSIS_AFTER = re.compile(rf"\.{{2,}}(?=[{_CJK_CLASS}])")


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return any(lo <= o <= hi for lo, hi in _CJK_RANGES)


def _neighbor_is_cjk(text: str, idx: int) -> bool:
    """index idx 的標點，左或右緊鄰是否為中文。"""
    left = text[idx - 1] if idx > 0 else ""
    right = text[idx + 1] if idx + 1 < len(text) else ""
    return (bool(left) and _is_cjk(left)) or (bool(right) and _is_cjk(right))


def normalize(text: str) -> str:
    # 1) 先收斂刪節號：鄰接中文的連續半形句點（2 個以上）→ 全形「……」。
    text = _ELLIPSIS_BEFORE.sub("……", text)
    text = _ELLIPSIS_AFTER.sub("……", text)

    # 2) 逐字處理單字元標點與單一句點。
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch in SIMPLE_MAP and _neighbor_is_cjk(text, i):
            out.append(SIMPLE_MAP[ch])
        elif ch == "." and _neighbor_is_cjk(text, i):
            # 此時刪節號已處理掉，剩下的單點若鄰接中文視為句號。
            out.append("。")
        else:
            out.append(ch)
    return "".join(out)


def find_residual(text: str) -> list[tuple[int, str]]:
    """回傳仍鄰接中文卻是半形的標點位置（--check 用）。

    索引一律相對「原始」輸入（呼叫端會拿索引切原文上下文），
    故不做刪節號替換；掃描時跳過 2 個以上連續句點的 run
    （視為刪節號候選，不列殘留）。
    """
    residual: list[tuple[int, str]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == ".":
            j = i
            while j < n and text[j] == ".":
                j += 1
            if j - i >= 2:
                i = j
                continue
        if (ch in SIMPLE_MAP or ch == ".") and _neighbor_is_cjk(text, i):
            residual.append((i, ch))
        i += 1
    return residual


def find_advisory_residual(text: str) -> list[tuple[int, str]]:
    """回傳需人工處理的半形標點位置（advisory，不自動轉）。

    - 半形引號 " ' 鄰接中文：該用「」，但開閉配對需人判，不自動轉。
    - 半形連字號 - 兩側皆中文（如「利率-通膨」）：明顯錯標點；
      單側英數（GPT-5、AI-驅動）不flag，避免誤報。
    """
    advisory: list[tuple[int, str]] = []
    for i, ch in enumerate(text):
        if ch in ('"', "'") and _neighbor_is_cjk(text, i):
            advisory.append((i, ch))
        elif ch == "-":
            left = text[i - 1] if i > 0 else ""
            right = text[i + 1] if i + 1 < len(text) else ""
            if left and right and _is_cjk(left) and _is_cjk(right):
                advisory.append((i, ch))
    return advisory


def _read_input(path: str | None) -> str:
    if path:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    return sys.stdin.read()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="鄰接中文的半形標點轉全形。")
    parser.add_argument("path", nargs="?", help="輸入檔；省略則讀 stdin")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只檢查不改寫；若有鄰接中文的半形標點則印出並 exit 1",
    )
    args = parser.parse_args(argv)

    text = _read_input(args.path)

    if args.check:
        residual = find_residual(text)
        advisory = find_advisory_residual(text)
        if advisory:
            print(
                f"提醒（不影響結果）：{len(advisory)} 處半形引號/連字號鄰接中文，請人工改「」或全形：",
                file=sys.stderr,
            )
            for idx, ch in advisory[:50]:
                ctx = text[max(0, idx - 6) : idx + 7].replace("\n", "⏎")
                print(f"  pos {idx}: {ch!r}  …{ctx}…", file=sys.stderr)
        if residual:
            print(f"發現 {len(residual)} 處鄰接中文的半形標點：", file=sys.stderr)
            for idx, ch in residual[:50]:
                ctx = text[max(0, idx - 6) : idx + 7].replace("\n", "⏎")
                print(f"  pos {idx}: {ch!r}  …{ctx}…", file=sys.stderr)
            return 1
        print("OK：未發現鄰接中文的半形標點。", file=sys.stderr)
        return 0

    sys.stdout.write(normalize(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
