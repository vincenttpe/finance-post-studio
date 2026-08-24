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

> ⚠ RSS 端點偶有改版/失效。腳本對每個 feed 採 best-effort，失敗自動略過並在 stderr 標示。若全部 feed 都拿不到（無網路/全失效），**不要編造行情**，改用下面的 HN 備援或請使用者直接給主題。新增/替換 feed：編輯 `scripts/sources.json` 的 `news_feeds`（缺檔時腳本 fallback 內建預設）。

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
