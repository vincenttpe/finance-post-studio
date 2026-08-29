# Trend Sources — Level 2 金融市場趨勢來源

> `fetch_trends.py` 多來源設計。財經新聞 RSS 為**可靠主來源**，Hacker News 為**可靠備援**，Reddit 財經版為 **best-effort**。
> 三者皆免費、免 API key。

---

## 主來源：財經新聞 RSS（預設，可靠）

抓多家財經媒體的公開 RSS（CNBC、NYT Business、MarketWatch、聯準會公告等），合併去重、依時間排序。RSS 多帶「具體事件 + 數據」，正合金融貼文的事實開場。

```bash
# 財經新聞 RSS（預設）
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py

# 用關鍵字過濾標題
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --query "Fed"
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --query "inflation"
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --query "NVDA"

# 列多一點
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --top 20

# 導讀模式選題：多關鍵字 OR 過濾（preset 定義在 scripts/sources.json 的 query_presets）
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --preset taiwan-supply-chain --top 12
```

> ⚠ RSS 端點偶有改版/失效。腳本對每個 feed 採 best-effort，失敗自動略過並在 stderr 標示。若全部 feed 都拿不到，**不要編造行情**——先看下一節分清是哪一類失敗，再決定退路。新增/替換 feed：編輯 `scripts/sources.json` 的 `news_feeds`（缺檔時腳本 fallback 內建預設）。

---

## 抓不到時：先分清是哪一類失敗（回傳碼即診斷）

三種失敗長得很像，但補救動作完全不同。腳本已用回傳碼把它們分開，**不要一律當成「今天沒新聞」**：

| 回傳碼 | 意思 | 該做什麼 |
|---|---|---|
| `0` | 有結果 | 正常出清單 |
| `1` | 來源可達，但沒有符合條件的結果 | 放寬 `--query`/`--preset`，或換 `--source hn` |
| `3` | **出口網路政策拒絕了全部來源**（CONNECT 403/407） | 見下方，重試無用 |

### 回傳碼 3：出口政策拒絕（403/407）

在受管執行環境（如 Claude Code on the web）中，對外連線走政策代理。若環境選的是只放行開發用網域的網路政策，**所有內容網站都會被回 403**，與 feed 是否健康無關。判別方式：

```bash
curl -sS "$HTTPS_PROXY/__agentproxy/status"   # recentRelayFailures 會列出 connect_rejected 的主機
```

`curl: (56) CONNECT tunnel failed, response 403` 就是政策拒絕，不是限流、不是 feed 掛掉。**重試、換 UA、改走別的網域都沒有用，也不該做**——繞過出口政策是明確禁止的。三條合法路徑：

1. **放寬環境的網路政策**（正解）。請環境擁有者在 Claude Code on the web 的 environment 設定改用允許外連的網路政策，或把本 skill 需要的網域加進允許清單。清單見下方〈需要放行的網域〉。
2. **離線標題模式**（降級但可用）。標題由別的通道取得（人工貼上、搜尋工具輸出），寫成一行一則的清單檔，餵回同一條管線：
   ```bash
   python3 scripts/fetch_trends.py --titles-file titles.txt --preset taiwan-supply-chain
   python3 scripts/check_probes.py --titles-file titles.txt
   ```
   格式：`標題<TAB>URL`，或只有標題；`#` 開頭與空行略過。此模式不發任何外連請求。
   **代價要說清楚**：標題不等於原文。此時 `source-critique.md` 的「逐則讀原文查證」沒有做到，
   凡因此無法證實的數字一律改定性描述，並在產出中明寫查證限制——不可讓報告看起來像讀過原文。
3. **請使用者直接給主題**。

> `check_probes.py` 同樣分開回傳：`0`=掃過沒命中、`2`=有觸發、`3`=**沒取得任何標題**。
> 回 3 時 backlog 這一期等於沒掃，不可記成「無觸發」。

### 需要放行的網域（給環境擁有者的清單）

趨勢抓取：`www.cnbc.com`、`rss.nytimes.com`、`feeds.marketwatch.com`、`www.federalreserve.gov`、`hn.algolia.com`、`www.reddit.com`

查證第一手來源（導讀/週報/法說會報告的 MUST 查證動作會用到）：`www.sec.gov`、`investor.nvidia.com` 等公司 IR 網域、`www.bls.gov`、`www.moea.gov.tw`、`www.trendforce.com`、`www.digitimes.com`

> 只放行趨勢抓取而不放行查證來源，等於讓流程停在「看得到標題、讀不到原文」——
> 那正是本 skill 來源分級護欄最不想要的狀態。兩組要一起開。

## 備援來源：Hacker News（可靠，帶互動數）

HN 本身偏科技，但 `--query` 搭財經關鍵字可撈到總經/金融科技/市場討論，且帶讚數與留言數可排互動。RSS 全失效時的穩定退路。

```bash
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --source hn --query "stock market"
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --source hn --query "Federal Reserve"
```

## best-effort 來源：Reddit 財經版

Reddit 近年常以 IP/UA 封鎖非瀏覽器請求（回 403）。抓不到時自動略過。帶讚數/留言數，能看散戶情緒。

```bash
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --source reddit
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --source reddit --subreddits stocks investing economics
python3 ~/.claude/skills/finance-post-studio/scripts/fetch_trends.py --source all --top 20
```

預設 subreddit 清單（`--source reddit` 時）：
`stocks`、`investing`、`StockMarket`、`wallstreetbets`、`economics`、`finance`、`Bogleheads`
可加：`SecurityAnalysis`、`personalfinance`、`CryptoCurrency`。

> Reddit 若持續 403，就靠新聞 RSS 與 HN；不必為它費心。

## 手動參考（不在腳本內，但很貼題材）

- **聯準會行事曆與公告**：FOMC 會議、會議紀要、主席談話——總經主軸的第一手事實。
- **行為金融研究**（Nature Human Behaviour / SSRN / 經典如 DALBAR 散戶報酬研究）：散戶進出場時點、處置效應、過度自信——register A 招牌「人性畫面」素材。
- **重要數據日**：CPI、非農、財報季——事件型 Hook 的天然時點。

> 聯準會貨幣政策 RSS（`Fed-Press`）已內建於 `sources.json`；要納更多 feed，直接加進 `scripts/sources.json` 的 `news_feeds` 即可。
