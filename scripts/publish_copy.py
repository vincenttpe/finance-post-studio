#!/usr/bin/env python3
"""把貼文正本轉成「可以直接貼上去」的那一份：剝掉證據綁定，其他一個字都不動。

正本（`post-*.md`）帶著兩樣不能貼出去的東西：行內的 `[evidence:<id>#欄位]` 標記，
與素材拆解／自我檢查那幾節。前者貼出去會把內部稽核 id 攤在公開平台上，後者是給
自己看的判讀紀錄。這支只做那個轉換。

**為什麼要有這支，而不是每次手剝**：2026-09-25 同一個轉換手做了兩次。手做的問題
不是麻煩，是**剝漏一個標記、或順手把文字「整理」一下，產出來的東西看起來完全正常**
——而它已經不是那份通過閘門的文字了。所以這支：

1. **先驗正本**。`cross_check_post` 有 FATAL 就拒絕產出。⚠️ **可貼上的副本只能從驗過
   的正本產生**——從一份綁定對不上的草稿剝出乾淨副本，等於把「還沒驗」洗成「看起來
   驗過了」。
   ⚠️ **但這一關只看得到 `validate_post._QUANT` 認得的數字寫法。** `41,456 百萬美元`
   它一個字都認不出來（`百萬` 不在單位清單裡），所以那種數字既不算綁定、也不算未綁
   ——一篇純中文、金額全寫成「N 百萬美元」的貼文，`--check-post` 會回報 OK 而**一個
   數字都沒驗**。2026-09-25 實測全庫 25 處這種寫法，**25 處全部看不到**；那天那篇
   記憶體貼文之所以仍算驗過，只是因為英文版把同樣的數字寫成 `41,456 million`。
   本支**不另寫一套數字偵測**去補它（EFM-026），只把這件事講明：`publish_copy` 保證
   的是「貼出去的字等於正本的字」，不是「正本的每個數字都驗過了」。
2. **再驗剝完的那一份**。丟回 `validate_post.analyze`，有 FATAL 就拒絕產出。剝除本身
   不該製造新問題，但這一關讓「剝的時候手滑」當場停住。
3. **逐字**。除了移除標記（用 `validate_post._MARKER`，與掃描綁定的是同一條正則）與
   去除前後空白之外，不 reflow、不折行、不換標點、不補標題——**任何「美化」都會讓輸出
   與通過閘門的那份文字分家，而兩者長得一模一樣**。

⚠️ **預設只印到 stdout，`--out` 才寫檔。** 衍生檔進了版控就會有兩份同樣的文字，哪天
正本改了而副本沒改，**看起來完全正常**；所以產檔要人明講，而且產出的檔案刻意不放進
repo（見 `--out` 的說明）。

⚠️ **這支不驗「該不該發」**：語氣、時機、法遵、以及素材拆解裡那些「最脆弱的一環」
都是人的判斷。它只保證**貼出去的字與驗過的字相同**。

⚠️ **數字型日期那個坑不在這裡擋**：`May 28, 2026` 會被當成段落裡的數字而它不在綁定
的引文裡——那是正本的問題，第 1 關的 `cross_check_post` 就會擋下來。這裡不另寫一套
（EFM-026：同一件事只能有一個判準）。

exit code 只表達「有沒有產出」，不表達「內容好不好」：
  0  產出了（印出或寫檔）
  1  拒絕產出（正本驗不過，或剝完的過不了貼文閘門）
  3  沒有東西可產出（找不到指定區段，或整份沒有平台區段）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_evidence as fe  # noqa: E402
import validate_post as vp  # noqa: E402

#: 標記與它前面的空白一起移除——`…同一列 [evidence:x]。` 剝完要是
#: `…同一列。` 而不是 `…同一列 。`
_MARKER_WITH_SPACE = re.compile(r"[ 　]*" + vp._MARKER.pattern)

#: 檔名裡不能留的字元。**換成 `-` 不是刪掉**：刪掉會讓「26:1-32」變成「261-32」，
#: 看起來像另一處經節；換成連字號至少看得出這裡原本有東西。
_UNSAFE_IN_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def strip_bindings(section_body: str) -> str:
    """移除證據綁定標記，其餘逐字保留。"""
    return _MARKER_WITH_SPACE.sub("", section_body).strip()


def _cut_at_meta(body: str) -> str:
    """砍掉區段尾端的素材拆解與自我檢查。

    ⚠️ **這一刀是必要的，而少了它會靜靜地把拆解貼上去。** `heading_sections` 止於
    下一個 `## ` 標題或 `---`，而輸出模板的素材拆解**是一行裸標題**（「素材拆解」），
    兩個條件都不符——於是最後一個平台區段會把整份拆解與自我檢查一起吞進來。實測：
    2026-09-25 那篇英文版因此由 2,591 字元變成 4,306，**而它照樣通過兩道閘門**
    （拆解裡沒有 FATAL），差別只有長度。拆解寫的是判讀與「最脆弱的一環」，
    那是給自己看的。

    界定問 `validate_post`（`_teardown_header_set` 與 `_SELF_CHECK_LINE`），
    不在這裡另寫一套——兩邊各認一次，「哪幾行算拆解」就會在某天漂開（EFM-026）。
    """
    lines = body.splitlines()
    heads = vp._teardown_header_set()
    for i, ln in enumerate(lines):
        if ln.strip().casefold() in heads or vp._SELF_CHECK_LINE.match(ln):
            return "\n".join(lines[:i])
    return body


def publishable_sections(text: str) -> list[tuple[str, str]]:
    """正本裡每一個平台區段的 (標題, 剝完的內文)，依出現順序。

    切割與平台判定都問 `validate_post`：`heading_sections` 是唯一的切法，
    `_PLATFORMS` 是唯一的平台清單。**同標題不去重**——`## LinkedIn 版（中文）`
    與 `## LinkedIn 版（英文）` 是兩則不同的貼文。
    """
    out: list[tuple[str, str]] = []
    for head, body in vp.heading_sections(text):
        if not any(plat in head for plat in vp._PLATFORMS):
            continue
        out.append((head[3:].strip(), strip_bindings(_cut_at_meta(body))))
    return out


def section_label(heading: str) -> str:
    """區段標題轉成適合當檔名的一段字。"""
    return _UNSAFE_IN_NAME.sub("-", heading).replace("（", "-").replace("）", "").strip(" -")


def _fatals(findings: list[fe.Finding] | list[vp.Finding]) -> list[str]:
    return [f"{f.code}: {f.message}" for f in findings if f.severity == "FATAL"]


def run(
    source: Path,
    *,
    only: str = "",
    out_dir: Path | None = None,
    evidence_dir: str = "",
) -> int:
    text = source.read_text(encoding="utf-8")

    # 第 1 關：正本的綁定要驗得過。
    records = fe._load_records(evidence_dir or fe.DEFAULT_EVIDENCE_DIR)
    bad = _fatals(fe.cross_check_post(text, records, evidence_dir=evidence_dir or fe.DEFAULT_EVIDENCE_DIR))
    if bad:
        print(f"拒絕產出：{source} 的證據綁定有 {len(bad)} 個 FATAL，先修正本。", file=sys.stderr)
        for line in bad:
            print(f"  {line}", file=sys.stderr)
        return 1

    sections = publishable_sections(text)
    if not sections:
        print(f"沒有東西可產出：{source} 裡找不到任何平台區段"
              f"（找的是含 {'／'.join(vp._PLATFORMS)} 的 `## ` 標題）。", file=sys.stderr)
        return 3
    if only:
        sections = [(h, b) for h, b in sections if only in h]
        if not sections:
            print(f"沒有東西可產出：{source} 裡沒有標題含「{only}」的區段。", file=sys.stderr)
            return 3

    # 第 2 關：剝完的每一節都要過貼文閘門，並且不得殘留任何標記。
    for head, body in sections:
        if not body:
            print(f"拒絕產出：「{head}」剝完是空的。空字串讀起來跟「這一節沒有內容」"
                  f"一樣，所以硬失敗。", file=sys.stderr)
            return 1
        if "[evidence:" in body:
            print(f"拒絕產出：「{head}」剝完仍殘留 evidence 標記。", file=sys.stderr)
            return 1
        bad = _fatals(vp.analyze(body))
        if bad:
            print(f"拒絕產出：「{head}」剝完後有 {len(bad)} 個 FATAL。", file=sys.stderr)
            for line in bad:
                print(f"  {line}", file=sys.stderr)
            return 1

    if out_dir is None:
        for i, (head, body) in enumerate(sections):
            if i:
                print()
            print(f"===== {head}（{len(body)} 字元）=====")
            print(body)
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for head, body in sections:
        path = out_dir / f"{source.stem}--{section_label(head)}.txt"
        path.write_text(body + "\n", encoding="utf-8")
        # 逐字回比：寫出去的必須等於剝完的那個字串，不是「差不多」。
        assert path.read_text(encoding="utf-8").rstrip("\n") == body, path
        print(f"{path}  ({len(body)} 字元)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="貼文正本 → 可直接貼上的文字（剝掉證據綁定，其餘逐字不動）",
        epilog="預設印到 stdout。`--out` 才寫檔，而且產出的檔案不要進版控——"
               "衍生檔與正本分家之後，兩者看起來一樣。",
    )
    parser.add_argument("source", help="貼文正本（post-*.md）")
    parser.add_argument("--section", default="",
                        help="只取標題含這段字的區段（例如「中文」「英文」）")
    parser.add_argument("--out", default="",
                        help="寫檔的目錄；省略則只印出來")
    parser.add_argument("--list", action="store_true",
                        help="只列出有哪些可發佈區段（不印內文、不驗）")
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not source.is_file():
        print(f"沒有東西可產出：找不到 {source}", file=sys.stderr)
        return 3

    if args.list:
        sections = publishable_sections(source.read_text(encoding="utf-8"))
        if not sections:
            print(f"沒有東西可產出：{source} 裡找不到任何平台區段。", file=sys.stderr)
            return 3
        for head, body in sections:
            print(f"{head}\t{len(body)} 字元")
        return 0

    return run(source, only=args.section, out_dir=Path(args.out) if args.out else None)


if __name__ == "__main__":
    raise SystemExit(main())
