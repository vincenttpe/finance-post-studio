#!/usr/bin/env python3
"""金融貼文輸出守門（確定性驗證，比自我檢查清單可靠）。

分層設計（呼應主專案「硬規則用 code、語意模糊的留 advisory」）：
  - FATAL（exit 1）：高信度、近零 FP —— emoji、箭頭符號、鄰接中文的半形標點殘留。
  - WARN（不擋）：強訊號喊單／保證字眼（必漲/穩賺/保證報酬…）、缺「非投資建議」免責、
    半形引號/中文間連字號（配對需人判）、條列行作為主體、導讀/週報選讀節缺來源層級標註、
    寫了具體數字卻無出處標註。
  - INFO（不擋）：買賣指令類關鍵字（買進/賣出/加碼…）—— 有 FP 風險（可能是批判性引用），
    只印出上下文供人判斷語意，不自動判定違規；hashtag 超量、Threads 單則超長。

「自我檢查：✅ …」行與「素材拆解」區塊的條列行皆屬輸出模板的 meta 資訊，掃描前整段遮蔽
（前者否則模板自身的 ✅ 會誤判 EMOJI FATAL；後者否則每次必然誤報 BULLET，稀釋真條列的訊號，
且其「不採用的情緒敘事」常複述喊單字眼而誤中 HYPE/CTA）。

用法：
    python3 validate_post.py draft.txt                 # 驗單一文字
    python3 validate_post.py --bundle three_versions.txt  # 另檢查三平台標題是否齊全
    cat draft.txt | python3 validate_post.py            # stdin
回傳碼：有任一 FATAL → 1；否則 0（WARN/INFO 不影響回傳碼）。
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass

# 與 normalize_punctuation 共用標點殘留偵測（單一事實來源，避免規則漂移）。
try:
    from normalize_punctuation import find_advisory_residual, find_residual
except ImportError:  # 允許從別的工作目錄呼叫
    import os

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from normalize_punctuation import find_advisory_residual, find_residual


SEVERITY_ORDER = {"FATAL": 0, "WARN": 1, "INFO": 2}

# emoji 主要區段（表情、符號、交通、旗幟、補充符號與雜項）。範圍刻意寬，
# 與箭頭區有重疊；重疊由 analyze() 的位置去重處理（箭頭優先），避免同字元重複計數。
_EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F\U00002190-\U000021FF]"
)
# 箭頭字元（涵蓋 emoji 區內外的純箭頭）。
_ARROWS = "→←↑↓↔➡⬅⬆⬇⟶⟵⇒⇐⇔▶◀▲▼"

# 強訊號喊單／保證（writer 本人語氣即違規；FP 低）。
_HYPE = [
    "必漲", "必跌", "穩賺", "穩賺不賠", "保證獲利", "保證報酬", "保證賺",
    "包賺", "一定漲", "一定賺", "快上車", "全押", "梭哈", "閉眼買", "無腦買",
]
# 買賣指令類（FP 風險高，僅 INFO 印上下文供人判語意）。
_CTA_HINTS = [
    "買進", "賣出", "加碼", "減碼", "抄底", "快買", "快賣", "目標價", "上車",
]
# 免責語（任一出現即視為已標；放寬涵蓋常見變體，如「不構成投資或任何判斷建議」）。
_DISCLAIMERS = [
    "非投資建議", "不構成投資", "不構成任何", "個人觀察", "個人市場觀察",
    "個人自省", "個人的一點", "一點自省", "一點觀察",
]

_PLATFORMS = ["LinkedIn", "Facebook", "Threads"]

# 自我檢查行（輸出模板規定用 ✅，屬 meta 資訊非貼文內容）——整行豁免掃描，
# 避免模板自身的 ✅ 被判 EMOJI FATAL。
_SELF_CHECK_LINE = re.compile(r"^[ \t]*自我檢查[:：].*$", re.MULTILINE)
# 條列主體（tone-of-voice 絕對禁區 #2）。「---」分隔線與 markdown 標題不會誤中。
_BULLET_LINE = re.compile(r"^[ \t]*(?:[-*•][ \t]+|\d+[.)][ \t]+)\S", re.MULTILINE)
# 素材拆解區塊標題（SKILL 規定動筆前附的可審計中間產物；屬 meta 非貼文主體）。
# 標題行後的連續條列行整段遮蔽（見 _mask_teardown）。
_TEARDOWN_HEADER = "素材拆解"
# 導讀/週報/法說的選讀節標記——出現任一即表示這是「每則須標來源層級」的長文體。
_CURATION_MARKERS = ("本期選讀", "本週三大訊號", "重點數字")
# 來源層級標註 token（source-critique.md 三層分級；產品差異化的核心紀律）。
_TIER_TOKENS = ("第一層", "第二層", "第三層")
# hashtag：# 後接文字、前面不是 # 或文字（排除 markdown 標題與 C# 類詞）。
# 具體數字（SKILL.md 步驟 2「數字來源門檻」與導讀步驟 1「數字 MUST 追到第一層」）。
# 刻意**只**認「數值 + 金融單位」，不認裸數字——裸數字在貼文裡多半是年份、月份、
# 股票代號、序數，全部收進來會讓這條檢查變成雜訊產生器。漏抓（FN）在此優於誤報（FP）：
# 這是 advisory，訊號被稀釋就等於沒有。
_QUANT = re.compile(
    r"(?<![\w.])\d+(?:[.,]\d+)*\s*"
    r"(?:%|％|個百分點|倍|元|美元|美金|日圓|人民幣|點|億|兆|萬|bps|BPS)"
)
# 來源可溯的訊號。任一出現即抑制 NUM_NO_SOURCE——本檢查驗的是「有沒有交代出處」
# 這個**必要條件**，不驗出處是否為真（後者需外部查證，無法碼化）。
# 清單刻意寬鬆：抑制訊號放寬 = 少報，符合上面「FN 優於 FP」的取捨。
_ATTRIBUTION = (
    *("第一層", "第二層", "第三層"),
    "財報", "法說", "新聞稿", "官方", "公告", "年報", "季報", "IR",
    "根據", "據報", "引述", "報導", "指出", "數據來自", "資料來源", "統計",
)
_QUANT_SAMPLE_LIMIT = 3  # 訊息裡最多列幾個數字，避免長文洗版

_HASHTAG = re.compile(r"(?<![#\w])#(?=\w)")
_THREADS_SINGLE_LIMIT = 500  # Threads 單則字元上限（post-formats.md）

# 每個碼對應的下一步。**訊息說「哪裡錯」不夠，要說「怎麼修」**——尤其 PUNCT：
# 半形標點的正解是跑 normalize_punctuation.py，而 SKILL.md 步驟 5 明文禁止手改
# （「呈現給使用者的是腳本輸出、不是自己手打的版本」）。只報「有個半形逗號」
# 會把人推向那個被禁止的做法，等於訊號把人帶錯方向。
_REMEDIES: dict[str, str] = {
    "PUNCT": "跑 `python3 scripts/normalize_punctuation.py <檔>`——**不要手改**（SKILL.md 步驟 5）",
    "PUNCT_QUOTE": "半形引號改「」、中文間連字號改全形；開閉配對需人確認",
    "EMOJI": "直接刪除。零 emoji 是 tone-of-voice 絕對禁區，不是風格偏好",
    "ARROW": "把箭頭改寫成連接詞（「導致」「進而」），不要用符號代替語句",
    "MISSING_PLATFORM": "bundle 模式需三版皆在，標題格式為 `## LinkedIn 版` / `## Facebook 版` / `## Threads 版`",
    "NO_DISCLAIMER": "每一版各補一句低調免責（如「非投資建議」「個人觀察」）",
    "HYPE": "改寫該句：喊單／保證是 writer 本人語氣即違規，轉述他人要標明出處",
    "BULLET": "貼文主體改回散文。條列只允許出現在「素材拆解」meta 區塊",
    "NO_TIER": "每則選讀標來源層級（第一／二／三層），見 references/source-critique.md",
    "NUM_NO_SOURCE": "補第一手來源，或把數字改成定性描述",
    "CTA": "人判：若是自身建議則刪除；若是引述／批判性提及則可保留",
    "HASHTAG": "LinkedIn 上限 0-2 個，其餘平台不堆砌",
    "THREADS_LEN": "濃縮該則，或拆成接龍",
}


def _mask_self_check(text: str) -> str:
    """把自我檢查行換成等長空白，保留 index 對位。"""
    return _SELF_CHECK_LINE.sub(lambda m: " " * len(m.group()), text)


def _mask_teardown(text: str) -> str:
    """把「素材拆解」標題後的連續條列行換成等長空白，保留 index 對位。

    素材拆解是 SKILL 要求的可審計中間產物（meta），其條列不是貼文主體；不豁免
    會每次必然觸發 BULLET WARN，稀釋真正條列的訊號，且其「不採用的情緒敘事」
    常複述喊單字眼而誤中 HYPE/CTA。標題行本身不含條列標記，僅遮蔽其後的條列行。
    """
    lines = text.split("\n")
    i, n = 0, len(lines)
    while i < n:
        if lines[i].strip() == _TEARDOWN_HEADER:
            j = i + 1
            while j < n and _BULLET_LINE.match(lines[j]):
                lines[j] = " " * len(lines[j])
                j += 1
            i = j
            continue
        i += 1
    return "\n".join(lines)


def _platform_sections(text: str) -> dict[str, str]:
    """依「## <平台>」標題切出各平台內文區段（至下一個 ## 標題或 --- 為止）。

    起訖偵測同錨「## 」——內文的 hashtag 行（#Threads）或其他層級標題
    不會被誤認為區段起點；同平台重複標題以先出現者為準。
    """
    lines = text.splitlines()
    heads: list[tuple[int, str]] = []
    for i, ln in enumerate(lines):
        stripped = ln.strip()
        if not stripped.startswith("## "):
            continue
        for plat in _PLATFORMS:
            if plat in stripped:
                heads.append((i, plat))
                break
    sections: dict[str, str] = {}
    for start, plat in heads:
        if plat in sections:
            continue
        end = len(lines)
        for j in range(start + 1, len(lines)):
            stripped = lines[j].strip()
            if stripped.startswith("## ") or stripped == "---":
                end = j
                break
        sections[plat] = "\n".join(lines[start + 1: end])
    return sections


def _threads_blocks(text: str) -> list[str]:
    """抽出 Threads 版區段，依空行切成單則（接龍每則各自計長）。"""
    section = _platform_sections(text).get("Threads", "")
    return [b.strip() for b in section.split("\n\n") if b.strip()]


@dataclass(frozen=True)
class Finding:
    severity: str  # FATAL / WARN / INFO
    code: str
    message: str
    context: str = ""


def _ctx(text: str, idx: int, width: int = 8) -> str:
    return text[max(0, idx - width): idx + width + 1].replace("\n", "⏎")


def analyze(text: str, *, bundle: bool = False) -> list[Finding]:
    findings: list[Finding] = []
    text = _mask_self_check(text)
    text = _mask_teardown(text)

    # FATAL: 箭頭（先處理，佔用該位置）
    arrow_pos: set[int] = set()
    for i, ch in enumerate(text):
        if ch in _ARROWS:
            arrow_pos.add(i)
            findings.append(Finding("FATAL", "ARROW", f"箭頭 {ch!r}", _ctx(text, i)))

    # FATAL: emoji（跳過已被判為箭頭的位置，避免重複計數）
    for m in _EMOJI.finditer(text):
        if m.start() in arrow_pos:
            continue
        findings.append(Finding("FATAL", "EMOJI", f"emoji {m.group()!r}", _ctx(text, m.start())))

    # FATAL: 標點殘留（鄰接中文的半形標點）
    for idx, ch in find_residual(text):
        findings.append(Finding("FATAL", "PUNCT", f"半形標點 {ch!r}", _ctx(text, idx)))

    # WARN: 喊單／保證
    for word in _HYPE:
        start = 0
        while (pos := text.find(word, start)) != -1:
            findings.append(Finding("WARN", "HYPE", f"喊單/保證字眼「{word}」", _ctx(text, pos)))
            start = pos + len(word)

    # WARN: 缺免責（post-formats.md：每篇各帶一句。bundle 逐平台驗；
    # 無平台標題或單篇模式退回全文檢查）
    sections = _platform_sections(text) if bundle else {}
    if sections:
        for plat, body in sections.items():
            if not any(d in body for d in _DISCLAIMERS):
                findings.append(Finding("WARN", "NO_DISCLAIMER", f"{plat} 版未偵測到「非投資建議」類免責語"))
    elif not any(d in text for d in _DISCLAIMERS):
        findings.append(Finding("WARN", "NO_DISCLAIMER", "未偵測到「非投資建議」類免責語"))

    # WARN: 導讀/週報/法說每則選讀 MUST 標來源層級（source-critique 三層分級是產品核心紀律）。
    # 選讀節標記出現卻全文無任何「第一/二/三層」即提示；素材拆解區塊已遮蔽，故驗證的是
    # 本文而非 meta 拆解，避免拆解裡的「來源層級：第X層」讓檢查形同虛設。啟發式、僅 advisory。
    if any(m in text for m in _CURATION_MARKERS) and not any(t in text for t in _TIER_TOKENS):
        findings.append(
            Finding("WARN", "NO_TIER", "偵測到導讀/週報選讀節，但全文未見來源層級標註（第一/二/三層）")
        )

    # WARN: 寫了具體數字卻沒交代來源（SKILL.md 步驟 2 / 導讀步驟 1 的機械化必要條件）。
    # 為什麼需要這條：NO_TIER 只在偵測到「本期選讀」等**策展標記**時才觸發，
    # 一般貼文直接寫死漲跌幅、點位、估值時完全不檢查——而那正是本 skill
    # 唯一會造成真實傷害的失效（假數字發到 LinkedIn，代價不對稱）。
    # 本條**不驗證數字為真**（需外部查證），只驗「有數字就要有出處」這個必要條件。
    quants = [m.group().strip() for m in _QUANT.finditer(text)]
    if quants and not any(tok in text for tok in _ATTRIBUTION):
        shown = "、".join(dict.fromkeys(quants))
        if len(dict.fromkeys(quants)) > _QUANT_SAMPLE_LIMIT:
            shown = "、".join(list(dict.fromkeys(quants))[:_QUANT_SAMPLE_LIMIT]) + " 等"
        findings.append(
            Finding(
                "WARN", "NUM_NO_SOURCE",
                f"貼文寫了具體數字（{shown}）但全文未見來源層級或出處標註"
                "——請補第一手來源，或改為定性描述",
            )
        )

    # WARN: 半形引號/中文間連字號（該用「」/全形，開閉配對需人判故不 FATAL）
    for idx, ch in find_advisory_residual(text):
        findings.append(Finding("WARN", "PUNCT_QUOTE", f"半形引號/連字號 {ch!r} 鄰接中文，請改「」或全形", _ctx(text, idx)))

    # WARN: 條列作為主體（tone-of-voice 絕對禁區；素材拆解區塊若混入也會報，人工確認）
    for m in _BULLET_LINE.finditer(text):
        findings.append(Finding("WARN", "BULLET", "偵測到條列行（貼文主體須純散文）", _ctx(text, m.start())))

    # INFO: 買賣指令類（需人判語意）
    for word in _CTA_HINTS:
        start = 0
        while (pos := text.find(word, start)) != -1:
            findings.append(Finding("INFO", "CTA", f"買賣指令類「{word}」（請人判是否為自身建議）", _ctx(text, pos)))
            start = pos + len(word)

    # INFO: hashtag 數量（LinkedIn 上限 0–2，其餘平台不堆砌）
    hashtags = _HASHTAG.findall(text)
    if len(hashtags) > 2:
        findings.append(Finding("INFO", "HASHTAG", f"hashtag 共 {len(hashtags)} 個（LinkedIn 上限 0–2，請檢視）"))

    # WARN: 三平台齊全（bundle 模式）＋ INFO: Threads 單則長度
    if bundle:
        for plat in _PLATFORMS:
            if plat not in text:
                findings.append(Finding("FATAL", "MISSING_PLATFORM", f"缺少平台版本標題：{plat}"))
        for i, block in enumerate(_threads_blocks(text), 1):
            if len(block) > _THREADS_SINGLE_LIMIT:
                findings.append(
                    Finding(
                        "INFO",
                        "THREADS_LEN",
                        f"Threads 第 {i} 則 {len(block)} 字元，超過單則上限 {_THREADS_SINGLE_LIMIT}（考慮濃縮或拆接龍）",
                    )
                )

    findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.code))
    return findings


def _read_input(path: str | None) -> str:
    if path:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    return sys.stdin.read()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="金融貼文輸出守門（FATAL 擋／WARN/INFO 提示）。")
    parser.add_argument("path", nargs="?", help="輸入檔；省略則讀 stdin")
    parser.add_argument("--bundle", action="store_true", help="檢查三平台標題是否齊全")
    args = parser.parse_args(argv)

    text = _read_input(args.path)
    findings = analyze(text, bundle=args.bundle)

    fatal = [f for f in findings if f.severity == "FATAL"]
    if not findings:
        print("OK：未發現問題。", file=sys.stderr)
        return 0

    for f in findings:
        line = f"[{f.severity}] {f.code}: {f.message}"
        if f.context:
            line += f"  …{f.context}…"
        print(line, file=sys.stderr)

    counts = {sev: sum(1 for f in findings if f.severity == sev) for sev in ("FATAL", "WARN", "INFO")}
    print(
        f"\n小結：FATAL={counts['FATAL']} · WARN={counts['WARN']} · INFO={counts['INFO']}"
        f"（FATAL 必修；WARN 建議檢視；INFO 需人判語意）",
        file=sys.stderr,
    )

    # 只印本次真的命中的碼，依原始順序去重——把「哪裡錯」補上「怎麼修」。
    hit_codes = list(dict.fromkeys(f.code for f in findings))
    if any(code in _REMEDIES for code in hit_codes):
        print("\n下一步：", file=sys.stderr)
        for code in hit_codes:
            if code in _REMEDIES:
                print(f"  {code}: {_REMEDIES[code]}", file=sys.stderr)
    return 1 if fatal else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
