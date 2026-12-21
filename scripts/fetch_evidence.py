#!/usr/bin/env python3
"""證據擷取與查核（把「某來源支持某數字」從 LLM 自述變成可稽核紀錄）。

`validate_intel.py` 已經用 code 強制 source_tier 必須是 1/2/3，但那個值目前
是 LLM 自己填的——來源層級是整套 source-critique 護欄的地基，地基卻靠自覺。
本腳本補上地基下面那塊：實際去抓、留原始快照與雜湊、層級由網域登錄表推導、
引文必須真的出現在抓回來的內容裡。

四個硬規則（皆為 code 強制，不靠自覺）：
  1. **層級用推導、不用宣告**：source_tier 由 sources.json 的 source_tiers
     網域登錄表決定，未登錄一律降為第三層（最不利假設）。
  2. **引文必須可溯源**：--quote 的字串要在抓回的內文中真的找得到（空白正規化後
     逐字比對），找不到即 FATAL，不產生紀錄。
  3. **擷取失敗 ≠ 資料變更**：403/429/登入轉址/挑戰頁/內容過短/連不上，一律標
     status=FETCH_FAILED 且**不帶任何 fields 與 evidence**，下游無從誤認為事實。
  4. **不關 TLS 驗證**：走環境的 proxy 設定與系統憑證鏈；寧可失敗，不做 MITM 妥協。

用法：
    python3 fetch_evidence.py URL --field price_twd --quote "建議售價：NT$16,800"
    python3 fetch_evidence.py URL --source-id official-site-A --out data/evidence
    python3 fetch_evidence.py --profile fed-press                 # 套用 sources.json 的來源設定
    python3 fetch_evidence.py --list-profiles                     # 列出可用的來源設定
    python3 fetch_evidence.py --all-profiles                      # 跑完所有來源並列摘要
    python3 fetch_evidence.py --verify data/evidence/<id>.json    # 用快照重驗雜湊與引文
    python3 fetch_evidence.py --check-intel items.json            # 週報 items 的證據覆蓋率
    python3 fetch_evidence.py --check-post draft.md               # 貼文/報告裡每個數字的綁定查核
    python3 fetch_evidence.py --check-tier-drift                  # 已存紀錄的層級 vs 現行登錄表
回傳碼：有任一 FATAL → 1；否則 0（WARN 不影響回傳碼）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DIR = os.path.dirname(_SCRIPT_DIR)
SOURCES_FILE = os.path.join(_SCRIPT_DIR, "sources.json")
DEFAULT_EVIDENCE_DIR = os.path.join(_REPO_DIR, "data", "evidence")
DEFAULT_SNAPSHOT_DIR = os.path.join(_REPO_DIR, "data", "snapshots")

# 綁定語法（`[evidence:<id>]` 怎麼寫、哪個數字算綁到了）與出處字眼清單都由
# `validate_post.py` 定義，本檔只加「紀錄層」的查核。兩邊各寫一份正則的話，語法就會
# 漂移成「守門說綁到了、查核說沒綁」，而那種不一致兩邊都印得出綠燈。
try:
    from validate_post import (
    _ATTRIBUTION,
    _mask_teardown,
    has_any,
    normalize_quant,
    scan_bindings,
    teardown_text,
)
except ImportError:  # 允許從別的工作目錄呼叫
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from validate_post import (
    _ATTRIBUTION,
    _mask_teardown,
    has_any,
    normalize_quant,
    scan_bindings,
    teardown_text,
)

# 抓取身分。**帶聯絡信箱是 SEC 的硬性要求**——SEC EDGAR 的存取政策要求 User-Agent
# 裡有可回聯的聯絡方式，不帶就回 403，而 403 與「這份文件不存在」在呼叫端長得一樣。
# 這條線擋住過真實的取證：SK hynix 的美國公開發行說明書（第一層、風險因子原文）讀得到
# 卻存不進 `data/evidence/`，於是那段引述一直只能靠人記得讀過。
#
# ⚠️ **改這個值會換掉 `context_key`**（見 DEFAULT_PROFILE）：同一個 URL 在新舊身分下
# 取回的可能是不同版本的頁面，所以舊紀錄不會被追溯改寫，跨 key 的值也不可直接相比。
# 這是刻意的——把新身分的結果寫進舊 key 才是真的問題。
#
# 信箱**只從 `FPS_CONTACT_EMAIL` 讀，程式碼裡沒有預設值**（2026-12-20 移除）。
# 這是公開 repo：寫死的信箱會進 git 歷史、跟著每一份 clone 與 fork 走，而且任何人
# 跑這支腳本都會用那個人的名義對外發請求。沒設定時 User-Agent 不帶聯絡方式，
# 一般來源照常可抓；SEC 會回 403，`fetch()` 會在訊息裡指出是少了這個變數。
#
# ⚠️ 2026-12-20 之前的證據紀錄與健檢紀錄是在「帶信箱」的身分下抓的。要讓新紀錄與
# 它們落在同一個 `context_key`，把 `FPS_CONTACT_EMAIL` 設成當時用的那個信箱；
# 沒設就是另一個身分，舊紀錄不會被追溯改寫，跨 key 的值照舊不可相比。
CONTACT_EMAIL = os.environ.get("FPS_CONTACT_EMAIL", "").strip()
_UA_BASE = "finance-post-studio/1.0 (personal content research tool"
USER_AGENT = f"{_UA_BASE}; {CONTACT_EMAIL})" if CONTACT_EMAIL else f"{_UA_BASE})"
TIMEOUT_SECONDS = 25
# 短於此長度的 HTML 幾乎都是錯誤頁或挑戰頁，不是內容頁。
MIN_BODY_BYTES = 512

SEVERITY_ORDER = {"FATAL": 0, "WARN": 1, "INFO": 2}

# 未登錄網域的層級。取最不利假設：當第三層（只能當情緒樣本，不能寫死數字）。
DEFAULT_TIER = 3

# 登錄表 fallback。正式定義在 sources.json 的 source_tiers；此處確保腳本永遠跑得起來。
# 政府／官方網域字尾 fallback。正式定義在 sources.json 的 source_tier_suffixes。
_FALLBACK_SUFFIXES: dict[str, int] = {
    ".gov": 1, ".go.jp": 1, ".gov.cn": 1, ".go.kr": 1, ".europa.eu": 1, ".gov.tw": 1,
}
_FALLBACK_TIERS: dict[str, int] = {
    "federalreserve.gov": 1,
    "sec.gov": 1,
    "twse.com.tw": 1,
    "anthropic.com": 1,
    "openai.com": 1,
    "menlovc.com": 2,
    "artificialanalysis.ai": 2,
    "cnbc.com": 3,
    "bloomberg.com": 3,
    "reuters.com": 3,
}

# 轉址到這些路徑代表拿到的是登入牆，不是內容。
_LOGIN_PATTERNS = re.compile(r"/(login|signin|sign-in|auth|account|subscribe)\b", re.I)
# 挑戰頁 / 反爬蟲頁的指紋。
#
# ⚠️ **2026-09-25 之前這裡六個指紋全是英文**，於是中文的驗證牆會被判成 `status: OK`。
# 實案是一個微信公眾號連結：18,165 bytes 的 HTML、抽出來**只有 72 個字**，內容是
# 「環境異常 當前環境異常，完成驗證後即可繼續訪問。 去驗證」——`TOO_SHORT` 擋不住
# （遠超 512 bytes 門檻）、`looks_like_js_shell` 也擋不住（需要 ≥50KB），於是那筆
# 紀錄寫著 OK。**後果不是少一行提醒**：`cross_check_intel` 只驗 `status == "OK"`，
# 所以「這個網址有證據紀錄」對一個我們從來沒讀到的頁面成立，而那正好打破本檔開頭
# 第 3 條硬規則（擷取失敗 ≠ 資料變更）。這與英文路徑那批洞是同一個家族的鏡像。
#
# **收哪些詞是量出來的**（語料：repo 全部 md ＋ `references/` ＋ 證據紀錄 ＋ 本機快照，
# 共 38 份／1,588,025 字元）：下面九個詞組**零命中**，簡繁各收一份。
# ⚠️ **零命中是沒有證據不是沒有風險**——這個語料以本 repo 自己的中文散文為主，不是
# 一批真實抓回來的中文財經頁；收它們靠的是「這些詞組只出現在驗證牆上」這個結構理由。
_CHALLENGE_MARKERS = (
    "captcha",
    "are you a robot",
    "verify you are human",
    "enable javascript and cookies",
    "cf-browser-verification",
    "access denied",
    # 中文（簡／繁各一份；`lowered` 對中文是 no-op，不影響比對）
    "环境异常", "環境異常",
    "完成验证", "完成驗證",
    "去验证", "去驗證",
    "人机验证", "人機驗證",
    "滑动验证", "滑動驗證",
    "安全验证", "安全驗證",
    "请输入验证码", "請輸入驗證碼",
    "访问受限", "訪問受限",
    "验证后", "驗證後",
)

# **量到會誤報所以不收**，理由記下來——同 `validate_post._EN_REJECTED` 的做法。
_CHALLENGE_REJECTED = {
    "验证／驗證": (
        "單獨的「驗證」在同一批語料裡命中 14 次、**全部是正當用法**"
        "（`客戶驗證、可靠性測試`／`CONFIRMED 才算交叉驗證通過`／`已驗證：本文沒有…`）。"
        "⚠️ 而誤報的後果是把一個好來源整筆標成 FETCH_FAILED，"
        "**那比漏判貴**——所以只收帶動詞或帶狀態的詞組，不收這兩個字本身。"
    ),
}

# 抽出來幾乎沒有文字的頁面。**這是上面那批指紋的補集**：驗證牆會自己講話，
# 而「抓到 200、HTML 有料、文字幾乎沒有」的頁面不一定講話。
# **門檻是量出來的**（`data/source_health.jsonl` 的 33 筆成功探測）：
#   72   那個微信驗證牆抽出來的字數
#   5／6  `krx.co.kr`／`reddit.com` 的首頁——抓到 200 而實質沒內容
#   249  `mops.twse.com.tw`／`twse.com.tw`（疑似框架頁，最接近門檻的模糊值）
#   1355 `federalreserve.gov` 的 profile URL——**真內容的下界**，那一筆有通過查核的引文
# 取 120：在 72 之上、在 249 與 1,355 之下，兩側都留餘裕。
#
# ⚠️ **這一項刻意只到 WARN，不進 `classify_failure`**——它是啟發式，而誤判的代價
# （擋掉一個好來源）比漏判（多一行提醒）大，同 `looks_like_js_shell` 的取捨。
# 真正的保證仍在別處：沒有欄位或引文通過查核，就沒有任何數字被授權寫進貼文。
MIN_TEXT_CHARS = 120
# JS 殼的指紋。抓得到 200、體積也夠大，但實質內容要等前端渲染才出現——
# 對本工具而言那等於沒抓到，卻不會被 TOO_SHORT 擋下。
_SHELL_MARKERS = re.compile(r"\b(loading|please enable javascript|you need to enable javascript)\b", re.I)
_SHELL_MIN_BYTES = 50_000
# 兩個訊號要同時成立才判：佔位詞數量是強訊號（真實文章不會出現五次 Loading），
# 文字佔比是弱訊號、門檻放寬到 0.05——實測 platform.claude.com 的文件殼是 0.025，
# 把門檻壓在 0.02 會剛好漏掉它。
_SHELL_MAX_TEXT_RATIO = 0.05
_SCRIPT_STYLE = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class Finding:
    severity: str  # FATAL / WARN / INFO
    code: str
    message: str


@dataclass
class Fetched:
    """一次擷取的原始結果。failure 非 None 即代表這次不可當資料用。"""

    url: str
    final_url: str
    status: int
    body: bytes
    content_type: str = ""
    failure: str | None = None
    findings: list[Finding] = field(default_factory=list)


# --------------------------------------------------------------------------
# 來源層級登錄表
# --------------------------------------------------------------------------

def load_tier_registry(path: str = SOURCES_FILE) -> dict[str, int]:
    """讀 sources.json 的 source_tiers；缺檔或格式壞掉時回退內建預設。"""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("source_tiers")
    except (OSError, json.JSONDecodeError):
        return dict(_FALLBACK_TIERS)
    if not isinstance(raw, dict):
        return dict(_FALLBACK_TIERS)
    registry: dict[str, int] = {}
    for domain, tier in raw.items():
        if isinstance(domain, str) and tier in (1, 2, 3):
            registry[domain.lower().lstrip(".")] = tier
    return registry or dict(_FALLBACK_TIERS)


def load_source_profile(source_id: str, path: str = SOURCES_FILE) -> dict | None:
    """讀 sources.json 的 source_profiles 取一組設定；找不到回 None。

    回傳的 dict 可能含 url / network_profile / extract / compare_key，
    讓 CLI 與程式呼叫共用同一份設定，不必兩邊各寫一次。
    """
    try:
        with open(path, encoding="utf-8") as fh:
            profiles = json.load(fh).get("source_profiles")
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(profiles, dict):
        return None
    entry = profiles.get(source_id)
    return entry if isinstance(entry, dict) else None


def list_source_profiles(path: str = SOURCES_FILE) -> list[str]:
    """列出可用的 profile 名稱，供 CLI 在打錯名字時給出可選清單。"""
    try:
        with open(path, encoding="utf-8") as fh:
            profiles = json.load(fh).get("source_profiles")
    except (OSError, json.JSONDecodeError):
        return []
    return sorted(profiles) if isinstance(profiles, dict) else []


def load_companies(path: str = SOURCES_FILE) -> dict[str, dict]:
    """讀 sources.json 的 companies 登錄表；缺檔或格式壞掉時回空 dict。

    代號是判定鍵——公司名稱會改，代號不會。
    """
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("companies")
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def load_tier_suffixes(path: str = SOURCES_FILE) -> dict[str, int]:
    """讀 source_tier_suffixes（政府／官方網域字尾）。

    字尾的註冊資格受限於公務機關，是可驗證的客觀性質，因此可以在不窮舉各國
    每一個部會的情況下推導層級。缺檔或格式壞掉時回退內建預設。
    """
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("source_tier_suffixes")
    except (OSError, json.JSONDecodeError):
        return dict(_FALLBACK_SUFFIXES)
    if not isinstance(raw, dict):
        return dict(_FALLBACK_SUFFIXES)
    parsed = {
        str(k).lower(): v for k, v in raw.items()
        if isinstance(k, str) and k.startswith(".") and v in (1, 2, 3)
    }
    return parsed or dict(_FALLBACK_SUFFIXES)


def derive_tier(
    url: str, registry: dict[str, int], suffixes: dict[str, int] | None = None
) -> tuple[int, str]:
    """由網域推導來源層級，回傳 (層級, 判定理由)。

    順序：精確網域（含各級父網域，取最長匹配）→ 官方網域字尾 → 預設第三層。
    精確登錄優先於字尾，是為了保留個別降級的能力——某個 .gov 子網域若只是
    轉載或公關頁面，可以單獨登錄成較低層級而不必動整條字尾規則。
    """
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host:
        return DEFAULT_TIER, "無法解析主機名，依最不利假設列第三層"
    labels = host.split(".")
    for i in range(len(labels) - 1):
        candidate = ".".join(labels[i:])
        if candidate in registry:
            return registry[candidate], f"網域 {candidate} 登錄為第 {registry[candidate]} 層"
    for suffix, tier in sorted((suffixes or {}).items(), key=lambda kv: -len(kv[0])):
        if host.endswith(suffix):
            return tier, f"網域 {host} 符合官方字尾 {suffix}，推導為第 {tier} 層"
    return DEFAULT_TIER, f"網域 {host} 未登錄，依最不利假設列第 {DEFAULT_TIER} 層"


# --------------------------------------------------------------------------
# 擷取與失敗判定
# --------------------------------------------------------------------------

def _text_of(body: bytes, content_type: str = "") -> str:
    """抽出可比對的純文字：去 script/style 與標籤，空白收斂成單一空格。"""
    text = body.decode("utf-8", errors="replace")
    if "html" in content_type.lower() or "<" in text[:2048]:
        text = _SCRIPT_STYLE.sub(" ", text)
        text = _TAG.sub(" ", text)
    return _WS.sub(" ", text).strip()


def _surface(body: bytes, scope: str, content_type: str = "") -> str:
    """引文要比對哪一個面：去標籤後的文字，或原始標記。

    meta 的 content 屬性、JSON-LD 的內容都只存在於標記裡（前者在屬性、後者在
    被 _text_of 剝掉的 <script> 內），拿去跟純文字比對永遠找不到。
    """
    if scope == "markup":
        return _WS.sub(" ", body.decode("utf-8", errors="replace")).strip()
    return _text_of(body, content_type or "text/html")


def looks_like_js_shell(body: bytes, content_type: str = "") -> bool:
    """這份回應像不像「還沒渲染的殼」。

    刻意只回布林、由呼叫端判 WARN 而非 FATAL：這是啟發式，誤判的代價
    （擋掉一個好來源）比漏判（多一行提醒）大。真正的保證仍在別處——
    沒有 extract 或 --quote 解析成功，就沒有任何數字被授權寫進貼文。
    """
    if len(body) < _SHELL_MIN_BYTES:
        return False
    text = _text_of(body, content_type)
    ratio = len(text) / max(len(body), 1)
    return ratio < _SHELL_MAX_TEXT_RATIO and len(_SHELL_MARKERS.findall(text)) >= 5


def classify_failure(status: int, final_url: str, body: bytes, content_type: str = "") -> str | None:
    """判定這次擷取是否失敗。回傳失敗碼，或 None 代表成功。

    順序刻意由確定到啟發：狀態碼 → 轉址目的地 → 內容指紋 → 長度。
    """
    if status == 403:
        return "HTTP_FORBIDDEN"
    if status == 429:
        return "RATE_LIMITED"
    if status >= 400:
        return "HTTP_ERROR"
    if _LOGIN_PATTERNS.search(urllib.parse.urlsplit(final_url).path or ""):
        return "LOGIN_REDIRECT"
    lowered = _text_of(body, content_type)[:4096].lower()
    if any(marker in lowered for marker in _CHALLENGE_MARKERS):
        return "CHALLENGE_PAGE"
    if len(body) < MIN_BODY_BYTES:
        return "TOO_SHORT"
    return None


def fetch(url: str, *, timeout: int = TIMEOUT_SECONDS) -> Fetched:
    """經環境 proxy 抓取 URL。TLS 一律驗證；連不上視為擷取失敗，不拋例外給呼叫端。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            body = response.read()
            final_url = response.geturl()
            status = getattr(response, "status", 200) or 200
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:  # 有回應但狀態碼是錯誤
        body = exc.read() if hasattr(exc, "read") else b""
        fetched = Fetched(url, exc.geturl() or url, exc.code, body,
                          exc.headers.get("Content-Type", "") if exc.headers else "")
        fetched.failure = classify_failure(exc.code, fetched.final_url, body, fetched.content_type)
        hint = ""
        if exc.code == 403 and not CONTACT_EMAIL:
            hint = (
                "（未設定 FPS_CONTACT_EMAIL：SEC 這類來源要求 User-Agent 帶聯絡方式，"
                "不帶就回 403。這是身分問題，不是文件不存在）"
            )
        fetched.findings.append(
            Finding("FATAL", fetched.failure or "HTTP_ERROR", f"{url} 回應 HTTP {exc.code}{hint}")
        )
        return fetched
    except (urllib.error.URLError, ssl.SSLError, OSError) as exc:
        fetched = Fetched(url, url, 0, b"")
        fetched.failure = "EGRESS_BLOCKED"
        fetched.findings.append(
            Finding("FATAL", "EGRESS_BLOCKED", f"{url} 連線失敗：{exc}（網路政策或 proxy 阻擋，非資料變更）")
        )
        return fetched

    fetched = Fetched(url, final_url, status, body, content_type)
    fetched.failure = classify_failure(status, final_url, body, content_type)
    if fetched.failure:
        fetched.findings.append(
            Finding("FATAL", fetched.failure, f"{url} 擷取失敗（{fetched.failure}），不得視為資料變更")
        )
    return fetched


# --------------------------------------------------------------------------
# 引文查核與紀錄產生
# --------------------------------------------------------------------------

def verify_quote(body: bytes, quote: str, content_type: str = "", *, scope: str = "text") -> bool:
    """引文是否真的出現在來源的指定面中（空白正規化後逐字比對）。"""
    needle = _WS.sub(" ", quote).strip()
    return bool(needle) and needle in _surface(body, scope, content_type)


# --------------------------------------------------------------------------
# 抓取條件（network profile）與欄位級擷取
# --------------------------------------------------------------------------

# 固定抓取條件的預設值。region/locale/user_agent/authenticated 任一不同，
# 取回的就可能是不同版本的頁面（地區定價、語言、A/B、登入狀態），
# 因此這四項構成 context_key，跨 key 的值一律不可直接相比。
DEFAULT_PROFILE: dict = {
    "profile_id": "default",
    "region": "",
    "locale": "",
    "user_agent": USER_AGENT,
    "authenticated": False,
}
_CONTEXT_FIELDS = ("region", "locale", "user_agent", "authenticated")

_JSONLD_BLOCK = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S
)
_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"(\w[\w:-]*)\s*=\s*[\"']([^\"']*)[\"']")
# 全形數字與標點收斂，避免「１６，８００」與「16,800」被判為不同值。
_FULLWIDTH = str.maketrans("０１２３４５６７８９．，％－＄", "0123456789.,%-$")
# 只在「符號／中文前綴＋幣別＋一個數字＋單位」時才抽數字。刻意不吃字母前綴：
# ABC-123 這種料號若被當成 -123，正規化本身就製造了不可追溯的失真。
_PURE_NUMBER = re.compile(
    # 前綴用非貪婪：貪婪會把負號當成前綴符號吃掉，-1,250.75 靜靜變成 1250.75。
    r"^[^\dA-Za-z]*?(?:NT|US|HK|RMB|TWD|USD)?\s*[$¥€£]?\s*"
    r"([-+]?\d[\d,]*(?:\.\d+)?)"
    r"\s*(?:元|塊|dollars?)?[^\dA-Za-z]*$"
)


def normalize_value(raw: str) -> str:
    """欄位正規化：空白收斂、全形轉半形、純數值去千分位。

    只在整個字串是「符號／中文前綴＋幣別＋一個數字＋單位」時才抽數字
    （NT$16,800 → 16800）。ABC-123（料號）、Rev. 1.4（版次）、2026-08-24（日期）
    一律原樣保留——正規化不該製造 value_raw 回不去的失真。
    """
    text = _WS.sub(" ", raw).strip().translate(_FULLWIDTH)
    matched = _PURE_NUMBER.fullmatch(text)
    return matched.group(1).replace(",", "") if matched else text


def _search_jsonld(node: object, key: str) -> str | None:
    """在 JSON-LD 結構中遞迴找 key，回傳第一個純量值。"""
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and isinstance(value, (str, int, float)):
                return str(value)
            found = _search_jsonld(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _search_jsonld(item, key)
            if found is not None:
                return found
    return None


# JSON 路徑語法：`a.b.c` 走字典，`[鍵=值]` 在陣列中選出第一個相符的元素。
# 例：`[公司代號=2330].營業收入-當月營收` —— 公開資料 API 一支涵蓋全體上市公司，
# 靠選列取出某一家，不必為每家公司各開一支 profile。
_JSON_TOKEN = re.compile(r"\[[^\]]*\]|[^.\[\]]+")
_JSON_SELECTOR = re.compile(r"\[([^\]=]+)=([^\]]*)\]")


def _json_lookup(node: object, path: str) -> object | None:
    """依路徑取出純量值；任何一步走不通就回 None（不猜、不回退）。"""
    for token in _JSON_TOKEN.findall(path):
        selector = _JSON_SELECTOR.fullmatch(token)
        if selector:
            if not isinstance(node, list):
                return None
            key, want = selector.group(1), selector.group(2)
            node = next(
                (e for e in node if isinstance(e, dict) and str(e.get(key, "")) == want), None
            )
        else:
            if not isinstance(node, dict):
                return None
            node = node.get(token)
        if node is None:
            return None
    return node if isinstance(node, (str, int, float)) else None


def _extract_one(kind: str, arg: str, body: bytes, content_type: str) -> tuple[str, str, str] | None:
    """依擷取器種類抽出 (原始值, 證據片段, 比對面)；抽不到回傳 None。

    第三個元素決定證據要拿去跟哪一個面比對——存錯面會讓 --verify 報出假的
    QUOTE_NOT_FOUND，把可信的紀錄誤判成被竄改。
    """
    html = body.decode("utf-8", errors="replace")
    text = _text_of(body, content_type)
    if kind == "jsonld":
        for block in _JSONLD_BLOCK.findall(html):
            try:
                data = json.loads(block.strip())
            except json.JSONDecodeError:
                continue
            found = _search_jsonld(data, arg)
            if found is not None:
                # 值本身逐字存在於 <script> 區塊內，但該區塊會被 _text_of 剝掉。
                return found, found, "markup"
        return None
    if kind == "meta":
        for tag in _META_TAG.findall(html):
            attrs = {k.lower(): v for k, v in _ATTR.findall(tag)}
            names = {attrs.get("name", ""), attrs.get("property", ""), attrs.get("itemprop", "")}
            if arg in names and "content" in attrs:
                return attrs["content"], tag.strip(), "markup"
        return None
    if kind == "json":
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return None
        value = _json_lookup(data, arg)
        return (str(value), str(value), "markup") if value is not None else None
    if kind == "xml":
        # XML 用 XML 解析，不用 regex：RSS 的第一個 <title> 是頻道標題不是最新一則，
        # regex 會靜靜給出錯的值——錯值比抓不到危險得多。
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return None
        node = root.find(arg)
        value = (node.text or "").strip() if node is not None else ""
        # 元素文字去標籤後仍逐字存在，證據就存值本身；路徑留在 extractor 欄位。
        return (value, value, "text") if value else None
    if kind == "regex":
        matched = re.search(arg, html, re.S)
        if matched:
            value = matched.group(1) if matched.groups() else matched.group(0)
            return value, matched.group(0)[:200], "markup"
        return None
    if kind == "near":
        idx = text.find(arg)
        if idx < 0:
            return None
        snippet = text[max(0, idx - 80): idx + 160].strip()
        return snippet, snippet, "text"
    return None


def apply_extractors(
    body: bytes, content_type: str, spec: dict[str, str]
) -> tuple[dict[str, dict], list[Finding]]:
    """依 extract 設定抽出欄位。抽不到即 FATAL——寧可缺值，不可讓模型補。"""
    fields: dict[str, dict] = {}
    findings: list[Finding] = []
    for name, rule in spec.items():
        kind, _, arg = str(rule).partition(":")
        if not arg:
            findings.append(Finding("FATAL", "BAD_EXTRACTOR", f"欄位 {name} 的設定 {rule!r} 須為 kind:arg"))
            continue
        if kind not in ("jsonld", "json", "xml", "meta", "regex", "near"):
            findings.append(
                Finding("FATAL", "BAD_EXTRACTOR", f"欄位 {name} 的擷取器 {kind!r} 不支援（可用 jsonld/json/xml/meta/regex/near）")
            )
            continue
        result = _extract_one(kind, arg, body, content_type)
        if result is None:
            findings.append(Finding("FATAL", "FIELD_NOT_FOUND", f"欄位 {name} 以 {rule!r} 抽不到值"))
            continue
        raw, evidence, scope = result
        fields[name] = {
            "value_raw": raw,
            "value_normalized": normalize_value(raw),
            "evidence": evidence,
            "evidence_scope": scope,
            "extractor": rule,
        }
    return fields, findings


def _normalized_of(value: object) -> str:
    """欄位可能是純字串（手動給值）或擷取器產出的結構，統一取正規化值。"""
    if isinstance(value, dict):
        return str(value.get("value_normalized", ""))
    return normalize_value(str(value))


def fields_digest(fields: dict) -> str:
    """欄位級 canonical hash——變更訊號取這個，不取整頁位元組雜湊。

    整頁雜湊會被廣告、時間戳與追蹤碼推著變，對「關鍵資訊有沒有改」是雜訊。
    """
    canonical = {name: _normalized_of(value) for name, value in fields.items()}
    payload = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_context_key(profile: dict) -> str:
    """由抓取條件算出 context_key；四項任一不同即視為不同脈絡。"""
    payload = json.dumps(
        {key: profile.get(key, DEFAULT_PROFILE[key]) for key in _CONTEXT_FIELDS},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_record(
    fetched: Fetched,
    *,
    source_id: str,
    registry: dict[str, int],
    fields: dict | None = None,
    quotes: dict[str, str] | None = None,
    retrieved_at: str | None = None,
    profile: dict | None = None,
    extract: dict[str, str] | None = None,
    compare_key: list[str] | None = None,
) -> tuple[dict, list[Finding]]:
    """組出證據紀錄。擷取失敗時回傳只有失敗資訊的紀錄（不含 fields/evidence）。"""
    findings = list(fetched.findings)
    tier, reason = derive_tier(fetched.final_url or fetched.url, registry, load_tier_suffixes())
    stamp = retrieved_at or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    resolved_profile = {**DEFAULT_PROFILE, **(profile or {})}
    record = {
        "source": source_id,
        "retrieved_at": stamp,
        "url": fetched.url,
        "final_url": fetched.final_url,
        "http_status": fetched.status,
        "source_tier": tier,
        "tier_reason": reason,
        "network_profile": resolved_profile,
        "context_key": build_context_key(resolved_profile),
        "content_type": fetched.content_type,
        "content_sha256": hashlib.sha256(fetched.body).hexdigest(),
        "byte_len": len(fetched.body),
    }
    if fetched.failure:
        record["status"] = "FETCH_FAILED"
        record["failure"] = fetched.failure
        return record, findings

    record["status"] = "OK"
    resolved_fields: dict = dict(fields or {})
    if extract:
        extracted, extract_findings = apply_extractors(fetched.body, fetched.content_type, extract)
        findings.extend(extract_findings)
        resolved_fields.update(extracted)

    evidence: list[dict] = []
    for name, quote in (quotes or {}).items():
        if verify_quote(fetched.body, quote, fetched.content_type):
            evidence.append({"field": name, "quote": quote, "scope": "text"})
        else:
            findings.append(
                Finding("FATAL", "QUOTE_NOT_FOUND", f"欄位 {name} 的引文未出現在擷取內容中：{quote!r}")
            )
    for name, value in resolved_fields.items():
        if isinstance(value, dict) and value.get("evidence"):
            evidence.append({
                "field": name,
                "quote": value["evidence"],
                "scope": value.get("evidence_scope", "text"),
                "extractor": value.get("extractor", ""),
                "value": value.get("value_raw", ""),
            })

    missing_keys = [k for k in (compare_key or []) if k not in resolved_fields]
    if missing_keys:
        findings.append(
            Finding("FATAL", "MISSING_COMPARE_KEY",
                    f"compare_key 欄位缺值：{missing_keys}——沒有判定鍵就無從確認是同一筆資料")
        )

    if any(f.severity == "FATAL" for f in findings):
        record["status"] = "UNVERIFIED"
        return record, findings

    record["fields"] = resolved_fields
    record["evidence"] = evidence
    record["compare_key"] = list(compare_key or [])
    # 變更訊號取欄位級 canonical hash，不取整頁位元組雜湊（後者被頁面雜訊主導）。
    record["fields_sha256"] = fields_digest(resolved_fields)
    if not record["fields"] and not record["evidence"]:
        findings.append(
            Finding("WARN", "NO_FIELDS_VERIFIED",
                    "抓到了，但沒有任何欄位或引文通過查核——這筆紀錄不授權任何數字，"
                    "只是一份快照")
        )
    text_len = len(_text_of(fetched.body, fetched.content_type))
    if text_len < MIN_TEXT_CHARS:
        findings.append(
            Finding("WARN", "LIKELY_NO_TEXT",
                    f"抽得出來的文字只有 {text_len} 字（HTML {len(fetched.body)} bytes）"
                    f"——低於 {MIN_TEXT_CHARS}，實質內容可能不在靜態 HTML 裡"
                    "（驗證牆、框架頁、前端渲染）。⚠️ 這是啟發式，不是判定")
        )
    if looks_like_js_shell(fetched.body, fetched.content_type):
        findings.append(
            Finding("WARN", "LIKELY_JS_SHELL",
                    "內容疑似尚未渲染的前端殼（體積大但文字極少且多為 Loading 佔位），"
                    "實質資料可能不在靜態 HTML 裡")
        )
    if tier >= 3 and record["fields"]:
        findings.append(
            Finding("WARN", "TIER3_FIELDS",
                    f"第 {tier} 層來源不得直接當事實寫進貼文，欄位僅供轉述使用（{reason}）")
        )
    return record, findings


def save_record(record: dict, body: bytes, *, evidence_dir: str, snapshot_dir: str) -> tuple[str, str]:
    """落地證據紀錄與原始快照，回傳兩者路徑。以雜湊命名，天然去重。"""
    os.makedirs(evidence_dir, exist_ok=True)
    os.makedirs(snapshot_dir, exist_ok=True)
    digest = record["content_sha256"]
    snapshot_path = os.path.join(snapshot_dir, f"{digest}.raw")
    if body:
        with open(snapshot_path, "wb") as fh:
            fh.write(body)
    record["snapshot_path"] = os.path.relpath(snapshot_path, _REPO_DIR) if body else ""
    record_path = os.path.join(evidence_dir, f"{digest[:16]}.json")
    with open(record_path, "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return record_path, snapshot_path


def verify_record(record_path: str) -> list[Finding]:
    """用留存快照重驗紀錄：雜湊是否一致、引文是否仍然找得到。"""
    with open(record_path, encoding="utf-8") as fh:
        record = json.load(fh)
    snapshot = record.get("snapshot_path", "")
    if not snapshot:
        return [Finding("FATAL", "NO_SNAPSHOT", f"{record_path} 沒有快照可重驗")]
    path = snapshot if os.path.isabs(snapshot) else os.path.join(_REPO_DIR, snapshot)
    try:
        with open(path, "rb") as fh:
            body = fh.read()
    except OSError as exc:
        return [Finding("FATAL", "NO_SNAPSHOT", f"讀不到快照 {path}：{exc}")]
    findings: list[Finding] = []
    digest = hashlib.sha256(body).hexdigest()
    if digest != record.get("content_sha256"):
        findings.append(Finding("FATAL", "HASH_MISMATCH", f"快照雜湊與紀錄不符（{digest[:16]}…）"))
    content_type = record.get("content_type", "")
    for item in record.get("evidence", []):
        rule = item.get("extractor", "")
        if rule:
            # 擷取器欄位：拿快照把同一支擷取器重跑一次比值。這比子字串搜尋精確——
            # CDATA、實體轉義（&amp;）與標籤剝除都會讓「值」在某一個面上找不到，
            # 猜哪個面是錯的方向，重跑則對兩者都成立。
            kind, _, arg = rule.partition(":")
            again = _extract_one(kind, arg, body, content_type)
            if again is None:
                findings.append(
                    Finding("FATAL", "EXTRACT_FAILED",
                            f"欄位 {item.get('field')} 以 {rule!r} 已無法從快照抽出值")
                )
            elif again[0] != item.get("value", ""):
                findings.append(
                    Finding("FATAL", "VALUE_CHANGED",
                            f"欄位 {item.get('field')} 重抽結果與紀錄不符："
                            f"{item.get('value', '')!r} → {again[0]!r}")
                )
            continue
        scope = item.get("scope", "text")
        if not verify_quote(body, item.get("quote", ""), content_type, scope=scope):
            findings.append(
                Finding("FATAL", "QUOTE_NOT_FOUND",
                        f"欄位 {item.get('field')} 的引文已無法在快照的 {scope} 面找到")
            )
    return findings


def cross_check_intel(items: list[dict], records: list[dict]) -> list[Finding]:
    """比對週報 items 的 source_url 是否有通過查核的證據，且宣告層級與推導一致。"""
    by_url: dict[str, dict] = {}
    for record in records:
        for key in (record.get("url"), record.get("final_url")):
            if key and (key not in by_url or record.get("status") == "OK"):
                by_url[key] = record
    findings: list[Finding] = []
    for idx, item in enumerate(items):
        url = item.get("source_url", "")
        record = by_url.get(url)
        if record is None:
            findings.append(Finding("FATAL", "NO_EVIDENCE", f"item[{idx}] 的 {url} 沒有對應證據紀錄"))
            continue
        if record.get("status") != "OK":
            findings.append(
                Finding("FATAL", "EVIDENCE_NOT_OK",
                        f"item[{idx}] 的證據狀態為 {record.get('status')}（{record.get('failure', '')}），不得成文")
            )
            continue
        declared, derived = item.get("source_tier"), record.get("source_tier")
        if declared != derived:
            findings.append(
                Finding("FATAL", "TIER_MISMATCH",
                        f"item[{idx}] 宣告第 {declared} 層，登錄表推導為第 {derived} 層")
            )
    return findings


# --------------------------------------------------------------------------
# 層級漂移（登錄表動了，而已存紀錄的層級凍結在抓取當下）
# --------------------------------------------------------------------------

TIER_ACK_FILE = os.path.join(_REPO_DIR, "data", "tier_drift_ack.json")

# 理由欄不可以是這些字。「還沒想過」不是理由——一個沒人讀過的登記表比沒有更糟，
# 因為它看起來像有人顧。
_PLACEHOLDER_REASONS = ("", "-", "todo", "tbd", "n/a", "na", "待確認", "待補", "未定", "還沒想過")


def load_tier_acks(path: str = TIER_ACK_FILE) -> dict[str, dict]:
    """讀層級漂移的登記表；缺檔回空 dict（沒有登記表不是錯誤，但漂移仍然要登記）。"""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh).get("acknowledged")
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def _record_id(record: dict) -> str:
    """紀錄代號＝檔名主幹＝content_sha256 前 16 碼（save_record 就是這樣命名的）。"""
    return str(record.get("content_sha256", ""))[:16]


def tier_drift(
    records: list[dict],
    registry: dict[str, int],
    suffixes: dict[str, int] | None = None,
    acks: dict[str, dict] | None = None,
) -> list[Finding]:
    """比對每筆已存紀錄的 source_tier 與**現行登錄表**推導出來的值。

    ⚠️ 本函式**不追溯改寫任何紀錄**。層級凍結在抓取當下是刻意的 provenance：
    那一刻這個網域確實還沒登錄。要抓的是另一件事——登錄表後來動了，而
    「舊紀錄還帶著舊層級」沒有任何東西在提。

    後果是實的：`compare_evidence._TIER_CONFIDENCE` 把 1/2/3 讀成 1.0/0.7/0.4，
    同一篇來源會依撈到哪一筆紀錄給出不同信心，而**兩筆看起來都正常**。

    每一筆漂移都要在 `data/tier_drift_ack.json` 登記過，且登記的兩個層級要對得上
    現況——對不上代表以為登記過了而事實早就變了（同 generator_literals_check 的
    FROZEN 行號會漂移）。處置（要不要沿用那筆舊紀錄）是人的判斷，本函式不代決。
    """
    suffixes = load_tier_suffixes() if suffixes is None else suffixes
    acks = {} if acks is None else acks
    findings: list[Finding] = []

    drifted: dict[str, tuple[dict, int, int]] = {}
    by_url: dict[str, set[int]] = {}
    for record in records:
        url = record.get("final_url") or record.get("url") or ""
        stored = record.get("source_tier")
        if not url or not isinstance(stored, int):
            continue
        # 層級推導與 build_record 看的是同一個面（final_url 優先），兩邊各取一個面
        # 的話，「重算說漂了」會變成本函式自己造出來的假漂移。
        current, _ = derive_tier(url, registry, suffixes)
        by_url.setdefault(str(record.get("url") or url), set()).add(stored)
        if stored != current:
            drifted[_record_id(record)] = (record, stored, current)

    for rid, (record, stored, current) in sorted(drifted.items()):
        ack = acks.get(rid)
        url = record.get("url", "")
        if ack is None:
            findings.append(
                Finding("FATAL", "TIER_DRIFT_UNACKED",
                        f"紀錄 {rid} 存的是第 {stored} 層，現行登錄表推導為第 {current} 層"
                        f"（{url}）——請在 data/tier_drift_ack.json 登記這筆漂移與理由；"
                        "舊紀錄不改寫，登記的是「有人知道這件事」")
            )
            continue
        if ack.get("stored_tier") != stored or ack.get("current_tier") != current:
            findings.append(
                Finding("FATAL", "TIER_ACK_STALE",
                        f"紀錄 {rid} 的登記寫 {ack.get('stored_tier')}→{ack.get('current_tier')}，"
                        f"實際是 {stored}→{current}——登記表自己過期了")
            )
        reason = str(ack.get("reason", "")).strip().lower()
        if reason in _PLACEHOLDER_REASONS:
            findings.append(
                Finding("FATAL", "TIER_ACK_NO_REASON",
                        f"紀錄 {rid} 的登記沒有理由（{ack.get('reason', '')!r}）"
                        "——「還沒想過」不是理由")
            )

    for rid in sorted(set(acks) - set(drifted)):
        findings.append(
            Finding("FATAL", "TIER_ACK_ORPHAN",
                    f"登記表有 {rid}，但那筆紀錄現在沒有漂移（或已不存在）"
                    "——登記留著會讓人以為還在顧著一件早就不成立的事")
        )

    for url, tiers in sorted(by_url.items()):
        if len(tiers) > 1:
            shown = "、".join(f"第 {t} 層" for t in sorted(tiers))
            findings.append(
                Finding("WARN", "SAME_URL_TIER_SPLIT",
                        f"{url} 有多筆紀錄、層級不同（{shown}）——"
                        "compare_evidence 的信心會依撈到哪一筆而不同")
            )
    return findings


_SENTENCE_SPLIT = re.compile(r"[。！？\n]")
# 中文倍量詞：帶這些字的數字與來源原文之間需要換算，而換算不由機器猜（見 normalize_quant）。
_CJK_SCALE = ("萬", "万", "億", "亿", "兆")


def _field_names(record: dict) -> set[str]:
    names = {str(item.get("field", "")) for item in record.get("evidence", [])}
    names |= {str(k) for k in (record.get("fields") or {})}
    return {n for n in names if n}


def _evidence_haystack(record: dict, field: str = "") -> str:
    """把紀錄裡「可以拿來核對數字」的文字併成一串（已正規化）。

    引文、擷取器抓到的值、手動給的欄位值都算。**只找數字、不做語義比對**——
    「這個數字確實出現在抓回來的內容裡」是必要條件，不是「這個數字是對的」。

    給了 `field` 就**只看那個欄位**（強形態）。不限定欄位的話，一筆多欄位的紀錄裡
    任何一個數字都能替別的主張背書——那就是「同一個數字、不同對象」的放行路徑。
    """
    parts: list[str] = []
    for item in record.get("evidence", []):
        if field and str(item.get("field", "")) != field:
            continue
        parts.append(str(item.get("quote", "")))
        parts.append(str(item.get("value", "")))
    for name, value in (record.get("fields") or {}).items():
        if field and str(name) != field:
            continue
        if isinstance(value, dict):
            parts.extend(str(value.get(key, "")) for key in ("value_raw", "value_normalized", "evidence"))
        else:
            parts.append(str(value))
    # ⚠️ 分隔符要挑 `normalize_quant` 不會吃掉的：它會去掉空白，於是用空白串接時
    # 「引文的 19,909」與「欄位值的 19,909」會併成 `1990919909`，而
    # `_contains_number` 的前後不接數字那道護欄就把**確實存在**的 19909 判成不存在。
    # 這個誤判只在「引文與欄位值都含同一個數字」時出現——而那正是綁定該成立的情形。
    return normalize_quant(" | ".join(parts))


def _contains_number(haystack: str, value: str) -> bool:
    """數字是否出現在紀錄裡，且前後不接其他數字（`40` 不可以命中 `1940`）。

    ⚠️ 取數字用 `search` 不用 `match`：**幣別符號寫在數字前面是英文的常態**
    （`$23 billion`、`US$5 billion`、`NT$16,800`），而 `match` 錨在字串開頭，
    遇到 `$` 直接回 None、整個綁定被判成「數字不在引文裡」。後果不是少一行提醒——
    那是 FATAL，於是**英文貼文只要把錢寫成 `$23 billion` 就永遠綁不上證據**，
    而寫成 `23 billion` 就過。中文路徑碰不到這個洞（`230 億美元` 以數字開頭），
    所以它可以長期存在而沒有人看見（同 `9f8c430` 那批英文路徑的洞）。
    """
    head = re.search(r"[0-9.]+", value)
    if not head:
        return False
    digits = head.group().rstrip(".")
    return re.search(rf"(?<![0-9.]){re.escape(digits)}(?![0-9])", haystack) is not None


def _sentences_of(text: str, raw: str) -> list[str]:
    """**本文**裡所有含這個數字的句子。

    **不是只取第一句**：同一個數字綁同一筆來源可能出現多次（一次轉述、一次寫死），
    綁定在語法層是去重的，所以只看第一句的話，後面那句寫死第三層數字不會被看見。

    **素材拆解先遮蔽**：綁定宣告列長得像「數字綁定：22% [evidence:…]」，沒有轉述語，
    掃進來就會讓每一筆第三層綁定都判成「寫成本文的事實」——而那一列根本不是本文，
    它是宣告本身。2026-09-22 第一次真實使用時踩到。
    """
    return [seg for seg in _SENTENCE_SPLIT.split(_mask_teardown(text)) if raw in seg]


# 拆解「來源層級」那一列宣稱的層級。第一層最強，所以宣稱第一層最需要背書。
_TIER_CLAIMS = (
    (1, ("第一層", "first-tier", "tier 1")),
    (2, ("第二層", "second-tier", "tier 2")),
)


def _tier_claim_findings(text: str, records: list[dict]) -> list[Finding]:
    """拆解宣稱「有第一層來源」時，要真的有一筆該層級、status=OK 的紀錄綁在這篇上。

    **為什麼這一關在這支而不在 `validate_post`**：這支讀得到 `data/evidence/`，
    那支是離線純文字守門。分工不變。

    **為什麼要這一關**：`SKILL.md:158` 寫著「別靠拆解充數」，而那是一句叮嚀——實測
    拆解寫「來源層級：我說是第一層就是第一層」，validate 與 check-post 都 exit 0。
    宣稱層級是**免費的**，而層級正是這整套護欄唯一真正管用的那一關
    （`cross_check_post` 的 docstring 自己寫著「層級那一關才是重點，存在性不是」）。
    這一關把宣稱從免費變成要付一筆紀錄。

    ⚠️ **嚴重度是 WARN 不是 FATAL，而且這是改過的**。第一版寫 FATAL，當場擋下今天
    最誠實的那一份草稿——它的拆解寫「風險因子原文為第一層**但擷取工具遭拒、無留存快照**」，
    也就是主動揭露沒有背書。**誠實揭露與心存僥倖在文字上分不開**（兩者都含「第一層」
    且都沒有紀錄），用 FATAL 等於懲罰我們想要的那個行為。
    ⚠️ 刻意**不**靠認「無留存快照」這類字眼來放行：那會變成「說對咒語就過」，
    而措辭是自由文字——那正是這一輪一直在抓的那種繞過方式。分不開就交人判。

    ⚠️ **只驗「說有而其實沒有」這一個方向**。反方向（有第一層紀錄而拆解謙虛地少報）
    不驗——那要讀語意，而且少報不會讓讀者高估證據。
    ⚠️ **也不驗「這一篇的每個數字都追到第一層」**，那是 NUM_UNBOUND 與逐筆綁定的事。
    """
    block = teardown_text(text)
    if not block:
        return []
    scan = scan_bindings(text)
    bound_ids = {b.record_id for b in scan.bindings}
    tiers = {
        int(r.get("source_tier") or 0)
        for r in records
        if str(r.get("content_sha256", ""))[:16] in bound_ids and r.get("status") == "OK"
    }
    out: list[Finding] = []
    for tier, aliases in _TIER_CLAIMS:
        if has_any(block, aliases) and not any(t and t <= tier for t in tiers):
            names = "／".join(aliases)
            out.append(
                Finding("WARN", "TIER_CLAIM_UNBACKED",
                        f"素材拆解提到{names}來源，但這篇沒有任何一筆該層級、status=OK "
                        f"且已綁定的證據紀錄。兩種情況都長這樣，請人分："
                        f"(a) 拆解已明講那一層抓不到、沒有快照——那是**正確**的寫法，本條略過；"
                        f"(b) 宣稱了而其實沒有——那要補紀錄或把層級改掉")
            )
    return out


def cross_check_post(text: str, records: list[dict], *, evidence_dir: str = "") -> list[Finding]:
    """貼文／報告裡每個 `[evidence:<id>]` 綁定的**紀錄層**查核。

    語法層（哪個數字綁了哪個 id）由 `validate_post.py` 判，這裡只問紀錄的四件事：
    紀錄在不在、status 是不是 OK、那個數字有沒有真的出現在抓回來的內容裡、
    層級夠不夠讓它被寫成本文的事實。

    **擋不住什麼**（要跟著這支一起被讀，否則綠燈會被誤讀）：
      - 只能證明「某個抓回來的快照裡有一句含這個數字」。不能證明數字為真、脈絡對、
        因果成立——找一個複述該數字的第三層頁面就能產生一筆 status=OK 的紀錄，
        所以**層級那一關才是重點，存在性不是**。
      - 仍然依賴有人跑它：貼文不進版控所以沒有 pre-commit，CI 也看不到。
    """
    scan = scan_bindings(text)
    findings = _tier_claim_findings(text, records)
    by_id: dict[str, dict] = {}
    for record in records:
        rid = str(record.get("content_sha256", ""))[:16]
        if rid and (rid not in by_id or record.get("status") == "OK"):
            by_id[rid] = record

    for binding in scan.bindings:
        record = by_id.get(binding.record_id)
        if record is None:
            where = f"（找過 {evidence_dir}）" if evidence_dir else ""
            findings.append(
                Finding("FATAL", "NO_EVIDENCE",
                        f"{binding.raw} 綁的 {binding.record_id} 沒有對應證據紀錄{where}"
                        "——先跑 fetch_evidence.py 取得紀錄，或把數字改成定性描述")
            )
            continue
        if record.get("status") != "OK":
            findings.append(
                Finding("FATAL", "EVIDENCE_NOT_OK",
                        f"{binding.raw} 綁的紀錄狀態為 {record.get('status')}"
                        f"（{record.get('failure', '')}）——擷取失敗不是資料，不得寫死")
            )
            continue
        if binding.field and binding.field not in _field_names(record):
            findings.append(
                Finding("FATAL", "FIELD_NOT_IN_EVIDENCE",
                        f"{binding.raw} 綁的是紀錄 {binding.record_id} 的欄位 "
                        f"{binding.field!r}，但那筆紀錄沒有這個欄位"
                        f"（有的是：{'、'.join(sorted(_field_names(record))) or '無'}）")
            )
            continue
        if not _contains_number(_evidence_haystack(record, binding.field), binding.value):
            if any(scale in binding.value for scale in _CJK_SCALE):
                findings.append(
                    Finding("WARN", "VALUE_NOT_IN_EVIDENCE",
                            f"{binding.raw} 在紀錄 {binding.record_id} 裡找不到同樣的數字，"
                            "但它帶中文倍量詞——可能只是單位換算，請人工確認換算與基準")
                )
            else:
                findings.append(
                    Finding("FATAL", "VALUE_NOT_IN_EVIDENCE",
                            f"{binding.raw} 沒有出現在紀錄 {binding.record_id} 的引文或欄位裡"
                            "——綁錯來源，或這個數字其實是自己算的（那要標明推導，不是綁成引用）")
                )
        tier = record.get("source_tier")
        if isinstance(tier, int) and tier >= 2:
            sentences = _sentences_of(text, binding.raw)
            bare = [seg for seg in sentences if not has_any(seg, _ATTRIBUTION)]
            if not sentences:
                findings.append(
                    Finding("WARN", "TIER_NOT_FIRST",
                            f"{binding.raw} 綁的是第 {tier} 層來源，但定位不到它在本文的句子，"
                            "無法判斷是寫死還是轉述——請人工確認")
                )
            elif bare:
                findings.append(
                    Finding("FATAL", "TIER_NOT_FIRST",
                            f"{binding.raw} 綁的是第 {tier} 層來源，卻有 {len(bare)} 句把它寫成本文的事實"
                            "——第二、三層一律轉述處理，或補第一手來源")
                )
            else:
                findings.append(
                    Finding("WARN", "TIER_NOT_FIRST",
                            f"{binding.raw} 綁的是第 {tier} 層來源，出現的句子都有轉述語——"
                            "請確認轉述對象具名（「某報導指出」要指得出是誰）")
                )
    if scan.unbound:
        shown = "、".join(scan.unbound[:5]) + (" 等" if len(scan.unbound) > 5 else "")
        findings.append(
            Finding("WARN", "NO_BINDING", f"這些數字沒有綁任何證據紀錄：{shown}")
        )
    # 弱形態只報一行總數，不逐筆報。逐筆 INFO 在長報告裡會蓋掉真正的 FATAL，
    # 而「摩擦過大會逼人省略參數」是這個介面已知的失敗方式。
    weak = [b for b in scan.bindings if not b.field]
    if weak:
        findings.append(
            Finding("WARN", "BINDING_NO_FIELD",
                    f"{len(weak)} 個綁定沒帶欄位名（寫成 `[evidence:<id>#欄位名]` 才是強形態）"
                    "——弱形態只擋得住「這個數字不在這份來源裡」，擋不住「同一個數字、不同對象」")
        )
    return findings


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _report(findings: list[Finding]) -> int:
    if not findings:
        print("OK：未發現問題。")
        return 0
    for finding in sorted(findings, key=lambda f: SEVERITY_ORDER[f.severity]):
        print(f"{finding.severity}\t{finding.code}\t{finding.message}")
    return 1 if any(f.severity == "FATAL" for f in findings) else 0


def _load_records(evidence_dir: str) -> list[dict]:
    records: list[dict] = []
    if not os.path.isdir(evidence_dir):
        return records
    for name in sorted(os.listdir(evidence_dir)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(evidence_dir, name), encoding="utf-8") as fh:
                records.append(json.load(fh))
        except (OSError, json.JSONDecodeError):
            continue
    return records


def run_profile(name: str, args) -> tuple[dict, list[Finding]]:
    """跑單一 profile，回傳 (紀錄, findings)。供 CLI 單跑與 --all-profiles 共用。"""
    config = load_source_profile(name) or {}
    fetched = fetch(config.get("url", ""))
    record, findings = build_record(
        fetched,
        source_id=name,
        registry=load_tier_registry(),
        profile=config.get("network_profile"),
        extract=config.get("extract"),
        quotes=config.get("claims"),
        compare_key=config.get("compare_key"),
    )
    save_record(record, fetched.body, evidence_dir=args.out, snapshot_dir=args.snapshot_dir)
    return record, findings


def _run_all_profiles(args) -> int:
    """依序跑完所有非範例 profile，印一行一則的摘要。

    刻意不因單一來源失敗就中止：一次跑完才看得出「哪些拿得到、哪些拿不到」，
    而那份清單本身就是要寫進貼文的來源分級資訊。
    """
    names = [n for n in list_source_profiles() if not (load_source_profile(n) or {}).get("example")]
    if not names:
        print("沒有可跑的 profile。")
        return 0
    failed = 0
    print(f"{'profile':<20} {'層級':<4} {'狀態':<14} {'bytes':>8}  說明")
    for name in names:
        record, findings = run_profile(name, args)
        status = record.get("status", "?")
        detail = record.get("failure", "")
        warn_codes = [f.code for f in findings if f.severity == "WARN"]
        if not detail:
            fatal = [f for f in findings if f.severity == "FATAL"]
            if fatal:
                detail = fatal[0].code
            elif "NO_FIELDS_VERIFIED" in warn_codes:
                detail = "／".join(warn_codes)
                status = "OK（未查核）"
            else:
                detail = f"{len(record.get('fields', {}))} 個欄位"
                if warn_codes:
                    detail += "，" + "／".join(warn_codes)
        if not status.startswith("OK") or status == "OK（未查核）":
            failed += 1
        print(f"{name:<20} {record.get('source_tier', '?'):<4} {status:<14} "
              f"{record.get('byte_len', 0):>8}  {detail}")
    print(f"\n{len(names)} 個來源，{len(names) - failed} 個查核到內容，{failed} 個沒有。"
          f"\n「沒有」包含抓不到、以及抓到但沒有任何欄位或引文通過查核——兩者一律當查不到"
          f"處理：\n改定性描述，不得回頭用搜尋摘要寫死數字。")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="證據擷取與查核")
    parser.add_argument("url", nargs="?", help="要擷取的 URL")
    parser.add_argument("--source-id", default="", help="來源代號（預設取主機名）")
    parser.add_argument("--profile", metavar="NAME",
                        help="套用 sources.json 的 source_profiles 設定（url／抓取條件／欄位擷取／compare_key）")
    parser.add_argument("--list-profiles", action="store_true", help="列出可用的 profile 後結束")
    parser.add_argument("--list-companies", action="store_true",
                        help="列出公司登錄表（代號／名稱／鏈段）後結束")
    parser.add_argument("--all-profiles", action="store_true",
                        help="跑完所有 profile（略過 example=true 者）並列出摘要")
    parser.add_argument("--field", action="append", default=[], metavar="NAME=VALUE",
                        help="要記錄的結構化欄位，可重複")
    parser.add_argument("--quote", action="append", default=[], metavar="NAME=QUOTE",
                        help="欄位對應的原文引述，必須真的出現在內容中，可重複")
    parser.add_argument("--out", default=DEFAULT_EVIDENCE_DIR, help="證據紀錄輸出目錄")
    parser.add_argument("--snapshot-dir", default=DEFAULT_SNAPSHOT_DIR, help="原始快照目錄")
    parser.add_argument("--verify", metavar="RECORD", help="用快照重驗既有證據紀錄")
    parser.add_argument("--check-intel", metavar="ITEMS", help="檢查週報 items 的證據覆蓋率")
    parser.add_argument("--check-tier-drift", action="store_true",
                        help="檢查已存證據紀錄的層級與現行登錄表是否一致（離線；漂移須在 data/tier_drift_ack.json 登記）")
    parser.add_argument("--check-post", metavar="DRAFT",
                        help="檢查貼文／報告裡每個 [evidence:<id>] 綁定（紀錄在不在、status、數字是否真的在引文裡、層級夠不夠寫死）")
    args = parser.parse_args(argv)

    if args.verify:
        return _report(verify_record(args.verify))

    if args.check_intel:
        with open(args.check_intel, encoding="utf-8") as fh:
            items = json.load(fh)
        if not isinstance(items, list):
            return _report([Finding("FATAL", "BAD_INPUT", "items 檔須為 JSON array")])
        return _report(cross_check_intel(items, _load_records(args.out)))

    if args.check_tier_drift:
        return _report(tier_drift(
            _load_records(args.out), load_tier_registry(), acks=load_tier_acks()
        ))

    if args.check_post:
        with open(args.check_post, encoding="utf-8") as fh:
            draft = fh.read()
        return _report(cross_check_post(draft, _load_records(args.out), evidence_dir=args.out))

    if args.list_companies:
        companies = load_companies()
        if not companies:
            print("sources.json 沒有 companies 登錄表。")
            return 0
        for code, info in companies.items():
            segments = "、".join(info.get("segments", [])) or "（無對應鏈段）"
            print(f"{code}  {info.get('name', ''):<10} {info.get('market', ''):<6} {segments}")
            if info.get("segment_note"):
                print(f"        註：{info['segment_note']}")
        return 0

    if args.list_profiles:
        names = list_source_profiles()
        print("\n".join(names) if names else "sources.json 沒有 source_profiles。")
        return 0

    if args.all_profiles:
        return _run_all_profiles(args)

    profile_config: dict = {}
    if args.profile:
        loaded = load_source_profile(args.profile)
        if loaded is None:
            available = "、".join(list_source_profiles()) or "（無）"
            parser.error(f"找不到 profile {args.profile!r}；可用：{available}")
        profile_config = loaded

    target_url = args.url or profile_config.get("url", "")
    if not target_url:
        parser.error("需要 URL（或用 --profile 帶入），或改用 --verify / --check-intel / --check-post")

    def _pairs(raw: list[str], flag: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for entry in raw:
            name, sep, value = entry.partition("=")
            if not sep:
                parser.error(f"{flag} 需為 NAME=VALUE 格式，實得 {entry!r}")
            out[name.strip()] = value
        return out

    fetched = fetch(target_url)
    source_id = (
        args.source_id
        or args.profile
        or (urllib.parse.urlsplit(target_url).hostname or "unknown")
    )
    record, findings = build_record(
        fetched,
        source_id=source_id,
        registry=load_tier_registry(),
        fields=_pairs(args.field, "--field"),
        quotes=_pairs(args.quote, "--quote"),
        profile=profile_config.get("network_profile"),
        extract=profile_config.get("extract"),
        compare_key=profile_config.get("compare_key"),
    )
    save_record(record, fetched.body, evidence_dir=args.out, snapshot_dir=args.snapshot_dir)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return _report(findings)


if __name__ == "__main__":
    sys.exit(main())
