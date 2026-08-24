#!/usr/bin/env python3
"""週報封存的 pre-commit 守門（把既有驗證接到真正會擋下手的那一刻）。

`validate_intel.py` 與 `fetch_evidence.py` 只有被呼叫時才生效，靠的是流程自覺。
本腳本把它們接到 commit 這個動作上：只要這次 commit 動到 `data/intel_log.jsonl`，
**新增的每一行**都必須同時通過 schema 守門與證據守門，否則擋下。

檢查項（任一 FATAL 即擋）：
  1. 新增行本身是合法 JSON，且過 `validate_intel` 的 schema/enum 守門。
  2. 每則在 `data/evidence/` 有 status=OK 的證據紀錄，且宣告的 source_tier
     與網域登錄表推導一致（`fetch_evidence.cross_check_intel`）。
  3. 測試全綠——守門本身壞掉時不該還放行。

只驗**新增行**，不重驗整個檔案庫：歷史行是既成事實，讓舊資料擋住新 commit
只會逼人用 --no-verify 繞過，反而把守門整個廢掉。

用法：
    python3 pre_commit_gate.py            # 驗這次 staged 的內容
    python3 pre_commit_gate.py --install  # 安裝成 .git/hooks/pre-commit
回傳碼：有任一 FATAL → 1；否則 0。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DIR = os.path.dirname(_SCRIPT_DIR)
sys.path.insert(0, _SCRIPT_DIR)

from fetch_evidence import Finding, cross_check_intel, _load_records  # noqa: E402
from validate_intel import analyze_items, load_taxonomy  # noqa: E402

INTEL_LOG = os.path.join("data", "intel_log.jsonl")
EVIDENCE_DIR = os.path.join(_REPO_DIR, "data", "evidence")

_HOOK = """#!/bin/sh
# finance-post-studio 週報守門。繞過請用 git commit --no-verify（並自己負責）。
exec python3 "$(git rev-parse --show-toplevel)/scripts/pre_commit_gate.py"
"""


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=_REPO_DIR, capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else ""


def staged_files() -> list[str]:
    return [line for line in _git("diff", "--cached", "--name-only").splitlines() if line]


def _added_from_diff(diff: str) -> list[str]:
    """從 unified diff 取出新增行，濾掉 +++ 標頭。純函式，便於測試。"""
    return [
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


def added_lines(path: str) -> list[str]:
    """取這次 staged 對某檔案新增的行（不含 diff 標頭與刪除行）。"""
    return _added_from_diff(_git("diff", "--cached", "-U0", "--", path))


def parse_added_items(lines: list[str]) -> tuple[list[dict], list[Finding]]:
    """把新增的 JSONL 行解析成 items；壞行即 FATAL，不靜默略過。"""
    items: list[dict] = []
    findings: list[Finding] = []
    for offset, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            findings.append(Finding("FATAL", "BAD_JSONL", f"新增第 {offset + 1} 行不是合法 JSON：{exc}"))
            continue
        if not isinstance(parsed, dict):
            findings.append(Finding("FATAL", "BAD_JSONL", f"新增第 {offset + 1} 行不是 JSON 物件"))
            continue
        items.append(parsed)
    return items, findings


def run_tests() -> list[Finding]:
    """守門本身壞掉時不該還放行。"""
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=_REPO_DIR, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        return [Finding("FATAL", "TESTS_FAILED", "測試未通過：" + " / ".join(tail))]
    return []


def gate(items: list[dict], *, evidence_dir: str = EVIDENCE_DIR) -> list[Finding]:
    """對新增的 items 跑 schema 與證據兩道守門。"""
    findings = list(analyze_items(items, load_taxonomy()))
    if any(f.severity == "FATAL" for f in findings):
        # schema 都沒過就別再談證據，錯誤訊息會互相淹沒。
        return findings
    findings.extend(cross_check_intel(items, _load_records(evidence_dir)))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="週報封存的 pre-commit 守門")
    parser.add_argument("--install", action="store_true", help="安裝成 .git/hooks/pre-commit")
    parser.add_argument("--skip-tests", action="store_true", help="略過測試（僅供除錯）")
    args = parser.parse_args(argv)

    if args.install:
        hook_path = os.path.join(_REPO_DIR, ".git", "hooks", "pre-commit")
        with open(hook_path, "w", encoding="utf-8") as fh:
            fh.write(_HOOK)
        os.chmod(hook_path, 0o755)
        print(f"已安裝 {hook_path}")
        return 0

    findings: list[Finding] = []
    if INTEL_LOG in staged_files():
        items, parse_findings = parse_added_items(added_lines(INTEL_LOG))
        findings.extend(parse_findings)
        if items:
            findings.extend(gate(items))
            print(f"守門：檢查 {INTEL_LOG} 新增的 {len(items)} 則。")
    if not args.skip_tests:
        findings.extend(run_tests())

    if not findings:
        print("OK：未發現問題。")
        return 0
    for finding in findings:
        print(f"{finding.severity}\t{finding.code}\t{finding.message}")
    if any(f.severity == "FATAL" for f in findings):
        print("\n擋下 commit。修正後重試，或 git commit --no-verify 自行負責。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
