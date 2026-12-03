# 週報體格式

> 只在週報模式讀。共同原則、金融內容硬護欄在 `post-formats.md`；
> Insight 層、類比校準、使用者上傳資料規則在 `format-longform-common.md`，週報模式一併讀。
> 深度版升級件（Board Brief、決策日曆、翻轉條件、信心標記）定義在 `format-earnings-call.md` §法說會報告體，
> 那一組法說會報告與週報皆適用，週報要用時再讀。

---

## 週報體（台灣供應鏈週報，雙版同出，封閉式發行）

> 觸發：使用者要求「出一期週報」。導讀體的定期化＋結構化版：每則入選事件
> 先過**事件判讀 JSON**（`validate_intel.py` code 守門），再成文。
> 讀者：投資研究視角＋品牌商/BD 協作視角，**雙版同出、共用事實前段**。
> 骨架遵循媒體人三問：**What's new? → So what? → Implications**
> （supply chain / industry / geopolitical strategy 三軸）。

- **封閉式發行（MUST）**：本文體是**限定讀者的內部簡報**，不是社群貼文——
  報頭 MUST 標示「內部參閱｜限定讀者｜請勿公開轉載」；不產三平台版本、
  零 hashtag、零導流；語氣可比貼文更密，但仍散文段落。
- **結構（六節固定，對映三問）**：
  1. 本週三大訊號 — **What's new?** 每則 2 句內＋影響方向＋來源層級標註；
     只放「真正新的」數字或事件（source-critique 第五步：新資訊與舊敘事分開）
  2. 事件解碼 — **So what?** 共同脈絡，MUST 顯性覆蓋三軸：供應鏈結構、產業影響、**地緣戰略含義**
  3. 台灣供應鏈映射 — **Implications｜supply chain**（taxonomy 見 `scripts/taiwan_supply_chain.json`）
  4. 投資視角 — **Implications｜industry**：只寫鏈段層級受惠/風險結構，**不出個股名單**（紅線，validate_intel 會 WARN）
  5. 協作視角 — **Implications｜strategy**：供應缺口、切入點、應接觸的夥伴類型
  6. 追蹤指標 — CAPEX、政策文本、認證進度等下一步訊號
- **原則庫檢查點（MUST，成文後對照 `principle-library.md` 自評四條）**：
  - Taleb：漲跌未掛單一因果、無倖存者偏差式神準故事
  - Schwed：所有專家預測標明「觀點」並連同其誘因位置一起讀
  - Kay：至少一處問過「這在服務誰／對實體經濟造福什麼」
  - Rosling：數據壓過戲劇——標題誇大已攔截、未販賣急迫感
- **判讀流程（MUST）**：選 3~5 則 → 逐則讀原文查證 → 每則產出事件判讀 JSON →
  `python3 scripts/validate_intel.py items.json --archive`（FATAL 必修；封存到 `data/intel_log.jsonl` 供跨期追蹤）→
  `python3 scripts/fetch_evidence.py --check-intel items.json`（每則須有 status=OK 的證據紀錄，
  且宣告的 source_tier 與網域登錄表推導一致；FATAL 必修）→ 成文。
- **文體/長度**：主體純散文段落，約 1200~1800 字；其餘護欄（零 emoji/箭頭/條列/喊單、免責雙句、
  normalize＋validate_post 單檔）與導讀體相同（`format-digest.md`）。
- **節奏**：手動出刊（使用者說「出一期」才出）；跑穩三期後再評估排程自動化。
