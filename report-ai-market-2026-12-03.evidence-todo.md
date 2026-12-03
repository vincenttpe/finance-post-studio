# AI 市場導讀（2026-12-03）補綁定清單

`report-ai-market-2026-12-03.md` 目前一個數字都沒有綁到證據紀錄。下面兩條指令要在**你自己的機器上**跑
（雲端工作階段裡 `fetch_evidence.py` 被隱私防護擋下，因為它預設把聯絡信箱帶進 User-Agent）。

下面 15 句引文都已在雲端用與 `_text_of` 相同的正規化規則（去 script/style、去標籤、空白收斂、**不解 HTML 實體**），
對 2026-12-03 抓到的頁面逐字比對過，全部找得到。表格列裡的 `&nbsp;` 是刻意保留的——工具不解實體，
所以引文必須照原始標記寫（與 `data/evidence/837ee57461b14137.json` 的 Oracle 前例同一個寫法）。
如果你抓到的頁面改版了，對不上的那幾句會以 FATAL 報出來，不會靜靜通過。

## 1. Nvidia 第三季新聞稿（一筆紀錄、13 個欄位）

```bash
python3 scripts/fetch_evidence.py 'https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-third-quarter-fiscal-2027' \
  --source-id nvda-q3fy27 \
  --field 'rev_q3=115.8 billion up 103%' \
  --quote 'rev_q3=revenue for the third quarter ended October 25, 2026, of $115.8 billion, up 20% from the previous quarter and up 103% from a year ago' \
  --field 'dc_rev_q3=107.6 billion up 110%' \
  --quote 'dc_rev_q3=Third-quarter revenue was $107.6 billion, up 21% from the previous quarter and up 110% from a year ago' \
  --field 'guide_q4=130.0 billion plus or minus 3%' \
  --quote 'guide_q4=Revenue is expected to be $130.0 billion, plus or minus 3%. NVIDIA is not assuming any Data Center compute revenue from China in its outlook.' \
  --field 'guide_extra_week=includes an additional week' \
  --quote 'guide_extra_week=outlook for the fourth quarter of fiscal 2027, which includes an additional week' \
  --field 'gm_q3=74.8%' \
  --quote 'gm_q3=GAAP and non-GAAP gross margins were 74.8% and 74.9%, respectively.' \
  --field 'gm_guide_q4=71.0% to 72.0%' \
  --quote 'gm_guide_q4=GAAP and non-GAAP gross margins are expected to be between 71.0% and 72.0%.' \
  --field 'net_income=65,287 / 31,910 / 183,297' \
  --quote 'net_income=Net income $ 65,287 &nbsp; $ 31,910 &nbsp; $ 183,297 &nbsp; $ 77,107' \
  --field 'ocf=48,253 / 23,750 / 122,675' \
  --quote 'ocf=Net cash provided by operating activities &nbsp; 48,253 &nbsp; &nbsp; &nbsp; 23,750 &nbsp; &nbsp; &nbsp; 122,675 &nbsp; &nbsp; &nbsp; 66,530' \
  --field 'receivables=81,033 / 38,466' \
  --quote 'receivables=Accounts receivable, net &nbsp; &nbsp; 81,033 &nbsp; &nbsp; 38,466' \
  --field 'inventories=39,724 / 21,403' \
  --quote 'inventories=Inventories &nbsp; &nbsp; 39,724 &nbsp; &nbsp; 21,403' \
  --field 'equity_purchases=58,100 / 4,952' \
  --quote 'equity_purchases=Purchases of equity securities &nbsp; (15,696 ) &nbsp; &nbsp; (3,706 ) &nbsp; &nbsp; (58,100 ) &nbsp; &nbsp; (4,952 )' \
  --field 'nonmarketable=65,528 / 22,251' \
  --quote 'nonmarketable=Non-marketable securities &nbsp; &nbsp; 65,528 &nbsp; &nbsp; 22,251' \
  --field 'lt_debt=32,371 / 7,469' \
  --quote 'lt_debt=Long-term debt &nbsp; &nbsp; 32,371 &nbsp; &nbsp; 7,469'
```

## 2. Nvidia 執行長異動公告（一筆紀錄、2 個欄位）

報告裡這一則沒有數字要綁，抓它是為了讓拆解「第一層」的宣稱有紀錄背書（否則 `TIER_CLAIM_UNBACKED`）。

```bash
python3 scripts/fetch_evidence.py 'https://nvidianews.nvidia.com/news/nvidia-announces-ceo-transition' \
  --source-id nvda-ceo-transition \
  --field 'ceo_resigned=resigned effective immediately' \
  --quote 'ceo_resigned=Jensen Huang has resigned as President, Chief Executive Officer, and a member of the Board, effective immediately.' \
  --field 'ceo_interim=Kress interim CEO' \
  --quote 'ceo_interim=has agreed to serve as Interim Chief Executive Officer'
```

兩條都 `status=OK` 之後，把 `data/evidence/` 新增的兩個 json commit 並推上
`claude/festive-feynman-2pbab8`，告訴我一聲，我把綁定填進報告並跑 `--check-post`。

## 報告數字與欄位對照

| 報告裡的數字 | 欄位 | 備註 |
|---|---|---|
| 1,158 億美元、年增 103% | `rev_q3` | |
| 1,076 億美元、年增 110% | `dc_rev_q3` | |
| 1,300 億美元、上下 3% | `guide_q4` | 「不假設中國」同一句 |
| 下一季多一週 | `guide_extra_week` | 「十四週」是 13＋1，屬推導 |
| 74.8%；71% 至 72% | `gm_q3`；`gm_guide_q4` | |
| 淨利 652.9／319.1 億美元 | `net_income` | |
| 營運現金流 482.5／237.5 億美元 | `ocf` | |
| 應收 810.3／384.7 億美元 | `receivables` | |
| 存貨 397.2／214.0 億美元 | `inventories` | |
| 買進權益證券 581.0／49.5 億美元 | `equity_purchases` | |
| 非上市證券 655.3／222.5 億美元 | `nonmarketable` | |
| 長期負債 323.7／74.7 億美元 | `lt_debt` | |

填綁定時我會順手把那張表改成來源原本的「百萬美元」寫法（65,287 而不是 652.9 億）。
帶「億」的數字對不上時只是 WARN（單位換算），寫成來源原字才是會被 FATAL 擋下的強比對——
這是 `report-semiconductor-2026-09-24.md` 寫「28,499 百萬美元」的同一個理由。

**不會綁、也不該綁的數字**：
- 推導值（74%、67%、47%、每週 89.1／92.9 億美元、季增約 4% 與 12%）會標「本報告推導」。
- 第三層轉述（Oracle 約 200 億美元與 7% 至 8.65%、OpenAI 300 億降到 200 億、Amazon 130 億美元、
  股價跌約四分之一）維持轉述語氣。

這兩類 `--check-post` 會報 `NO_BINDING` WARN，那是正確的狀態。
