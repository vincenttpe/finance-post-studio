# Skill 評估與優化建議（2026-09-05）

**對象**: `finance-post-studio`（單一 skill：`SKILL.md` + 8 份 references + 9 支 scripts）
**證據標準**: 每條 claim 附 `file:line` 或可重跑指令；本檔只評估、不改 skill 本體。
**與 `QUALITY_GATES_AUDIT.md` 的分工**: 那份盤點「哪條 MUST 由哪層機制保證」；本檔問「下一步改哪裡最划算」，並記錄那份盤點已漂移的指標。

---

## 0. TL;DR

| 問題 | 答案 |
|------|------|
| 測試 | `python3 -m unittest discover -s tests` → **242 tests OK**（audit 文件寫 139，已過時） |
| 最高風險規則 | 「數字 MUST 追到第一層」仍是 **WARN**（`scripts/validate_post.py:255` `NUM_NO_SOURCE`），且「根據／指出／報導」等字眼即可抑制（`:88`）——編造的出處照樣綠燈 |
| 每次載入量 | 6 份必讀合計 34,625 字元；以 CJK 約 1.1 token/字估，**~38K tokens**，其中 `post-formats.md` 85% 是模式專用內容 |
| 觸發 description | 有「何時用」、**無「何時不用」**，與姊妹 skill `ai-post-studio` 只靠「金融/市場」一詞分流 |
| 可移植性 | 18 處 `~/.claude/skills/finance-post-studio/...` 硬路徑（`SKILL.md` 7、`references/trend-sources.md` 11）；腳本本身用 `_SCRIPT_DIR` 定位所以搬到哪都能跑，失效的只有文件裡的指令 |

---

## 1. 量測

### 1.1 載入預算

| 檔案 | 字元 | 載入時機（`SKILL.md`） |
|---|---|---|
| `SKILL.md` | 9,102 | 每次 |
| `references/voice-profile.md` | 5,657 | 每次（L21） |
| `references/tone-of-voice.md` | 3,491 | 每次（L22） |
| `references/post-formats.md` | 9,986 | 每次（L23） |
| `references/source-critique.md` | 4,162 | 每次（L24） |
| `references/principle-library.md` | 2,227 | 每次（L25） |
| **每次合計** | **34,625** | |

每次都讀、但不是「三平台貼文規則」的區段：

| 區段 | 行號 | 字元 | 性質 |
|---|---|---|---|
| `post-formats.md` 法說會報告體、追問展開、報告參數、三基線 | L112–222 | 5,161 | 只在「法說會報告」模式用 |
| `post-formats.md` 導讀體、週報體 | L43–97 | 2,246 | 模式專用 |
| `post-formats.md` 追蹤日誌體、上傳資料 | L224–243 | 686 | 模式專用 |
| `voice-profile.md` §七 語料原文 | L188–257 | 2,274 | 七篇原文照錄（證據，非規則） |
| `source-critique.md` code 強制層說明 | L66–108 | 1,698 | 與 `scripts/fetch_evidence.py:1-27` docstring 重複 |
| `principle-library.md` 四本書摘要 | L9–57 | 1,727 | 背景（WHY），非可檢查規則 |

`post-formats.md` 對三平台貼文真正必要的只有 L1–41 與 L247–276（1,471 字元）。

### 1.2 規則執行層級（對照 `SKILL.md` §規則執行層級）

`SKILL.md` 實際含 17 個 `MUST`（`grep -o MUST SKILL.md | wc -l`），`SKILL.md:192` 自述「14 處」已過時。

| MUST（`SKILL.md` 行） | code 層 | 層級 |
|---|---|---|
| L93 全形標點正規化 | `normalize_punctuation.py` 改寫；殘留 → `PUNCT` FATAL | T5 |
| L99 輸出守門 FATAL、三平台齊全 | `validate_post.py` `ARROW`/`EMOJI`/`PUNCT`/`MISSING_PLATFORM`（`MISSING_PLATFORM` 僅 `--bundle`） | T5 |
| L132 事件判讀 JSON | `validate_intel.py` FATAL | T5 |
| L145 intel_log 新增行證據 | `pre_commit_gate.py`；本機 hook，`--no-verify` 可繞 | T5-local |
| **L55／L158 數字追到第一層** | **`NUM_NO_SOURCE` WARN**（`validate_post.py:255`）；`fetch_evidence.py` 能擋但無閘門強制執行 | **T3 + T1** |
| L57 層級與引文用 code 定案、L114 逐則讀原文 | `fetch_evidence.py` 可判，貼文路徑無人強制跑（`SKILL.md:204-208` 自承） | T1 |
| L99 免責／選讀節層級 | `NO_DISCLAIMER`、`NO_TIER` WARN | T3 |
| L19/21 載入順序、L31 register、L76/78 敘事拆解＋中間產物、L119 前提敘事、L151 原則庫四點、L166 自我檢查 | 無；拆解區塊存在與否不查，只被 `_mask_teardown` 遮蔽 | T0 |

### 1.3 測試與 CI

| script | 測試檔 | cases |
|---|---|---|
| `validate_post.py` | `test_validate_post.py` | 52 |
| `fetch_evidence.py` | `test_fetch_evidence.py` | 76 |
| `validate_intel.py` | `test_validate_intel.py` | 34 |
| `fetch_trends.py` | `test_fetch_trends.py` | 28 |
| `normalize_punctuation.py` | `test_normalize.py` | 21 |
| `compare_evidence.py` | `test_compare_evidence.py` | 13 |
| `pre_commit_gate.py` | `test_pre_commit_gate.py` | 10 |
| `check_probes.py` | `test_check_probes.py` | 8 |
| **`md2pdf.py`** | **無**（依賴 `reportlab`，本機與 CI 皆未裝，`ci.yml:29-32` 自承） | 0 |

`ci.yml` 跑 unittest（3.11/3.12）＋ ruff；不跑 `pre_commit_gate`、`data/*.jsonl` schema、`md2pdf`。`ci.yml:29` 註解「受測的四支腳本」已過時（現為 8 支）。私有 repo 無法設 required checks（`QUALITY_GATES_AUDIT.md` §0.6）。

### 1.4 資料檔耦合

| 檔案 | 讀取者 | 狀態 |
|---|---|---|
| `data/intel_log.jsonl` | `validate_intel.py:37`、`pre_commit_gate.py:38`、`SKILL.md:138,145` | 已追蹤，刻意（稽核軌跡）；`data/evidence/` 不存在，現有 8 行無證據紀錄 |
| `data/probe_backlog.jsonl` | `check_probes.py:25`、`post-formats.md:152` | 已追蹤；個人研究待辦 |
| `data/capacity_ledger/tsmc.md` | 無 script 讀；僅 `post-formats.md:203` SHOULD 維護 | 已追蹤；內容授權待確認 |
| `data/instances/techsoda/style-profile.md` | **無任何 script／SKILL／reference 引用** | 已追蹤；孤兒檔，含具名第三方作者風格萃取 |
| `.DS_Store`、`scripts/.DS_Store` | — | **已追蹤**（`git ls-files \| grep DS_Store` → 2），`.gitignore` 未排除 |

### 1.5 文件指標漂移

`QUALITY_GATES_AUDIT.md` §1.4 的行號（`SKILL.md:79/85/117/62/100/104/127/142`）現為 `93/99/132/76/114/119/151/166`；`validate_post.py:276/88/199` 現為 `341/127/238`。§0 TL;DR「零 code 防線」與 §1.1「CI 不存在」已被 §0.5 推翻但正文未改。

---

## 2. 優化建議（依 ROI 排序）

| # | 問題 | 建議 | 效益 | 風險 |
|---|---|---|---|---|
| **1** | 最高風險規則只到 WARN：`NUM_NO_SOURCE` 靠出處字眼即可壓掉；`fetch_evidence.py` 無人強制跑 | `validate_post.py` 加 `--evidence-dir`：貼文含數字時，須有一筆 `status=OK` 的證據紀錄**同時**匹配欄位名（`--field 名=值` 的名，代表公司／指標／期間／單位）、值、以及 `--quote` 引文，缺一即 FATAL；`SKILL.md` 步驟 6 帶此參數。**先用正常與錯誤案例量誤判率**（不同年度／不同公司的同一數字必須被擋），再決定哪些缺陷擋交付 | strict 路徑從 T1 升到 T5；**非 strict 路徑仍是 T1**，文件只能宣稱「strict 路徑有強制檢查」，不能宣稱整體升級 | 只比對值不比對欄位與引文會放行「同一個數字、不同對象」；數字正則 FP；摩擦過大會逼人省略參數——保留非 strict 模式並在輸出標明走的是哪條 |
| **2** | 每次載入 ~38K tokens，`post-formats.md:43-243`（8,500 字元）為模式專用 | 拆成 `post-formats.md`（L1-41＋L247-276）＋ `formats/digest.md`、`formats/weekly.md`、`formats/earnings-call.md`；載入順序 L23 改「依模式追加讀」；`SKILL.md:105/128/154` 各加明確讀取指令 | 每次省約 24%，降低 `SKILL.md:220` 自己點名的對齊稅 | 模式觸發若漏讀會失規 |
| **3** | 18 處硬路徑 | 改「本 skill 目錄下 `scripts/…`」或 `${SKILL_DIR:-~/.claude/skills/finance-post-studio}`；`trend-sources.md` 指令表只留一份 | project-skill／clone 場景不失效；避免 agent 路徑失敗後退回手打標點（`SKILL.md:93` 禁止的事） | 低；純文件 |
| **4** | description 無「何時不用」、無姊妹分流、未列週報／法說模式（`SKILL.md:3`） | 補「非金融題材的個人貼文請用 ai-post-studio」＋列出「週報／法說會報告／追蹤日誌」觸發詞 | 減少互相誤觸發；模式在 routing 階段可見 | 需同步對方 skill 的排他句 |
| **5** | 文件指標漂移與孤兒資料（§1.4、§1.5） | audit 行號改節錨點或加 grep 對照測試；`SKILL.md:192` 改 17；`ci.yml:29` 改 8 支；`.gitignore` 加 `.DS_Store`；`data/instances/`、`partner-docset-template.md` 移出或 ignore | 稽核文件可信度；個人／合作資料不隨 skill 散布 | 移出 instances 需確認無外部流程依賴（repo 內查無） |

**建議案 #1 已於 2026-09-22 實作**，但**介面與這裡寫的不同**：不是 `validate_post.py --evidence-dir`
參數，而是在文字裡寫 `[evidence:<id>#欄位名]` 標記——把「哪個數字對哪一筆紀錄」寫進草稿本身，
而不是讓一支指令去猜整篇的數字該對哪些紀錄。分層落點：`validate_post.py` 驗語法（`NUM_UNBOUND`，
WARN），`fetch_evidence.py --check-post` 驗紀錄層（五種 FATAL）。本欄點名的「同一個數字、不同對象」
由 `#欄位名` 的強形態擋住，弱形態（省略欄位名）只報一行 WARN 不擋。本欄的結論照舊成立：
**只有綁定路徑升到 T5**，見 `docs/QUALITY_GATES_AUDIT.md` 同一列。

**不建議做的事**：宣稱「整體已從 T1 升到 T5」（只要 `--evidence-dir` 是選填，就只有 strict 路徑成立）；把 T0 的敘事拆解、register 選擇寫成偵測器——這些是語意判定，硬做只會產生 FP（與 `SKILL.md:220` 護欄從嚴增列原則一致）。

---

## 3. 重跑方式

```bash
python3 -m unittest discover -s tests            # 242 OK
grep -o MUST SKILL.md | wc -l                     # 17
grep -n '~/.claude/skills' SKILL.md references/*.md | wc -l   # 18
git ls-files | grep DS_Store                      # 2
grep -n "NUM_NO_SOURCE" scripts/validate_post.py  # :88 抑制詞、:255 WARN
```


---

## 補記（2026-09-24）：第 5 列的孤兒那一半已執行

`partner-docset-template.md` 已由 `references/` 移到 `docs/PARTNER_DOCSET_TEMPLATE.md`
（理由照本列：個人／合作資料不隨 skill 散布；`references/` 是 skill 的 payload）。

⚠️ **那件事在本文件點名之後仍然躺了一段時間**——全 repo 零指向、SKILL.md 零次提及，
而**已知而沒被擋住的東西，看起來跟沒問題一樣**。所以同時補了
`tests/test_skill_reachability.py`，兩個方向都驗：

- `references/` 底下每一份 `.md` 都要在 SKILL.md 被提到（孤兒偵測）
- SKILL.md 提到的每一個 `references/...` 都要真的存在（斷鏈偵測）

⚠️ **驗得到的是「有沒有被指名」，不是「有沒有被讀」**。SKILL.md 寫著要讀而模型跳過去，
這一支看不出來，那一半是 T0。

**這一列還有一半沒做**：`data/instances/techsoda/style-profile.md` 仍在版控內
（repo 內查無依賴）。⚠️ 那一半要先決定的是**移出還是 ignore**，而且要知道
**兩者都不會把內容從 git 歷史裡移除**——真的當敏感資料處理就不只是改追蹤狀態。
未裁。


---

## 補記（2026-12-03）：第 2 列已執行

`references/post-formats.md` 由 401 行拆成三平台核心（每次讀）加四份依模式追加讀的格式檔：
`format-digest.md`、`format-weekly.md`、`format-earnings-call.md`（含追蹤日誌體）、
`format-longform-common.md`（Insight 層、判讀體例、使用者上傳資料規則）。
條文是逐行搬移，只改了三處章節指向；「這取決於什麼」一條因為 register B 貼文也用，留在核心。

檔名與本列原先建議的 `formats/*.md` 不同：`tests/test_skill_reachability.py` 的路徑比對
只認 `references/` 下的單層檔名，放子目錄會讓斷鏈偵測看不到它們。

超過 100 行的 reference 也都補了 `## Contents` 目錄（部分讀取時仍看得到全檔範圍）。

**漏讀風險的防線**：同一支測試新增一條，驗 SKILL.md 三個長文模式那一節各自指名了自己的格式檔。
追蹤日誌沒有獨立的模式節，靠載入順序第 7 條與 `post-formats.md` 的路由表指過去。
同樣只驗得到「有沒有被指名」，不是「有沒有被讀」。

第 1 節的字元數與行號表是 2026-09-05 的快照，沒有重算。


---

## 補記（2026-12-03）：MUST 由 70 個降到 21 個

`SKILL.md` 19 → 11，`references/` 51 → 10（兩邊各含一到三處是在談 MUST 這個詞本身）。分法：**有程式檢查的規則與產品紅線留 MUST，
其餘改平述句**，規則本身與理由一個字沒刪，只拿掉大寫。

留下的：數字來源門檻與追到第一層、層級與引文用 code 定案、標點正規化、輸出守門、
紀錄層查核、`publish_copy.py`、事件判讀 JSON、三版同出、週報判讀流程（以上有程式）；
金融內容硬護欄、語氣絕對禁區、MNPI 劃界、疑似未公開資料隔離、週報封閉式發行（以上紅線）。

⚠️ **留下 MUST 不等於擋得住**——「數字追到第一層」仍然只有綁定路徑是 blocking，
見 `SKILL.md` §規則執行層級。這次改的是讀起來的份量，沒有任何一條規則的執行層級因此改變。

⚠️ **哪一條算紅線是人工判定**。`tests/test_skill_reachability.py` 的棘輪只釘住數量上限
（`SKILL.md` 11、`references/` 10），不驗留下的那些留得對。

`docs/QUALITY_GATES_AUDIT.md` 與本檔第 1.2 節裡的 MUST 行號與數量是當時的快照，沒有重算。

---

## 補記（2026-12-03）：產出物搬出 skill 根目錄

- 五篇貼文正本搬到 `outputs/posts/`，兩份報告搬到 `outputs/reports/`（`git mv`，內容不動）。
  證據紀錄的位置由 `scripts/` 推導（`fetch_evidence.py` 的 `DEFAULT_EVIDENCE_DIR`），
  所以 `--check-post` 與 `publish_copy.py` 對搬過去的正本照常運作。
- `SKILL.md`「邊界與原則」寫明新產出放哪裡；`tests/test_skill_reachability.py` 擋根目錄多出的 `.md`。
- 第 5 列的 `.DS_Store`：兩份已解除追蹤、`.gitignore` 已排除。

⚠️ **`outputs/` 仍在 repo 裡**，若整個 repo 被當作 skill 目錄安裝，它照樣會被帶走。
這次解決的是「產出物跟 skill 本體混在同一層、看不出哪些是 payload」，不是安裝體積。

**第 5 列仍未裁**：`data/instances/techsoda/style-profile.md` 沒有動。它含具名第三方作者的風格萃取，
該移出、ignore 還是刪除需要使用者決定；三種做法都不會把內容從 git 歷史裡移除。

