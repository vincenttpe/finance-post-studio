---
name: finance-post-studio
description: 用使用者本人的語氣產出金融市場觀察社群貼文（LinkedIn、Facebook、Threads 三版本），可在「沉思散文＋價值反思」與「專業財經分析」兩種 register 間切換；另有四種長文：新聞導讀、週報、單一公司法說會報告、追蹤日誌。可先抓財經新聞 RSS／社群熱門市場話題供挑選（Level 2）。使用者要你分析最新或最熱門的財經新聞、多角度拆解一則市場事件、出一期週報或某公司法說會報告時也用這個 skill，即使沒有說「貼文」。不用於非金融題材的貼文（那是 ai-post-studio）、個人投資組合或買賣建議、純資料查詢。當使用者想寫金融/市場/投資觀察貼文、想出一期新聞導讀、發想市場主題、或輸入 /finance-post 時觸發。
---

# Finance Post Studio

把「找市場話題 → 撰寫專屬貼文」封裝成一鍵流程，是 `ai-post-studio` 的金融市場姊妹版。語氣忠於使用者本人，並可依需求在兩種 register 間切換（見 `references/tone-of-voice.md`），絕不套用喊單／財經網紅式模板。

## 何時用
- 使用者想寫一篇金融市場／投資／總經觀察貼文
- 使用者「不知道寫什麼」，想先看市場熱門話題
- 使用者直接給一個市場主題要求成文
- 使用者想出一期「新聞導讀」（策展長文，走下方導讀模式）
- 使用者輸入 `/finance-post`

---

## 載入順序

1. 讀 `references/voice-profile.md` — **語氣契約：真實貼文歸納、結構骨架、反例、生成前自檢（非選讀）**
2. 讀 `references/tone-of-voice.md` — 雙 register 語氣規則（規則層；與第 1 條衝突時，以第 1 條為準）
3. 讀 `references/post-formats.md` — 三平台格式規則 ＋ 金融內容護欄（所有模式都讀）
4. 讀 `references/source-critique.md` — **敘事拆解與來源分級護欄（撰寫前必過，不被表面訊息左右）**
5. 讀 `references/principle-library.md` — 四本經典的判斷原則（Taleb／Schwed／Kay／Rosling；滲進視角，不掉書袋）
6. 需要金融題材落地示意時讀 `references/reference-posts.md` — ⚠ 多為「初始種子」鷹架，非真實語料，**不可當語氣基準**
7. 進入長文模式時追加讀該模式的格式檔（三平台貼文不讀，省下每次載入量）：
   - 導讀：`references/format-digest.md`
   - 週報：`references/format-weekly.md`
   - 法說會報告、追蹤日誌：`references/format-earnings-call.md`
   - 以上四種都要再讀 `references/format-longform-common.md`（Insight 層、判讀體例與類比校準、使用者上傳資料規則）


---

## Register 選擇（每次撰寫前先決定）

本 skill 內建兩種聲音，預設依下列規則自動選，使用者明講則以使用者為準：

- **A. 沉思散文＋價值反思（預設）**：市場事件當入口，貪婪/恐懼/羊群/管家職分/不被己利迷失等價值反思當出口，謙卑自問＋縮小願望收尾（見 voice-profile §五）。延續 `ai-post-studio` 的辨識度。
- **B. 專業財經分析**：數據導向、中性客觀、像專業 newsletter。事件 → 數據 → 脈絡 → 可能影響 → 風險/不確定性揭露。**仍零 emoji、零喊單、零保證**。

自動選法：題目偏「一個值得反思的對比/人性畫面」走 A；題目偏「純數據事件、要的是研判脈絡」走 B；使用者說「分析一下」「中性一點」走 B，說「加點反思」「像平常那樣」走 A。**不確定就走 A、直接產出，在輸出末尾標註一行「可改 B 分析體」**（不卡流程、不在開頭反問）。

---

## 流程

下面所有指令的 `scripts/…` 都相對於這個 skill 的根目錄（`SKILL.md` 所在的資料夾）；skill 裝在哪裡、是不是 symlink 都一樣，先 `cd` 到那裡再跑。

### Level 2 — 找市場話題（使用者沒有指定主題時）

1. 跑趨勢抓取腳本（預設走可靠的財經新聞 RSS）：
   ```bash
   python3 scripts/fetch_trends.py
   # 過濾關鍵字：--query "Fed"／"inflation"／"NVDA"
   # 改抓社群討論（best-effort）：--source reddit
   # HN 財經討論：--source hn --query "stock market"
   ```
   來源細節見 `trend-sources.md`；新增/調整 feed 與 subreddit 改 `scripts/sources.json` 即可（找不到該檔會自動 fallback 內建預設）。
2. 把回傳的排序清單呈現給使用者，**請使用者挑一個**（或自己給主題）。
   - **數字來源門檻（MUST）**：選題後若貼文要寫**具體數字**（漲跌幅、估值、點位），因預設抓的是媒體 RSS（第三層），先補第一手來源（財報/官方數字）或請使用者提供；無法證實就改定性描述，**不寫死**（呼應 `source-critique.md` 來源分級）。

     **層級與引文用 code 定案（MUST，勿靠自覺）**：要寫進貼文的每個具體數字，先跑一次證據擷取，
     由網域登錄表推導層級、並強制引文真的出現在抓回的內容裡：
     ```bash
     python3 scripts/fetch_evidence.py <URL> \
       --field share_anthropic=40 --quote "share_anthropic=40% of enterprise LLM API spend"
     ```
     抓 SEC 需要使用者自己設好環境變數 `FPS_CONTACT_EMAIL`（SEC 要求 User-Agent 帶聯絡方式）；
     沒設會回 403。那是身分問題，不要替使用者填信箱，請他設定後再抓。

     同一個數字有兩個來源時，用 `compare_evidence.py a.json b.json` 判定，**不要自己比**：
     它會先擋掉抓取失敗與脈絡不同（不同地區／語言／登入狀態的值不可相比），
     `CONFIRMED` 才算交叉驗證通過，`MISMATCH`／`NEEDS_REVIEW` 一律轉人工，不自行選邊。

     擷取成功後，**把紀錄 id 與欄位名綁到那個數字上**（`data/evidence/<id>.json` 的檔名即 id，
     欄位名就是 `--field 名=值` 的那個名）：正文行內寫 `[evidence:<id>#<欄位名>]`，
     或收在素材拆解的「數字綁定」列（見步驟 0）。
     成文後用 `fetch_evidence.py --check-post <草稿>` 查核——**綁定是這條 MUST 唯一可被機器
     檢查的形態**；只寫「根據財報」之類的字眼，`validate_post.py` 的 `NUM_NO_SOURCE` 就會被
     抑制，而那個字眼可以是編的。

     `status` 不是 `OK`（EGRESS_BLOCKED／HTTP_FORBIDDEN／LOGIN_REDIRECT／CHALLENGE_PAGE／TOO_SHORT）
     一律視為**擷取失敗，不是資料變更**——該數字當作沒查到，改定性描述或請使用者提供，
     **不得因為抓不到就退回用搜尋摘要寫死數字**。
   - 使用者把選題交給你時（「最新的」「聲量最大的」「你挑」），自己選一則直接往下寫，不要停下來反問；在輸出裡列出落選的候選與選它的理由，讓使用者一眼能改題。
3. 若回傳空清單（無網路/feed 失效/限流/環境的網路政策擋下來源）：先試 `--source hn`；仍然是空的而手上有網路搜尋工具，就用搜尋選題。搜尋結果與摘要一律是第三層，只當選題索引：用來決定寫哪一則、去哪裡找第一手原文，裡面的數字不進正文。兩條路都不通才請使用者直接給主題。不論走哪條，在自我檢查寫明選題沒有經過 `fetch_trends.py` 與原因；**不要假裝抓到資料，也不要自己編造行情數字**。

### Level 1 — 撰寫貼文（核心）

拿到主題後：

0. **敘事拆解（動筆前先做）＋可審計產物**：依 `source-critique.md` 對手上素材跑「五步事實／觀點拆解」＋判定來源層級。把「事實候選（可溯源數字/事件）」與「觀點區（看好/預期/恐怕等推論）」分開；只讓第一層原始資料當事實寫進貼文，第二、三層一律用「某某認為／某報導指出」轉述。寫作時自己也不複製六大操弄手法（標題黨、事後歸因、幸存者偏差、循環論證、模板化、陰謀恐慌）。

   **把拆解收斂成一段可審計的中間產物**（讓 `source-critique.md` 不只是理念），用以下短格式，附在三版貼文「之前」（預設每列一行；使用者要詳細再展開）：
   ```
   素材拆解
   - 事實候選（可溯源）：…
   - 觀點區（轉述處理）：…
   - 來源層級：第幾層（多數趨勢 RSS = 第三層）
   - 不採用的情緒敘事：…（指明哪個標題框架/單一因果被我擋掉）
   - 數字綁定：<正文的數字> [evidence:<紀錄 id>#<欄位名>]；…（沒有具體數字就寫「無」）
   ```

   **數字綁定那一列是什麼**：`<id>` 就是 `fetch_evidence.py` 落地的紀錄檔名
   （`data/evidence/<id>.json`，即內容雜湊前 16 位），不是另一套編號。正文要寫死的每個
   具體數字都要綁得到一筆——正文行內直接寫 `[evidence:<id>]` 也算（報告體建議行內，
   貼文建議收在這一列，因為散文裡塞 id 會壞掉語氣，Threads 還有 500 字上限）。
   **`#欄位名` 要帶上**（`[evidence:abc123…#capex]`）：帶了才會要求數字出現在那筆紀錄的
   **那個欄位**裡。不帶也算綁定，但那是弱形態——只擋得住「這個數字不在這份來源裡」，
   擋不住「同一個數字、不同對象」（一筆多欄位紀錄裡別的欄位剛好有同一個數字）；
   `--check-post` 會用一行 `BINDING_NO_FIELD` 提醒還有幾個是弱形態。
   ⚠️ 拆解區塊在驗證時是被遮蔽的（「別靠拆解充數」），**綁定列是唯一例外**，
   理由是它不是被當文字讀的出處宣告，而是要去 `data/evidence/` 解析的鍵——解析不到就是 FATAL。
1. 依上方規則決定 register（A 沉思體／B 分析體）。
2. 依 `tone-of-voice.md` 的對應結構撰寫。
3. 依 `post-formats.md` **同時產出三個版本**：LinkedIn / Facebook / Threads。
4. 內容要求：
   - 以**具體市場事實/數據/畫面 + 意外反差**開場（不用抽象大道理）。
   - register A：市場觀察與**價值/信仰反思熔成一條線**；register B：研判與**風險/不確定性誠實揭露**熔成一線。
   - 收尾：A 用自問句＋縮小願望（「只是」「但總不好」）；B 用開放觀察點。不下喊單或 CTA。
5. **全形標點正規化（MUST，code 強制，不靠自覺）**：三版草稿寫好後，**務必把每一版實際過一次** `scripts/normalize_punctuation.py`，用程式把鄰接中文的半形標點轉全形（`5.6`、`1,000`、`12:30`、URL、股票代號自動保留）。做法：把草稿寫進暫存檔再跑，**呈現給使用者的是腳本輸出、不是自己手打的版本**。
   ```bash
   python3 scripts/normalize_punctuation.py /tmp/draft.txt
   # 或驗殘留：... normalize_punctuation.py --check /tmp/draft.txt
   ```
   > 全形標點是確定性轉換，LLM 手打不穩定；這一步把它收斂成程式規則，等同主專案「硬規則用 code 強制」的原則。
6. **輸出守門（MUST，code 驗證優先於自覺）**：三版正規化後合成一個暫存檔，依序過三道關卡。各代碼的意思、數字偵測認哪些寫法、已知漏抓，都在 `references/output-gates.md`；報出 WARN／INFO 或要寫帶綁定的數字時去讀，不要憑印象解讀代碼。
   ```bash
   python3 scripts/validate_post.py --bundle /tmp/three_versions.txt        # 語法層
   python3 scripts/fetch_evidence.py --check-post /tmp/three_versions.txt   # 紀錄層，有綁定就跑（MUST）
   python3 scripts/publish_copy.py <正本.md> --section 中文                  # 要貼出去的那一份（MUST，不要手剝）
   ```
   - `validate_post.py`：FATAL（emoji／箭頭／標點殘留／三平台缺版本／LinkedIn 超過 3,000 字元）修完才能交付；WARN 與 INFO 逐項看過，該改就改，判斷不必改的在自我檢查裡說明。驗證檔放三版內文即可，素材拆解與自我檢查行會被自動遮蔽。
   - `--check-post`：驗的是紀錄在不在、`status` 是不是 `OK`、數字有沒有出現在引文裡、層級夠不夠寫死。它只能證明「某個快照裡有這個數字」，所以層級那一關才是重點。
   - `publish_copy.py`：正本帶著 `[evidence:…]`、素材拆解與自我檢查，三者都不能貼上公開平台；這支先驗正本再剝標記，其餘一個字不動。預設只印到 stdout，產出的檔案不進版控。
   - 證據工具跑不起來時（環境擋下抓取，或工具本身被拒絕執行）：照實告訴使用者，正文不寫任何具體數字。自己讀過第一手原文也一樣，沒有紀錄就沒有綁定，讀過只夠支撐定性描述；在自我檢查寫明 `--check-post` 未跑與原因。
7. 跑下方自我檢查，附在輸出末尾。

### 導讀模式（使用者要求「導讀」時，取代三平台輸出）

產出單篇策展長文。**先讀 `references/format-digest.md` 與 `references/format-longform-common.md`**（規格在這兩份，不在 `post-formats.md`），流程差異：

1. 選題用 preset 抓多關鍵字 OR 過濾：
   ```bash
   python3 scripts/fetch_trends.py --preset taiwan-supply-chain --top 12
   ```
   preset 定義在 `scripts/sources.json` 的 `query_presets`，新讀者群/新主題直接加一組即可。
2. 選 2~3 則**互相成脈絡**的事件，逐則讀原文查證（fetch 清單只是索引），
   查證結果以 `fetch_evidence.py` 留下證據紀錄與快照；
   讀不到原文的降為定性引用並在文中明說層級。第一手來源（公司新聞稿/官方數據）能查就查，
   查了沒有也要在文中誠實揭露（例如「官網僅見財報，未見獨立新聞稿」）。
3. 敘事拆解與素材拆解產物（上方步驟 0）照常，附在導讀之前；
   若使用者的提問自帶前提敘事（如「勝負已反轉」），要放進〈風險與反方〉誠實檢驗，不直接放大；
   自帶類比時（「下一個台積電」「像 2008」）另依 `format-longform-common.md` §類比校準寫出該類比隱含的等價命題與失效指標。
4. 標點正規化照常；輸出守門改跑**單檔**（不加 `--bundle`）：
   ```bash
   python3 scripts/validate_post.py /tmp/digest.txt
   ```
   > 單檔模式會額外檢查來源層級：導讀本文（本期選讀節）未逐則標「第一/二/三層」會 WARN `NO_TIER`。
   > 檢查前素材拆解區塊已遮蔽，故驗證的是本文而非拆解裡的層級標記——別靠拆解充數。
5. 自我檢查清單照用，「三版同出」與「`--bundle`」兩項以「單檔 validate」替代。

### 週報模式（使用者要求「出一期週報」時）

導讀模式的定期化＋結構化版。**先讀 `references/format-weekly.md` 與 `references/format-longform-common.md`**，差異只在兩點：

1. 每則入選事件 MUST 先產出**事件判讀 JSON**（欄位定義見 `scripts/validate_intel.py` 檔頭；
   enum 事實來源為 `scripts/taiwan_supply_chain.json`），過 code 守門後才成文：
   ```bash
   python3 scripts/validate_intel.py /tmp/items.json --archive
   ```
   FATAL（缺欄/enum 錯/層級錯/`event_date` 格式錯）必修；WARN 人判兩件：TICKER_HINT
   ——**投資/協作視角只寫鏈段、不出個股**是產品紅線；FUTURE_DATE——日期晚於今天。

   **兩個欄位容易填錯**：`event_date` 是**事件發生日**（報告與公告用發布日），不是抓取日
   也不是入庫日，格式只收 `YYYY-MM-DD`。`companies` 是這則事件的公司主體，**沒有主體
   （總體數據、政策、產業統計）就寫空陣列 `[]`，不可以省略欄位**——空陣列是「查過而沒有」，
   缺欄位是「沒人查過」，兩者在 `docs/POSITION_TABLE.md` 的公司線一節要分得開。公司名
   刻意沒有 enum，所以**沿用檔案庫裡已經在用的寫法**：換一種寫法會多出一條公司線，
   而折疊提示只看得出大小寫與全半形的差異，看不出「台積電 vs TSMC」。
2. 判讀通過後自動封存 `data/intel_log.jsonl`（source_url 去重），累積跨期事件庫；
   寫「事件解碼」時可回讀檔案庫對照前幾期訊號。

   **封存這一刻由 pre-commit 守門（裝一次就好）**：
   ```bash
   python3 scripts/pre_commit_gate.py --install
   ```
   之後只要 commit 動到 `data/intel_log.jsonl`，**新增的每一行**都必須同時通過
   schema 守門與證據守門（有 status=OK 的證據紀錄、宣告層級與網域登錄表推導一致），
   否則擋下 commit。只驗新增行，不重驗歷史——讓舊資料擋住新 commit 只會逼人
   `--no-verify` 繞過，反而把守門整個廢掉。
3. 週報是**封閉式發行**（內部參閱、限定讀者、報頭標示、不產社群版本），
   骨架遵循三問框架（What's new? / So what? / Implications 三軸），
   成文後對照 `principle-library.md` 跑四條原則庫檢查點——
   兩者細節見 `format-weekly.md`。

### 法說會報告模式（使用者要求「某公司法說會報告」時）

單一公司財報/法說事件的專題深掘。**先讀 `references/format-earnings-call.md` 與 `references/format-longform-common.md`**。使用者要求「出追蹤日誌」時讀同兩份（§追蹤日誌體）。流程要點：

1. 數字 MUST 追到第一層（公司新聞稿/IR 頁；逐字稿或使用者上傳資料可補充，上傳資料依
   `format-longform-common.md` §使用者上傳資料規則標注層級與公開性）。
2. 抽出「公司自己強調的重點項目」，沿供應鏈軸＋客戶軸展開，逐格標 Insight 強度
   （`format-longform-common.md` §Insight 層）。
3. 事件判讀入庫、素材拆解、標點/輸出守門與雙免責照常（單檔 validate）。

---

## 自我檢查清單（每次輸出都自評並附結果）

逐項打勾，任一不過就重寫：

- [ ] **零 emoji**、零箭頭符號、零項目符號條列作為主體（分析體可用少量分段，但不堆條列）
- [ ] **市場事實/數據/畫面開場**，非抽象大道理或標題金句
- [ ] register 內部一線到底（A：市場×價值熔合；B：研判×風險揭露熔合），非拼貼
- [ ] 收尾是**A：自問＋縮小願望／B：開放觀察點**，**沒有** CTA 或喊單（中文：買進／賣出／快上車／必漲；英文：guaranteed returns／no-brainer／price target 之類，偵測器兩種語言都看，英文走詞界比對故 `buyers`、`Buy-side`、`long-term` 不會誤中）
- [ ] **沒有投資建議**：不給具體買賣指令、不喊目標價當建議、不保證報酬；帶一句低調的「非投資建議」免責
- [ ] 不販賣 FOMO、不製造恐慌、不浮誇、不油
- [ ] **已做敘事拆解**：事實與觀點分開、判明來源層級，貼文沒被原始素材的標題情緒框架牽著走
- [ ] **不複製操弄手法**：沒有事後硬掛單一因果、沒有幸存者偏差的神準故事、沒有陰謀恐慌敘事
- [ ] **數字誠實**：未經來源證實的行情/數據一律不寫死；不確定就用定性描述
- [ ] **標點已過 `normalize_punctuation.py`**（不是手打）：鄰接中文的標點全形（，、。「」？……），`5.6`/`1,000`/`12:30`/URL/股票代號保留半形；`--check` 零殘留
- [ ] **拆解產物已附**：素材拆解 5 列（事實候選／觀點區／來源層級／不採用的情緒敘事／數字綁定，無數字寫「無」）出現在貼文之前
- [ ] **數字已綁證據**：寫死的具體數字都有 `[evidence:<id>]`（正文行內或素材拆解的綁定列），
      且已過 `fetch_evidence.py --check-post`（FATAL=0）；沒綁的數字已改成定性描述
- [ ] **已過 `validate_post.py --bundle`**：FATAL=0；WARN/INFO 逐項檢視過
- [ ] 立場謙卑（揭露自身限制與盲點）
- [ ] 信仰內容（若用 A）：個人見證語氣、不做神學斷言、不預設宗派

輸出末尾附一行 `自我檢查：`，列出已通過的項目；未通過或無法確認的項目照實寫出並說明原因（例：`自我檢查：✅ 零 emoji/箭頭 · ✅ 非投資建議 · ⚠️ 第二段營收數字只有第二層來源，已改轉述`）。

> **validator 是地板、不是證明**：`FATAL=0` 只代表沒踩到硬雷，不代表文章好或誠實。語意層（數字是否真的可溯源、事實與觀點是否真的分開）仍須自判；**別為了通過檢查而寫**——湊 ✅、硬塞免責句、只避開 FATAL 字元，都是把驗證器當成目標的獎勵欺騙（reward hacking），驗證器與判斷不可互相取代。

### 規則執行層級（哪幾條有 code 撐、哪幾條只靠自覺）

完整的層級表在 `references/output-gates.md` §規則執行層級。動筆時記得三件事：

- 真正擋得下交付的只有標點正規化、`validate_post.py` 的 FATAL、三平台齊全、事件判讀 JSON 欄位，以及**已綁定**數字的 `--check-post`。
- 一個數字都沒綁的貼文不在任何閘門裡：`NUM_NO_SOURCE` 只看有沒有出處字眼，而「根據財報」四個字可以是編的。所以驗證器綠燈不等於「數字追到第一層」。
- 載入順序、register 選擇、拆解有沒有真的做、原文有沒有真的讀，全部沒有程式在看，只能靠自己。

---

## 邊界與原則

- **語氣優先於互動**：寧可保留辨識度，也不為衝流量套用喊單/網紅模板。
- **非投資建議**：本 skill 只產「觀察與反思」初稿，不構成任何買賣建議；具體決策由使用者自行負責。
- **不編造數字**：行情、漲跌幅、估值等數據若未由抓取結果或使用者提供證實，一律不寫死，改用定性語言或請使用者補上。
- **不自動發布**：本 skill 只到「產出貼文」，複製貼上由使用者決定。
- **產出物存放處**：要留檔的貼文正本放 `outputs/posts/`，導讀／週報／法說會報告放 `outputs/reports/`，不放在 skill 根目錄。根目錄是 skill 本體，安裝時會整個帶走；`tests/test_skill_reachability.py` 會擋根目錄多出的 `.md`。
- **新增範本即演進語氣**：使用者貼新範本時，更新 `reference-posts.md`，必要時校準 `tone-of-voice.md`。
- **MUST 只留給有程式檢查的規則與產品紅線**：其餘規則用平述句加理由。大寫到處都是就不再顯眼，而且會讓沒有任何東西擋的規則讀起來跟擋得住的一樣重。新增規則時照這個分法，上限由 `tests/test_skill_reachability.py` 的棘輪顧著。
- **護欄從嚴增列（避免對齊稅）**：能碼化的硬規則優先用 code 強制；不能碼化的軟護欄，新增前先問「是否值得占 prompt 預算」，寧刪勿疊——護欄過度堆疊會讓語氣變僵、換不到等值的品質，那是對齊稅。
