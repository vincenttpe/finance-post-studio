（本次 register：B 分析體）

素材拆解
- 事實候選（可溯源）：全部來自我自己的 bible-study-generator repo（第一方開發紀錄，repo 未公開）。投影片工具只設「保留原文」時自行捏造了四處經文節號；一次整批補齊聖經語料的併節空白，兩道完整性檢查都報綠，語料裡卻多了六十二段重複經文，而判斷一節是不是併節只要看一個欄位、十秒的事；一份由模型憑記憶寫出整段經文的教材，警告裡只有兩條是真的記錯、讀起來完全通順；覆核工具讓「真作者、假內容」的兩句引文十秒內被看見；人名身分覆核裡有一組三個機器訊號全部指向合併，正確答案是不合併；工程踩坑目錄已記到第三十一條（`CLAUDE.md` 與 `docs/ENGINEERING_FAILURE_MODES.md`）
- 觀點區（轉述處理）：「急著裁掉判別者會付出更大的挽回成本」「AI 協作第一階段該擴大判斷力並把經驗留下，人力節省是熟練之後的事」是本文研判，樣本只有一個小團隊、一個領域；挽回成本沒有量化，文中以連鎖代價呈現而不寫數字
- 來源層級：第一層（作者本人 repo 的紀錄）。無第二、三層來源；刻意不引用任何「AI 裁員」新聞或顧問報告的數字
- 不採用的情緒敘事：「AI 會取代白領」與「AI 導入都是泡沫」兩端都不用；也不把企業裁員掛成單一因果，本文只談導入順序，不評論任何特定公司的人事決定
- 數字綁定：無（數字全部來自非公開 repo，`fetch_evidence.py` 抓不到，無法綁定；正文以「我自己 repo 的紀錄」明示出處與樣本限制）

## LinkedIn 版（中文）

一個 AI 產出的經文節號，和正確的只差一個數字，看起來完全合理，只有讀過那段經文的人會停下來。

這是我自己開發查經教材生成系統時的日常。投影片工具明明設了「保留原文」，還是自己捏造了四處經文節號。一次整批補齊聖經語料的空白，兩道完整性檢查都報綠，語料裡卻多了六十二段重複經文，而判斷那一節該不該補，懂的人看一個欄位，十秒的事。還有一次，三個機器訊號一致指向「這兩個人名是同一位學者」，答案是不是，機器錯得很有信心。

每一次抓到錯的，都不是更強的模型，是一個知道那一行在講什麼的人。

所以看到生成結果漂亮，就急著把有能力判別的人裁掉，省下的是看得見的薪水，付出的是看不見的挽回成本。錯的經文一旦進了語料，下游每一份教材都繼承它；要挽回，得先知道哪些教材用過那一版，要知道，得有人當初留下紀錄，而留紀錄的那個人，已經不在了⋯⋯

我不是說 AI 省不了人力。熟練通達之後一定可以，只是那是第二步，不是第一步。第一步該做的，不是縮編，而是擴大：讓同一個有判斷力的人，看得到原本看不過來的範圍，並把他每一次的判斷留下來。那個 repo 後來長出一份工程踩坑目錄，記到第三十一條，每一條都是某一次有人抓到錯，然後寫成下一次會自己亮燈的檢查。人會離開，檢查會留下。

但這有邊界。能碼化的經驗有限，「這一格該不該合併」「這個字是修訂還是錯字」，最後還是要人簽，所以 AI 的建議與人的裁定一律分欄放，人工那一格不替人簽。經驗能沉澱，判斷力不能外包。以上都來自我自己 repo 的紀錄，樣本只有一個小團隊，外推要打折。

一種剛裝好自動駕駛，就先把會開車的人請下車的概念。個人觀察，不構成投資建議，也不構成任何人事決策建議。

## LinkedIn 版（英文）

An AI-generated scripture reference that is off by a single number looks entirely plausible. Only someone who has actually read the passage stops.

That has been routine while building my own Bible study generation system. A slide tool set to preserve the original text still invented four verse references on its own. A bulk fill of gaps in the Bible text corpus passed both integrity checks and left sixty-two duplicated passages behind, when telling whether a verse should be filled at all takes someone who knows the source about ten seconds. In another case, three machine signals agreed that two author names belonged to the same scholar. They did not. The machine was wrong with great confidence.

Every one of those errors was caught not by a stronger model, but by a person who knew what that line was about.

So cutting the people who can tell right from wrong the moment the output looks good saves a visible salary and buys an invisible recovery bill. Once a wrong verse enters the corpus, every downstream study guide inherits it. Recovering means knowing which guides used that version, which means someone kept a record, and the person who would have kept it is no longer there.

I am not saying AI cannot save headcount. Once a team is fluent with it, it will. That is step two, not step one. Step one is not to shrink but to extend: let the same person with judgment cover ground they could never cover before, and make every judgment they make stay behind. That repo now carries an engineering failure catalogue thirty-one entries long, and each entry is a moment when someone caught a mistake and turned it into a check that lights up on its own next time. People leave. Checks stay.

There is a boundary. Only so much experience can be encoded. Whether two records should merge, whether a character is a revision or a typo, still needs a person to sign. So AI suggestions and human rulings sit in separate columns, and the human column is never filled in on anyone's behalf. Experience can be kept. Judgment cannot be outsourced. All of the above comes from my own repository, one small team in one domain, so discount accordingly before generalising.

Rather like installing autopilot and then asking the person who knows how to drive to step out of the car. Personal observation, not investment advice, and not advice on any staffing decision.

自我檢查：✅ 零 emoji/箭頭/條列 · ✅ 具體畫面開場（差一個數字的節號） · ✅ 一篇一個研判（先擴大與留經驗，節省人力是第二步） · ✅ 判斷層翻轉（抓錯的不是更強的模型而是懂行的人；第一步不是縮編而是擴大） · ✅ 連鎖代價（錯經文進語料到留紀錄的人已不在） · ✅ 洩重（十秒的事／請下車） · ✅ 比喻只在結論處 · ✅ 旁觀判決收尾 · ✅ 邊界與樣本限制揭露 · ✅ 非投資建議＋非人事決策建議 · ✅ 全形標點（已過 normalize）
