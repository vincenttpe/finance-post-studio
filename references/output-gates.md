# Output Gates — 輸出守門的細節與規則執行層級

> `SKILL.md` 步驟 6 的展開。步驟 6 只留「跑哪三支、什麼必修」；這份回答的是
> 「驗證器報的代碼是什麼意思」「這個數字為什麼被抓或沒被抓」「綠燈到底保證了什麼」。
> 驗證器報出 WARN／INFO、要寫帶綁定的數字、或要產出可貼上的副本時讀。

## Contents

- 第一關：`validate_post.py`（語法層）
- 第二關：`fetch_evidence.py --check-post`（紀錄層）
- 第三關：`publish_copy.py`（可貼上的副本）
- 規則執行層級

---

## 第一關：`validate_post.py`（語法層）

三版正規化後合成一個暫存檔，過 `scripts/validate_post.py --bundle`（長文模式不加 `--bundle`）。

```bash
python3 scripts/validate_post.py --bundle /tmp/three_versions.txt
```

**FATAL（emoji／箭頭／標點殘留／三平台缺版本／LinkedIn 可發佈長度超過 3,000 字元）必修才能交付。**

WARN：喊單保證字眼／缺免責／半形引號／條列行／導讀選讀節缺來源層級／**素材拆解欄位缺列**（`TEARDOWN_INCOMPLETE`）／**寫了具體數字卻無出處標註**（`NUM_NO_SOURCE`）／**已經在綁定卻還有數字沒綁**（`NUM_UNBOUND`）。

INFO：買賣指令類關鍵字／hashtag 超量／Threads 超長，需人判語意。WARN 與 INFO 都逐項檢視。

數字偵測認哪些寫法：

- **中英文都認**：`$4.2 billion`／`59.5 percent`／`15 percentage points`／`1.2 million units` 與中文單位同等對待。裸數字刻意不算——年份、月份、則數會誤報。
- **漢字數字也認**（`八成`／`兩兆`／`四百二十億美元`／`百分之三點七五`）。⚠️ 這條以前是個正字法大小的後門：同一組數字寫成漢字就完全隱形。`點` 刻意不收（「中性一點」「差異只在兩點」誤報壓倒性地多），位數字不能單獨構成數量。

驗證檔放三版內文即可。「自我檢查：✅ …」行與「素材拆解」區塊的條列行皆為 meta，驗證器已自動遮蔽，混入也不會誤判 FATAL/BULLET/HYPE。**中英文標題都認**（`素材拆解`／`Source teardown`、`自我檢查：`／`Self-check:`；英文拆解的綁定宣告列寫 `Number bindings:` 也解析得到）。

**喊單與買賣指令類中英文都驗**。英文清單與「量到會誤報所以不收」的退場詞記在 `scripts/validate_post.py` 的 `_HYPE_EN`／`_EN_REJECTED`。

---

## 第二關：`fetch_evidence.py --check-post`（紀錄層）

有綁定就一定要跑。`validate_post.py` 只驗語法（哪個數字綁了哪個 id、有沒有數字沒綁）；紀錄在不在、`status` 是不是 `OK`、那個數字有沒有真的出現在抓回來的內容裡、層級夠不夠寫死，全部在這一支：

```bash
python3 scripts/fetch_evidence.py --check-post /tmp/three_versions.txt
```

FATAL 必修：

- `NO_EVIDENCE`：紀錄不存在
- `EVIDENCE_NOT_OK`：擷取失敗
- `FIELD_NOT_IN_EVIDENCE`：綁到紀錄沒有的欄位
- `VALUE_NOT_IN_EVIDENCE`：數字不在該欄位的引文裡
- `TIER_NOT_FIRST`：第二三層卻寫成本文事實

WARN `TIER_CLAIM_UNBACKED`：**拆解提到第一／二層而這篇沒有該層級、已綁定的紀錄**。⚠️ 這條是 WARN 不是 FATAL，因為「已明講那一層抓不到、沒有快照」是**正確**的寫法，與心存僥倖在文字上分不開，所以交人分。

WARN `BINDING_NO_FIELD`：綁定沒帶 `#欄位名`，屬弱形態（見 `SKILL.md` 步驟 0）。

⚠️ **一個已知漏抓**：帶萬／億／兆的數字對不上時只是 WARN 不是 FATAL（單位換算是合法的 FP 來源），而中文財經寫法裡多數大數字落在這個分支——那是刻意的漏抓，不是「查過了沒事」。

⚠️ **它只能證明「某個抓回來的快照裡有一句含這個數字」**——不能證明數字為真、脈絡對、因果成立；找一個複述該數字的第三層頁面照樣產生 `status=OK` 的紀錄，所以**層級那一關才是重點，存在性不是**。

---

## 第三關：`publish_copy.py`（可貼上的副本）

要貼出去的那一份用 `publish_copy.py` 產，不要手剝。正本帶著行內的 `[evidence:<id>#欄位]` 與素材拆解／自我檢查，三者都不能貼上公開平台。

```bash
python3 scripts/publish_copy.py <正本.md> --list
python3 scripts/publish_copy.py <正本.md> --section 中文
```

它先驗正本（`cross_check_post` 有 FATAL 就拒絕產出——**可貼上的副本只能從驗過的正本產生**）、再驗剝完的那一份（`analyze` 有 FATAL 就拒絕），中間**除了移除標記之外一個字都不動**：不 reflow、不折行、不換標點。

⚠️ **預設只印到 stdout**，`--out` 才寫檔，而且產出的檔案不要進版控——衍生檔與正本分家之後兩者看起來一樣。

⚠️ 第 1 關的覆蓋範圍等於 `_QUANT` 認得的數字寫法（`N 百萬美元` 曾經漏掉、已於 2026-09-25 補上，見 `docs/QUALITY_GATES_AUDIT.md` §0.11）。

---

## 規則執行層級

> 為什麼要有這張表：`SKILL.md` 的硬性規則只留給兩種——有程式檢查的，與產品紅線；其餘規則用平述句寫，
> 份量靠理由不靠大寫。但**有程式檢查不等於擋得住**：有的只擋綁定路徑、有的只是 WARN。
> 不標出來，`validate_post.py` 綠燈就會被誤讀成「這篇可以發了」。
> 完整盤點見 `docs/QUALITY_GATES_AUDIT.md`。

| 層級 | 意思 | 本 skill 的實體 |
|------|------|----------------|
| **T5 blocking** | 真正擋下交付 | 全形標點正規化（步驟 5，程式改寫）、輸出守門 FATAL（步驟 6，`exit 1`）、三平台齊全、事件判讀 JSON 欄位（`validate_intel.py`） |
| **T5 local** | 擋下 **commit**，但**只在本機且可繞過** | `data/intel_log.jsonl` 新增行的證據守門（`pre_commit_gate.py --install`）——裝成 `.git/hooks/pre-commit`，**不在 CI**，`git commit --no-verify` 即繞過。只涵蓋週報封存，**不涵蓋貼文** |
| **T3 advisory** | 偵測到會提示，但不擋 | 缺免責、喊單字眼、條列主體、導讀選讀節缺層級、**寫了數字卻無出處**（`NUM_NO_SOURCE`） |
| **T5 blocking（僅綁定路徑）** | 擋下交付，但**只涵蓋已綁定的那些數字** | `fetch_evidence.py --check-post`（`exit 1`）：紀錄不存在／`status` 不是 OK／數字不在引文裡／第二三層被寫成本文事實。層級由網域登錄表推導、引文必須真的出現在抓回的內容裡，**兩者都不是自報的** |
| **T3 advisory（有沒有綁）** | 偵測到會提示，但不擋 | `NUM_UNBOUND`（WARN）：**只在這篇已經有綁定時才報**。一篇完全不綁的貼文退回 `NUM_NO_SOURCE`，也就是上面那一列的老問題 |
| **T4 CI（會紅、擋不住合併）** | CI 每次跑，紅了看得見，但不阻止合併（`QUALITY_GATES_AUDIT.md` §0.6） | **層級漂移**（`fetch_evidence.py --check-tier-drift`）：已存紀錄的 `source_tier` 凍結在抓取當下而登錄表會變，每一筆漂移都要在 `data/tier_drift_ack.json` 登記且登記值要對得上現況。**不改寫任何舊紀錄**——凍結是刻意的 provenance，要抓的是「沒有人知道舊紀錄還在用舊層級」 |
| **T4 CI（棘輪）** | 同上，且只准降不准升 | **來源准入抽樣**（`source_health.py --check`）：第一層網域「從來沒探過」的數量上限為 0。登錄一個新的第一層網域而沒探過它會紅。⚠️ **探不到不算破棘輪**（那是已知事實），沒探過才算；⚠️ 量的是抓不抓得到，**不是那個層級給對了** |
| **T1 有工具、需人主動跑** | 有確定性程式可查，但**沒有任何閘門強制它被執行** | **一個數字都沒綁時的層級查核**（`fetch_evidence.py` 抓取與 `compare_evidence.py` 雙來源判定）——沒有任何東西強迫先去抓；不綁、不跑，就退回 T0 |
| **T0 prompt-only** | 只能靠自覺，**零 code 偵測** | 載入順序、register 選擇、敘事拆解是否真的做過、逐則讀原文查證、前提敘事是否放進〈風險與反方〉、原則庫四條檢查點、自我檢查清單的內容 |

**這張表最重要的一列是「僅綁定路徑」那個限定詞。** `[evidence:<id>]` 綁定讓「這個數字背後
那筆紀錄」變成可解析的鍵：紀錄不在、抓取失敗、數字不在引文裡、層級不夠寫死，四種都擋得下來，
而層級是推導的、引文是核過的，**都不是自報值**。但升級只發生在**綁了的那些數字**上：

- 一個數字都沒綁的貼文，路徑與從前一模一樣——`NUM_NO_SOURCE` 只驗「有數字就要有出處字眼」，
  而「根據財報」四個字可以是編的。所以**不可以宣稱「數字追到第一層」整體升到 T5**。
- `NUM_UNBOUND` 只在已有綁定時才報，且維持 WARN：`data/evidence/` 起步時是空的，一上線就 FATAL
  會讓每一篇都紅，而全紅的閘門會被繞過（同 `pre_commit_gate.py` 只驗新增行的理由）。
- `--check-post` 本身仍要有人跑。貼文不進版控所以沒有 pre-commit，CI 也看不到——
  **工具存在 ≠ 工具被跑**，這一句沒有因為綁定而失效。
