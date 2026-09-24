#!/usr/bin/env python3
"""來源准入抽樣（把「登錄表說它是第一層」變成「我們真的抓得到它」）。

`sources.json` 的 `source_tiers` 是**按網域登錄**的：寫進去就給層級，而
「這個網域我們實際抓不抓得到、抽不抽得出文字」沒有任何紀錄。這不是假設——
`sec.gov` 一直登錄著第一層，而在 User-Agent 補上聯絡信箱之前它一律回 403，
**登錄表上看不出任何異狀**。登錄 ≠ 取得到，同「工具存在 ≠ 工具被跑」。

本腳本對登錄網域各抓一篇樣本，把結果落成 `data/source_health.jsonl`，
再由 `--report` / `--check` 離線讀它。**只列不判**：探不到不代表該降級
（可能是暫時性封鎖），探得到也不代表那個層級給對了——層級是人的判斷。

三個 probe_kind，強弱不同，一律記下來（不記的話「首頁答得出來」會被讀成
「文章抓得到」）：
  profile   `source_profiles` 裡真的在用的那個 URL（最忠實）
  evidence  既有證據紀錄裡屬於這個網域的 URL
  root      `https://<網域>/` ——**最弱**：首頁答得出來 ≠ 內容頁抓得到

⚠️ **健檢紀錄以 (網域, context_key) 為鍵**。context_key 由抓取條件算出，
User-Agent 是其中一項——換了身分，舊探測對新身分什麼都沒說（sec.gov 那件事
就是這個形狀：舊 UA 的 403 不是新 UA 的證據，反之亦然）。所以換 UA 之後
所有網域都會回到「沒探過」，那是對的，不是壞掉。

⚠️ **量的是「抓不抓得到、抽不抽得出文字」，不是「抽不抽得出我們要的欄位」。**
欄位級擷取要 `source_profiles` 有 extract 規則，59 個登錄網域裡只有 10 個有。

⚠️ **量到的是「這一台、這條網路、這個當下」**，所以 `--label` 是**必填且由人寫**
（同 BSG 的 `jev_reachability.py`）：雲端容器的 egress 政策擋掉的網域，在你自己的
機器上可能完全正常。**一條網路上的 `失敗` 不是另一條網路的證據**，所以棘輪只數
「有沒有任何一次探過」，不數「在你這條路上通不通」——後者會讓閘門依所在網路而變。

⚠️ **「探得到」只代表 HTTP 答得出來、且不是已知的失敗形態。** `text_len` 很小
（個位數、幾百字）代表實質內容不在靜態 HTML 裡，那跟抓不到沒有差別——本工具
**刻意不設字數門檻**（門檻是憑空發明的），把數字印出來讓人讀。

用法：
    python3 source_health.py --probe --label "台灣家用光纖"        # 探所有登錄網域（會連網）
    python3 source_health.py --probe sec.gov --label "雲端容器"    # 只探指定網域
    python3 source_health.py --report                # 離線：印現況表
    python3 source_health.py --check                 # 離線：棘輪（CI 用）
回傳碼：
    --probe   0=至少探到一個／3=一個都沒探到（**沒探到不是都沒問題**）
    --report  0
    --check   0=通過／1=棘輪被破
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from datetime import datetime, timezone

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DIR = os.path.dirname(_SCRIPT_DIR)
sys.path.insert(0, _SCRIPT_DIR)

# 抓取、失敗判定、層級推導、context_key 全部沿用 fetch_evidence 的實作。
# 兩邊各寫一份的話，「健檢說抓得到、取證說抓不到」這種不一致兩邊都印得出綠燈。
from fetch_evidence import (  # noqa: E402
    DEFAULT_PROFILE,
    _load_records,
    _text_of,
    build_context_key,
    derive_tier,
    fetch,
    list_source_profiles,
    load_source_profile,
    load_tier_registry,
    load_tier_suffixes,
    looks_like_js_shell,
)

HEALTH_FILE = os.path.join(_REPO_DIR, "data", "source_health.jsonl")

# 探測用的逾時比取證短：這裡要的是「答不答得出來」，不是「等它慢慢吐完」。
PROBE_TIMEOUT = 12

# 棘輪：第一層網域裡「在現行 context_key 下從來沒探過」的數量上限。
# **只准降不准升**——登錄一個新的第一層網域而沒探過它，就是把地基再次交給自覺。
# 2026-09-24 實測後設為當時的實際值；要降低就去探，不要改這個數字。
NEVER_PROBED_TIER1_MAX = 0



def _host_matches(host: str, domain: str) -> bool:
    """host 是不是 domain 本身或它的子網域（`asec.gov` 不算 `sec.gov`）。"""
    host, domain = host.lower(), domain.lower()
    return host == domain or host.endswith("." + domain)


def probe_targets(
    registry: dict[str, int],
    *,
    evidence_dir: str | None = None,
    sources_path: str | None = None,
) -> dict[str, tuple[str, str]]:
    """每個登錄網域挑一個探測 URL，回傳 {網域: (URL, probe_kind)}。

    優先序即可信度：profile（真的在用的 URL）→ evidence（抓過的 URL）→ root（首頁）。
    """
    by_domain: dict[str, tuple[str, str]] = {}

    names = list_source_profiles(sources_path) if sources_path else list_source_profiles()
    for name in names:
        config = (load_source_profile(name, sources_path) if sources_path
                  else load_source_profile(name)) or {}
        if config.get("example"):
            continue
        url = config.get("url", "")
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        for domain in registry:
            if host and _host_matches(host, domain) and domain not in by_domain:
                by_domain[domain] = (url, "profile")

    for record in _load_records(evidence_dir or os.path.join(_REPO_DIR, "data", "evidence")):
        url = record.get("url") or ""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        for domain in registry:
            if host and _host_matches(host, domain) and domain not in by_domain:
                by_domain[domain] = (url, "evidence")

    for domain in registry:
        by_domain.setdefault(domain, (f"https://{domain}/", "root"))
    return by_domain


def probe(domain: str, url: str, kind: str, tier: int, reason: str, label: str) -> dict:
    """探一個網域，回傳一行健檢紀錄。擷取失敗不拋例外——失敗本身就是要記的事實。

    `label` 是人寫的網路標籤，原樣存下不做解讀：同一個網域在不同網路上的結果
    可以完全相反，不標的話那兩筆會被當成同一件事的兩次觀察。
    """
    fetched = fetch(url, timeout=PROBE_TIMEOUT)
    text = _text_of(fetched.body, fetched.content_type) if fetched.body else ""
    return {
        "domain": domain,
        "network_label": label,
        "tier": tier,
        "tier_reason": reason,
        "probe_url": url,
        "probe_kind": kind,
        "final_url": fetched.final_url,
        "http_status": fetched.status,
        "failure": fetched.failure,
        "byte_len": len(fetched.body),
        "text_len": len(text),
        # 「抓到 200 但實質內容要前端渲染」用 fetch_evidence 自己的偵測器，不另寫一套。
        "js_shell": looks_like_js_shell(fetched.body, fetched.content_type) if fetched.body else False,
        "context_key": build_context_key(DEFAULT_PROFILE),
        "user_agent": DEFAULT_PROFILE["user_agent"],
        "probed_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }


def append_health(lines: list[dict], path: str = HEALTH_FILE) -> None:
    """附加寫入。**不覆蓋**——每次探測都是一筆獨立觀察，歷史要留著才看得出趨勢。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")


def load_health(path: str = HEALTH_FILE) -> list[dict]:
    """讀健檢檔；缺檔回空清單（還沒探過不是錯誤，但**也不是通過**）。"""
    if not os.path.exists(path):
        return []
    out: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("domain"):
                out.append(parsed)
    return out


def latest_by_domain(health: list[dict], context_key: str) -> dict[str, dict]:
    """取每個網域在**這個 context_key 下**最後一次探測。

    ⚠️ 不同 key 的探測不合併：換了 User-Agent 之後取回的可能是完全不同的東西，
    拿舊 key 的成功去蓋新 key 的未知，就是把「沒驗到」記成「驗過了」。
    """
    out: dict[str, dict] = {}
    for line in health:
        if line.get("context_key") != context_key:
            continue
        domain = str(line["domain"])
        current = out.get(domain)
        if current is None or str(line.get("probed_at", "")) >= str(current.get("probed_at", "")):
            out[domain] = line
    return out


def states(registry: dict[str, int], health: list[dict], context_key: str) -> dict[str, dict]:
    """每個登錄網域的三態：ok / failed / never。

    ⚠️ `never` **不是** `ok`：那是「沒探過」，要人讀，不可以算進「都沒問題」。
    """
    latest = latest_by_domain(health, context_key)
    out: dict[str, dict] = {}
    for domain, tier in sorted(registry.items()):
        line = latest.get(domain)
        if line is None:
            out[domain] = {"state": "never", "tier": tier}
            continue
        state = "failed" if line.get("failure") else "ok"
        out[domain] = {
            "state": state,
            "tier": tier,
            "failure": line.get("failure"),
            "network_label": line.get("network_label", ""),
            "js_shell": bool(line.get("js_shell")),
            "probe_kind": line.get("probe_kind"),
            "probe_url": line.get("probe_url"),
            "http_status": line.get("http_status"),
            "text_len": line.get("text_len"),
            "probed_at": line.get("probed_at"),
        }
    return out


def label_conflicts(health: list[dict], context_key: str) -> dict[str, dict[str, str]]:
    """同一個網域在不同網路標籤下結果相反的清單：{網域: {標籤: ok|failed}}。

    這是「一條網路上的失敗不是另一條網路的證據」的直接證物。只列不判——
    哪一條網路才算數是人的判斷（要看這份 repo 實際在哪裡跑取證）。
    """
    seen: dict[str, dict[str, str]] = {}
    for line in health:
        if line.get("context_key") != context_key:
            continue
        label = str(line.get("network_label", ""))
        outcome = "failed" if line.get("failure") else "ok"
        seen.setdefault(str(line["domain"]), {})[label] = outcome
    return {d: labels for d, labels in seen.items() if len(set(labels.values())) > 1}


def never_probed(state_map: dict[str, dict], tier: int | None = None) -> list[str]:
    """從來沒探過的網域（可限定層級）。"""
    return sorted(
        d for d, s in state_map.items()
        if s["state"] == "never" and (tier is None or s["tier"] == tier)
    )


def render(state_map: dict[str, dict], conflicts: dict[str, dict[str, str]] | None = None) -> str:
    """現況表。三態各自成段，`never` 排最後但**不省略**。"""
    buckets: dict[str, list[tuple[str, dict]]] = {"ok": [], "failed": [], "never": []}
    for domain, info in state_map.items():
        buckets[info["state"]].append((domain, info))

    lines = [
        "來源准入抽樣現況",
        "",
        f"登錄網域 {len(state_map)} 個："
        f"探得到 {len(buckets['ok'])}／探不到 {len(buckets['failed'])}／"
        f"沒探過 {len(buckets['never'])}",
        "⚠️ 「沒探過」不是「沒問題」，「探得到」也不代表那個層級給對了（層級是人的判斷）。",
        "⚠️ 每一列都標著是在哪一條網路上探的。雲端容器與家用網路擋掉的東西不一樣，"
        "**一條網路上的「探不到」不是另一條網路的證據**。",
        "",
    ]
    labels = {"ok": "探得到", "failed": "探不到", "never": "沒探過"}
    for key in ("failed", "ok", "never"):
        rows = sorted(buckets[key], key=lambda kv: (kv[1]["tier"], kv[0]))
        lines.append(f"## {labels[key]}（{len(rows)}）")
        if not rows:
            lines.append("（無）")
            lines.append("")
            continue
        for domain, info in rows:
            if key == "never":
                lines.append(f"  第{info['tier']}層  {domain}")
                continue
            detail = info.get("failure") or f"{info.get('text_len', 0)} 字"
            if info.get("js_shell"):
                detail += "（疑似 JS 殼）"
            lines.append(
                f"  第{info['tier']}層  {domain:<28} {info.get('probe_kind', ''):<9} "
                f"HTTP {info.get('http_status', '?'):<4} {detail:<22} "
                f"[{info.get('network_label', '')}]"
            )
        lines.append("")
    if conflicts:
        lines.append(f"## 不同網路上結果相反（{len(conflicts)}）")
        for domain, labels in sorted(conflicts.items()):
            shown = "、".join(f"{k or '（未標）'}＝{v}" for k, v in sorted(labels.items()))
            lines.append(f"  {domain:<28} {shown}")
        lines.append("")
    lines.append(
        "probe_kind：profile＝真的在用的 URL／evidence＝抓過的 URL／"
        "root＝首頁（**最弱**，首頁答得出來 ≠ 內容頁抓得到）"
    )
    lines.append(
        "⚠️ text_len 個位數或只有幾百字＝實質內容不在靜態 HTML 裡，那跟抓不到沒有差別；"
        "本工具刻意不設字數門檻，數字印出來讓人讀。"
    )
    return "\n".join(lines)


def check(state_map: dict[str, dict]) -> list[str]:
    """棘輪：第一層「沒探過」的數量不可以超過 NEVER_PROBED_TIER1_MAX。"""
    problems: list[str] = []
    gaps = never_probed(state_map, tier=1)
    if len(gaps) > NEVER_PROBED_TIER1_MAX:
        problems.append(
            f"第一層網域有 {len(gaps)} 個在現行 context_key 下從來沒探過"
            f"（上限 {NEVER_PROBED_TIER1_MAX}）：{'、'.join(gaps)}\n"
            f"    修法：跑 `python3 scripts/source_health.py --probe {gaps[0]}`，"
            f"或先別把它登錄成第一層。\n"
            f"    ⚠️ 探不到不算破棘輪（那是已知事實）；沒探過才算——"
            f"「不知道抓不抓得到」與「抓不到」不是同一件事。"
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="來源准入抽樣")
    parser.add_argument("--probe", nargs="*", metavar="DOMAIN",
                        help="探測（不給網域＝全部登錄網域）；會連網並附加寫入健檢檔")
    parser.add_argument("--label", default="", metavar="TEXT",
                        help="這條網路叫什麼（--probe 必填，由人寫；工具不自動偵測）")
    parser.add_argument("--report", action="store_true", help="離線：印現況表")
    parser.add_argument("--check", action="store_true", help="離線：跑棘輪（CI 用）")
    parser.add_argument("--health-file", default=HEALTH_FILE, help="健檢檔路徑")
    args = parser.parse_args(argv)

    registry = load_tier_registry()
    suffixes = load_tier_suffixes()
    context_key = build_context_key(DEFAULT_PROFILE)

    if args.probe is not None:
        if not args.label.strip():
            parser.error(
                "--probe 需要 --label：量到的是「這一台、這條網路、這個當下」，"
                "不標的話不同網路的結果會被當成同一件事的兩次觀察"
            )
        targets = probe_targets(registry)
        wanted = args.probe or sorted(targets)
        unknown = [d for d in wanted if d not in targets]
        if unknown:
            parser.error(f"未登錄的網域：{'、'.join(unknown)}")
        lines = []
        for domain in wanted:
            url, kind = targets[domain]
            tier, reason = derive_tier(url, registry, suffixes)
            line = probe(domain, url, kind, tier, reason, args.label.strip())
            lines.append(line)
            mark = line["failure"] or f"{line['text_len']} 字"
            print(f"{domain:<28} {kind:<9} HTTP {line['http_status']:<4} {mark}", flush=True)
        append_health(lines, args.health_file)
        probed = [x for x in lines if not x["failure"]]
        print(f"\n{len(lines)} 個探測，{len(probed)} 個取得內容。已附加到 {args.health_file}")
        if not lines:
            print("⚠️ 一個都沒探到——這不是「都沒問題」。")
            return 3
        return 0

    state_map = states(registry, load_health(args.health_file), context_key)

    if args.check:
        problems = check(state_map)
        if problems:
            for problem in problems:
                print(f"FAIL\t{problem}")
            return 1
        gaps = never_probed(state_map)
        print(
            f"OK：第一層網域全部探過。"
            f"（全體 {len(state_map)} 個網域中仍有 {len(gaps)} 個沒探過，"
            f"不在本棘輪範圍內）"
        )
        return 0

    print(render(state_map, label_conflicts(load_health(args.health_file), context_key)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
