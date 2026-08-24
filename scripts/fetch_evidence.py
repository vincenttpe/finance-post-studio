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
    python3 fetch_evidence.py --verify data/evidence/<id>.json    # 用快照重驗雜湊與引文
    python3 fetch_evidence.py --check-intel items.json            # 週報 items 的證據覆蓋率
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
from dataclasses import dataclass, field
from datetime import datetime, timezone

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DIR = os.path.dirname(_SCRIPT_DIR)
SOURCES_FILE = os.path.join(_SCRIPT_DIR, "sources.json")
DEFAULT_EVIDENCE_DIR = os.path.join(_REPO_DIR, "data", "evidence")
DEFAULT_SNAPSHOT_DIR = os.path.join(_REPO_DIR, "data", "snapshots")

USER_AGENT = "finance-post-studio/1.0 (personal content research tool)"
TIMEOUT_SECONDS = 25
# 短於此長度的 HTML 幾乎都是錯誤頁或挑戰頁，不是內容頁。
MIN_BODY_BYTES = 512

SEVERITY_ORDER = {"FATAL": 0, "WARN": 1, "INFO": 2}

# 未登錄網域的層級。取最不利假設：當第三層（只能當情緒樣本，不能寫死數字）。
DEFAULT_TIER = 3

# 登錄表 fallback。正式定義在 sources.json 的 source_tiers；此處確保腳本永遠跑得起來。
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
_CHALLENGE_MARKERS = (
    "captcha",
    "are you a robot",
    "verify you are human",
    "enable javascript and cookies",
    "cf-browser-verification",
    "access denied",
)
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


def derive_tier(url: str, registry: dict[str, int]) -> tuple[int, str]:
    """由網域推導來源層級，回傳 (層級, 判定理由)。

    比對主機名與其各級父網域，取最長（最精確）的登錄項；未登錄降為第三層。
    """
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host:
        return DEFAULT_TIER, "無法解析主機名，依最不利假設列第三層"
    labels = host.split(".")
    for i in range(len(labels) - 1):
        candidate = ".".join(labels[i:])
        if candidate in registry:
            return registry[candidate], f"網域 {candidate} 登錄為第 {registry[candidate]} 層"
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
        fetched.findings.append(
            Finding("FATAL", fetched.failure or "HTTP_ERROR", f"{url} 回應 HTTP {exc.code}")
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

def verify_quote(body: bytes, quote: str, content_type: str = "") -> bool:
    """引文是否真的出現在內文中（空白正規化後逐字比對）。"""
    needle = _WS.sub(" ", quote).strip()
    return bool(needle) and needle in _text_of(body, content_type)


def build_record(
    fetched: Fetched,
    *,
    source_id: str,
    registry: dict[str, int],
    fields: dict[str, str] | None = None,
    quotes: dict[str, str] | None = None,
    retrieved_at: str | None = None,
) -> tuple[dict, list[Finding]]:
    """組出證據紀錄。擷取失敗時回傳只有失敗資訊的紀錄（不含 fields/evidence）。"""
    findings = list(fetched.findings)
    tier, reason = derive_tier(fetched.final_url or fetched.url, registry)
    stamp = retrieved_at or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    record = {
        "source": source_id,
        "retrieved_at": stamp,
        "url": fetched.url,
        "final_url": fetched.final_url,
        "http_status": fetched.status,
        "source_tier": tier,
        "tier_reason": reason,
        "content_sha256": hashlib.sha256(fetched.body).hexdigest(),
        "byte_len": len(fetched.body),
    }
    if fetched.failure:
        record["status"] = "FETCH_FAILED"
        record["failure"] = fetched.failure
        return record, findings

    record["status"] = "OK"
    evidence: list[dict] = []
    for name, quote in (quotes or {}).items():
        if verify_quote(fetched.body, quote, fetched.content_type):
            evidence.append({"field": name, "quote": quote})
        else:
            findings.append(
                Finding("FATAL", "QUOTE_NOT_FOUND", f"欄位 {name} 的引文未出現在擷取內容中：{quote!r}")
            )
    if findings and any(f.severity == "FATAL" for f in findings):
        record["status"] = "UNVERIFIED"
        return record, findings

    record["fields"] = dict(fields or {})
    record["evidence"] = evidence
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
    for item in record.get("evidence", []):
        if not verify_quote(body, item.get("quote", "")):
            findings.append(
                Finding("FATAL", "QUOTE_NOT_FOUND", f"欄位 {item.get('field')} 的引文已無法在快照中找到")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="證據擷取與查核")
    parser.add_argument("url", nargs="?", help="要擷取的 URL")
    parser.add_argument("--source-id", default="", help="來源代號（預設取主機名）")
    parser.add_argument("--field", action="append", default=[], metavar="NAME=VALUE",
                        help="要記錄的結構化欄位，可重複")
    parser.add_argument("--quote", action="append", default=[], metavar="NAME=QUOTE",
                        help="欄位對應的原文引述，必須真的出現在內容中，可重複")
    parser.add_argument("--out", default=DEFAULT_EVIDENCE_DIR, help="證據紀錄輸出目錄")
    parser.add_argument("--snapshot-dir", default=DEFAULT_SNAPSHOT_DIR, help="原始快照目錄")
    parser.add_argument("--verify", metavar="RECORD", help="用快照重驗既有證據紀錄")
    parser.add_argument("--check-intel", metavar="ITEMS", help="檢查週報 items 的證據覆蓋率")
    args = parser.parse_args(argv)

    if args.verify:
        return _report(verify_record(args.verify))

    if args.check_intel:
        with open(args.check_intel, encoding="utf-8") as fh:
            items = json.load(fh)
        if not isinstance(items, list):
            return _report([Finding("FATAL", "BAD_INPUT", "items 檔須為 JSON array")])
        return _report(cross_check_intel(items, _load_records(args.out)))

    if not args.url:
        parser.error("需要 URL，或改用 --verify / --check-intel")

    def _pairs(raw: list[str], flag: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for entry in raw:
            name, sep, value = entry.partition("=")
            if not sep:
                parser.error(f"{flag} 需為 NAME=VALUE 格式，實得 {entry!r}")
            out[name.strip()] = value
        return out

    fetched = fetch(args.url)
    source_id = args.source_id or (urllib.parse.urlsplit(args.url).hostname or "unknown")
    record, findings = build_record(
        fetched,
        source_id=source_id,
        registry=load_tier_registry(),
        fields=_pairs(args.field, "--field"),
        quotes=_pairs(args.quote, "--quote"),
    )
    save_record(record, fetched.body, evidence_dir=args.out, snapshot_dir=args.snapshot_dir)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return _report(findings)


if __name__ == "__main__":
    sys.exit(main())
