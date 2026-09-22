#!/usr/bin/env python3
"""週報事件判讀 JSON 守門（schema/enum 用 code 強制，不靠 LLM 自覺）。

每一則入選週報的事件，LLM 先產出一筆結構化判讀 JSON（欄位定義見 REQUIRED_FIELDS），
本腳本驗證。欄位對應媒體人三問框架：facts=What's new? / so_what=So what? /
taiwan_segments+investment_angle+collaboration_angle=Implications。

  - FATAL（exit 1）：輸入非 JSON array、item 非物件、缺欄位、欄位型別錯誤、
    字串欄位為空、清單欄位為空或含空元素、來源層級不是 1/2/3、URL 非 http(s)、
    event_date 不是合法的 YYYY-MM-DD、enum 不在 taxonomy（taiwan_supply_chain.json）。
  - WARN（不擋）：investment_angle / collaboration_angle 出現疑似個股代號
    （台股四碼，排除 19xx/20xx 年份）——「只寫鏈段、不出個股」是產品紅線，
    但偵測是啟發式，需人判故不 FATAL；event_date 晚於今天（記的是事件發生日，
    未來日期通常是打錯或填了預定日程）。

欄位數以 REQUIRED_FIELDS 為唯一真相來源，勿在文件或訊息中寫死數字。

驗證通過後可用 --archive 追加到 JSONL 檔案庫（以 source_url 去重）。

用法：
    python3 validate_intel.py items.json                  # 驗證（JSON array）
    python3 validate_intel.py items.json --archive        # 驗證＋封存到預設檔案庫
    python3 validate_intel.py items.json --archive-path /path/to/log.jsonl
回傳碼：有任一 FATAL → 1；否則 0。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from dataclasses import dataclass

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TAXONOMY_FILE = os.path.join(_SCRIPT_DIR, "taiwan_supply_chain.json")
DEFAULT_ARCHIVE = os.path.join(os.path.dirname(_SCRIPT_DIR), "data", "intel_log.jsonl")

REQUIRED_FIELDS = (
    "title",
    "source_url",
    "source_tier",
    "event_date",
    "companies",
    "event_type",
    "regions",
    "industries",
    "taiwan_segments",
    "impact_direction",
    "facts",
    "so_what",
    "views",
    "investment_angle",
    "collaboration_angle",
    "next_signal",
)
_LIST_FIELDS = ("regions", "industries", "taiwan_segments")
# **可以是空陣列**的清單欄位。空陣列與沒有這個鍵不是同一件事：空＝查過而這則沒有公司
# 主體（總體數據、政策、產業統計），沒有鍵＝加欄位之前入庫的，沒有人查過。把兩者混成
# 同一個「沒有」，等於把「查證過的零」與「還沒查」印成同一格。
_OPEN_LIST_FIELDS = ("companies",)
_ANGLE_FIELDS = ("investment_angle", "collaboration_angle")
# 其餘必填欄位一律為非空字串；source_tier 另有 int 專檢、event_date 另有日期格式專檢。
# 由 REQUIRED_FIELDS 推導，新增欄位時不需要同步第二份清單。
_STR_FIELDS = tuple(
    f
    for f in REQUIRED_FIELDS
    if f not in _LIST_FIELDS + _OPEN_LIST_FIELDS and f != "source_tier"
)

# 日期只收 YYYY-MM-DD。**不可以只靠 date.fromisoformat**——Python 3.11 起它也吃
# `20260717` 與 `2026-W29-3`，那些格式進了檔案庫之後排序仍然會動，但人讀不出來是哪天。
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 台股四碼（排除 19xx/20xx 年份）。啟發式，僅 WARN。
_TW_TICKER = re.compile(r"(?<!\d)(?!19\d\d|20\d\d)\d{4}(?!\d)")

SEVERITY_ORDER = {"FATAL": 0, "WARN": 1}


def parse_event_date(value: object) -> datetime.date | None:
    """把 event_date 解析成 date；不是合法的 YYYY-MM-DD 就回 None。

    `position_table` 排時間軸用的是這一支，不另外寫一份——**兩份日期解析器遲早會對
    同一個字串給出不同答案**，而那時排序看起來仍然正常。
    """
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:  # 格式對但日子不存在（2026-02-30）
        return None


class ArchiveError(Exception):
    """檔案庫本身損壞，拒絕在其上追加。"""


@dataclass(frozen=True)
class Finding:
    severity: str  # FATAL / WARN
    code: str
    message: str


def load_taxonomy(path: str = TAXONOMY_FILE) -> dict:
    """載入 taxonomy 並攤平出 all_segments 供 enum 驗證。"""
    with open(path, encoding="utf-8") as fh:
        tax = json.load(fh)
    all_segments: set[str] = set()
    for chain in tax.get("industries", {}).values():
        all_segments.update(chain.get("segments", []))
    return {
        "industries": tax.get("industries", {}),
        "all_segments": all_segments,
        "event_types": set(tax.get("event_types", [])),
        "regions": set(tax.get("regions", [])),
        "impact_directions": set(tax.get("impact_directions", [])),
        "segment_roles": tax.get("segment_roles", {}),
        "segment_role_assignments": tax.get("segment_role_assignments", {}),
        "segment_role_axes": tax.get("segment_role_axes", []),
        "segment_role_assignment_basis": tax.get("segment_role_assignment_basis", {}),
    }


def validate_taxonomy(tax: dict) -> list[Finding]:
    """驗 taxonomy 自己——角色座標系的指派表與 segments 必須逐段對齊。

    為什麼要驗這個：角色指派是**人工判定**（空字串＝未指派），而漏列一段與未指派
    長得不一樣——未指派是「還沒人判」，漏列是「沒人知道它要判」。少一列不會讓任何
    現有檢查變紅，而缺的那一段會靜靜從定位總表上消失。
    """
    findings: list[Finding] = []
    roles = tax.get("segment_roles") or {}
    assignments = tax.get("segment_role_assignments")
    if not isinstance(roles, dict) or not roles:
        findings.append(Finding("FATAL", "BAD_TAXONOMY", "taxonomy 缺 segment_roles（角色詞彙表）"))
    if not isinstance(assignments, dict):
        findings.append(
            Finding("FATAL", "BAD_TAXONOMY", "taxonomy 缺 segment_role_assignments（逐鏈段指派表）")
        )
        return findings
    missing = sorted(tax["all_segments"] - set(assignments))
    if missing:
        findings.append(
            Finding("FATAL", "ROLE_TABLE_INCOMPLETE",
                    f"segment_role_assignments 漏列鏈段：{'、'.join(missing)}"
                    "——漏列與未指派不是同一件事")
        )
    unknown = sorted(set(assignments) - tax["all_segments"])
    if unknown:
        findings.append(
            Finding("FATAL", "ROLE_TABLE_UNKNOWN_SEGMENT",
                    f"segment_role_assignments 列了不存在的鏈段：{'、'.join(unknown)}")
        )
    basis = tax.get("segment_role_assignment_basis")
    if not isinstance(basis, dict):
        findings.append(
            Finding("FATAL", "BAD_TAXONOMY", "taxonomy 缺 segment_role_assignment_basis（逐格依據）")
        )
    elif set(basis) != set(assignments):
        findings.append(
            Finding("FATAL", "ROLE_BASIS_MISMATCH",
                    "segment_role_assignment_basis 的鍵必須與 segment_role_assignments 完全相同"
                    "——少一格就是有一個指派沒人知道憑什麼")
        )
    else:
        for segment, role in sorted(assignments.items()):
            if role and not str(basis.get(segment, "")).strip():
                findings.append(
                    Finding("FATAL", "ROLE_WITHOUT_BASIS",
                            f"{segment!r} 指派了角色卻沒有寫依據——填好的格子與算出來的格子長得一樣，"
                            "依據是唯一分得開的東西")
                )

    for segment, role in sorted(assignments.items()):
        if not isinstance(role, str):
            findings.append(
                Finding("FATAL", "BAD_ROLE",
                        f"segment_role_assignments[{segment!r}] 須為字串（未指派寫空字串）")
            )
        elif role and role not in roles:
            findings.append(
                Finding("FATAL", "BAD_ROLE",
                        f"segment_role_assignments[{segment!r}] 值 {role!r} 不在 segment_roles")
            )
    return findings


def _check_enums(idx: int, item: dict, tax: dict) -> list[Finding]:
    """enum 比對。呼叫端須先確保相關欄位型別正確（字串可雜湊），否則 set 比對會炸。"""
    findings: list[Finding] = []

    def bad(field: str, value: object, allowed: str) -> None:
        findings.append(
            Finding("FATAL", "BAD_ENUM", f"item[{idx}].{field} 值 {value!r} 不在 {allowed}")
        )

    if item["event_type"] not in tax["event_types"]:
        bad("event_type", item["event_type"], "taxonomy.event_types")
    for region in item["regions"]:
        if region not in tax["regions"]:
            bad("regions", region, "taxonomy.regions")
    for industry in item["industries"]:
        if industry not in tax["industries"]:
            bad("industries", industry, "taxonomy.industries")
    for seg in item["taiwan_segments"]:
        if seg not in tax["all_segments"]:
            bad("taiwan_segments", seg, "taxonomy segments")
    if item["impact_direction"] not in tax["impact_directions"]:
        bad("impact_direction", item["impact_direction"], "taxonomy.impact_directions")
    return findings


def _analyze_item(idx: int, item: object, tax: dict) -> list[Finding]:
    """驗證單一 item。型別閘先行，確保 enum 比對永遠拿到可雜湊的字串。"""
    if not isinstance(item, dict):
        return [
            Finding(
                "FATAL",
                "BAD_ITEM",
                f"item[{idx}] 須為 JSON 物件，實得 {type(item).__name__}",
            )
        ]

    missing = [f for f in REQUIRED_FIELDS if f not in item]
    if missing:
        # 欄位不齊就不再往下驗，避免後續檢查的 KeyError 噪音
        return [Finding("FATAL", "MISSING_FIELD", f"item[{idx}] 缺欄位：{', '.join(missing)}")]

    findings: list[Finding] = []
    typed = True  # 型別是否全數過關；未過關就不進 enum 比對

    for field in _STR_FIELDS:
        value = item[field]
        if not isinstance(value, str):
            findings.append(
                Finding(
                    "FATAL",
                    "BAD_TYPE",
                    f"item[{idx}].{field} 須為字串，實得 {type(value).__name__}",
                )
            )
            typed = False
        elif not value.strip():
            findings.append(Finding("FATAL", "EMPTY_STR", f"item[{idx}].{field} 不可為空字串"))
            typed = False

    for field in _LIST_FIELDS:
        value = item[field]
        if not isinstance(value, list) or not value:
            findings.append(Finding("FATAL", "EMPTY_LIST", f"item[{idx}].{field} 須為非空清單"))
            typed = False
        elif not all(isinstance(v, str) and v.strip() for v in value):
            findings.append(Finding("FATAL", "BAD_TYPE", f"item[{idx}].{field} 元素須為非空字串"))
            typed = False

    # 可空清單：空陣列合法（總體數據沒有公司主體），但元素仍須是非空字串。
    for field in _OPEN_LIST_FIELDS:
        value = item[field]
        if not isinstance(value, list):
            findings.append(
                Finding("FATAL", "BAD_TYPE",
                        f"item[{idx}].{field} 須為陣列（沒有公司主體就寫空陣列 []，"
                        "不要省略這個欄位——省略與空陣列不是同一件事）")
            )
            typed = False
        elif not all(isinstance(v, str) and v.strip() for v in value):
            findings.append(Finding("FATAL", "BAD_TYPE", f"item[{idx}].{field} 元素須為非空字串"))
            typed = False

    # 日期：格式與日曆都要對。錯的日期會排進時間軸，而排錯的時間軸看起來仍然是條時間軸。
    raw_date = item["event_date"]
    if isinstance(raw_date, str) and raw_date.strip():
        parsed = parse_event_date(raw_date)
        if parsed is None:
            findings.append(
                Finding("FATAL", "BAD_DATE",
                        f"item[{idx}].event_date 須為 YYYY-MM-DD 且是存在的日子，實得 {raw_date!r}")
            )
        elif parsed > datetime.date.today():
            findings.append(
                Finding("WARN", "FUTURE_DATE",
                        f"item[{idx}].event_date（{raw_date}）在今天之後——這個欄位記的是"
                        "**事件發生日**，未來日期通常是打錯或誤填了預定日程，請人判")
            )

    # bool 是 int 的子類，True in (1,2,3) 為真，須先排除
    tier = item["source_tier"]
    if isinstance(tier, bool) or not isinstance(tier, int) or tier not in (1, 2, 3):
        findings.append(Finding("FATAL", "BAD_TIER", f"item[{idx}].source_tier 須為 1/2/3（int）"))

    url = item["source_url"]
    if isinstance(url, str) and not url.startswith(("http://", "https://")):
        findings.append(Finding("FATAL", "BAD_URL", f"item[{idx}].source_url 須為 http(s) URL"))

    if typed:
        findings.extend(_check_enums(idx, item, tax))
        for field in _ANGLE_FIELDS:
            if _TW_TICKER.search(item[field]):
                findings.append(
                    Finding(
                        "WARN",
                        "TICKER_HINT",
                        f"item[{idx}].{field} 疑似出現個股代號——紅線是只寫鏈段不出個股，請人判",
                    )
                )
    return findings


def analyze_items(items: list, tax: dict) -> list[Finding]:
    findings: list[Finding] = []
    for idx, item in enumerate(items):
        findings.extend(_analyze_item(idx, item, tax))
    findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.code))
    return findings


def build_schema(tax: dict) -> dict:
    """輸出欄位契約與 taxonomy 允許值，供外部協作者產生合規 JSON。

    契約以 REQUIRED_FIELDS 與 taxonomy 檔案為唯一來源，不另行維護一份說明。
    """
    return {
        "required_fields": list(REQUIRED_FIELDS),
        "field_types": {
            **{f: "非空字串" for f in _STR_FIELDS},
            **{f: "非空字串陣列（至少一個元素）" for f in _LIST_FIELDS},
            **{
                f: "字串陣列，**可以是空陣列**；元素須為非空字串"
                for f in _OPEN_LIST_FIELDS
            },
            "source_tier": "int，須為 1 / 2 / 3（bool 不接受）",
            "event_date": "非空字串，YYYY-MM-DD（且須為存在的日子）",
        },
        "enums": {
            "event_type": sorted(tax["event_types"]),
            "regions": sorted(tax["regions"]),
            "industries": sorted(tax["industries"]),
            "taiwan_segments": sorted(tax["all_segments"]),
            "impact_direction": sorted(tax["impact_directions"]),
        },
        "notes": [
            "source_url 須為 http(s) 開頭的 URL",
            "event_date 記的是**事件發生日**，不是抓取日也不是入庫日；報告或公告類事件"
            "用它的發布日。晚於今天會 WARN（不擋），因為那通常是打錯或填了預定日程",
            "companies 是這則事件的公司主體。**沒有公司主體（總體數據、政策、產業統計）"
            "就寫空陣列 `[]`，不要省略欄位**——空陣列是「查過而沒有」，缺欄位是「沒人查過」，"
            "兩者在表上要分得開",
            "companies 刻意**沒有 enum**：公司集合是開放的，寫死一份清單只會讓新公司被擋在"
            "門外。代價是同一家公司的兩種寫法（大小寫、全半形、中英文名）會變成兩條公司線，"
            "由 position_table 的公司線一節把疑似同名的並排印出來，工具不判定它們是不是同一家",
            "investment_angle / collaboration_angle 出現台股四碼代號會產生 WARN"
            "（產品紅線：只寫鏈段、不出個股），不擋但需人判",
            "segment_roles 是鏈段角色座標系的詞彙；哪個鏈段是哪個角色寫在 taxonomy 的"
            "segment_role_assignments，屬人工判定，item 不帶這個欄位",
        ],
    }


def archive_items(items: list[dict], path: str) -> int:
    """把 items 追加到 JSONL 檔案庫，以 source_url 去重；回傳實際寫入筆數。

    檔案庫本身若有損壞行，raise ArchiveError——在壞掉的檔案庫上追加只會擴大損害。
    """
    seen: set[str] = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ArchiveError(f"{path} 第 {lineno} 行非合法 JSON：{exc.msg}") from exc
                if not isinstance(record, dict):
                    raise ArchiveError(f"{path} 第 {lineno} 行非 JSON 物件")
                seen.add(record.get("source_url", ""))

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    written = 0
    with open(path, "a", encoding="utf-8") as fh:
        for item in items:
            if item["source_url"] in seen:
                continue
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            seen.add(item["source_url"])
            written += 1
    return written


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=f"週報事件判讀 JSON 守門（必填 {len(REQUIRED_FIELDS)} 欄）。"
    )
    parser.add_argument("path", nargs="?", help="判讀 JSON 檔（array of items）")
    parser.add_argument(
        "--print-schema",
        action="store_true",
        help="輸出欄位契約與 taxonomy 允許值（JSON）後結束，供外部協作者對齊",
    )
    parser.add_argument("--archive", action="store_true", help="驗證通過後封存到預設 JSONL 檔案庫")
    parser.add_argument(
        "--archive-path", default=DEFAULT_ARCHIVE, help="檔案庫路徑（預設 data/intel_log.jsonl）"
    )
    args = parser.parse_args(argv)

    if args.print_schema:
        print(json.dumps(build_schema(load_taxonomy()), ensure_ascii=False, indent=2))
        return 0
    if not args.path:
        parser.error("需要判讀 JSON 檔路徑（或改用 --print-schema）")

    try:
        with open(args.path, encoding="utf-8") as fh:
            items = json.load(fh)
    except FileNotFoundError:
        print(f"[FATAL] BAD_INPUT: 找不到輸入檔：{args.path}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(
            f"[FATAL] BAD_INPUT: {args.path} 非合法 JSON"
            f"（第 {exc.lineno} 行第 {exc.colno} 欄）：{exc.msg}",
            file=sys.stderr,
        )
        return 1
    if not isinstance(items, list):
        print(
            f"[FATAL] BAD_INPUT: 輸入須為 JSON array，實得 {type(items).__name__}。",
            file=sys.stderr,
        )
        return 1

    tax = load_taxonomy()
    # taxonomy 自己先驗：enum 的來源壞了，逐筆比對出來的綠燈沒有意義
    findings = validate_taxonomy(tax) + analyze_items(items, tax)
    for f in findings:
        print(f"[{f.severity}] {f.code}: {f.message}", file=sys.stderr)

    fatal = [f for f in findings if f.severity == "FATAL"]
    if fatal:
        print(f"\n小結：FATAL={len(fatal)}，不可封存/出刊。", file=sys.stderr)
        return 1

    print(f"OK：{len(items)} 筆判讀通過 schema 守門。", file=sys.stderr)
    if args.archive or args.archive_path != DEFAULT_ARCHIVE:
        try:
            written = archive_items(items, args.archive_path)
        except ArchiveError as exc:
            print(f"[FATAL] BAD_ARCHIVE: {exc}", file=sys.stderr)
            return 1
        print(f"已封存 {written} 筆（去重後）→ {args.archive_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
