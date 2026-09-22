#!/usr/bin/env python3
"""鏈段定位總表（固定欄位卡，由資料產生而非每期手打）。

**為什麼是程式而不是每期手寫**：`post-formats.md` 的追蹤日誌體要求附一張「各線一句話
定位」快照表。手打的表第三期就會開始欄位漂移——某一期多一欄、某一期少列兩段，
而**並排比較的全部價值就在欄位一字不差地相同**（自外部市場報告蒸餾的同一條：
一份用同一組欄位並排十一個市場、另一份用三軸把企業分成四個梯隊）。
所以欄位固定在這支程式裡，每一段都出現，沒有事件的段也出現。

**哪些是算的、哪些是判的**：事件數、影響方向分布、最近一筆、下一個訊號都從
`data/intel_log.jsonl` 算；**角色一格都不是算出來的**——指派與逐格依據寫在
`scripts/taiwan_supply_chain.json` 的 `segment_role_assignments` 與
`segment_role_assignment_basis`（空字串＝未指派），由 `validate_intel.validate_taxonomy`
擋掉漏列、非法值，以及**有指派卻沒有依據**。這個 repo 裡沒有鏈段層級的量體與毛利率資料，
機器算就是憑空造數字；依據欄是「填好的格子」與「算出來的格子」唯一分得開的地方。
⚠️ 軸於 2026-09-22 由「規模 × 成長率」換成「量體 × 毛利率方向」，同日把機櫃與整機整合
併入伺服器 ODM——原委寫在 taxonomy 的註解與本表表尾。

**四個誠實缺口**（印在表尾，不只寫在這裡）：
  1. 事件 schema **沒有日期欄**，所以「最近一筆」＝入庫序最後一筆，不是時間最後一筆。
  2. 事件數 0 只代表這個檔案庫裡沒有，不代表那個鏈段沒事發生——入庫要有人跑
     `validate_intel.py --archive`。
  3. `post-formats.md` 定義的定位總表單位是**公司線**，而事件 schema 沒有公司欄，
     所以本表是**鏈段層級**。要做公司線版本得先加欄位，不是把鏈段表改個標題。
  4. 產能藍圖檔案（`data/capacity_ledger/`）是公司層級的，與鏈段的對應**沒有機械依據**，
     所以只列檔案、不猜對應。

用法：
    python3 position_table.py                # 印出表（不寫檔）
    python3 position_table.py --write        # 寫入 docs/POSITION_TABLE.md
    python3 position_table.py --check        # 比對檔案是否過期（過期 exit 1）
回傳碼：--check 不一致 → 1；其餘 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DIR = os.path.dirname(_SCRIPT_DIR)
DEFAULT_LOG = os.path.join(_REPO_DIR, "data", "intel_log.jsonl")
DEFAULT_LEDGER_DIR = os.path.join(_REPO_DIR, "data", "capacity_ledger")
DEFAULT_OUTPUT = os.path.join(_REPO_DIR, "docs", "POSITION_TABLE.md")

# 標題截短長度。截短是為了讓表讀得下去，**截點標 `…`**——沒有標記的截短會被讀成完整標題。
_TITLE_WIDTH = 30
_UNASSIGNED = "未指派"

try:
    from validate_intel import load_taxonomy
except ImportError:  # 允許從別的工作目錄呼叫
    sys.path.insert(0, _SCRIPT_DIR)
    from validate_intel import load_taxonomy


class LogError(Exception):
    """檔案庫損壞。在壞掉的檔案庫上算統計只會產生看起來正常的錯數字。"""


def load_events(path: str = DEFAULT_LOG) -> list[dict]:
    """讀 JSONL 檔案庫。壞行一律 raise——不可以跳過。

    跳過壞行的後果是「少算了幾筆」，而那和「本來就只有這幾筆」印出來一模一樣。
    """
    events: list[dict] = []
    if not os.path.exists(path):
        return events
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise LogError(f"{path} 第 {lineno} 行非合法 JSON：{exc.msg}") from exc
            if not isinstance(item, dict):
                raise LogError(f"{path} 第 {lineno} 行不是物件")
            events.append(item)
    return events


def _truncate(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= _TITLE_WIDTH else text[: _TITLE_WIDTH - 1] + "…"


def _cell(text: str) -> str:
    """表格欄位轉義：管線符號會把一格切成兩格，而切開後的表看起來仍然像表。"""
    return _truncate(text).replace("|", "\\|")


def ledger_files(ledger_dir: str = DEFAULT_LEDGER_DIR) -> list[tuple[str, str]]:
    """列出產能藍圖檔案與各自的第一個標題行（檔名, 標題）。"""
    out: list[tuple[str, str]] = []
    if not os.path.isdir(ledger_dir):
        return out
    for name in sorted(os.listdir(ledger_dir)):
        if not name.endswith(".md"):
            continue
        title = ""
        with open(os.path.join(ledger_dir, name), encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
        out.append((name, title))
    return out


def scan(
    events: list[dict] | None = None,
    tax: dict | None = None,
    ledger_dir: str = DEFAULT_LEDGER_DIR,
) -> dict:
    """把每個鏈段的機器訊號併成一張表的資料。**只併合、不判定。**

    另外算出 `orphans`：封存事件用到、而 taxonomy 裡已經不存在的鏈段名。
    **改名或併段會讓那些事件靜默掉出這張表**——表看起來仍然完整，只是少了幾筆，
    而少了幾筆與「本來就只有這幾筆」印出來一模一樣。2026-09-22 併段前先查過這一項。
    """
    events = load_events() if events is None else events
    tax = load_taxonomy() if tax is None else tax
    roles = tax["segment_roles"]
    assignments = tax["segment_role_assignments"]
    basis = tax.get("segment_role_assignment_basis") or {}

    rows: list[dict] = []
    for industry_key, chain in tax["industries"].items():
        for segment in chain.get("segments", []):
            hits = [e for e in events if segment in (e.get("taiwan_segments") or [])]
            directions: dict[str, int] = {}
            for event in hits:
                key = str(event.get("impact_direction", ""))
                directions[key] = directions.get(key, 0) + 1
            assigned = assignments.get(segment, "")
            rows.append({
                "industry": chain.get("label", industry_key),
                "segment": segment,
                "role": roles.get(assigned, {}).get("label", "") if assigned else "",
                "role_key": assigned,
                "basis": basis.get(segment, ""),
                "count": len(hits),
                "directions": directions,
                "latest": hits[-1] if hits else None,
            })
    known = {seg for chain in tax["industries"].values() for seg in chain.get("segments", [])}
    used: set[str] = set()
    for event in events:
        used |= {str(seg) for seg in (event.get("taiwan_segments") or [])}
    return {
        "rows": rows,
        "roles": roles,
        "axes": tax.get("segment_role_axes", []),
        "event_total": len(events),
        "ledger": ledger_files(ledger_dir),
        "orphans": sorted(used - known),
    }


def _directions_cell(directions: dict[str, int]) -> str:
    if not directions:
        return "—"
    ordered = sorted(directions.items(), key=lambda kv: (-kv[1], kv[0]))
    return "／".join(f"{name} {count}" for name, count in ordered)


def render(data: dict | None = None) -> str:
    """產生整份文件。**統計量一律現算**，字串常數裡不寫死任何數字。"""
    data = scan() if data is None else data
    rows = data["rows"]
    assigned = [r for r in rows if r["role_key"]]
    with_events = [r for r in rows if r["count"]]

    lines = [
        "# 鏈段定位總表（機器產生）",
        "",
        "> 由 `python3 scripts/position_table.py --write` 產生，`--check` 防過期（有測試在顧）。",
        "> **不要手改這個檔案**：欄位固定在程式裡，手改的那一列會在下次重新產生時消失。",
        "> 角色要改就改 `scripts/taiwan_supply_chain.json` 的 `segment_role_assignments` 與"
        "`segment_role_assignment_basis`（兩者要一起改，只改一邊會被閘門擋下來）。",
        "",
        "## 一、現況",
        "",
        f"- 鏈段共 {len(rows)} 段；**已指派角色 {len(assigned)} 段、未指派 {len(rows) - len(assigned)} 段**",
        f"- 檔案庫事件共 {data['event_total']} 筆；有事件的鏈段 {len(with_events)} 段、"
        f"無事件 {len(rows) - len(with_events)} 段",
        f"- 角色詞彙 {len(data['roles'])} 種；產能藍圖檔案 {len(data['ledger'])} 份",
        "",
        "## 二、角色座標系（兩軸）",
        "",
    ]
    lines.extend(f"- {axis}" for axis in data["axes"])
    lines.extend(["", "| 角色 | 判準 |", "|---|---|"])
    for key, role in data["roles"].items():
        lines.append(f"| {role.get('label', key)} | {role.get('criterion', '')} |")

    lines.extend([
        "",
        "## 三、角色指派與依據",
        "",
        "> 指派是**判定不是計算**。這個 repo 沒有鏈段層級的量體與毛利率資料，工具不會自動填；",
        "> 下表的值與依據寫在 `scripts/taiwan_supply_chain.json`，要推翻就改那裡。",
        "> 依據欄空著而角色有值會被 `validate_intel.validate_taxonomy` 擋下來——"
        "**填好的格子與算出來的格子長得一樣，依據是唯一分得開的東西**。",
        "",
        "| 鏈段 | 角色 | 依據 |",
        "|---|---|---|",
    ])
    for row in rows:
        lines.append(
            f"| {row['segment']} | {row['role'] or _UNASSIGNED} | {row['basis'] or '—'} |"
        )

    lines.extend([
        "",
        "## 四、定位總表",
        "",
        "| 鏈 | 鏈段 | 角色 | 事件 | 影響方向 | 最近一筆（入庫序） | 下一個訊號 |",
        "|---|---|---|---|---|---|---|",
    ])
    for row in rows:
        latest = row["latest"]
        lines.append(
            f"| {row['industry']} | {row['segment']} | {row['role'] or _UNASSIGNED} "
            f"| {row['count']} | {_directions_cell(row['directions'])} "
            f"| {_cell(latest['title']) if latest else '—'} "
            f"| {_cell(latest.get('next_signal', '')) if latest else '—'} |"
        )

    lines.extend(["", "## 五、產能藍圖檔案", ""])
    if data["ledger"]:
        lines.extend(["| 檔案 | 標題 |", "|---|---|"])
        lines.extend(f"| `{name}` | {_cell(title)} |" for name, title in data["ledger"])
    else:
        lines.append("（`data/capacity_ledger/` 沒有檔案）")

    lines.extend(["", "## 六、孤兒鏈段名（改名與併段的靜默失效偵測）", ""])
    if data["orphans"]:
        lines.append(
            f"⚠️ **{len(data['orphans'])} 個鏈段名只存在於封存事件裡、taxonomy 已經沒有它們**："
            + "、".join(f"`{name}`" for name in data["orphans"])
            + "。這些事件已經從上面的表裡掉出去了，而表看起來仍然完整。"
        )
    else:
        lines.append(
            "封存事件用到的鏈段名全部仍在 taxonomy 裡（0 個孤兒）。"
            "併段或改名時這一節會亮——**少掉幾筆事件與「本來就只有這幾筆」印出來一模一樣**。"
        )

    lines.extend([
        "",
        "## 七、這張表看不到什麼",
        "",
        "1. **沒有時間軸。** 事件 schema 沒有日期欄，所以「最近一筆」是**入庫序**的最後一筆，"
        "不是時間上最後發生的那一筆。要有時間軸得先加欄位。",
        "2. **事件數 0 不等於那個鏈段沒事發生**，只代表這個檔案庫裡沒有——入庫要有人跑 "
        "`validate_intel.py --archive`。",
        "3. **單位是鏈段，不是公司線。** `references/post-formats.md` 的追蹤日誌體寫的是「各線"
        "一句話定位」，而事件 schema 沒有公司欄位，所以這裡只做得到鏈段層級。"
        "要做公司線版本得先加欄位，**不是把這張表改個標題**。",
        "4. **產能藍圖與鏈段的對應沒有機械依據**（檔案是公司層級的），所以第五節只列檔案、不猜對應。",
        "5. **角色是判定不是計算。** 判準在第二節、逐格依據在第三節。工具不會自動填，也不會"
        "驗依據對不對——它只驗「有指派就要有依據」。這個 repo 沒有鏈段層級的規模與成長率數據，"
        "機器算就是憑空造數字。",
        "6. **換軸之後仍然集中，只是集中在別的地方。** 原軸（規模 × 成長率）有三段落在「量體大而且"
        "成長快」這個不存在的格子裡；現軸（量體 × 毛利率方向）把它們分開了——這是換軸的目的，"
        "而且達到了。但四個象限裡「利基擴利型」吃下大部分鏈段、「利基承壓型」是空的。⚠️ "
        "**那不是分類失敗，是上行循環的樣子**：幾乎每一段的毛利率方向都朝上。所以這組軸的"
        "鑑別力要等循環轉向才看得出來，而空著的那一格會是最早出現變化的地方。刻意不為了讓"
        "分布好看而調整指派。",
        "7. **毛利率方向沒有一格是算出來的。** 只有伺服器 ODM 那一格有實際觀察支撐（料件成本"
        "稀釋已見報導），其餘十一格是判斷。⚠️ 最不確定的是網通與交換器——交換器代工的結構與"
        "伺服器 ODM 同構、可能同樣被稀釋，目前歸為上行，應優先用季報覆核。方向讀得到（季報），"
        "所以這組軸原則上可機械覆核，只是這個 repo 目前沒有那份資料。",
        "8. **併段紀錄。** 機櫃與整機整合已併入伺服器 ODM（台灣是同一批公司的 L10 與 L11 兩個"
        "交付層級，並排計數會重複計算）。**刻意保留「伺服器 ODM」這個舊字串不改名**，因為封存"
        "事件用的是它——改名會讓那些事件靜默掉出本表。下方孤兒檢查就是在看這件事。",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="鏈段定位總表（固定欄位，由資料產生）。")
    parser.add_argument("--write", action="store_true", help=f"寫入 {DEFAULT_OUTPUT}")
    parser.add_argument("--check", action="store_true", help="比對檔案是否過期（過期 exit 1）")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="輸出路徑")
    args = parser.parse_args(argv)

    try:
        text = render()
    except LogError as exc:
        print(f"[FATAL] BAD_LOG: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if not os.path.exists(args.output):
            print(f"[FATAL] MISSING: {args.output} 不存在——跑 --write 產生", file=sys.stderr)
            return 1
        with open(args.output, encoding="utf-8") as fh:
            current = fh.read()
        if current != text:
            print(
                f"[FATAL] STALE: {args.output} 與現在的資料不一致"
                "——跑 `python3 scripts/position_table.py --write` 重新產生（不要手改）",
                file=sys.stderr,
            )
            return 1
        print(f"OK：{args.output} 與資料一致。", file=sys.stderr)
        return 0

    if args.write:
        os.makedirs(os.path.dirname(args.output), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"已寫入 {args.output}", file=sys.stderr)
        return 0

    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
