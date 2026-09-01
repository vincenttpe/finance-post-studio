#!/usr/bin/env python3
"""證據比對狀態機（程式先判，模型只解釋差異是否有意義）。

`fetch_evidence.py` 負責取得與查核，本腳本負責「兩筆證據該不該被視為同一件事、
值有沒有變」。判定完全由規則決定，模型拿到的是已定案的狀態與差異清單，
不是兩份網頁讓它自己比。

六種狀態（判定順序即優先序，先命中先返回）：
  - `FETCH_FAILED`   任一方不是 status=OK。**不可視為值改變。**
  - `CONTEXT_CHANGED` 兩方 context_key 不同（region/locale/user_agent/authenticated
    任一不同）。地區定價、語言版本、A/B、登入狀態造成的差異不是資料衝突，不可相比。
  - `NEEDS_REVIEW`   compare_key 對不上（根本不是同一筆資料），或兩個第一層來源
    互相矛盾（A 對 A 不一致時保留雙方版本，不讓模型選邊）。
  - `MISMATCH`       同一筆資料、同一脈絡，關鍵欄位值不同。
  - `MATCH`          同一來源、同一脈絡、欄位級雜湊相同。
  - `CONFIRMED`      不同來源、同一筆資料，欄位值一致（交叉驗證通過）。

`confidence` 是**規則層的資料品質**，由來源層級與證據完整度算出，不是模型自評。

用法：
    python3 compare_evidence.py a.json b.json
    python3 compare_evidence.py a.json b.json --json
回傳碼：MISMATCH／NEEDS_REVIEW → 1（需要人覆核）；其餘 → 0。
FETCH_FAILED 與 CONTEXT_CHANGED 刻意不回 1：那是「無法確認」，不是「資訊已改變」，
把兩者混為一談會讓基礎設施故障變成假警報。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field

# 需要人覆核的狀態（也是唯一該通知的兩種，避免頁面雜訊變成告警）。
NOTIFY_STATES = ("MISMATCH", "NEEDS_REVIEW")
# 來源層級對應的規則層信心值。第一層可直接當事實，第三層只能轉述。
_TIER_CONFIDENCE = {1: 1.0, 2: 0.7, 3: 0.4}


@dataclass
class Decision:
    decision: str
    reason: str
    differences: list[dict] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "differences": self.differences,
            "evidence_ids": self.evidence_ids,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
        }


def _normalized(record: dict, name: str) -> str:
    value = (record.get("fields") or {}).get(name)
    if isinstance(value, dict):
        return str(value.get("value_normalized", ""))
    return "" if value is None else str(value)


def _evidence_ids(record: dict) -> list[str]:
    digest = str(record.get("content_sha256", ""))[:16]
    return [f"{digest}:{item.get('field', '')}" for item in record.get("evidence", [])]


def _confidence(a: dict, b: dict) -> float:
    """規則層信心：取兩方層級較低者的基準，證據不全再打折。"""
    base = min(
        _TIER_CONFIDENCE.get(a.get("source_tier", 3), 0.4),
        _TIER_CONFIDENCE.get(b.get("source_tier", 3), 0.4),
    )
    if not a.get("evidence") or not b.get("evidence"):
        base *= 0.5
    return base


def compare(a: dict, b: dict) -> Decision:
    """比對兩筆證據紀錄，回傳定案狀態。判定順序即優先序。"""
    ids = _evidence_ids(a) + _evidence_ids(b)
    confidence = _confidence(a, b)

    for record, label in ((a, "a"), (b, "b")):
        if record.get("status") != "OK":
            return Decision(
                "FETCH_FAILED",
                f"{label} 的狀態為 {record.get('status')}（{record.get('failure', '')}），"
                "屬擷取失敗，不得視為值改變",
                evidence_ids=ids,
                confidence=0.0,
            )

    if a.get("context_key") != b.get("context_key"):
        return Decision(
            "CONTEXT_CHANGED",
            f"抓取條件不同（{a.get('network_profile', {}).get('profile_id')} vs "
            f"{b.get('network_profile', {}).get('profile_id')}），跨脈絡的值不可直接比較",
            evidence_ids=ids,
            confidence=0.0,
        )

    keys = list(a.get("compare_key") or b.get("compare_key") or [])
    key_diffs = [
        {"field": k, "a": _normalized(a, k), "b": _normalized(b, k)}
        for k in keys
        if _normalized(a, k) != _normalized(b, k)
    ]
    if key_diffs:
        return Decision(
            "NEEDS_REVIEW",
            "compare_key 對不上，兩筆不是同一筆資料",
            differences=key_diffs,
            evidence_ids=ids,
            confidence=confidence,
        )

    names = sorted(set(a.get("fields") or {}) | set(b.get("fields") or {}))
    diffs = [
        {"field": n, "a": _normalized(a, n), "b": _normalized(b, n)}
        for n in names
        if _normalized(a, n) != _normalized(b, n)
    ]

    if not diffs:
        if a.get("source") == b.get("source"):
            return Decision("MATCH", "同一來源、同一脈絡，欄位值未變",
                            evidence_ids=ids, confidence=confidence)
        return Decision("CONFIRMED", "不同來源在同一脈絡下給出一致的值，交叉驗證通過",
                        evidence_ids=ids, confidence=confidence)

    if a.get("source_tier") == 1 and b.get("source_tier") == 1:
        return Decision(
            "NEEDS_REVIEW",
            "兩個第一層來源互相矛盾，保留雙方版本，不由模型選邊",
            differences=diffs,
            evidence_ids=ids,
            confidence=confidence,
        )

    return Decision(
        "MISMATCH",
        "同一筆資料、同一脈絡下關鍵欄位值不同",
        differences=diffs,
        evidence_ids=ids,
        confidence=confidence,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="證據比對狀態機")
    parser.add_argument("record_a", help="第一筆證據紀錄 JSON")
    parser.add_argument("record_b", help="第二筆證據紀錄 JSON")
    parser.add_argument("--json", action="store_true", help="只輸出判定 JSON")
    args = parser.parse_args(argv)

    with open(args.record_a, encoding="utf-8") as fh:
        a = json.load(fh)
    with open(args.record_b, encoding="utf-8") as fh:
        b = json.load(fh)

    decision = compare(a, b)
    if args.json:
        print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"{decision.decision}\t{decision.reason}")
        for diff in decision.differences:
            print(f"  {diff['field']}: {diff['a']!r} vs {diff['b']!r}")
        print(f"  confidence={decision.confidence:.2f} evidence={len(decision.evidence_ids)}")
    return 1 if decision.decision in NOTIFY_STATES else 0


if __name__ == "__main__":
    sys.exit(main())
