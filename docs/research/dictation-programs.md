<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #175 哪些中文聽寫程式在聽寫之後提供候選，候選從哪裡來

狀態：**文獻與原始碼調查**（2026-12-24）。題目：文字已經出來之後，使用者能不能替聽錯的詞挑另一個候選？候選來自讀音、語言模型、辨識器自己的其他答案，還是大型語言模型的改寫？
相關：#229（同音字校正）、#242（修正視窗裡選字）、[`homophone-context.md`](homophone-context.md)。

**沒有試用任何一個程式。** 本文只讀官方說明、更新紀錄、原始碼與少數報導，所有連結都在 2026-12-24 打開。

**用語**：候選（candidate）、辨識器自己的其他答案（n-best）、大型語言模型（LLM）、臺灣口音合併（把 zh/z、ch/c、sh/s、ing/in、eng/en 等當成同一個音）。

**來源標記**：[文件] = 作者或廠商自己的說明、更新紀錄；[原始碼] = 讀了程式碼（附 commit）；[第三方] = 報導或封存的舊文件；
[未記載] = 找過，沒有找到，**不等於「沒有這個功能」**。「（中國）」= 中華人民共和國的公司或模型；本專案不使用它們的權重與資料。

## TL;DR

- **「聽寫之後從候選裡挑」不是新的想法，而且繁體中文已經有開源的程式在做。**
  最接近 #242 操作方式的是[聲聲慢 SpeakSlow](https://github.com/Jeffrey0117/SpeakSlow)（臺灣繁體、Apache-2.0）：在結果面板選取任一段（最多 20 字），就列出數個候選，點一下換掉；候選由 LLM 依上下文提出（可接本機的 Ollama），不檢查讀音 [原始碼]。
- **把辨識器的 n-best 給使用者挑，也已經有了**：[zhtw-voice-typing](https://github.com/Harrison-Chiu/zhtw-voice-typing)（臺灣繁體、MIT）把沒把握的字畫底線，點了列出 beam search 其他結果在那裡寫了什麼 [原始碼]。
- **選取錯詞、得到多個依讀音與上下文排序的候選**：[LocalDictation](https://github.com/armyja/LocalDictation)（簡體、Windows、離線；原始碼公開，沒有找到授權）已經做了，候選限於個人詞庫、附近文字與內建術語，不看聲調 [原始碼]。
- **最接近 #229 同音檢查的是 [talk2cli](https://github.com/ccyu015/talk2cli)**（臺灣華語、MIT、預覽版）：聽寫後由本機 LLM 自動提出的建議要通過同音檢查（不看聲調，zh/z、ch/c、sh/s 視為同音），每個錯詞只留一個；字典、固定詞表與超過 360 字時的建議走別的路，不受這些限制 [原始碼]。
- **Windows 的「語音存取」支援 zh-TW**（2025 年 3 月起在測試版提供），辨識在電腦上做；它的更正指令會列出編號的替代文字 [文件]。微軟沒有寫明這個功能在中文裡是否可用：中文說明頁的例子是英文，指令的譯名也不一致。候選從哪裡來也沒有寫。
- **據 2020 年 7 月的報導，訊飛輸入法（中國）的「語音候選詞」會標示可疑處，點了出現同音、近音候選**；現況未查證 [第三方]。
- **聲調與臺灣口音合併都已經有人用在開源程式裡**：[聽字](https://github.com/skydreamer0/tingzi)用在注音選字，[f8-voice-input](https://github.com/youky0822/f8-voice-input) 用在聽寫後的自動替換，[UTUVO Type](https://github.com/mickyyang-1407/utuvo-type) 在臺北捷運站名上合併口音 [原始碼]。
- **沒有找到**把這些放在一起的開源程式：選取聽寫結果的任一段，得到多個依讀音產生、考慮聲調與臺灣口音、再由本機模型排序的候選（條件與限制見 §4）。

## 1. 聽寫之後提供候選的程式

### 1.1 是什麼、怎麼挑、候選從哪裡來

| 程式（查看的版本） | 性質與系統 | 使用者怎麼得到候選 | 候選的來源 |
|---|---|---|---|
| [Windows 語音存取](https://support.microsoft.com/en-us/accessibility/windows/voice-access/correct-text-with-voice)（說明頁，無版本） | 商業；Windows 11 22H2 以後；維護中 | 用說的：「Correct that」或「Correct〈文字〉」，也可先選取；出現編號清單，說號碼。官方建議一次改一個詞 [文件] | [未記載] |
| [Windows 語音辨識](https://support.microsoft.com/en-gb/accessibility/windows/voice-access/dictate-text-using-speech-recognition)（舊） | 商業；2024 年 9 月起在 Windows 11 22H2 以後由語音存取取代 [文件] | 用說的：「correct that」，開啟 Alternates 面板，說號碼 [文件] | [未記載] |
| [Word 聽寫](https://support.microsoft.com/en-us/word/dictate-your-documents-in-word-for-the-web)（網頁版的說明） | 商業；Microsoft 365 | 可能聽錯、而且有替代文字的詞下方有標記 [文件] | [未記載] |
| [macOS 聽寫](https://support.apple.com/zh-tw/guide/mac-help/mh40584/mac)（macOS 27 的說明） | 商業 | 不確定的文字有藍色底線，按一下選替代文字 [文件] | [未記載]；例子是同音詞 flour／flower |
| [Apple 語音控制](https://support.apple.com/zh-tw/guide/iphone/iph2c21a3c88/ios)（iOS 的說明） | 商業 | 「某些語言」裡，有多個詞的發音符合時，全部顯示在螢幕上，點一下選 [文件] | 讀音相符的詞 [文件]；哪些語言 [未記載] |
| [Google 文件語音輸入](https://support.google.com/docs/answer/4492226) | 商業；網頁 | 某些詞有灰色底線，按右鍵看替代清單 [文件] | [未記載] |
| [Gboard 進階語音輸入](https://support.google.com/gboard/answer/11197787) | 商業；Pixel 6 以後 | 點聽錯的詞，選建議的替代詞，也可重說、打字或拼出來 [文件] | [未記載] |
| [訊飛輸入法（中國）](https://news.mydrivers.com/1/699/699327_all.htm)（2020-07 的報導；Android 9.1.9671、iOS 9.1.2930） | 商業；手機 | 可能有誤的地方標成藍色，點了之後候選列出現可替換的結果；要在設定打開「語音候選詞」[第三方] | 「同音、近音或英文」，並稱用到語意 [第三方] |
| [搜狗輸入法（中國）](https://m.jiemian.com/article/13948227.html)（20.0，2026-01） | 商業；手機 | 對「他她它」、「的地得」這類易混音提供候選與替換 [第三方] | 易混音；做法 [未記載] |
| [聲聲慢 SpeakSlow](https://github.com/Jeffrey0117/SpeakSlow)（v1.0.41，`eae2837`） | 開源 Apache-2.0；Windows、macOS、Linux；維護中 | 在結果面板選取任一段（最多 20 字），跳出候選小視窗，點一下換掉；也可自己輸入 [原始碼] | LLM 依整句提出 3 到 5 個，最多留 6 個；沒有讀音檢查，也沒有分數 [原始碼] |
| [zhtw-voice-typing](https://github.com/Harrison-Chiu/zhtw-voice-typing)（`376b026`） | 開源 MIT；Windows；作者說自己每天使用 | 沒把握的字畫底線，點了列出其他辨識結果 [文件]；不能自己選範圍 | **辨識器的 n-best**：beam search 其他結果和採用的文字不同的地方，每處最多 3 個 [原始碼] |
| [LocalDictation](https://github.com/armyja/LocalDictation)（`f752470`） | 原始碼公開，沒有找到授權；Windows，另有手機端；維護中 | 在輸入框選取錯詞，按 F9，從清單挑；可選「只改這次」或「改這次並記住」[文件] | 個人詞庫、附近文字、記住的修正與內建術語裡讀音相近的詞；依拼音相似度、附近是否出現、使用次數與過去的確認排序 [原始碼] |
| [PurrType](https://github.com/355070xx/PurrType)（v0.1.7，`9e66d1e`） | 開源 MIT；macOS 輸入法；語音是 Beta | 語音結果的候選列，直接點選；不能自己選範圍 [文件] | 先用 Apple 語音辨識的其他結果；沒有時，從句尾往前找**一個字**，列出同音字與內建字典裡的字，最多 5 個 [原始碼] |
| [犀術 XSIME](https://github.com/scholay-xsime/xsime)（v1.2.1，`c8a39e7`） | 開源 Apache-2.0；五個平台，語音只在 iOS 鍵盤上、實驗性；維護中 | 語音結果排成一格一格的詞，移到哪一格就列出那一格的候選 [原始碼] | **辨識器的其他答案**：Apple 語音辨識每一段的 `alternativeSubstrings` [原始碼] |
| [如流 PhraseFlow](https://github.com/BurntRoses/PhraseFlow)（v1.2.3，`cd2e34a`） | 原始碼公開，**沒有找到授權**；macOS、Windows | 證據不足的地方提供候選寫法，可點選替換、批次確認或撤銷 [文件] | 辨識結果、發音、上下文與詞庫 [文件] |
| [talk2cli](https://github.com/ccyu015/talk2cli)（v0.2.0-alpha.4，`5581fef`） | 開源 MIT；Windows；維護中 | 「辨識與學習」視窗列出「待確認 原詞 → 建議」；也可反白一段，按「AI 校對」[文件]、[原始碼] | LLM 提出、再過同音檢查；使用者字典裡的同音詞；記住的修正；固定的術語表與拼法相近的英文（§2）[原始碼] |
| [vinput](https://github.com/vinput-universe/vinput)（原名 fcitx5-vinput；3.0.1，`19c7895`） | 開源 GPL；Linux 的 Fcitx5、Fcitx4、IBus；維護中 | 辨識後若結果不只一種，跳出輸入法的候選選單，選**整句** [文件] | 原始辨識文字，加上 LLM 的多個改寫；沒有用到讀音或 n-best [原始碼] |

### 1.2 聲調與口音、學習、在哪裡處理、繁體中文

| 程式 | 聲調、口音合併 | 從修正中學習 | 在哪裡處理 | 臺灣的繁體中文 |
|---|---|---|---|---|
| Windows 語音存取 | [未記載] | 使用者詞彙；更正之後可以把詞加進去 [[文件]](https://support.microsoft.com/en-us/accessibility/windows/voice-access/history-of-voice-access-updates) | 辨識在電腦上 [文件]；候選 [未記載] | 支援 zh-TW，[2025-03-17 起在測試版提供](https://blogs.windows.com/windows-insider/2025/03/17/announcing-windows-11-insider-preview-build-26120-3576-dev-and-beta-channels/) [文件]；更正清單在中文裡是否可用 [未記載] |
| Windows 語音辨識 | [未記載] | 語音字典，手動加詞 [文件] | [未記載] | 繁體中文 [文件]；是否指臺灣 [未記載] |
| Word 聽寫 | [未記載] | [未記載] | 語音送到微軟 [文件] | 「中文（台灣）」是預覽語言 [文件]；標記是否適用於中文 [未記載] |
| macOS 聽寫 | [未記載] | [未記載] | 依語言與設定，在裝置上或送到伺服器 [文件] | [macOS 的適用範圍表](https://www.apple.com/macos/feature-availability/)：「聽寫」有國語（臺灣），「裝置端聽寫」只有中國大陸的國語 [文件]；藍色底線是否適用 [未記載] |
| Apple 語音控制 | [未記載] | 自訂詞彙，不是每種語言都有 [文件] | 語言下載後可離線使用 [文件] | 「語音控制」支援國語（臺灣）[[文件]](https://www.apple.com/ios/feature-availability/)；列出同音詞的功能是否適用 [未記載] |
| Google 文件 | [未記載] | [未記載] | [未記載] | 語言清單有繁體中文 [文件]；灰色底線是否適用 [未記載] |
| Gboard 進階語音輸入 | [未記載] | 會依改過的詞調整，可關閉 [文件] | 聽寫在裝置上，部分編輯功能除外 [文件] | **不支援中文**：只有英、法、德、義、日、西六種語言 [文件] |
| 訊飛輸入法（中國） | 有近音 [第三方]；聲調、臺灣 [未記載] | [未記載] | 有離線語音 [第三方]；候選 [未記載] | [未記載] |
| 搜狗輸入法（中國） | [未記載] | [未記載] | [未記載] | [未記載] |
| SpeakSlow | 都沒有（不檢查讀音）[原始碼] | 選字改過、兩個字以上的詞自動記進字典 [文件] | 辨識在電腦上；候選送到使用者設定的 AI 服務，接本機的 Ollama 就不出電腦 [文件] | 有，以臺灣為主；辨識模型是 Paraformer（中國）[文件] |
| zhtw-voice-typing | 都沒有（只看辨識器的結果）[原始碼] | 手動的修正表 [文件] | 都在電腦上，要 NVIDIA 顯示卡；雲端引擎預設停用 [文件] | 有；用 OpenCC 轉字形，不改用詞 [文件] |
| LocalDictation | 聲調：不看；沒有列出口音合併，但拼音只差幾個字母的詞會得到部分分數 [原始碼] | 「改這次並記住」寫進個人詞庫，之後影響候選與自訂詞彙（hotwords） [文件] | 都在電腦上；連網的候選要另外打開 [文件] | [未記載]：文件只談簡體 |
| PurrType | [未記載] | 同音字的選擇會影響之後的排序 [原始碼] | Apple 語音辨識，沒有自家的雲端 [文件] | 有：廣東話（香港）與國語（臺灣）[文件] |
| XSIME | 不適用（候選來自辨識器） | [未記載] | 裝置支援時在裝置上辨識，否則送到 Apple [文件] | 語音固定用 zh-CN [原始碼] |
| PhraseFlow | 程式碼把同調、同音節與近音（zh/z、ch/c、sh/s、ang/an、eng/en、ing/in）分成不同等級；看到的是古文校對的模組，沒有確認每一種候選都用它 [原始碼] | 改過的寫法先當候選，在不同錄音再次確認後才自動採用 [文件] | 都在電腦上 [文件] | [未記載]：文件只談簡體 |
| talk2cli | 聲調：不看；口音：只有 LLM 的建議合併 zh/z、ch/c、sh/s，沒有 ing/in、n/l；字典的同音詞不合併 [原始碼] | 字典，以及「修正並記住語境」；拒絕也會記住；不重新訓練模型 [文件] | 預設都在電腦上，也可選雲端 [文件] | 以臺灣華語為主：Breeze-ASR-25（臺灣）辨識；校對用千問 Qwen3.5-4B（中國）[文件] |
| vinput | 不適用（候選是改寫） | [未記載] | 辨識與改寫都可選本機或雲端 [文件] | [未記載] |

## 2. 最接近的開源程式

- **聲聲慢 SpeakSlow** [原始碼]：操作方式就是 #242 的「選取任一段、從多個候選挑一個」。選取的那段連同整句交給 LLM，提示詞要它「依上下文，給 3~5 個最可能的「正確」候選」，回來的簡體再轉成繁體
  （[`TextDisplay.jsx`](https://github.com/Jeffrey0117/SpeakSlow/blob/eae2837/src/components/panel/TextDisplay.jsx)、[`transcription.js`](https://github.com/Jeffrey0117/SpeakSlow/blob/eae2837/src/helpers/ipc/transcription.js#L25)）。
  和我們不同的地方：候選不是從讀音產生，也不檢查讀音；只在它自己的面板上，要先設定 AI 服務。
- **zhtw-voice-typing** [原始碼]：faster-whisper 的 beam search 留下最多 5 個結果，把其他結果和採用的文字比對，有差異的地方就是「沒把握」，選項是其他結果在那裡寫的字
  （[`candidates.py`](https://github.com/Harrison-Chiu/zhtw-voice-typing/blob/376b026/src/asr_input/processing/candidates.py)）。所有 beam 都錯在同一個地方時，就沒有底線，也沒有候選。
- **LocalDictation** [原始碼]：同時有「選取」、「多個候選」、「依讀音產生」與「依上下文排序」，而且離線，是這次看到條件最齊的。候選只來自已知的詞（個人詞庫、附近文字、內建術語），不查一般的發音辭典；拼音去掉聲調，用編輯距離給分；排序是固定的加分規則，不是語言模型
  （[`personalization.py`](https://github.com/armyja/LocalDictation/blob/f752470/local_dictation/personalization.py)、[`phonetic.py`](https://github.com/armyja/LocalDictation/blob/f752470/local_dictation/phonetic.py)）。沒有找到授權，也沒有談到繁體中文。
- **talk2cli** [原始碼]：本機的 LLM 先指出「原詞、正詞」，程式只留下兩邊都是 2 到 6 個漢字、去掉聲調並合併 zh/z、ch/c、sh/s 之後讀音相同的，最多 4 組；同一個原詞如果有兩個不同的建議，就**都不顯示**。
  這條路只在 24 到 360 字、至少 16 個漢字、而且沒有其他建議待確認時才走，結果只給人看，不會自動套用。超過 360 字時的分析、固定的術語表與使用者字典走別的路：沒有口音合併，也可能對同一個詞列出幾個建議
  （[`corrections.py`](https://github.com/ccyu015/talk2cli/blob/5581fef/breeze_voice/corrections.py#L209) 第 209 行起、[`text_polisher.py`](https://github.com/ccyu015/talk2cli/blob/5581fef/breeze_voice/text_polisher.py#L528) 第 528 行起）。
  和 #242 不同的地方：不是「選取任一段、從多個候選挑一個」，也沒有候選之間的排序分數。
- **聽字 Tingzi**（v0.14.0，`9ae9d51`，開源 MIT，Windows）：口述的錯字要**刪掉或選取，再重打注音**，從候選選字 [文件]。
  它的近音清單很完整：ㄓㄗ、ㄔㄘ、ㄕㄙ、ㄋㄌ、ㄖㄌ、ㄈㄏ、ㄣㄥ、ㄢㄤ 等，加上其他聲調與鍵盤上相鄰的鍵，能和前後字組成詞的排前面
  （[`windows/README.md`](https://github.com/skydreamer0/tingzi/blob/9ae9d51/windows/README.md) [文件]；[`engine.h`](https://github.com/skydreamer0/tingzi/blob/9ae9d51/windows/engine.h#L798) 第 798 行起 [原始碼]）。
  口述的詞改對一次，之後同音的口述會自動換成它；單一個字不學 [文件]。
- **f8-voice-input**（v1.0.0，`c2f3ac8`，開源 MIT，Windows）：把與使用者詞彙同音的字**自動換掉**，沒有候選可挑。三個字以上不看聲調，並合併 zh/z、ch/c、sh/s、en/eng、in/ing，註解寫明是臺灣口音；兩個字的詞要連聲調都相同，也不合併，
  以免「平鎮」吃掉「憑證」[[原始碼]](https://github.com/youky0822/f8-voice-input/blob/c2f3ac8/src/VoiceStudio.Providers/HomophoneCorrector.cs)。

## 3. 其他看過的程式

### 3.1 開源的聽寫程式

| 程式（commit） | 聽寫之後的候選 | 和修正有關的功能 | 中文 |
|---|---|---|---|
| [whisper-writer](https://github.com/savbell/whisper-writer)（`370333b`，GPL，2024-08 之後沒有更新） | 沒有：結果直接打出去（`src/main.py` 第 165 行）[原始碼] | 無 | 不轉換繁簡 [原始碼] |
| [nerd-dictation](https://github.com/ideasman42/nerd-dictation)（`41f3727`，GPL，Linux） | 沒有：只取 Vosk 的最終結果 [原始碼] | — | 依使用者選的 Vosk 模型 |
| [FUTO Voice Input](https://github.com/futo-org/voice-input)（`cfdd409`，原始碼公開，Android） | 沒有：候選列的函式傳回 null，註解寫語音輸入不需要 [原始碼] | — | README 說繁簡表現不穩定 [文件] |
| [Handy](https://github.com/cjpais/Handy)（`cbde284`，MIT，桌面三平台） | 沒有：直接貼上 [原始碼] | 使用者詞彙的模糊比對只用於英數字 [原始碼] | 有臺灣繁體的轉換 [原始碼] |
| [CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)（`84912d5`，MIT） | [未記載] | 自訂詞彙（hotwords）用音素（含聲調）與近音比對，超過門檻就自動替換 [文件]、[原始碼] | 可轉成繁體 [文件] |
| [UTUVO Type](https://github.com/mickyyang-1407/utuvo-type)（`1109b6e`，MIT，手機與 Mac） | [未記載] | iOS 版：LLM 的更正只收同音的替換，自動套用 [原始碼] | 臺灣繁體，附注音鍵盤 [文件] |
| [breeze-voice-input](https://github.com/juliatsai0605-stack/breeze-voice-input)（`1bd6928`，MIT，Windows） | [未記載] | 選取錯字，按 F10 **重說**正確的詞，換掉並記進名詞表 [文件] | 臺灣華語 [文件] |
| [WowType](https://github.com/Gloridust/WowType)（`de0aa92`，Linux 等） | 沒有：「語音輸入只有一個識別結果，不能在候選裡改」（原文簡體）[文件] | 打字有模糊音 | 可輸出繁體 [文件] |
| [靈犀拼音](https://github.com/Devin-Linux/lingxi)（`367a205`，GPL） | [未記載] | 試過把拼音放進提示詞給 LLM 糾錯，實測後放棄，改列 n-best 為後續工作 [文件] | 簡體為主 |
| [OpenLess](https://github.com/Open-Less/openless)（`2179aa2`，AGPL）、[Type4Me](https://github.com/joewongjc/type4me)（`f87c4ce`，MIT） | [未記載] | 觀察使用者怎麼改，確認後記住詞 [文件] | — |
| [OpenWhispr](https://github.com/OpenWhispr/openwhispr)（`f5095d1`）、[VoiceInk](https://github.com/Beingpax/VoiceInk)（`321d29e`）、[Whispering](https://github.com/EpicenterHQ/epicenter)（`a29bc1d`）、[Buzz](https://github.com/chidiwilliams/buzz)（`67db33e`）、[Vibe](https://github.com/thewh1teagle/vibe)（`0a957b0`）、[Speech Note](https://github.com/mkiol/dsnote)（`73689f3`） | [未記載]：在原始碼裡搜尋 `n_best`、`alternativ`、`homophon`、「同音」，沒有找到相關的功能；沒有逐行讀 | VoiceInk 的近音比對只處理英文字母 [原始碼] | OpenWhispr 會轉繁簡 [原始碼]；Speech Note 可在漢字與拼音之間切換 [原始碼] |
| [SayKey](https://github.com/gary0413/SayKey)（`ef02253`）、[Lamitype](https://github.com/felixfu824/Lamitype)（`52a03c1`）、[talky](https://github.com/intentionltd888/talky)（`4828f07`）、[whisper-dictate-tw](https://github.com/xiangerwu/whisper-dictate-tw)（`e746458`） | [未記載]（同上的搜尋） | SayKey、Lamitype 有固定的對照表或字典 [文件] | 都以臺灣繁體為主 [文件] |
| [VRTwKeyboard](https://github.com/sakiwatashi/VRTwKeyboard)（`8bc47d7`，Apache-2.0，Meta Quest） | [未記載] | 辨識出詞庫沒有的詞時，自動換成同音的詞 [原始碼] | 臺灣注音輸入法，附離線語音 [文件] |
| [better-os](https://github.com/TimLai666/better-os)（`3a0681d`，GPL，Linux） | **只有設計**：聽寫的詞按 ↓，列出辨識器的其他結果與新酷音的同音字；原始碼裡還沒有這個元件 [文件] | — | 介面稿是繁體中文 [文件] |
| [順字 shunzi](https://github.com/KYStr/shunzi)（`5549d1c`，MIT） | 不做語音辨識：校對已經在 ChatGPT 網頁輸入框裡的文字，本機詞庫產生同音候選，再由線上模型選 [文件] | — | 繁體中文 [文件] |

### 3.2 商業的聽寫程式

| 程式 | 聽寫之後的候選 | 說明裡有的修正方式 |
|---|---|---|
| [superwhisper](https://superwhisper.com/docs/get-started/interface-vocabulary) | [未記載] | 詞彙提示與固定替換 [文件] |
| [Wispr Flow](https://docs.wisprflow.ai/articles/4052411709-teach-flow-your-words-with-the-dictionary) | [未記載] | 字典與「更正拼錯的詞」[文件] |
| [Aqua Voice](https://aquavoice.com/info/faq) | [未記載] | 字典、自訂指示；雲端 [文件] |
| [Typeless](https://www.typeless.com/) | [未記載] | 個人字典，自動或手動加入 [文件] |
| [MacWhisper](https://www.macwhisper.com/) | [未記載]（只看了首頁） | 本機或雲端模型 [文件] |
| [微信輸入法（中國）](https://tech.ifeng.com/c/8yReR4Azams)，iOS 4.0.2 測試版 | [未記載] | 用說的下修改指令、語音個人詞典 [第三方] |
| [雅婷逐字稿](https://apps.apple.com/tw/app/id1343659994)（臺灣） | [未記載]（App Store 頁） | — |
| Dragon | 沒有找到中文版的可靠來源，**不下結論** | — |
| IBM ViaVoice 繁體中文版（1998，已停產） | [未記載] | [當時的報導](https://www.ithome.com.tw/news/5789)說口音在臺灣取樣，帶「台灣國語」也能辨識 [第三方] |

百度輸入法與三星鍵盤：找不到廠商談「聽寫後的候選」的頁面，[未記載]。ChromeOS 的[聽寫說明](https://support.google.com/chromebook/answer/12001244)只有語音編輯指令，沒有提到候選，[未記載]。
[Windows 語音輸入](https://support.microsoft.com/en-us/accessibility/windows/use-voice-typing-to-talk-instead-of-type-on-your-pc)（Win+H）支援臺灣繁體中文、在線上辨識 [文件]；候選 [未記載]。

### 3.3 打字的輸入法

候選視窗是輸入法的老功能，但它從**按鍵的讀音**產生候選，不知道聽寫的事。

- 小麥注音（`be42b29`）與唯音（`7800e42`）的原始碼裡沒有找到語音輸入，只有朗讀 [未記載]。
- 舊版微軟新注音的[說明](https://documentation.help/Microsoft-IME/IMEEditReconversion.htm)有「再轉換」（Reconversion）：選取已經輸入的字，開啟候選清單 [第三方，封存]。[現在的說明](https://support.microsoft.com/en-us/windows/hardware/input-devices/microsoft-traditional-chinese-ime)沒有提到，[未記載]。
- 智慧注音輸入法（Windows）在打完一句後，用約 400 MB 的本機模型找出選錯的同音字，按 Tab 修正 [[文件]](https://www.techbang.com/posts/135056-smart-zhuyin-ai-typo-fix)（開發者自己寫的文章）。文章沒有提到語音。
- Yahoo! 奇摩輸入法早已[停止下載](https://www.techbang.com/posts/11609-yahoo-ime-blew-taps-officials-would-stop-development-and-downloads)，不列入。
- RIME 的前端：小狼毫（`e019e31`）與鼠鬚管（`822ed90`）的原始碼裡搜尋不到語音輸入 [未記載]；同文（Trime，`04fe9cf`）有「首選語音輸入法」的設定，也就是切換到手機上的另一個語音輸入法 [原始碼]。Google 注音沒有查。

### 3.4 逐字稿編輯器與雲端服務

- [Descript](https://help.descript.com/script-editing/correct-your-transcript)：選取詞、自己打正確的字，可一次改全部 [文件]；候選 [未記載]。
- Subtitle Edit（`f7018c0`）：接 Google 的辨識時，只取第一個結果，其他的丟掉 [原始碼]。oTranscribe（`758d2d7`）是手動聽打的工具，搜尋不到辨識或候選的程式碼 [未記載]。
- 雲端的介面會回傳 n-best：[Google](https://docs.cloud.google.com/speech-to-text/docs/reference/rest/v1/speech/recognize)（`maxAlternatives`）、[AWS](https://docs.aws.amazon.com/transcribe/latest/dg/alternatives.html)（最多 10 種，以段落為單位，只限批次）、
  [Azure](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-speech-to-text-short)（`NBest`）[文件]。它們的網頁主控台是否讓人挑選，沒有查到。

## 4. 結論

**常見的**是使用者詞彙、固定替換，以及用 LLM 把整段改寫；這三種都不需要使用者挑選。**較少見的**是聽寫後的候選清單：作業系統與大公司的產品有，2026 年也有好幾個小型的公開原始碼程式在做（SpeakSlow、zhtw-voice-typing、LocalDictation、PurrType、XSIME、PhraseFlow、talk2cli、vinput）。
**大公司多半不寫明**候選的來源：微軟與 Google 只說「替代文字」；Apple 的聽寫也是，只有「語音控制」寫明列出的是發音相符的詞。說明**候選或校正**用到聲調或臺灣口音的，只在原始碼公開的程式裡看到。
直接拿辨識器的 n-best 給使用者挑中文詞的開源程式已經有了：zhtw-voice-typing（臺灣繁體）把 beam search 其他結果不同的地方畫底線；XSIME 與 PurrType 用 Apple 語音辨識的其他結果，PurrType 沒有其他結果時才查同音字與字典 [原始碼]。

**可以寫進報告的句子**（條件不能拿掉）：

> 截至 2026-12-24，我們沒有找到一個開源的繁體中文聽寫程式，讓使用者選取聽寫結果中的任一段，並得到多個依讀音產生、同時考慮聲調與臺灣口音合併、由本機模型依上下文排序的候選。

這句話靠的是**所有條件同時成立**；只看其中幾個條件，都已經有程式做到。報告裡旁邊必須同時寫出：

1. Windows 語音存取支援 zh-TW，並有編號的替代文字（中文是否適用沒有寫明；封閉原始碼，來源不明）。
2. SpeakSlow 已經讓使用者選取任一段並從多個候選挑選，但候選由 LLM 提出，不依讀音產生。
3. zhtw-voice-typing 已經把辨識器的其他結果列成候選。
4. LocalDictation 已經讓使用者選取錯詞、從多個依讀音產生並依上下文排序的候選挑選；它沒有找到授權，談的是簡體，不看聲調，候選限於已知的詞。
5. talk2cli 已經在聽寫後提出同音建議給使用者確認。
6. 據 2020 年 7 月的報導，訊飛輸入法會標示可疑處並列出同音與近音候選（現況未查證）。

**不能寫「第一個」**，而且「沒有找到」的把握有限（§6）。

## 5. 對我們的候選清單有參考價值的事實

1. **入口有兩種，可以並存**：程式標出可疑處（Apple、Google 文件、zhtw-voice-typing），或使用者自己指定範圍（語音存取、SpeakSlow、LocalDictation）。只有前者時，沒被標出的錯就沒有候選。
2. **詞越短，近音的條件要越嚴**：f8-voice-input 對兩個字的詞要求聲調相同、不合併口音，三個字以上才放寬。
3. **近音的範圍可以對照**：聽字的清單有 ㄢㄤ、ㄡ／ㄨㄛ、ㄜ／ㄡ，[`homophone-context.md`](homophone-context.md) 列的合併裡沒有；它還把能和前後字組成詞的排前面。
4. **修正可以連同語境一起記**：talk2cli 記住主題與前後文，也記住「拒絕」；聽字不學單一個字，避免改到太多地方；LocalDictation 把「只改這次」和「改這次並記住」分成兩個按鈕。
5. **把讀音交給 LLM 不一定有用**：靈犀拼音的紀錄說，在提示詞加上拼音後，4B 模型改對 4 個同音錯中的 0 個，理由是錯字的讀音本來就和正確的字一致。樣本很小；紀錄沒有寫不加拼音時改對幾個，所以不能說拼音讓結果變差。

## 6. 限制

- 沒有試用，所以「文件說有」不代表中文上可用，也不知道候選的品質。語音存取、Word、Google 文件與 macOS 的候選在 zh-TW 上實際怎麼運作，要試了才知道。
- [未記載] 很多來自看不到的頁面：訊飛官網、雅婷的網頁、Typeless 的說明頁需要 JavaScript，內容沒有讀到。訊飛與搜狗的功能只有報導，沒有廠商文件；訊飛那篇是 2020 年 7 月的，現在的版本是否還有這個功能不清楚。
- **「沒有找到」的把握有限。** 第一輪用技術詞搜尋 GitHub 的專案簡介（同音字、候選、n-best、homophone 等），漏掉了四個有候選的程式：SpeakSlow、zhtw-voice-typing、PurrType、PhraseFlow。
  第二位讀者改用 README 會寫的話（「語音輸入 錯字 候選」）很快就找到。之後再用同類的字詞搜尋 README 與程式碼，又多了兩個：LocalDictation 與 XSIME。每一輪都找到新的，所以很可能還有沒看到的。
- 搜尋只看每組字詞的前 15 到 30 筆結果；不在 GitHub 上的程式幾乎看不到。這一類程式每週都有新的，本文很快會過時。
- 只讀了和問題有關的程式碼，沒有建置或執行。
