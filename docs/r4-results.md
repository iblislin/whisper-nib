# Round 4 結果與 2026-12-11 的決定

**TL;DR：** r4 在維護者自己的 50 段評估集上，整體 CER（character error rate，字元錯誤率）從 r3.2 的 5.98 % 降到
4.07 %，進步主要來自英文與專有名詞；但在公開的台灣華語資料集上，r4 比 r3.2 差一點、比原版 turbo 約差 2.8 個百分點
（pp）。它是針對維護者的領域與聲音調出來的模型；維護者仍打算把 r4 提供給使用者（2026-12-11 的決定）。
加了維護者的 hotwords 之後，formosaspeech 會惡化 17–20 pp，原因分析還在進行（見第 4 節的預留段落）。

本文件記錄 round 4 的訓練、評估與當天的決定，讓之後規劃下一輪時有據可查。**準備階段**（工具、指令、trial）見
[`r4-prep.md`](r4-prep.md)；**前幾輪**的歷史見 [`PLAN-breeze-turbo-pilot.md`](PLAN-breeze-turbo-pilot.md)；
model card 草稿見 [`models/whisper-turbo-zhtw-r4.md`](models/whisper-turbo-zhtw-r4.md)。

**隱私：** 本文件只記錄數量與 CER，不含維護者錄音的任何文字或評估集的逐段內容。

## 1. r4 配方與訓練

出處：`.claude/scratch/r4-night/r4-night.md`（git 不追蹤，只在維護者的工作站上）、
`~/.config/whisperwriter/profiles/breeze-turbo-r4.yaml` 檔頭（維護者的本機設定，不在 repo）。

| 項目 | 內容 |
|---|---|
| 配方 | r3.2 的配方照舊：同一份公開 mix、同樣的種子、標籤正規化與閘門、prompt conditioning、LoRA r32／α64（rank 32、alpha 64）、1,793 步 |
| 新增資料 | 維護者自己標註的 312 段錄音，共 39.5 分鐘，在 mix 裡**重複 4 份**（`--user-copies 4`）＝ 1,248 列，佔 17,179 列的 7.3 % |
| 與評估集的關係 | 以檔名與音訊 sha256 兩種方式證明不相交（`tools/build_r4_user_set.py --evalset-dir`）：評估集名單 85 筆（Windows 那台錄的評估集）中 0 筆在訓練集內；評估集 50 個 wav 與訓練集 312 個 wav 都算了 sha256，沒有相同的 |
| 硬體與時間 | 1 張 V100（GPU 1，單一 process，batch 16 × gradient accumulation 2），2026-12-11 01:17:40–05:48:21，訓練 16,241 秒（4 小時 31 分） |
| 結果 | 1793／1793 步（`stop=max_steps`）、`final_train_loss` 0.0946、`final_dev_loss` 0.2679 |
| 後處理 | 合併轉換 22 秒（CT2 載入檢查通過）、公開資料集評估 1,269 秒；每個階段第一次就通過，沒有需要修的東西 |
| 產物 | CT2 float16，`model.bin` sha256 前綴 `e94f6601c8ba1e78`；本機 `~/.local/share/whisper-models/breeze-turbo-r4`，5 個檔案的 sha256 與 V100 上逐一相同 |
| 清理 | 訓練後 V100 上含使用者文字或聲音的檔案（`private-r4`、`train/r4data/real`、`train/r4data/checks`，共 3,811 個）全部 `shred -u` 並移除目錄；只保留 adapter、合併後權重、CT2、公開資料集的 hyps 與只含數量的 log |

`pipeline_r4.sh` 這一輪新增 `--user-copies`（commit `b0da218`；撰寫 r4-night.md 當時本機 GPU 掉線、
測試套件跑不完，所以尚未推到 main，之後是否已推請查 `git log`）。

## 2. Windows 那台的評估集（50 段）

出處：`.claude/scratch/r4-night/r4-night.md` 的 PART 3 與 EXTRA 兩節。

**設定：** 50 段 = blind（自由口述、不看草稿）12 段、assisted（在草稿上修正）23 段、read（朗讀）15 段，共 820 秒
音訊。三個模型都走 app 的 CTranslate2 路徑、CPU、float32，設定、hotwords 與後處理完全相同（Breeze-ASR-25 的
`initial_prompt` 設為 null，其餘跟 r3.2 一樣）。CER 在去掉贅詞（filler）後計算，標點不計；括號後的 kept 版本
保留贅詞。參考答案是維護者輸入或修正的文字（這個評估集沒有 `ref_normalized`）。assisted 的草稿來自第三方的
`faster-whisper-large-v3-turbo`，不是 r3.2 也不是 r4。三個模型的輸出都沒有 U+FFFD、沒有重複迴圈。

CER %（CER 去贅詞／CER 保留贅詞）：

| 子集（段數） | r3.2 | r4 | Breeze-ASR-25 | r4 − r3.2（pp） | Breeze − r3.2（pp） |
|---|---|---|---|---|---|
| blind（12） | 11.42 / 11.73 | 5.13 / 5.46 | 5.13 / 5.46 | −6.29 | −6.29 |
| assisted（23） | 2.37 / 2.24 | 2.69 / 2.56 | 2.69 / 2.63 | +0.32 | +0.32 |
| read（15） | 7.29 / 7.29 | 5.78 / 5.78 | 3.99 / 3.99 | −1.51 | −3.30 |
| **全部（50）** | **5.98 / 6.00** | **4.07 / 4.10** | **3.66 / 3.72** | **−1.91** | **−2.32** |

r4 與 Breeze 在 blind 和 assisted 的 CER 完全一樣，是**巧合**：兩者的編輯字數相同（blind 44／858 字、assisted
42／1,559 字），但文字不同；50 段裡只有 2 段的輸出逐字相同（r4 與 r3.2 則有 17 段相同）。

**錯誤類別**（假設與參考答案去贅詞、NFKC 正規化後比對，標點保留；格式為「錯誤區域數／編輯字元數」；標點不計入 CER）：

| 模型 | 同音字（homophone） | 近音字（near-homophone） | 英文／專有名詞 | 標點 | 其他 |
|---|---|---|---|---|---|
| r3.2 | 8/9 | 3/4 | 46/183 | 125/145 | 39/72 |
| r4 | 12/13 | 0/0 | 46/114 | 118/137 | 45/70 |
| Breeze-ASR-25 | 6/6 | 0/0 | 46/151 | 176/182 | 25/42 |

- **r4 的進步主要是英文與專有名詞**（編輯字元 183 → 114），集中在 blind 與 read；同音字區域反而從 8 增加到 12。
- **台灣口音的音近混淆：** 近音字類別看的是 -eng/-en、-ing/-in 與捲舌／平舌（zh/z、ch/c、sh/s）這類台灣華語常見的
  合併。r3.2 有 3 個區域（-eng/-en 1、-ing/-in 1、zh/z 1；ch/c 與 sh/s 為 0），r4 與 Breeze 都是 0。
- 同音字區域裡逐字看聲調：r3.2 同聲調 7／聲調不同 2；r4 10／2；Breeze 4／2。
- **提醒：** 50 段、一位說話者，同音字與近音字的數量都是個位數，只能說是跡象，不是結論。

**解碼時間**（CPU、`taskset -c 4-19`、nice 19；共用 CPU，所以只是近似值）：

| 模型 | 總時間 | RTF（real-time factor，處理時間／音訊長度） |
|---|---|---|
| r3.2 | 778 秒（另一次跑：564 秒，當時 CPU 較空） | 0.95 |
| r4 | 816 秒 | 1.00 |
| Breeze-ASR-25 | 1,498 秒 | 1.83（約 r3.2 的 1.9 倍；逐段中位數 23.8 秒，範圍 13.9–77.6 秒） |

**決定性（determinism）檢查：** r3.2 在 03:16–03:29 以同樣設定重跑一次，50 段輸出與第一次逐位元組相同
（0／50 不同）；對照組 Breeze 與 r3.2 有 49／50 段不同，所以這個比較確實分得出差異，也確認 CPU 解碼是確定性的。

## 3. 公開資料集

出處：V100 上的 `~/breeze-turbo/eval/results/r4/REPORT.md`（條件：GPU fp16、beam 5、`language=zh`、不開 VAD；各 300 段；
CER 在雙方都做 OpenCC `s2twp`、去掉標點與空白後計算）。

| 模型 | 解碼 | hotwords | formosaspeech CER % | CV zh-TW test CER % |
|---|---|---|---|---|
| r3.2 | 含時間戳記 | 無 | 26.71 | 6.75 |
| r4 | 含時間戳記 | 無 | 27.37 | 6.75 |
| r3.2 | 不含時間戳記 | 無 | 26.13 | 6.79 |
| r4 | 不含時間戳記 | 無 | 27.54 | 6.58 |
| r3.2 | 含時間戳記 | 有（維護者的 52 個） | 42.96 | 6.62 |
| r4 | 含時間戳記 | 有 | 47.40 | 6.91 |
| r3.2 | 不含時間戳記 | 有 | 39.81 | 6.62 |
| r4 | 不含時間戳記 | 有 | 44.62 | 6.71 |

U+FFFD 行數（formosaspeech）：不加 hotwords 時 r4 為 1（含時間戳記）與 4（不含），r3.2 為 0；加 hotwords 時
r4 29／21，r3.2 37／22。其餘細節（重複標點行數、`！` 計數）見 `REPORT.md`；CV 上三項都是 0。

**與原版模型比較**（較早一次評估的結果，**不在這次 r4 的 `REPORT.md` 裡**；出處 `docs/PLAN-breeze-turbo-pilot.md`
第 109 行，2026-09-29 的 P2 階段，fp16、beam 5、不開 VAD、無 prompt／hotwords，formosaspeech）：
原版 `large-v3-turbo` 24.60 %、Breeze-ASR-25 22.07 %。

**白話結論：在一般的台灣華語（formosaspeech）上，r4 約比原版 turbo 差 2.8 pp**（27.37 對 24.60；不含時間戳記
27.54 對 24.60 則差 2.9 pp），也比 r3.2 差 0.7–1.4 pp，離 Breeze-ASR-25 更遠（約 5.3 pp）。Common Voice 的短音檔上
r3.2 與 r4 相當（差在 ±0.3 pp 內）。r4 是針對維護者的領域與聲音調的模型，不是通用的台灣華語模型。
**維護者仍打算把 r4 提供給使用者**（2026-12-11 的決定）；model card 必須如實寫出這點。

## 4. Hotwords

- repo 內出貨的範本（`config.zh-TW.yaml`、`config.zh-TW.windows.yaml`）都是 `hotwords: []`，這一節只談維護者自己的設定。
- 用維護者的 52 個 hotwords（共 160 個 token）時：formosaspeech 惡化 **17–20 pp**（r4 不含 hotwords 27.37／27.54，
  含 hotwords 47.40／44.62）；Common Voice 幾乎不變（±0.3 pp 內）；維護者自己的 50 段評估集則**略有改善 0.2 pp**
  （r4、`initial_prompt: null`：有 hotwords 4.07 %、無 hotwords 4.26 %；換成出貨的 base prompt 時方向相反，
  有 4.23 %、無 4.10 %，差 +0.13 pp，所以這 0.2 pp 在雜訊範圍內，見第 5 節）。
- 前面幾輪已經量到：原版 turbo 也有同樣的惡化（長音檔、很長的英文詞表放進 `<|startofprev|>` 會引發重複迴圈與寫出英文），
  見 `docs/PLAN-breeze-turbo-pilot.md` 的「Round 3.2 results」。

### 待補：hotwords 傷害分析（`.claude/scratch/hw-analysis/report.md` 完成後補上）

根因分析進行中，**尚無結論**；這一節在報告完成前不要引用任何機制說法。

## 5. Prompt 預算的發現（#5 layer 1）

出處：`.claude/scratch/numbers-l1/`（`report-live.txt`、`report-nohw.txt`、`prompt-budget.txt`；git 不追蹤）。
計畫與驗收標準見 [`numbers-plan.md`](numbers-plan.md)。

**發現：** 載入維護者 live 的 hotwords（160 個 token）之後，Whisper 的 previous-text 預算（223 個 token）只剩
**63 個**。出貨的 `initial_prompt` 是 74 個 token，所以放進去時會被從開頭截掉：只留最後 63 個 token，開頭的第一句被丟了
（留下的片段從「…述紀錄，內容中英夾雜。範…」開始）。加了數字範例的 arm C 有 145 個 token，被截得只剩從
「輪測試共 12 個檔案…」開始的尾巴。沒有 hotwords 時整段 prompt 都保留。

**實驗：** r4、GPU fp16、整個 50 段評估集（820 秒），每段用三種 prompt 解碼，其餘設定相同：
A = `initial_prompt: null`；B = 出貨的 base prompt（`config.zh-TW.yaml`）；C = B 加上阿拉伯數字範例句。
各做一次「live hotwords」與一次「hotwords 清空」。CER % 是去贅詞版：

| 子集（段數） | live：A | live：B | live：C | 無 hotwords：A | 無 hotwords：B | 無 hotwords：C |
|---|---|---|---|---|---|---|
| blind（12） | 5.13 | 5.01 | 5.01 | 5.01 | 4.90 | 5.24 |
| assisted（23） | 2.69 | 3.01 | 2.63 | 2.95 | 2.82 | 3.01 |
| read（15） | 5.78 | 5.91 | 5.91 | 6.19 | 5.91 | 6.19 |
| **全部（50）** | **4.07** | **4.23** | **4.04** | **4.26** | **4.10** | **4.36** |

- 配對差異（live，全部）：B−A +0.16 pp（95 % bootstrap 信賴區間 [−0.16, +0.53]）、C−B −0.19 pp（[−0.54, +0.06]）、
  C−A −0.03 pp（[−0.26, +0.19]）；無 hotwords 時 B−A −0.16 pp（[−0.68, +0.35]）、C−B +0.25 pp（[+0.04, +0.49]）。
  所有差異都在 ±0.5 pp 左右，信賴區間大多包含 0；50 段中各 arm 編輯字數不同的只有 11 段。
- 重複標點（doubled punctuation）：三個 arm、兩種 hotwords 條件，模型原始輸出與後處理後**都是 0**。
- 數字：24 組數字片段（13 段、26 個數字）。三個 arm **完全相同**：值正確 24／26、寫成阿拉伯數字 17、寫成中文數字 7；
  參考答案寫阿拉伯數字的 14 個裡，三個 arm 都寫對 12 個。數字範例沒有讓任何一個數字多寫成阿拉伯數字。
- 對照與確定性：B 重跑一次，輸出 0／50 不同；各 arm 之間的原始輸出有差異（live：A/B 18、B/C 9、A/C 18 段），所以比較分得出差異。
  GPU 解碼時間 24–35 秒（820 秒音訊）。

**決定：保留現在的 prompt，不加數字範例**（numbers-plan 的判定 1：B 沒有比 A 差到超出雜訊，C 又沒有讓數字更常寫成
阿拉伯數字，加範例沒有收益）。不另外修改範本或 config 升級步驟。**留給後續的疑點：** prompt 在 hotwords 很長時會被
截斷，這代表「出貨的 prompt」對有大量 hotwords 的使用者實際上是被截短的版本；是否要在 UI 上提示預算，尚未決定。

## 6. 2026-12-11 的決定

- **#63 的 teacher：** 以 MediaTek 的 Breeze-ASR-25（Apache-2.0、台灣；32 層 decoder）為基底，用 r4 的資料做 LoRA
  fine-tune（記為 r5t）；**不**從零訓練 32 層 decoder——資料量遠遠不夠。
- **權重來源：** 不使用中華人民共和國（PRC）製造的權重，也不用它們的 fine-tune；架構可以沿用。
- **r5t 訓練狀態：** 第一次執行在 07:51:19 啟動，V100 磁碟在第 1362 步時被填滿；12:16 重新啟動，預計 18:30 左右完成。
  訓練腳本在 `r5t-teacher` 分支（commit `6f7805a`，尚未合併）；準備與接手步驟在 r4-night.md 的「R5T teacher」一節。
  試跑：16×2 每步約 11.2 秒、peak VRAM 8.94 GB（V100 為 16 GB）。
- **服務已切換到 r4**（本機的 whisperwriter service）；回退指令在 profile 檔頭（`whisper-profile breeze-turbo-r32`）。
- **#66 選項 B（streaming partials，串流中間結果）的設計已核准**，M0 已合併；功能預設隱藏／關閉。
- **提供 r4 給使用者：** 維護者仍打算提供，附上第 3 節的如實數字。

## 7. 觀察：孤立的 "." 或 "…"

聽寫輸出裡偶爾會有一個孤立的 "." 或 "…" 取代模型解不出來的英文單字，例如「這個.還有」（實際說的是「這個 account 還有」，
這個例子由維護者提供）。不過聽寫 log 裡大部分的 "..." 是真正的停頓（2026-10-01 以來共 431 行）。維護者之後遇到
個案會回報；目前沒有量化數字，也沒有針對它做任何處理。

## 附：出處清單

| 內容 | 出處 |
|---|---|
| 第 1、2 節、r5t | `.claude/scratch/r4-night/r4-night.md`（git 不追蹤） |
| r4 profile 檔頭 | `~/.config/whisperwriter/profiles/breeze-turbo-r4.yaml` |
| 第 3 節 | V100 `~/breeze-turbo/eval/results/r4/REPORT.md`；較早的 24.60／22.07 來自 `docs/PLAN-breeze-turbo-pilot.md` 第 109 行 |
| 第 4 節預留 | `.claude/scratch/hw-analysis/report.md`（進行中） |
| 第 5 節 | `.claude/scratch/numbers-l1/report-live.txt`、`report-nohw.txt`、`prompt-budget.txt` |
