# CLAUDE.md — finance-post-studio

> 本 repo 沒有 `README.md`；入口是根目錄的 `SKILL.md`。

## 1. 專案說明

Finance Post Studio 是一個 Claude skill 加一組驗證腳本，用 Vincent 本人的語氣產出金融市場觀察內容：

- 三平台社群貼文（LinkedIn、Facebook、Threads），可在兩種 register 間切換：A「沉思散文＋價值反思」（預設）、B「專業財經分析」。
- 長文模式：導讀、週報、法說會報告、追蹤日誌。
- 使用者沒指定主題時，可以先抓財經新聞 RSS 和熱門話題供挑選（Level 2）。

它只產出初稿，不構成投資建議，也不會自動發布。

## 2. 技術棧與環境

- 內容規則寫在 Markdown：`SKILL.md` 和 `references/*.md`。
- 腳本是 Python 3，受測的腳本只用標準函式庫。CI 在 Python 3.11 和 3.12 上跑。
- 唯一的第三方依賴是 `reportlab`，只有 `scripts/md2pdf.py` 會用到。
- Lint 用 ruff，CI 釘死在 `ruff==0.15.8`。
- 沒有套件設定檔，也不需要 API key；RSS 和 Hacker News 來源都是公開的。
- `fetch_evidence.py` 的 User-Agent 聯絡信箱只從環境變數 `FPS_CONTACT_EMAIL` 讀，程式碼裡沒有預設值。抓 SEC 需要它；沒設時 SEC 回 403，來源准入的棘輪測試會跳過。
- Claude Code 的 skill 連結：`~/.claude/skills/finance-post-studio` 是指向 `/workspace/finance-post-studio` 的 symlink，也就是這個 repo 在本機的 clone。

## 3. 建置與執行

不需要建置。以 repo 根目錄當作 skill 來用，流程見 `SKILL.md`。

```bash
python3 -m unittest discover -s tests -v       # 測試，與 CI 相同
ruff check scripts/ tests/                     # lint
python3 scripts/fetch_trends.py                # Level 2：抓市場話題
python3 scripts/normalize_punctuation.py       # 鄰接中文的半形標點轉全形
python3 scripts/validate_post.py --bundle      # 貼文輸出守門，FATAL 會 exit 1
python3 scripts/fetch_evidence.py --check-post # 已綁定數字的證據查核
python3 scripts/publish_copy.py                # 從正本產出可直接貼上的版本
python3 scripts/validate_intel.py              # 週報事件判讀 JSON 守門
python3 scripts/pre_commit_gate.py --install   # 安裝本機 pre-commit 證據守門（只涵蓋週報封存）
python3 scripts/md2pdf.py                      # Markdown 轉 PDF（需要 reportlab）
```

CI（`.github/workflows/ci.yml`）在 push 或 PR 到 `main` 時跑測試和 ruff。

## 4. 主要目錄

| 路徑 | 用途 |
|---|---|
| `SKILL.md` | skill 入口：觸發條件、載入順序、register、流程、自我檢查、規則執行層級 |
| `references/` | 語氣契約 `voice-profile.md`、`tone-of-voice.md`、`post-formats.md`、`source-critique.md`、`principle-library.md`，以及各長文模式的格式檔 |
| `scripts/` | 抓取、證據、驗證、標點、發布轉換、PDF 等腳本，另有 `sources.json` 來源層級登錄表 |
| `tests/` | 12 個 unittest 檔，本機跑出 464 個測試 |
| `data/` | 證據紀錄 `evidence/`（進版控）、`intel_log.jsonl`、`source_health.jsonl`、`probe_backlog.jsonl`、`tier_drift_ack.json`；`snapshots/` 不進版控 |
| `outputs/posts/` | 要留檔的貼文正本 |
| `outputs/reports/` | 導讀、週報、法說會報告 |
| `docs/` | 品質閘門盤點、評估、定位總表等 |

## 5. 編碼慣例

- 產出物不要放在 skill 根目錄；`tests/test_skill_reachability.py` 會擋根目錄多出的 `.md`。
- 語氣忠於使用者本人，不用喊單或財經網紅式模板；零 emoji、零箭頭。
- 不編造數字：沒有來源證實的行情、漲跌幅、估值不寫死，改用定性描述。寫死的數字要綁 `[evidence:<id>]`。
- 第一層原始資料才能當事實寫；第二、三層一律轉述。
- 標點交給 `normalize_punctuation.py`，不要手打。
- 新增的 MUST 只留給有程式檢查的規則和產品紅線，上限由測試的棘輪控管。
- 軟護欄新增前先評估是否值得占用 prompt 預算，寧刪勿疊。
- ruff 版本要刻意升級，不要跟著最新版走。
- 證據紀錄凍結在抓取當下，不改寫舊紀錄；層級漂移要登記在 `data/tier_drift_ack.json`。
- 近期 commit 都透過 PR 進 `main`，標題結尾帶 PR 編號。

## 6. 驗收條件

- `python3 -m unittest discover -s tests -v` 通過，`ruff check scripts/ tests/` 無錯誤。
- 每篇產出都要：標點已過 `normalize_punctuation.py`（`--check` 零殘留）、`validate_post.py --bundle` 的 FATAL 為 0、有綁定數字時 `fetch_evidence.py --check-post` 的 FATAL 為 0。
- 貼文前附「素材拆解」5 列，輸出末尾附一行 `自我檢查：`，沒通過或無法確認的項目照實寫。
- 沒有投資建議、沒有喊單或 CTA，並帶一句低調的「非投資建議」免責。
- 驗證器只是最低標準，語意層仍要自行判斷，不要為了通過檢查而寫。

## 7. 貢獻與 main 的變更方式

- 這個 repo 是公開 repo，歡迎外部貢獻。
- 對 `main` 的任何變更都要先開 pull request，經 Vincent 審查後才能合併。
- 不要直接 push 到 `main`。
