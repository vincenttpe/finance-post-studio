#!/usr/bin/env python3
"""追問 backlog 觸發比對：抓當日新聞標題，命中待展開題的 trigger_keywords 即提示。

「邊界收斂三路徑」的第二條（訊號觸發）之自動化——待展開的追問不主動花預算全展開，
而是掛關鍵字被動監測；訊號出現才升優先。backlog 檔：data/probe_backlog.jsonl，
欄位：id / question / company / origin_report / source_path / priority / status
（pending｜expanded｜retired）/ trigger_keywords / created（＋retired 時記 reason）。

用法：
    python3 check_probes.py                # 抓新聞（fetch_trends news 來源）比對 pending 題
    python3 check_probes.py --titles-file titles.txt   # 離線：一行一標題（測試/自備清單）
回傳碼：0=無觸發；2=有觸發（供腳本化串接，不是錯誤）；3=未取得任何標題
（政策擋住或來源回空）——此時「無觸發」不成立，不可當成掃過了。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _SCRIPT_DIR)

DEFAULT_BACKLOG = os.path.join(os.path.dirname(_SCRIPT_DIR), "data", "probe_backlog.jsonl")


def load_backlog(path: str = DEFAULT_BACKLOG) -> list[dict]:
    """讀 backlog JSONL；缺檔回空清單（尚未建立 backlog 不是錯誤）。"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(ln) for ln in fh if ln.strip()]


def match_probes(probes: list[dict], titles: list[str]) -> list[tuple[dict, list[str]]]:
    """回傳 [(pending 題, 命中標題清單)]；關鍵字比對不分大小寫。"""
    hits: list[tuple[dict, list[str]]] = []
    for probe in probes:
        if probe.get("status") != "pending":
            continue
        keywords = [k.casefold() for k in probe.get("trigger_keywords", []) if k]
        if not keywords:
            continue
        matched = [t for t in titles if any(k in t.casefold() for k in keywords)]
        if matched:
            hits.append((probe, matched))
    return hits


def _fetch_titles(timeout: float) -> list[str]:
    from fetch_trends import fetch_all_news

    return [t.title for t in fetch_all_news(timeout)]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="追問 backlog 觸發比對。")
    parser.add_argument("--backlog", default=DEFAULT_BACKLOG, help="backlog JSONL 路徑")
    parser.add_argument("--titles-file", help="離線模式：一行一標題的檔案（略過抓取）")
    parser.add_argument("--timeout", type=float, default=12.0, help="抓取逾時秒數")
    args = parser.parse_args(argv)

    probes = load_backlog(args.backlog)
    pending = [p for p in probes if p.get("status") == "pending"]
    if not pending:
        print("backlog 無 pending 追問。", file=sys.stderr)
        return 0

    if args.titles_file:
        with open(args.titles_file, encoding="utf-8") as fh:
            titles = [ln.strip() for ln in fh if ln.strip()]
    else:
        titles = _fetch_titles(args.timeout)

    # 抓不到標題時「無觸發」是假的安心：沒掃到不等於沒訊號。政策擋住與今天沒新聞
    # 是兩件事，回傳碼也分開（3 vs 0），別讓 backlog 監測靜靜地空轉。
    if not titles:
        from fetch_trends import BLOCKED_HOSTS

        if BLOCKED_HOSTS:
            hosts = "、".join(sorted(BLOCKED_HOSTS))
            print(
                f"未取得任何標題：出口網路政策拒絕了全部來源（{hosts}）。"
                "本次未做觸發比對——這不是「無觸發」。"
                "請放寬環境網路政策，或改用 --titles-file 提供標題清單。",
                file=sys.stderr,
            )
            return 3
        print(
            "未取得任何標題（來源可達但回空）。本次未做觸發比對，不等於無觸發。",
            file=sys.stderr,
        )
        return 3

    hits = match_probes(pending, titles)
    print(f"pending {len(pending)} 題 × 標題 {len(titles)} 則", file=sys.stderr)
    if not hits:
        print("無觸發。", file=sys.stderr)
        return 0
    for probe, matched in hits:
        print(f"\n[觸發] 追問 {probe['id']}：{probe['question']}", file=sys.stderr)
        for t in matched[:5]:
            print(f"  · {t}", file=sys.stderr)
    print(f"\n共 {len(hits)} 題觸發——建議優先展開上列追問。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
