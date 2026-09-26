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

# --- 英文變體（本 skill 會出英文版 LinkedIn，中文清單對它完全盲） ---
#
# ⚠️ **中文那套比對方式不可以照搬**：中文沒有詞界，`text.find` 是唯一選擇；英文照做
# 會把 `buy` 咬進 `buyers`。實測 `buy` 在一篇真實英文貼文裡命中 3 次，全部是 `buyers`。
# 所以英文一律走 `\b` 詞界正則，且空白與連字號互通（`no-brainer` / `no brainer`、
# `back up the truck` / `back-up-the-truck` 是同一個詞）。
#
# **收哪些詞是量出來的，不是想出來的**：候選字先跑過 repo 裡的真實英文語料
# （證據紀錄引文、產能藍圖、事件檔案庫、實際發過的英文貼文）與一組合法分析句，
# 命中合法句的一律不收，理由逐條記在 `_EN_REJECTED`。
_HYPE_EN = [
    "guaranteed return", "guaranteed profit", "guaranteed gains",
    "can't lose", "cannot lose", "can't go wrong",
    "risk-free return", "to the moon", "back up the truck",
    "no-brainer", "sure thing", "easy money", "free money", "slam dunk",
]
_CTA_EN = [
    "price target", "take profit", "load up", "accumulate",
    "overweight", "underweight", "go long", "long position", "short position",
]

# **量到會誤報所以不收**，逐條記下理由——不寫下來的話，下一個人會「順手補上」，
# 而補上之後誤報要再被發現一次。
_EN_REJECTED = {
    "moonshot": "Moonshot AI 是公司名，檔案庫裡已經有 2 筆（Kimi K3）",
    "all in": "命中 `All in all`（句首轉折）與 `all-in cost`（全包成本）",
    "buy": "命中 `Buy-side`（買方研究）——而 `buyers` 之類由詞界擋掉的不算在內",
    "sell": "命中 `sell its stake`（敘述交易）與 `Sell-through`（通路出貨）",
    "long": "命中 `long run`、`long-term`——單字在一般散文裡就是「久」",
    "short": "命中 `Short-term`——同上",
}


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    """英文詞／片語的詞界正則。空白與連字號互通、撇號收直曲兩種、末字可帶複數 `s`。

    三件事各有理由，都是實測逼出來的：

      - **空白與連字號互通**：`no-brainer` 與 `no brainer` 是同一個詞。
      - **撇號收兩種**：`can't` 經過編輯器或平台常變成 `can’t`，而**換了一個撇號的
        喊單句看起來與原句一模一樣**。
      - **末字可帶 `s`**：`\b` 之下 `guaranteed return` 咬不到 `guaranteed returns`，
        而後者才是比較自然的講法；`price target` 與 `price targets` 同理。第一版漏了
        這件事，對抗樣本裡的 `Guaranteed returns` 直接穿過去——**穿過去的樣子與
        「這句沒問題」一模一樣**。
    """
    parts = [re.escape(tok) for tok in re.split(r"[\s\-]+", phrase) if tok]
    body = r"[\s\-]+".join(parts).replace(re.escape("'"), "['\u2019]")
    return re.compile(r"\b" + body + r"s?\b", re.IGNORECASE)


_HYPE_EN_RE = [(w, _phrase_pattern(w)) for w in _HYPE_EN]
_CTA_EN_RE = [(w, _phrase_pattern(w)) for w in _CTA_EN]
# 免責語（任一出現即視為已標；放寬涵蓋常見變體，如「不構成投資或任何判斷建議」）。
# **英文變體是必要的，不是放寬**：本 skill 會出英文版（LinkedIn），而只認中文字串
# 等於對英文輸出全盲——一篇帶了 "This is not investment advice" 的貼文會被報缺免責，
# 那個誤報會訓練人忽略這個碼。比對一律小寫化後進行。
_DISCLAIMERS = [
    "非投資建議", "不構成投資", "不構成任何", "個人觀察", "個人市場觀察",
    "個人自省", "個人的一點", "一點自省", "一點觀察",
    "not investment advice", "not financial advice", "no investment advice",
    "personal observation", "personal view", "my own view", "not a recommendation",
]

_PLATFORMS = ["LinkedIn", "Facebook", "Threads"]

# 自我檢查行（輸出模板規定用 ✅，屬 meta 資訊非貼文內容）——整行豁免掃描，
# 避免模板自身的 ✅ 被判 EMOJI FATAL。
# 自我檢查行（輸出模板規定用 ✅，屬 meta 非貼文內容）。**英文別名是必要的不是方便**：
# 不認 `Self-check:` 的話，英文稿的 ✅ 會變成 EMOJI **FATAL**——被自己的模板擋下來，
# 而擋下來的理由與「這篇真的放了 emoji」長得一模一樣。
_SELF_CHECK_LINE = re.compile(
    r"^[ \t]*(?:自我檢查|自我檢查表|Self[-\s]?check|Self[-\s]?checklist)[:：].*$",
    re.MULTILINE | re.IGNORECASE,
)
# 條列主體（tone-of-voice 絕對禁區 #2）。「---」分隔線與 markdown 標題不會誤中。
_BULLET_LINE = re.compile(r"^[ \t]*(?:[-*•][ \t]+|\d+[.)][ \t]+)\S", re.MULTILINE)
# 素材拆解區塊標題（SKILL 規定動筆前附的可審計中間產物；屬 meta 非貼文主體）。
# 標題行後的連續條列行整段遮蔽（見 _mask_teardown）。
#
# **英文別名是必要的**：本 skill 會出英文版，而只認中文標題會讓英文稿的拆解整段
# 變成貼文主體——實測 5 條 BULLET WARN、「不採用的情緒敘事」那行複述喊單字眼
# 誤報 HYPE（英文喊單偵測上線後才出現的迴歸），且綁定宣告列被當成本文解析，
# 同一個數字同時被報成「已綁」與「未綁」。
#
# ⚠️ **擴大別名等於擴大豁免範圍**，而這個區塊正是驗證器刻意不看的那一塊。
# 遮蔽因此多一個條件：區塊要**至少命中一個拆解標籤**，否則不豁免。
#
# ⚠️ **講清楚這個條件擋得到什麼**：它擋的是「標題字串偶然撞到」，**擋不到刻意繞過**
# ——會加一行標題讓自己免檢的人，也會順手加一個標籤詞。門檻一度設成 2，理由寫的是
# 防繞過，那是**講過頭了**：它擋不到繞過，只會讓精簡的真拆解漏掉遮蔽（當場擋到三條
# 既有測試，那些 fixture 只有一列標籤）。真正的答案是**要求並檢查拆解本身**
# （存在性、欄位齊全、宣稱的層級要有紀錄背書），那是另一件事，不是靠收緊豁免條件。
_TEARDOWN_HEADERS = ("素材拆解", "素材拆解區", "source teardown", "material teardown")
# 拆解該有的欄位標籤（SKILL.md 步驟 0 規定的那幾列）。中英各一組，比對時小寫化。
_TEARDOWN_LABELS = (
    "事實候選", "觀點區", "來源層級", "不採用", "數字綁定", "語言備註",
    "verifiable facts", "fact candidates", "opinion", "source tier", "source tiers",
    "rejected", "number binding", "number bindings", "language note",
)
_TEARDOWN_LABEL_MIN = 1
# `SKILL.md` 步驟 0 規定的五列。**拆解是這份輸出裡唯一被刻意排除在檢查之外的區塊**
# （遮蔽的理由正當：條列會誤觸 BULLET、「不採用的情緒敘事」會複述喊單字眼誤觸 HYPE），
# 副作用是**它整段缺席、或內容整段編造，驗證器都回報全綠**——實測寫
# 「來源層級：我說是第一層就是第一層」exit 0。`SKILL.md:158` 自己寫著「別靠拆解充數」，
# 而那是一句叮嚀，沒有任何東西在看。
#
# ⚠️ **只在拆解存在時才驗它的欄位**，缺席不報。理由是 `SKILL.md:118` 明文允許
# 「驗證檔放三版內文即可」——要求拆解會讓**文件寫的工作流**每次都紅，而每次都紅的
# 閘門會退化成沒人看的雜訊。缺席那件事人讀輸出就看得見，欄位空洞看不見。
#
# ⚠️ **驗得到的是形狀，不是誠意**：「不採用的情緒敘事」寫「無」與真的沒考慮過長得
# 一模一樣。那一半留在 T0，明文不假裝驗過。
_TEARDOWN_REQUIRED = (
    ("事實候選", "verifiable facts", "fact candidates"),
    ("觀點區", "opinion"),
    ("來源層級", "source tier"),
    ("不採用", "rejected"),
    ("數字綁定", "number binding", "numeric binding"),
)
# 導讀/週報/法說的選讀節標記——出現任一即表示這是「每則須標來源層級」的長文體。
# 英文別名同理：只認中文會讓英文導讀**永遠不報** NO_TIER（實測：零層級標註全綠）。
_CURATION_MARKERS = (
    "本期選讀", "本週三大訊號", "重點數字",
    "in this issue", "this week's three signals", "key numbers", "selected reading",
)
# 來源層級標註 token（source-critique.md 三層分級；產品差異化的核心紀律）。
# 英文寫法與 `_ATTRIBUTION` 裡那幾個一致，兩邊刻意用同一組字面。
_TIER_TOKENS = (
    "第一層", "第二層", "第三層",
    "first-tier", "second-tier", "third-tier", "tier 1", "tier 2", "tier 3",
)
# hashtag：# 後接文字、前面不是 # 或文字（排除 markdown 標題與 C# 類詞）。
# 具體數字（SKILL.md 步驟 2「數字來源門檻」與導讀步驟 1「數字 MUST 追到第一層」）。
# 刻意**只**認「數值 + 金融單位」，不認裸數字——裸數字在貼文裡多半是年份、月份、
# 股票代號、序數，全部收進來會讓這條檢查變成雜訊產生器。漏抓（FN）在此優於誤報（FP）：
# 這是 advisory，訊號被稀釋就等於沒有。
# ⚠️ **英文單位是必要的不是加分**：只認中文單位與 `%` 符號時，英文最自然的寫法
# 全部隱形——實測 `$4.2 billion`／`59.5 percent`／`15 percentage points`／
# `1.2 million units` 一律全綠，只有帶 `%` 符號的兩句被抓到。中文那個洞要刻意寫成
# 漢字數字才會踩到，這個洞是**默認寫法就踩**，所以更急。
#
# 兩種形狀分開處理，因為英文的量詞在數字**後面**、貨幣符號在**前面**：
#   1. 數值 ＋ 單位（中英同形）：`59.5%`、`4.2 billion`、`15 percentage points`
#   2. 貨幣符號 ＋ 數值（英文特有）：`$420`、`$4.2bn`、`US$0.042`
# 第 2 種**沒有單位也算**，因為 `$420` 本身就是一個具體金額；而裸數字 `420` 仍然不算
# （年份、月份、則數會誤報，這是原本刻意的取捨，不改）。
# 單位分兩組，因為**詞界只能加在字母單位上**：`%` 後面常接句點或中文，兩邊都不是
# 文字，強制 `\b` 會讓原本抓得到的 `59.5%.` 變成抓不到；而字母單位少了 `\b` 會咬進
# 別的字。（第一版寫成 `\b?` 直接 `re.error: nothing to repeat`——零寬斷言不能加量詞。）
# ⚠️ **多字倍量詞 MUST 排在單字的前面**，而理由只對 `萬億` 成立：它與 `萬` 在同一個
# 起點都能匹配，交替是 leftmost-first，`萬` 在前就會只吃掉 `萬`——實測 `1 萬億美元`
# 在此之前被認成 `1 萬`，**那不是漏認，是認錯**（值被截短之後拿去比引文，可能產生
# 一個看起來很正常的 FATAL）。`百萬｜千萬｜百億｜千億` 與既有單位**沒有共同前綴**
# （第二個字就分開了），順序對它們不生效——2026-09-25 補電力單位時我寫過一句
# 「長形要排在前面否則詞界會失敗」，那句話在該處是錯的（`MW｜MWh` 後面有 `\b`，`MW`
# 失敗時會回溯改試 `MWh`）。⚠️ **而它在這裡是對的**，差別是本交替**沒有尾隨條件**：
# `萬` 一命中整段就成立，沒有任何東西逼它回溯。完整判準是「**共用前綴、且後面沒有
# 尾隨條件時，長的必須排在前面**」——只記其中一半都會在另一邊犯錯。
_QUANT_SYMBOL_UNITS = r"%|％|個百分點|倍|元|美元|美金|日圓|人民幣|點|萬億|百萬|千萬|百億|千億|億|兆|萬"
# 電力與能源單位（2026-09-25 加）。**為什麼是量詞而不是裸數字**：資料中心的交付量以
# 「850MW」這種形狀寫，而在此之前它不被當成數量，於是那個數字既不進 `NUM_NO_SOURCE`
# 也綁不上證據紀錄——`scan_bindings` 對它視而不見，**而標記照樣印在稿子上**，
# 看起來像已查核（實案：09-25 那篇貼文的 `[evidence:…#dc_capacity_added]`）。
#
# **收哪些是量出來的**（樣本：repo 全庫 31 個 md／json／jsonl／txt，含 references/ 與
# data/）：`MW` 10 次命中全部是真的電力容量、零誤報；`MWh`／`GWh`／`kWh`／`TWh`／
# `GW`／`kW` 各 0 次——⚠️ **0 次是沒有證據，不是沒有風險**，收它們靠的是同族結構
# 相同（數字＋大寫字母縮寫，`\b` 擋得住咬進別的字），不是量測背書。
# **`W` 不收**：單字母加上 IGNORECASE 會把 `5 w` 之類的東西都算進來。
_QUANT_WORD_UNITS = (
    r"percentage\s+points?|percent|pct"
    r"|basis\s+points?|bps"
    r"|trillion|billion|million|thousand|tn|bn|mn"
    # 長形寫在前面純粹是讀起來清楚。⚠️ **順序不影響結果**——交替會回溯：`850MWh` 上
    # `MW` 先命中後 `\b` 卡在 `h` 上失敗，正則會退回去試 `MWh` 並成功。第一版的註解
    # 宣稱順序是必要的，而把長形排到後面的突變測試**沒有轉紅**，那句話因此是錯的。
    r"|MWh|GWh|kWh|TWh|MW|GW|kW"
)

# **量到（或推得）會誤報所以不收的單位**，理由逐條記下——同 `_EN_REJECTED` 的理由。
_QUANT_UNIT_REJECTED = {
    "TW": (
        "台股代號的寫法會撞上：`2330 TW`（Reuters／Yahoo 式）會被讀成 2330 兆瓦。"
        "⚠️ 本庫目前 0 次命中，但這是一個台灣供應鏈 skill，那個寫法是可預見的，"
        "而**誤報的樣子與真的電力數字一模一樣**。`TWh` 不在此列——`2330 TWh` 不是代號寫法。"
    ),
    "W": "單字母＋IGNORECASE，`5 w` 這類都會算進來；真要收得先量瓦特級數字在本庫的寫法",
}
# 貨幣符號 ＋ 數值：**沒有量詞也算**，因為 `$420` 本身就是一個具體金額。
_QUANT_CURRENCY = r"US\$|NT\$|HK\$|RMB|USD|EUR|JPY|[$€£¥]"
_QUANT_SCALE = r"trillion|billion|million|thousand|tn|bn|mn"
# 漢字數字。⚠️ **這是一個正字法大小的後門**：同一組數字寫成阿拉伯數字會被擋，寫成
# 漢字就完全隱形——實測「毛利率五成九點五，資本支出四百二十億美元」零回報，而**繞過
# 的樣子與通過一模一樣**。
#
# **收哪些字是量出來的**（樣本：repo 裡 16 份中文散文共 78,590 字元 ＋ 對抗樣本 15 句）：
#   - **`點` 退掉**：8 次命中全是誤報（「中性一點」「差異只在兩點」「列多一點」
#     「保守了一點」）。指數點數是真單位，但日常用法壓倒性地多。
#   - **`成` 收進來**：2 次命中全是真的（「毛利率逾八成」「季增幅都在七成上下」），
#     只需對 `一成不變` 加負向預查。
#   - **數字串必須含至少一個真數字**：`萬億兆` 全是位數字，命中的是
#     `QUALITY_GATES_AUDIT.md` 討論單位本身那一句。所以位數字不能單獨構成數量。
_CJK_DIGIT = "一二三四五六七八九十兩零〇"
_CJK_SCALE = "百千萬億兆"
_CJK_RUN = f"[{_CJK_SCALE}]*[{_CJK_DIGIT}][{_CJK_DIGIT}{_CJK_SCALE}]*"
_CJK_UNITS = r"成(?!不變)|倍|個百分點|元|美元|美金|日圓|人民幣|億|兆|萬"
_QUANT = re.compile(
    r"(?:"
    r"(?<![\w.])\d+(?:[.,]\d+)*\s*(?:" + _QUANT_SYMBOL_UNITS + r")"
    r"|(?<![\w.])\d+(?:[.,]\d+)*\s*(?:" + _QUANT_WORD_UNITS + r")\b"
    r"|(?:" + _QUANT_CURRENCY + r")\s*\d+(?:[.,]\d+)*(?:\s*(?:" + _QUANT_SCALE + r")\b)?"
    # 漢字數字兩種形狀：數字串＋單位，以及「百分之…」（後者自帶 `點` 當小數點，
    # 所以整串一起認——單獨的 `點` 是誤報來源，見上方註解）
    r"|" + _CJK_RUN + r"\s*(?:" + _CJK_UNITS + r")"
    r"|百分之" + _CJK_RUN + r"(?:點" + _CJK_RUN + r")?"
    r")",
    re.IGNORECASE,
)
# 來源可溯的訊號。任一出現即抑制 NUM_NO_SOURCE——本檢查驗的是「有沒有交代出處」
# 這個**必要條件**，不驗出處是否為真（後者需外部查證，無法碼化）。
# 清單刻意寬鬆：抑制訊號放寬 = 少報，符合上面「FN 優於 FP」的取捨。
# 英文變體同上：`--check-post` 的層級檢查要求「第二、三層的數字所在句子必須有轉述語」，
# 只認中文的話，一句 "According to TrendForce, …" 會被判成寫成本文的事實。
_ATTRIBUTION = (
    *("第一層", "第二層", "第三層"),
    "財報", "法說", "新聞稿", "官方", "公告", "年報", "季報", "IR",
    "根據", "據報", "引述", "報導", "指出", "數據來自", "資料來源", "統計",
    "according to", "estimates", "estimated", "reported", "reports", "said",
    "press release", "filing", "prospectus", "risk factor",
    "first-tier", "second-tier", "third-tier", "tier 1", "tier 2", "tier 3",
)
_QUANT_SAMPLE_LIMIT = 3  # 訊息裡最多列幾個數字，避免長文洗版

# 證據綁定標記。id **就是** `fetch_evidence.py` 落地的紀錄檔名（`content_sha256[:16]`），
# 刻意不另造一套編號體系——另造就會有「編號對到哪一筆」這個新的漂移面。
# 本檔只驗語法（哪個數字綁了哪個 id、有沒有數字沒綁）；紀錄是否存在、status 是否 OK、
# 引文裡有沒有這個數字、層級夠不夠，全部在 `fetch_evidence.py --check-post`——
# 那一層要讀 `data/evidence/`，不屬於這支離線純文字守門的職責。
# 可選的 `#欄位名` 是**強形態**：`[evidence:<id>#capex]` 會要求數字出現在該筆紀錄的
# **那個欄位**裡，而不只是「這份來源的某處有這個數字」——後者放行得了「同一個數字、
# 不同對象」（`docs/SKILL_ASSESSMENT_2026-09.md` 建議案 #1 點名的風險）。
_MARKER = re.compile(r"\[evidence:([0-9a-f]{16})(?:#([A-Za-z0-9_.\-]+))?\]")
# 「素材拆解」裡宣告綁定的那一列（正文不寫 id 時的落點；報告體則行內回指）。
# 英文別名同理：只認「數字綁定」時，英文拆解寫 `Number bindings:` 那一列**解析不到**，
# 於是正文的數字找不到宣告、被報成未綁——而那個數字明明綁好了。實測就是這樣，而
# 「叫人去綁一個已經綁好的數字」這種訊息會直接讓人不再相信這個碼。
_BIND_LABEL = re.compile(
    r"^[ \t]*[-*•][ \t]+(?:數字綁定|Number\s+bindings?|Numeric\s+bindings?)[:：]",
    re.IGNORECASE,
)
_BIND_SPLIT = re.compile(r"[；;]")
# 數字寫法正規化：全形數字與全形百分號轉半形（千分位與空白另外去掉）。
_QUANT_FULLWIDTH = str.maketrans("０１２３４５６７８９％", "0123456789%")

_HASHTAG = re.compile(r"(?<![#\w])#(?=\w)")
_THREADS_SINGLE_LIMIT = 500  # Threads 單則字元上限（post-formats.md）
#: LinkedIn 單篇字元上限。**與 Threads 那一條不同級**：Threads 超長有一個在體例內的
#: 解法（拆成接龍），所以那裡是 WARN；LinkedIn 一篇就是一篇，超了平台會截斷或拒收，
#: 沒有「換個寫法就好」的出路，所以這裡是 FATAL。
#: ⚠️ 3,000 這個數字來自平台規則（使用者 2026-09-26 指出），**不是我從 LinkedIn 文件
#: 抓回來核對過的**——它變了這裡要跟著改，而閘門不會自己知道。
_LINKEDIN_LIMIT = 3000

#: 標記與它前面的空白一起移除——`…同一列 [evidence:x]。` 剝完要是 `…同一列。`
_MARKER_WITH_SPACE = re.compile(r"[ \u3000]*" + _MARKER.pattern)


def strip_bindings(section_body: str) -> str:
    """移除證據綁定標記，其餘逐字保留。**發佈與量長度共用這一份**（EFM-026）。"""
    return _MARKER_WITH_SPACE.sub("", section_body).strip()


def cut_at_meta(body: str) -> str:
    """砍掉區段尾端的素材拆解與自我檢查。

    ⚠️ **量長度一定要先砍這個。** `heading_sections` 止於下一個 `## ` 或 `---`，而輸出
    模板的素材拆解是一行裸標題，兩個條件都不符——最後一個平台區段會把整份拆解吞進來，
    於是「超過上限」會對每一篇都成立（假紅），而假紅與真紅長得一模一樣。
    """
    lines = body.splitlines()
    heads = _teardown_header_set()
    for i, ln in enumerate(lines):
        if ln.strip().casefold() in heads or _SELF_CHECK_LINE.match(ln):
            return "\n".join(lines[:i])
    return body


def publishable_text(section_body: str) -> str:
    """真正會被貼出去的那串字：砍掉 meta、剝掉綁定。"""
    return strip_bindings(cut_at_meta(section_body))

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
    "NUM_UNBOUND": "這篇已經在用證據綁定了，剩下的數字也要綁：跑 `fetch_evidence.py` 取得紀錄 id，寫成 `[evidence:<id>]`（正文行內或素材拆解的「數字綁定」列），再用 `--check-post` 查核",
    "CTA": "人判：若是自身建議則刪除；若是引述／批判性提及則可保留",
    "TEARDOWN_INCOMPLETE": "補上缺的那幾列（格式見 SKILL.md 步驟 0）。沒有具體數字時「數字綁定」寫「無」也算填",
    "HASHTAG": "LinkedIn 上限 0-2 個，其餘平台不堆砌",
    "THREADS_LEN": "濃縮該則，或拆成接龍",
    "LINKEDIN_LEN": "刪措辭不要刪事實：先砍重複的修飾與已經講過的補語，研判與數字留著。⚠️ 這裡量的是**可發佈長度**（已砍掉素材拆解、剝掉綁定標記），所以不能靠刪拆解來過關。LinkedIn 一篇就是一篇，沒有拆成接龍那條路",
}


def _mask_self_check(text: str) -> str:
    """把自我檢查行換成等長空白，保留 index 對位。"""
    return _SELF_CHECK_LINE.sub(lambda m: " " * len(m.group()), text)


def _teardown_header_set() -> frozenset[str]:
    """拆解標題的比對集合（小寫化）。函式而非常數，讓測試改別名時不必重載模組。"""
    return frozenset(h.casefold() for h in _TEARDOWN_HEADERS)


def _teardown_lines(lines: list[str]) -> set[int]:
    """「素材拆解」標題後連續條列行的行號集合（遮蔽與綁定解析共用同一份界定）。

    兩邊各認一次的話，遮蔽範圍與綁定列的認定就會各自漂移——而「綁定列被當成貼文主體」
    與「貼文主體被當成綁定列」兩種錯法都不會有人發現。
    """
    marked: set[int] = set()
    i, n = 0, len(lines)
    while i < n:
        if lines[i].strip().casefold() in _teardown_header_set():
            j = i + 1
            block = []
            while j < n and _BULLET_LINE.match(lines[j]):
                block.append(j)
                j += 1
            # 至少命中一個拆解標籤才豁免。這一項擋的是標題偶然撞到，
            # **不是刻意繞過**（見上方註解）——不要把它讀成豁免有在被把關。
            body = "\n".join(lines[k] for k in block).casefold()
            if sum(1 for label in _TEARDOWN_LABELS if label.casefold() in body) >= _TEARDOWN_LABEL_MIN:
                marked.update(block)
            i = j
            continue
        i += 1
    return marked


def teardown_text(text: str) -> str:
    """拆解區塊的原文（沒有就回空字串）。`fetch_evidence` 要讀它宣稱的層級。

    兩邊共用同一份界定（`_teardown_lines`），不各認一次——不然「哪幾行算拆解」會在
    兩支腳本之間漂移，而漂移之後兩邊各自看起來都正常。
    """
    lines = text.split("\n")
    marked = _teardown_lines(lines)
    return "\n".join(lines[i] for i in sorted(marked))


def teardown_gaps(text: str) -> tuple[str, ...]:
    """拆解區塊缺了哪幾列（回傳第一個別名當代表名）。沒有拆解區塊就回空。

    **只驗形狀**：欄位在不在。欄位裡寫的是不是真的，這支看不出來也不假裝看得出來。
    """
    lines = text.split("\n")
    marked = _teardown_lines(lines)
    if not marked:
        return ()
    body = "\n".join(lines[i] for i in sorted(marked)).casefold()
    return tuple(
        aliases[0] for aliases in _TEARDOWN_REQUIRED
        if not any(alias.casefold() in body for alias in aliases)
    )


def _mask_teardown(text: str) -> str:
    """把「素材拆解」標題後的連續條列行換成等長空白，保留 index 對位。

    素材拆解是 SKILL 要求的可審計中間產物（meta），其條列不是貼文主體；不豁免
    會每次必然觸發 BULLET WARN，稀釋真正條列的訊號，且其「不採用的情緒敘事」
    常複述喊單字眼而誤中 HYPE/CTA。標題行本身不含條列標記，僅遮蔽其後的條列行。
    """
    lines = text.split("\n")
    for i in _teardown_lines(lines):
        lines[i] = " " * len(lines[i])
    return "\n".join(lines)


def normalize_quant(raw: str) -> str:
    """數字寫法正規化：全形轉半形、去千分位與空白。`16,800 元` 與 `16800元` 同一個鍵。

    刻意**不**做單位換算（`1.68 萬元` 不會變成 `16800元`）——換算要知道基準，猜錯的話
    「綁錯來源」會長得跟綁對一模一樣。換算留給人判，見 `--check-post` 的 CJK 量詞分支。
    """
    return raw.translate(_QUANT_FULLWIDTH).replace(",", "").replace(" ", "").replace("\u3000", "").strip()


@dataclass(frozen=True)
class Binding:
    """一個具體數字綁到一筆證據紀錄。"""

    value: str       # 正規化後的數字（含單位）
    record_id: str   # data/evidence/<id>.json 的 id
    raw: str         # 正文原本的寫法（訊息與定位用）
    field: str = ""  # 選填；有給就是強形態，數字必須出現在紀錄的這個欄位裡


@dataclass(frozen=True)
class BindingScan:
    bindings: tuple[Binding, ...]
    unbound: tuple[str, ...]   # 正文出現、但沒有任何綁定的數字（原文寫法，去重）


def _pair(segment: str) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """單一片段裡把數字配給它**後面**最近的標記；配不到的列為未綁。

    「後面最近」而不是「同一段只准一個數字」：`毛利率 51%-53% [evidence:x]` 是一個來源
    兩個數字的正常寫法，要求拆成兩段只會逼人把標記塞進數字中間。
    """
    marks = [(m.start(), m.group(1), m.group(2) or "") for m in _MARKER.finditer(segment)]
    paired: list[tuple[str, str, str, str]] = []
    loose: list[str] = []
    for q in _QUANT.finditer(segment):
        mark = next(((rid, field) for pos, rid, field in marks if pos >= q.end()), None)
        raw = q.group().strip()
        if mark:
            paired.append((normalize_quant(raw), mark[0], raw, mark[1]))
        else:
            loose.append(raw)
    return paired, loose


def scan_bindings(text: str) -> BindingScan:
    """解析證據綁定：正文行內標記 ＋ 素材拆解的「數字綁定」列。

    MUST 在遮蔽之前呼叫——綁定列本身就在被遮蔽的那幾行裡。**遮蔽的用意沒有被放寬**：
    拆解裡的文字仍然不能當出處（`NO_TIER` 驗的是本文），綁定列是例外只因為它不是被
    當文字讀的宣告，而是要去 `data/evidence/` 解析的鍵——解析不到就是 FATAL。
    """
    lines = text.split("\n")
    teardown = _teardown_lines(lines)
    declared: dict[str, tuple[str, str]] = {}
    for i in sorted(teardown):
        m = _BIND_LABEL.match(lines[i])
        if not m:
            continue
        for entry in _BIND_SPLIT.split(lines[i][m.end():]):
            for value, rid, _raw, field in _pair(entry)[0]:
                declared.setdefault(value, (rid, field))

    bindings: dict[tuple[str, str], Binding] = {}
    unbound: list[str] = []
    for i, line in enumerate(lines):
        if i in teardown:
            continue
        paired, loose = _pair(line)
        for value, rid, raw, field in paired:
            bindings.setdefault((value, rid), Binding(value, rid, raw, field))
        for raw in loose:
            value = normalize_quant(raw)
            found = declared.get(value)
            if found:
                bindings.setdefault((value, found[0]), Binding(value, found[0], raw, found[1]))
            elif raw not in unbound:
                unbound.append(raw)
    return BindingScan(tuple(bindings.values()), tuple(unbound))


def heading_sections(text: str) -> list[tuple[str, str]]:
    """依「## 」標題切出所有區段，回 (標題原文, 內文) 依出現順序。

    起訖偵測錨在「## 」——內文的 hashtag 行（#Threads）或其他層級標題不會被誤認為
    區段起點；區段止於下一個 ## 標題或單獨一行的 `---`。

    **刻意回 list 而不是 dict，也刻意不去重**：`_platform_sections` 需要「同平台以先
    出現者為準」，而 `publish_copy` 需要**每一個**標題各自成立（`## LinkedIn 版（中文）`
    與 `## LinkedIn 版（英文）` 兩者都含 "LinkedIn"，在平台視角下是重複、在發佈視角下
    是兩則不同的貼文）。去重的判準因此留給呼叫方，這裡只負責切。
    """
    lines = text.splitlines()
    out: list[tuple[str, str]] = []
    for i, ln in enumerate(lines):
        if not ln.strip().startswith("## "):
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            stripped = lines[j].strip()
            if stripped.startswith("## ") or stripped == "---":
                end = j
                break
        out.append((ln.strip(), "\n".join(lines[i + 1: end])))
    return out


def _platform_sections(text: str) -> dict[str, str]:
    """依「## <平台>」標題切出各平台內文區段；同平台重複標題以先出現者為準。

    切割本身由 `heading_sections` 負責（唯一實作），這裡只做平台比對與去重。
    """
    sections: dict[str, str] = {}
    for head, body in heading_sections(text):
        for plat in _PLATFORMS:
            if plat in head:
                sections.setdefault(plat, body)
                break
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


# 拉丁字母開頭與結尾的 needle 要走詞界（見 has_any 的 docstring）。
_LATIN_NEEDLE = re.compile(r"^[A-Za-z0-9].*[A-Za-z0-9]$|^[A-Za-z0-9]$")


def has_any(text: str, needles: tuple[str, ...] | list[str]) -> bool:
    """任一 needle 出現即為真。中日韓字走子字串，**拉丁字母走詞界**。

    小寫化比對是必要的（英文變體在句首會大寫，"Not investment advice." 與小寫是同一件
    事），⚠️ **但單靠小寫化會把短的拉丁 needle 變成通配符**。實測的後果：`_ATTRIBUTION`
    裡的 `IR`（投資人關係）咬進 `first`／`third`／`their`／`requires`／`direction`／
    `environment`／`airline`／`chair`——於是**英文文本只要出現 `their` 或 `first`，
    `NUM_NO_SOURCE` 就整條失效**，而那些字在英文財經寫作裡避不開。

    ⚠️ 這是一個**由改善引入的迴歸**：加小寫化之前 `IR` 只咬得到字面大寫的 `IR`，
    加了之後才變成通配符。原本無害的 needle 在比對方式改變之後才變得有害，
    而兩者在清單上長得一模一樣。

    中日韓不能走詞界（沒有詞界可言，`\b` 在 CJK 之間不成立），所以按 needle 的字元
    種類分流，不是一視同仁。`fetch_evidence.cross_check_post` 共用這一支，
    兩邊各寫一次就會漂移。
    """
    lowered = text.lower()
    for needle in needles:
        low = needle.lower()
        if _LATIN_NEEDLE.match(needle):
            if re.search(r"\b" + re.escape(low) + r"\b", lowered):
                return True
        elif low in lowered:
            return True
    return False


def _sample(values: tuple[str, ...] | list[str]) -> str:
    """訊息裡最多列幾個數字，避免長文洗版。"""
    uniq = list(dict.fromkeys(values))
    if len(uniq) > _QUANT_SAMPLE_LIMIT:
        return "、".join(uniq[:_QUANT_SAMPLE_LIMIT]) + " 等"
    return "、".join(uniq)


def analyze(text: str, *, bundle: bool = False) -> list[Finding]:
    findings: list[Finding] = []
    scan = scan_bindings(text)   # MUST 在遮蔽之前：綁定列就在要被遮蔽的那幾行裡
    gaps = teardown_gaps(text)   # 同理：要看得到還沒被遮蔽的那幾行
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

    # WARN: 喊單／保證（中文子字串比對；英文走詞界正則，理由見 _HYPE_EN 上方註解）
    for word in _HYPE:
        start = 0
        while (pos := text.find(word, start)) != -1:
            findings.append(Finding("WARN", "HYPE", f"喊單/保證字眼「{word}」", _ctx(text, pos)))
            start = pos + len(word)
    for word, pattern in _HYPE_EN_RE:
        for m in pattern.finditer(text):
            findings.append(
                Finding("WARN", "HYPE", f"喊單/保證字眼 {m.group()!r}（英文清單 {word!r}）", _ctx(text, m.start()))
            )

    # WARN: 缺免責（post-formats.md：每篇各帶一句。bundle 逐平台驗；
    # 無平台標題或單篇模式退回全文檢查）
    sections = _platform_sections(text) if bundle else {}
    if sections:
        for plat, body in sections.items():
            if not has_any(body, _DISCLAIMERS):
                findings.append(Finding("WARN", "NO_DISCLAIMER", f"{plat} 版未偵測到「非投資建議」類免責語"))
    elif not has_any(text, _DISCLAIMERS):
        findings.append(Finding("WARN", "NO_DISCLAIMER", "未偵測到「非投資建議」類免責語"))

    # WARN: 導讀/週報/法說每則選讀 MUST 標來源層級（source-critique 三層分級是產品核心紀律）。
    # 選讀節標記出現卻全文無任何「第一/二/三層」即提示；素材拆解區塊已遮蔽，故驗證的是
    # 本文而非 meta 拆解，避免拆解裡的「來源層級：第X層」讓檢查形同虛設。啟發式、僅 advisory。
    # **一律走 `has_any`（小寫化比對）不用裸 `in`**：中文標記沒有大小寫問題，英文有
    # ——`In this issue` 句首大寫，對 `"in this issue" in text` 是 False，於是英文導讀
    # 永遠不報 NO_TIER。**加了別名而沒改比對方式，看起來跟補好了一模一樣。**
    if has_any(text, _CURATION_MARKERS) and not has_any(text, _TIER_TOKENS):
        findings.append(
            Finding("WARN", "NO_TIER", "偵測到導讀/週報選讀節，但全文未見來源層級標註（第一/二/三層）")
        )

    # WARN: 寫了具體數字卻沒交代來源（SKILL.md 步驟 2 / 導讀步驟 1 的機械化必要條件）。
    # 為什麼需要這條：NO_TIER 只在偵測到「本期選讀」等**策展標記**時才觸發，
    # 一般貼文直接寫死漲跌幅、點位、估值時完全不檢查——而那正是本 skill
    # 唯一會造成真實傷害的失效（假數字發到 LinkedIn，代價不對稱）。
    # 本條**不驗證數字為真**（需外部查證），只驗「有數字就要有出處」這個必要條件。
    # 已綁定的數字不算在內：一筆解析得到的 `[evidence:<id>]` 是比「全文出現『根據』」
    # 更強的出處交代。**一旦這篇開始用綁定，這條就整條讓位給下面的 NUM_UNBOUND**——
    # 否則同一個未綁數字會同時收到兩個訊息，而後者講得更準（說得出已綁幾個、缺哪些）。
    if scan.unbound and not scan.bindings and not has_any(text, _ATTRIBUTION):
        findings.append(
            Finding(
                "WARN", "NUM_NO_SOURCE",
                f"貼文寫了具體數字（{_sample(scan.unbound)}）但全文未見來源層級或出處標註"
                "——請補第一手來源，或改為定性描述",
            )
        )

    # WARN: 這篇已經在用證據綁定，卻還有數字沒綁。
    # **只在已有綁定時才報**：一篇都沒綁的，上面的 NUM_NO_SOURCE 已經涵蓋，再報一次是雜訊；
    # 而開始綁之後留下的未綁數字才是真的缺口（讀者會以為整篇都綁過了）。
    # 這條刻意維持 WARN 不升 FATAL：`data/evidence/` 目前是空的，一上線就 FATAL 會讓每一篇
    # 都紅，而全紅的閘門會被繞過——同 `pre_commit_gate.py` 只驗新增行的理由。
    if scan.bindings and scan.unbound:
        findings.append(
            Finding(
                "WARN", "NUM_UNBOUND",
                f"已綁定 {len(scan.bindings)} 個數字，但這些還沒綁：{_sample(scan.unbound)}",
            )
        )

    # WARN: 拆解區塊在、而 SKILL.md 步驟 0 規定的欄位缺了幾列。
    # **缺席不報**（見 _TEARDOWN_REQUIRED 上方註解）；驗的是形狀不是誠意。
    if gaps:
        findings.append(
            Finding(
                "WARN", "TEARDOWN_INCOMPLETE",
                f"素材拆解缺這幾列：{'、'.join(gaps)}"
                "——拆解是驗證器唯一不看內容的區塊，欄位缺了沒有別的東西會發現",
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
    for word, pattern in _CTA_EN_RE:
        for m in pattern.finditer(text):
            findings.append(
                Finding("INFO", "CTA", f"買賣指令類 {m.group()!r}（英文清單 {word!r}，請人判是否為自身建議）",
                        _ctx(text, m.start()))
            )

    # FATAL: LinkedIn 單篇字元上限。量的是**可發佈長度**（砍掉 meta、剝掉綁定）——
    # 量原始區段會把拆解與標記算進去，那是假紅。同一平台的多個區段（中英各一版都含
    # "LinkedIn"）**各自量**，所以這裡走 heading_sections 而不是 _platform_sections，
    # 後者刻意「同平台以先出現者為準」，會讓第二版完全不被量到。
    for head, body in heading_sections(text):
        if "LinkedIn" not in head:
            continue
        n = len(publishable_text(body))
        if n > _LINKEDIN_LIMIT:
            findings.append(
                Finding(
                    "FATAL",
                    "LINKEDIN_LEN",
                    f"{head[3:].strip()} 可發佈長度 {n} 字元，超過 LinkedIn 單篇上限 "
                    f"{_LINKEDIN_LIMIT}（超出 {n - _LINKEDIN_LIMIT}）",
                )
            )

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
