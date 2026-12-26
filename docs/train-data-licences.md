<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 訓練資料的授權與託管計畫（2026-12-12，#74 第 2 步）

這份文件回答三個問題：新訓練用哪些資料、每一份**授權是什麼、能不能再散布、要不要標示來源**；
**哪些放進公開的 Hugging Face 資料集、哪些由 notebook 自己去原處下載**；以及**為什麼不再用合成語音**。
授權文字在 2026-12-12 重新讀過原文（出處附在最後）；查不到的寫「未能確認」。**這不是法律意見**；公開發佈由維護者決定，本次沒有上傳任何東西。
**r6（#111）用的資料與授權在最後的「r6 的訓練資料與授權」一節（2026-12-17）**；上面各節說的是 2026-12-12 為 Colab 訓練準備的資料。
**2026-12-22 起 Colab notebook 不再用這些公開資料訓練**（#68）：它改成在最新一輪的模型上、只用使用者自己的錄音微調；
公開語音只剩 Common Voice 17.0 zh-TW test 的 300 段，用來評分。下面提到 notebook 下載資料、`DATASET_REPO`、`MAX_STEPS`、預設步數與 T4 時間的段落是當時的紀錄；
資料的授權與打包方式仍然有效。

## 結論

1. **從 2026-12-12 起，新訓練的資料只用真人語音**：Common Voice 17.0 zh-TW（CC0：train 7,113 段、dev 多出來的 4,682 段、未驗證 `other` 中通過回讀檢查的 29,302 段）加 NTUML2021 的 3,000 段，共 44,097 筆。
   **BreezyVoice 合成的語音（`synth4`）不再使用**：不在公開資料集、不在 notebook、不在 #74 的 large-v3 teacher 訓練裡。
   原因見下一節：BreezyVoice 的產生器包含 CosyVoice（阿里巴巴，PRC）釋出的權重，落在「不使用 PRC 製造的權重」的規則底下（維護者 2026-12-11 的規則、2026-12-12 的決定）。
   已經發佈的 r3.2、r4 維持發佈，模型卡加註說明（不在這份文件處理）。
2. **公開資料集只放 Common Voice zh-TW**（train、dev 的 300 段、dev-extra、通過檢查的 other，CC0，約 2.0 GB）。「公開並附下架管道」已獲維護者同意；整份標 CC0，卡片附下架聯絡方式。
3. **NTUML2021 不放，要用的人自己從原處下載**（`tools/gpu-train/fetch_ntuml_subset.py`；Colab notebook 不下載它）：卡片寫 MIT，但那是上傳者的聲明，講課人與標註者的權利沒有確認，而且從原處抓只要 5 到 15 分鐘。
4. **不需要使用者重新產生任何東西。**
5. **代價**：少了合成語音，標點會少很多（合成句子取自標點完整的網頁文字，是 r3.2 會加標點的來源）。資料量因為新加的兩份 Common Voice 反而變成 44,097 筆，
   所以預設訓練步數是 4,961 步，T4 估計 28 到 48 小時（見「新的訓練資料混合」）。「額外的 Common Voice 資料」說明那兩份的挑法與回讀檢查；
   最後一節「其他來源」列了更多**候選（只是提議，沒有加進任何東西）**。
6. 另有一個事實更正：`openai/whisper-large-v3` 的 Hugging Face 模型卡寫的是 **Apache-2.0**，不是 MIT（turbo 才是 MIT）；`docs/model-lineage.md` 已更正。

## 為什麼不用合成語音（BreezyVoice）

BreezyVoice（MediaTek Research，台灣，Apache-2.0）本身是台灣製的，但它不是從零訓練的：

* 論文（arXiv 2501.17790）：「Building upon CosyVoice, we incorporate a S3 tokenizer, a large language model (LLM), an optimal-transport conditional flow matching model …」，
  第 3.2.2 節「Training Details」：**「We train only the LLM, which has been reported to mostly capture semantic and prosody information.」**，
  第 4 節：「The standard inference pipeline of BreezyVoice is derived from CosyVoice (Du et al., 2024a).」
  模型卡也寫「BreezyVoice is partially derived from CosyVoice」。
* 也就是 S3 語音 tokenizer 與 flow matching（再加上 vocoder）沿用 CosyVoice（FunAudioLLM／阿里巴巴，PRC）釋出的權重，只有 LLM 是 MediaTek 訓練的。
  **這一點我用 Hugging Face 的檔案雜湊核對過**（2026-12-12，`tree` API 回報的 LFS sha256）：`MediaTek-Research/BreezyVoice` 的 `flow.pt`（`fd80b089444a95e5…`）、
  `hift.pt`（`91e679b6ca1eff71…`）、`speech_tokenizer_v1.onnx`（`23b5a723ed9143aa…`）、`campplus.onnx`（`a6ac6a63997761ae…`）
  與 `FunAudioLLM/CosyVoice-300M` 的同名檔案**完全相同**；只有 `llm.pt` 不同（BreezyVoice `310c74da4315729c…`，CosyVoice `59f7eb172d2f33f6…`）。
* 所以用它合成的語音，是 PRC 製造的權重產生的。規則是「不使用 PRC 製造的權重，也不用它們的 fine-tune」；合成語音是這些權重的輸出，維護者決定一律排除。

**影響：** 已發佈的 r3.x、r4、r5t 以及串流 Zipformer M0 的訓練資料含有 BreezyVoice 合成語音；新模型不含。這份文件前一版對 FineWeb2 句子的授權分析（ODC-By 1.0、Common Crawl 條款）
因此不再適用；`package_dataset.py` 仍保留「含個資樣式的列預設不放」與下架管道，以備日後再加入任何網頁文字。

## 授權表（新訓練用的資料）

| 資料 | 來源 | 授權（引用的原文） | 大小 | 可再散布？ | 標示要求 |
|---|---|---|---|---|---|
| **Common Voice 17.0 zh-TW train** | 鏡像 <https://huggingface.co/datasets/fsicoli/common_voice_17_0>（官方 `mozilla-foundation/common_voice_17_0` 已不在 Hugging Face 提供，卡片寫「exclusively available through Mozilla Data Collective」） | 鏡像卡片 `license: cc0-1.0`。CC0 1.0 法律文字：權利人「irrevocably and unconditionally waives, abandons, and surrenders」其著作權，並涵蓋「publicity and privacy rights pertaining to a person's image or likeness」 | 7,113 段、6.48 小時、175 位說話者；wav 約 747 MB | **可以**（CC0） | 不要求；資料集卡片致謝 Mozilla Common Voice。說話者 id（`client_id` 雜湊）在打包時換成 `cv-0001`… |
| **Common Voice 17.0 zh-TW dev** | 同上 | 同上 | 4,982 段，**只取 300 段**（只用來記錄 dev loss；取法與組訓練資料時完全相同） | **可以**（CC0） | 同上 |
| **NTUML2021**（`ky552/ML2021_ASR_ST`） | <https://huggingface.co/datasets/ky552/ML2021_ASR_ST>（2021 年臺大機器學習課程錄音、中文轉寫與英文翻譯） | 卡片 YAML `dataset_info` 底下有 `license: mit`；Hugging Face API 的 `cardData.license` 是空的（所以頁面不顯示授權欄位）。卡片請使用者引用 Yang 等人（ICASSPW 2024）的論文；論文沒有寫授權條款 | train 共 17,779 段，13 個 parquet（合計 4.11 GB）；**只用 3,000 段、1.82 小時（約 210 MB）** | **卡片說可以，但我們不轉發**：MIT 是上傳者自己的聲明，錄音是課程講者的講課內容，講者與標註者是否授權沒有向權利人確認 | 若使用：保留 MIT 聲明；引用論文 |
| **`openai/whisper-large-v3`**（基底權重，由 notebook 在訓練時從 Hugging Face 下載，不屬於資料） | <https://huggingface.co/openai/whisper-large-v3> | 模型卡 `license: apache-2.0`（`license:apache-2.0` 標籤）；**不是** MIT。GitHub 的 `openai/whisper` 程式碼庫是 MIT（LICENSE 檔首行「MIT License」、「Copyright (c) 2022 OpenAI」），兩處說法不一致，權重以下載來源的模型卡為準。（`whisper-large-v2` 的模型卡也是 Apache-2.0，`whisper-large-v3-turbo` 是 MIT） | 約 3 GB（fp16） | 本專案不散布它 | 散布衍生模型時依 Apache-2.0：附授權全文、保留著作權與 NOTICE、註明修改過 |

## 託管計畫

1. **公開的 Hugging Face 資料集 `iblislin/whisper-zhtw-train-real`**（名稱可改；舊名稱 `…-turbo-zhtw-train-r32` 已不符內容，2026-12-12 查詢時兩個名稱都沒有被使用）：
   `cv-zhtw/train/`（7,113 段、6.48 h）、`cv-zhtw/dev/`（300 段、0.28 h）、`cv-zhtw/dev-extra/`（4,682 段、4.40 h）、`cv-zhtw/other/`（29,302 段、30.26 h），
   每個資料夾一份 `manifest.jsonl` 加數個約 400 MB 的 `wav-NNNNN.tar`（無損 FLAC，16 kHz 單聲道），
   外加 `README.md`（卡片：授權、致謝、筆數、下架聯絡方式、`other` 的挑法）、`SHA256SUMS`、`packaging-report.json`（只有筆數）。
   **我已在本機（不在 v100）用打包腳本實際打包並 `verify` 通過：共 2.0 GB、825 位匿名說話者**，輸出在 `.claude/scratch/colab-nb/pkg/`（未上傳，git 不追蹤）。
2. **授權寫法**：整份 `license: cc0-1.0`，卡片致謝 Mozilla Common Voice，並說明說話者 id 已匿名化、含個資樣式的列已排除、可由 GitHub issue 要求下架。
3. **要用的人自己從原處下載**：NTUML2021。Colab notebook 不下載它。`tools/gpu-train/fetch_ntuml_subset.py` 一次只下載 13 個 parquet 中的一個、只留需要的 3,000 段、立刻刪掉那個檔案，
   所以磁碟最多只多 320 MB；挑哪 3,000 段與 r3.2 完全相同（`random.Random(0).sample(range(17779), 3000)`，已與 r3.2 實際訓練資料的 3,000 段逐筆比對：索引集合與檔名都一致）。
4. **使用者要重新產生的**：無。使用者自己的錄音是選用，只留在他自己的雲端硬碟（見 notebook 第 6 步）。
5. **永遠不放**：維護者本人的錄音與標註（r4 的資料）、評估集（formosaspeech、本人評估集）、維護者的個人詞彙清單（`--hotwords-file`、`--terms-file`；notebook 改用中性的範例清單，所以它訓練出來的模型與 r3.2 在 prompt 詞彙上略有不同）。

## 新的訓練資料混合（沒有合成語音）

`tools/gpu-train/build_train_mix_real.py`：**r3.2／r4 訓練資料裡的真人部分，一列不差**（同樣的抽樣、同樣的順序、同樣的標籤處理）——
NTUML2021 抽 3,000 段（`random.Random(0)`）、Common Voice train 全部（再加下面兩份額外的 Common Voice，`--cv-train-manifest` 接受多個）、（選用）使用者自己的錄音 × `--user-copies`，開發集是 Common Voice dev 抽 300 段。
`test_data_scripts.py` 以真正的 `build_train_mix_r4.py` 為對照，證明新的混合等於舊混合去掉合成列之後的樣子。拿掉的是：合成語音本身、
它專用的過度取樣，以及把 2 到 3 段合成語音接成多句的處理（那一步只是為了改造合成語音的長度分布）。

**訓練步數**：r3.2 是 1,793 步、每步 32 筆、15,931 筆資料，約 3.6 輪。加了下面兩份 Common Voice 之後資料是 **44,097 筆**（7,113＋3,000＋4,682＋29,302），
同樣 3.6 輪是 **4,961 步**，notebook 預設用這個值（由 `colab_helpers.steps_for` 算出，不是手打的數字）。以估計的每步 20 到 35 秒計，T4 要 **28 到 48 小時**
（這個速度是由 V100 的每步 11 秒推估的，沒有在 T4 上量過）。**這比先前的 1,150 步（6 到 11 小時）長很多**，免費版要分好幾天；想縮短就調小 `MAX_STEPS`
（每 100 步 0.6 到 1 小時，續訓時也可以改，但看的輪數會變少）。

**可以預期的後果**：（1）標點變少：合成句子取自標點完整的網頁文字，Common Voice 的句子幾乎沒有標點，r3.2 價值之一就是會加標點（`docs/models/whisper-turbo-zhtw-r3.2.md`「評估」）；
（2）說話者多樣性大幅增加（Common Voice 825 位）但仍只有 NTUML2021 的一位講課人（先前分析：98% 是同一個人）；（3）資料約 43 小時（Common Voice 41.1＋NTUML2021 1.8），其中 30.3 小時是「未驗證」的 `other`（見下）。這些都需要訓練後實測，我沒有量。

## 額外的 Common Voice 資料（2026-12-12 加入）

維護者決定把兩份 CC0 的 Common Voice zh-TW 資料加進配方（同一份 `fsicoli/common_voice_17_0` 鏡像，轉寫檔與音訊 tar 都已下載到
`.claude/scratch/colab-nb/`，不在 v100）。做法在 `tools/gpu-train/cv_extra.py`，有 `tests/test_cv_extra.py` 的測試。

**兩份資料共同的規則**：（1）**client_id 出現在 CV zh-TW test 的錄音一律不用**，（2）句子等於 test 的句子或 300 段 dev-loss 句子的也不用，
（3）可選的私人句子清單（`--exclude-texts`，例如維護者自己的評估集）命中的也不用（只印筆數）。這三道讓 test 保持乾淨。
維護者自己的評估集與使用者錄音的互斥檢查（`tools/build_r4_user_set.py`）維持原樣；公開資料與維護者的私人評估集沒有可以比對的檔案，
所以那一道只能靠上面的句子清單，由維護者在自己的機器上跑。

| 步驟 | dev-extra（段 / 小時） | other（段 / 小時） |
|---|---|---|
| 鏡像裡的錄音 | 4,682 / 4.40（dev 4,982 段扣掉 300 段 dev-loss） | 47,568 / 48.44 |
| 有句子 | 4,682 | 47,567 |
| client_id 不在 CV test | 4,682 / 4.40（dev 與 test 的說話者本來就不重疊） | 40,448 / 41.06 |
| 句子不是 CV test 的句子 | 4,682 / 4.40 | 31,712 / 32.76 |
| 句子不是 300 段 dev-loss 的句子 | 4,682 / 4.40 | **31,201 / 32.24**（647 位說話者） |
| **語音辨識回讀檢查（只有 other）** | 不需要（dev 是驗證過的） | **留下 29,302 / 30.26；丟掉 1,899 / 1.98（6.1%）** |

300 段 dev-loss 與 r3.2 完全相同（`random.Random(0).sample` 與 r3.2 實際的 dev.jsonl 逐筆比對一致）。**注意**：dev-extra 的說話者與這 300 段有重疊
（原本 dev 與 train 的說話者互斥，現在不是了），所以 dev loss 會比以前樂觀；它仍然只用來記錄，不用來挑 checkpoint。

**回讀檢查（只有 `other`）**：`other` 是票數不足、沒有被驗證的錄音（79% 是 0 上 0 下；維護者抽聽 10 段全對）。方法：
1. 用**非 PRC 的原版模型**（`mobiuslabsgmbh/faster-whisper-large-v3-turbo`，OpenAI 的 large-v3-turbo 轉成 CT2；本機 GPU、float16、貪婪解碼）轉寫；
2. 一段 30 秒的視窗只能放約 6 段短錄音，所以把同一位說話者的錄音接成視窗（中間靜音 1 秒，上限 28 秒、8 段），轉寫整個視窗，
   再用 Levenshtein 對齊把**每個錯誤算給它落在的那一段**（比對前兩邊都做 NFKC、去標點、OpenCC `t2s`）；
3. 一定要開時間戳記：沒開時我量到模型常在第一段後就結束，後面幾段全被當成遺漏（已驗證的錄音有 5% 的 CER≥1.0，p95 ＝ 1.0）；開了之後 p95 降到 0.5；
4. **門檻不是猜的**：用 1,500 段**已驗證**的 CV train 錄音，用完全相同的方法量，取它們 CER 的第 95 百分位數 ＝ **0.5**（也就是只讓 5% 的已驗證錄音被誤丟）。

| 量測（CER） | 平均 | 中位數 | p90 | p95 | p97 | p99 |
|---|---|---|---|---|---|---|
| 已驗證（CV train 1,500 段） | 0.143 | 0.000 | 0.358 | **0.500** | 0.667 | 2.5 |
| other（31,201 段） | 0.167 | 0.000 | 0.400 | 0.667 | 1.000 | 2.5 |
| 對照：標註錯配（拿別的視窗的辨識結果比） | 1.10 | 1.00 | 1.25 | 1.72 | 2.20 | 3.00 |

門檻 0.5 丟掉 4.6% 的已驗證錄音（誤丟）、**99.7% 的錯配標註**（抓到），和 6.1% 的 `other`。`other` 比已驗證多丟的 1.5 個百分點就是「真的有問題」的上限估計：
`other` 的標註大致和已驗證的一樣可靠。其他門檻：0.3 丟 12.7%／13.8%，0.4 丟 7.7%／9.2%，0.667 丟 2.8%／4.2%（已驗證／other）。
**交叉驗證**：隨機 600 段 `other` 各自單獨轉寫（不接成視窗），與接成視窗的結果在同一個門檻下有 94.5% 做出同樣的留下／丟掉決定；
接成視窗的比較嚴（丟 28 段，單獨轉寫丟 15 段），也就是接視窗的方法會多丟、不會少丟。局限：（a）CV 的數字寫成阿拉伯數字或國字時 CER 會誤差，已驗證的錄音同樣受影響，所以反映在門檻裡；
（b）檢查只看「與標註差多遠」，標註正確但音質差的錄音會留下；（c）只用一個模型，它的盲點（例如同音字）不會被抓到。

## 可以補回時數的其他來源（候選，只是提議，沒有加進任何東西）

| 候選 | 授權 | 能補多少 | 問題 |
|---|---|---|---|
| **NTUML2021 多抽一些** | 卡片寫 MIT（見上） | train 共 17,779 段、約 10.8 小時，現在只用 3,000 段 | 幾乎同一位講課人，多抽只是加深偏向；授權未確認 |
| **其他台灣華語語料** | **未查證** | 未知 | 我沒有找到並驗證過可以訓練用的台灣華語語料。已知的 FormosaSpeech／FLUD（`MediaTek-Research/formosaspeech`，上游是政府資料開放授權條款第 1 版）是**評估集**，不能拿來訓練；`google/fleurs`（CC-BY-4.0）只有 `cmn_hans_cn`（中國大陸、簡體），不是台灣華語。需要另外盤點（例如政府公開的議事錄影、廣播），每一份都要先讀授權 |
| **非 PRC 的 TTS 重新合成** | 見右 | 理論上不限 | 我查到的非 PRC 模型都不合用：`hexgrad/Kokoro-82M`（Apache-2.0，美國，基於 StyleTTS 2）有中文聲音但是中國大陸腔、訓練資料來源卡片沒有交代，**未查證**；`coqui/XTTS-v2` 的授權是 `other`（Coqui Public Model License，非商用）；`suno/bark`（MIT）中文品質低、也不是台灣腔。BreezyVoice 本來是唯一台灣華語的 TTS。**不建議投入，除非找到台灣華語的非 PRC 模型** |
| **偽標註（pseudo-labelling）** | 取決於音訊來源 | 不限 | 用 teacher（例如 r5t：Breeze-ASR-25，Apache-2.0、台灣）替有授權的無標註台灣華語音訊打標註（#70 M1 已在做同類的事）。授權取決於音訊本身 |

## 打包流程（維護者在 GPU 機器上做，本次沒有執行）

```
# 需要 numpy 與 soundfile（訓練用的容器裡都有）；腳本只寫本機資料夾，沒有任何網路程式碼
python3 tools/gpu-train/package_dataset.py build \
  --cv-train-manifest data/cv-zhtw/train/manifest.jsonl \
  --cv-dev-manifest data/cv-zhtw/dev/manifest.jsonl \
  --out /path/to/whisper-zhtw-train-real
python3 tools/gpu-train/package_dataset.py verify /path/to/whisper-zhtw-train-real
```

* **含個資樣式的列預設不放**（e-mail、網址、電話、身分證字號；`--keep-flagged` 可關掉）。Common Voice 的句子是公眾領域的句庫，命中應該很少，
  但檢查保留著，被排除的筆數寫在 `packaging-report.json`；
* `client_id` 換成 `cv-0001`…；dev 的 300 段用與組訓練資料相同的抽樣；
* 音訊存成 FLAC（無損，`verify` 會逐檔解碼並與原 wav 比對取樣值），分成約 400 MB 的 tar；tar 內容固定（同樣輸入得到同樣的位元組）；
* 輸出資料夾必須是空的，不會覆蓋任何東西。

審閱 `README.md` 與 `packaging-report.json` 之後，**由維護者親手**建立資料集並上傳（建議先建成 private，看過卡片再改 public）：

```
hf upload-large-folder iblislin/whisper-zhtw-train-real /path/to/whisper-zhtw-train-real --repo-type dataset
```

## 在這個 repo 裡的檢查（沒有用到真實資料）

* `tools/gpu-train/test_data_scripts.py`：用合成的小資料測打包（只收 Common Voice、含個資樣式的列被排除、FLAC 無損、說話者匿名、
  dev 抽樣與組訓練資料一致、分片、位元組可重現、損壞偵測、卡片是 CC0 且沒有合成語音）、NTUML 的抽樣與檔名、
  新的混合與舊的 `build_train_mix_r4.py` 的真人列逐列相同，以及**把打包結果解開後交給 notebook 的指令**組出一份訓練資料；
* 抽樣的對照（不在測試裡，因為要用真實資料）：2026-12-12 在 GPU 機器上唯讀比對，r3.2 的訓練資料裡 3,000 段 NTUML 的索引集合
  等於 `random.Random(0).sample(range(17779), 3000)`，並且資料集的第 12623、13781、1326、2 列與 r3.2 的檔名對得上。

## 待決問題（要維護者決定）

1. **步數與時間。** 預設 4,961 步（3.6 輪）在 T4 估計要 28 到 48 小時，免費版很吃力；要不要預設改成 1 到 2 輪（1,378 到 2,756 步，8 到 27 小時）？門檻 0.5（已驗證錄音的第 95 百分位數）也可以改嚴（0.4 丟 9.2% 的 other）。
2. **資料集名稱。** `iblislin/whisper-zhtw-train-real` 是我取的，可以改；改了要同步改 notebook 第 3 步的 `DATASET_REPO` 預設與 `colab_helpers.DEFAULT_DATASET_REPO`。
3. **Common Voice 的鏡像。** 官方在 Hugging Face 的版本已移除，我們依賴第三方鏡像 `fsicoli/common_voice_17_0`；放進我們的資料集可以避免它哪天消失。
   Mozilla 現行條款（Data Collective）對它之前以 CC0 釋出的舊版本怎麼說，未能確認；CC0 的拋棄文字寫明不可撤回。
4. **NTUML2021 的授權確認。** 若日後想轉發它，需要先向權利人（課程講者與資料集作者）確認；目前不需要。

## r6 的訓練資料與授權（2026-12-17，#111）

r6（r4 的後繼者，model card 在 [`models/whisper-turbo-zhtw-r6.md`](models/whisper-turbo-zhtw-r6.md)）的資料與上面「新訓練用的資料」不同：
多了 Common Voice 25（標籤由模型產生）與維護者較多的標註錄音，也用了兩個模型來**產生或過濾標籤**。
這一節逐項回答：授權寫在哪裡、原文怎麼說、有什麼條件、我們怎麼做、可不可以發佈用它訓練出來的模型。
**頁面都在 2026-12-17 重新讀過**（網址與引文見最後的出處表）；讀不到的寫「未能讀到」，沒有猜。**這不是法律意見**；沒有上傳、發佈任何東西。

r6 沒有使用任何合成語音。資料量：76,065 列、不重複的音訊 69.87 小時（`mix_summary.json`）。

### 判定一覽

「判定」只有三種：**可以公開**（可以發佈用它訓練的模型）、**需要維護者決定**、**未能確認**。

| 來源 | 列數／小時 | 授權 | 判定 |
|---|---|---|---|
| Common Voice 17.0 zh-TW（train、dev 多出來的、`other`） | 41,080／41.12 | CC0 1.0 | **可以公開**（取自第三方鏡像，見註） |
| Common Voice 25.0 zh-TW（`validated`、`other`；標籤由模型產生） | 28,601／25.16 | 鏡像卡片寫 CC0 1.0；來源頁的條款**未能讀到** | **需要維護者決定** |
| NTUML2021（`ky552/ML2021_ASR_ST`） | 3,000／1.82 | 上傳者在卡片寫 MIT | **未能確認**（與 r3.2、r4 相同的狀況） |
| 維護者自己的標註錄音 | 846 段 ×4 ＝ 3,384／1.77（不重複） | 維護者本人的聲音與文字 | **需要維護者決定**（內容確認與草稿來源，見下） |
| v3t2b（我們自己的 `whisper-large-v3` LoRA 微調）：產生 Common Voice 25 的標籤 | 無資料列 | 基底 Apache-2.0；輸出沒有限制 | **可以公開** |
| `CohereLabs/cohere-transcribe-2.0`：與 v3t2b 一致才採用的第二個標籤來源 | 無資料列 | Apache-2.0（卡片與模型中繼資料） | **可以公開**（repo 裡沒有 LICENSE 檔，見下） |
| `dropbox-dash/faster-whisper-large-v3-turbo`（原名 `mobiuslabsgmbh/…`）：只用來過濾 Common Voice 17 的 `other` | 無資料列 | MIT | **可以公開** |
| 基底 `openai/whisper-large-v3-turbo` | 無資料列 | MIT | **可以公開**（保留著作權聲明） |

註：Common Voice 17 與 25 都是從 Hugging Face 上的第三方鏡像取得；Mozilla 的說法見下，CC0 的拋棄不可撤回，但說話者撤回同意時 Mozilla 沒有辦法讓鏡像跟著更新。

### 1. Common Voice 17.0 zh-TW

- **授權與出處。** 鏡像 `fsicoli/common_voice_17_0`：卡片 YAML `license: cc0-1.0`（Hugging Face API 的 `cardData.license` 也是 `cc0-1.0`），
  內文「Licensing Information：Public Domain, CC-0」。CC0 1.0 的法律文字（<https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt>）：
  權利人「irrevocably and unconditionally waives, abandons, and surrenders all of」其著作權及相關權利，涵蓋「publicity and privacy rights pertaining to a person's image or likeness」。
- **條件。** 無：不要求標示、不要求相同方式分享、沒有禁止衍生、沒有禁止商用。
- **我們做的。** 資料集卡片與 model card 致謝 Mozilla Common Voice（禮貌，不是義務）；錄音者的 `client_id` 在任何公開資料裡都換成匿名編號；不嘗試辨識說話者。
- **鏡像的問題。** `mozilla-foundation/common_voice_17_0` 現在只剩一段說明：「Effective October 2025, Mozilla Common Voice datasets are now exclusively available through Mozilla Data Collective」。
  Mozilla 的 FAQ（見出處）說明不在第三方平台提供的理由：「when someone chooses to revoke their consent to be included in a dataset, we need a way to remove them from the dataset and update the data listings. When a given dataset is mirrored and hosted in multiple places, it becomes difficult to respect these requests」。
  也就是：我們取得的副本不會隨 Mozilla 的移除名單更新。這不改變 CC0 對已取得副本的效力，但維護者要知道這一點（model card 的下架一節已寫明）。
- **判定：可以公開。**
- 組成（訓練資料摘要）：train 7,113 段（6.48 小時）、dev 多出來的 4,682 段（4.40 小時）、未驗證 `other` 通過回讀檢查的 29,302 段（30.26 小時）＝ 41,097 段；
  r6 再扣掉句子與評估集相同的 17 段，留下 41,080 段（41.12 小時）。回讀檢查的方法與局限見上一節「額外的 Common Voice 資料」。

### 2. Common Voice 25.0 zh-TW（r6 新增，標籤由模型產生）

- **取得方式。** 第三方鏡像 `OpenFormosa/common_voice_25_zh-TW`（固定在某個 revision，取 `validated` 與 `other` 兩個 split；鏡像的 Hugging Face 更新時間 2026-12-05）。
  不是從 Mozilla Data Collective（MDC）下載的。
- **授權與出處（鏡像卡片）。** YAML `license: cc0-1.0`；內文：「The source dataset is released under CC0-1.0. The Mozilla Data Collective page also lists additional restrictions and constraints:
  Do not attempt to determine the identity of speakers in Common Voice datasets. / The source page states that re-hosting or re-sharing the dataset is forbidden. /
  Use of this mirror should follow the Mozilla Data Collective dataset page and its current terms.」
- **來源頁沒有讀到。** 鏡像卡片指向的 MDC 頁面 `https://mozilladatacollective.com/datasets/cmn2g7eaj01fio10769r1m96n`：
  不登入時，頁面（用一般下載與用瀏覽器開，結果相同）只顯示「Dataset removed ／ Sorry, this dataset has been removed.」；
  同一個資料集的 API 回應 HTTP 403 `{"error":"Access to this dataset has not been granted"}`。
  所以**這份資料集本身的授權與「額外限制」原文沒有讀到**；上面那三條只是鏡像卡片轉述的。頁面顯示「已移除」是這個資料集真的被移除，還是只對沒有登入的人這樣顯示，**未能確認**。
- **MDC 的服務條款**（<https://mozilladatacollective.com/terms>，頁面標示 Last Updated：October 28, 2026）：
  - 「All licenses for access to and use of Datasets are granted to you directly by the applicable Data Provider, under that Data Provider's license terms for such Dataset」，
    「Your rights to use any Dataset are solely as granted in that Data Consumer License.」
  - 附錄 1（Supplemental Dataset Use Terms）：「Data Consumer shall not … scrape, mirror, or redistribute the Dataset」；
    「Data Consumer shall ensure that any synthetic data, derivative datasets, or model outputs generated using the Dataset (a) do not contain personal data, copyrighted material without authorization, harmful or unlawful speech, or other prohibited content, and (b) are clearly disclosed to downstream users as machine-generated.」
  - 這些條款對「從 MDC 下載的人」生效。我們不是從 MDC 下載的；條款是否也約束從鏡像取得的副本，**未能確認**。附錄 1 的「model outputs」是否包含訓練出來的語音辨識模型權重，也未能確認（我的讀法：權重不是「generated using the Dataset 的輸出」，但這是判斷，不是條文）。
- **條件。** 若 CC0 成立：無。若來源頁的額外限制適用：不辨識說話者（我們沒有）、不再散布資料集（我們沒有散布；訓練資料不上傳）。
- **標籤是模型輸出。** 這 28,601 段的標籤是 v3t2b 的輸出，且與 Cohere Transcribe 2 的輸出一致才採用（兩個模型的授權見下）；Common Voice 自己的句子不是標籤。
  model card 已寫明這部分是模型標註，這也符合附錄 1(b)「clearly disclosed … as machine-generated」的精神。
- **我們做的。** 評估集（Common Voice 17 test 整份、維護者 50 段、formosaspeech）與這部分資料的音訊、句子、說話者重疊都是 0（`mix_summary.json` 的 `hits_in_the_finished_mix: 0`，並有放入已知重疊列的對照檢查）；
  取樣時每位說話者上限 2 %（最後留下的 28,601 段裡單一說話者最多佔 3.55 %），不辨識說話者。
- **判定：需要維護者決定。** 這部分佔訓練步數 37.6 %。CC0 在鏡像卡片上成立，但來源頁已讀不到、鏡像自己警告來源禁止再散布、MDC 的條款又比 CC0 嚴；
  **沒有做拿掉這部分資料的對照訓練**，所以不知道拿掉的代價。選項：（a）照現況發佈，model card 如實寫出；（b）發佈前先向 Mozilla 或鏡像維護者確認；（c）不含這部分，重新訓練一輪。

### 3. NTUML2021（`ky552/ML2021_ASR_ST`）

- **授權與出處。** 卡片（<https://huggingface.co/datasets/ky552/ML2021_ASR_ST>）YAML 的 `dataset_info` 底下有 `license: mit`；
  Hugging Face API 的 `cardData.license` 是空的（所以頁面不顯示授權欄位）。卡片內文只寫「This dataset contains the audio recordings, the transcriptions, and the English translation of the transcriptions of the Machine Learning Course in 2021 at National Taiwan Univeristy」，
  並請使用者引用 Yang 等人（ICASSPW 2024）的論文。卡片最後修改 2024-12-21，與 2026-12-12 讀到的內容相同。
- **條件。** 若 MIT 成立：保留著作權與授權聲明（卡片沒有給著作權人名字）。我們只用 3,000 段、不轉發。
- **問題。** MIT 是上傳者自己的聲明；錄音是課程講者的講課，講者與標註者是否授權，沒有向權利人確認。
- **我們做的。** 不轉發音訊；引用論文。r3.2 與 r4 已經用同樣的 3,000 段（抽樣方式相同）發佈。
- **判定：未能確認。** 影響小（3.9 % 的訓練步數、1.82 小時），也可以拿掉（需要重新訓練一輪）；維護者決定要沿用 r3.2、r4 的處理，還是這一輪起不再使用。

### 4. 維護者自己的標註錄音

- 846 段（849 段扣掉 3 段句子與評估集相同的），1.77 小時，每段重複 4 份。聲音與文字都是維護者本人的，沒有第三方授權問題；錄音與逐字稿不散布。
  標籤只取維護者按「接受」或「修正」的文字（`accept`、`edit`），不取模型原本的草稿；`weak`、`exclude` 的不用（r4 的建置工具的規則；r6 沿用，細節我沒有逐行核對）。
- 兩件需要維護者確認的事，**我沒有也不應該讀這些錄音的內容**，所以無法代為確認：
  1. **內容。** r4 用了 312 段；r6 多了 486 段新的。權重可能記住片語，請維護者確認這些口述裡沒有第三方的個人資料或機密，或不想公開的內容。
  2. **「接受」的標籤來自哪個模型。** 維護者「接受」的文字原本是某個模型給的草稿，所以它也是模型的輸出。檔案裡沒有記錄當時是哪個模型（我讀過的 `r4-prep.md` 與建置工具只說明取 `corrected`）；
     可能的候選是原版 `large-v3-turbo`（MIT）與我們自己的 r3.2、r4（Apache-2.0），授權都沒有限制輸出，但這是推測，未能確認。
- **判定：需要維護者決定**（上面兩點）。

### 5. 只負責產生或過濾標籤的模型

| 模型 | 做了什麼 | 授權與出處 | 授權對「用它的輸出訓練」怎麼說 | 判定 |
|---|---|---|---|---|
| v3t2b：`openai/whisper-large-v3`＋LoRA（我們訓練；資料是 Common Voice 17、NTUML2021 與維護者 363 段） | 為 Common Voice 25 產生標籤文字 | 基底 `openai/whisper-large-v3` 卡片 `license: apache-2.0`（<https://huggingface.co/openai/whisper-large-v3>） | Apache-2.0 的條文沒有限制輸出；卡片的使用說明（Evaluated Use）只有建議：「we caution against using Whisper models to transcribe recordings of individuals taken without their consent」，不是授權條件。它的訓練資料有第 3 項（NTUML2021）的疑問，輸出文字也沿用同樣的狀況 | **可以公開** |
| `CohereLabs/cohere-transcribe-2.0`（2B；加拿大公司） | 第二個標籤來源：只有它與 v3t2b 一致的片段才採用，並**不**直接提供標籤文字 | 卡片 YAML `license: apache-2.0`，卡片表格「License：Apache 2.0」；Hugging Face API 回報同樣的授權，非 gated（<https://huggingface.co/CohereLabs/cohere-transcribe-2.0>）。repo 裡**沒有 LICENSE 檔**（`/raw/main/LICENSE` 回 404），授權只在卡片與中繼資料 | 卡片沒有任何關於使用輸出、或用輸出訓練其他模型的限制或條件；Apache-2.0 本身也沒有。它的訓練資料來源沒有審查 | **可以公開**（授權只靠卡片，沒有 LICENSE 檔） |
| `dropbox-dash/faster-whisper-large-v3-turbo`（原名 `mobiuslabsgmbh/faster-whisper-large-v3-turbo`；OpenAI turbo 的 CTranslate2 轉換） | 只用來過濾 Common Voice 17 的 `other`（轉寫後與標註比對，差太多的丟掉）；不產生任何訓練標籤 | 卡片 `license: mit`（<https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo>，轉址到現名） | MIT 沒有限制輸出 | **可以公開** |
| 基底 `openai/whisper-large-v3-turbo` | r6 的基底權重（合併後的衍生模型） | 卡片 `license: mit`（<https://huggingface.co/openai/whisper-large-v3-turbo>） | 衍生模型要保留 MIT 的著作權與授權聲明（Copyright (c) 2022 OpenAI），r4 的 model card 已這樣做 | **可以公開** |

沒有用到的：Breeze-ASR-25（只在評估時當比較基準）、r5t、Cohere Transcribe 2 Nano（只評估）、串流 Zipformer（#70）的自動標註資料（r6 的資料來源只有上面四項，見 `mix_summary.json` 的 `sources`）。
文字轉換用的 OpenCC 是工具，不是模型，不在這張表裡。

### 6. 沒有用來訓練、但在流程裡出現的資料

- **Common Voice 17 test 整份**（4,982 段、1,210 位說話者）、**維護者 50 段評估集**、**formosaspeech**（上游是政府資料開放授權條款第 1 版，只用來評估）：
  只用來當「訓練資料不可以和它重疊」的比對對象，依音訊雜湊、句子、說話者核對。它們的音訊沒有放進訓練。
- **300 段 dev**：Common Voice 17 dev 的 300 段，只用來記錄 dev loss 與選 checkpoint（CC0，授權同第 1 項）。

### 維護者的決定（2026-12-17）

1. **Common Voice 25**：照現況發佈，model card 如實寫出取得方式與沒有讀到的條款；另外打算去信詢問 Mozilla。CC0 1.0 本身沒有禁止再散布，也沒有要求公開訓練資料；
   禁止鏡像的是下載平台的條款，對象是資料集。若得知這份資料因為有人撤回同意而下架，下一輪就不再使用對應的資料。
2. **NTUML2021**：沿用 r3.2、r4 的處理。
3. **維護者的錄音**：維護者確認內容可以用在公開的模型；錄音與逐字稿不散布。
4. **權重的授權**：Apache-2.0，與 r4 相同。
5. **發佈位置**：Hugging Face `iblislin/whisper-turbo-zhtw-ct2` 與 `iblislin/whisper-turbo-zhtw-ggml`，tag `r6`。

### 這次沒能讀到的

- Mozilla Data Collective 上 Common Voice 25 zh-TW 的授權原文與額外限制（頁面顯示已移除，API 沒有授權存取）。
- Mozilla 對「已以 CC0 釋出的 Common Voice 舊版本，在第三方鏡像上」的明確說明；只讀到 FAQ 的一般性說法。
- NTUML2021 講課人與標註者的授權。
- Cohere Transcribe 2 的 repo 之外是否有其他授權文件（repo 裡沒有 LICENSE 檔）。
- 兩個標籤模型各自的訓練資料來源（沒有審查）。

### 出處（2026-12-17 讀取）

| 內容 | 位置 |
|---|---|
| Common Voice 17 鏡像卡片與 API | <https://huggingface.co/datasets/fsicoli/common_voice_17_0>（`license: cc0-1.0`） |
| Mozilla 官方 Common Voice 17 的搬遷說明 | <https://huggingface.co/datasets/mozilla-foundation/common_voice_17_0> |
| Mozilla FAQ：Common Voice 能不能從其他平台取得 | <https://community.mozilladatacollective.com/faq-can-i-get-the-common-voice-or-other-mdc-datasets-from-other-platforms-like-github-or-hugging-face/> |
| Common Voice 25 zh-TW 鏡像卡片與 API | <https://huggingface.co/datasets/OpenFormosa/common_voice_25_zh-TW>（`license: cc0-1.0`） |
| Common Voice 25 zh-TW 的來源頁（「Dataset removed」） | <https://mozilladatacollective.com/datasets/cmn2g7eaj01fio10769r1m96n>（API 回 403） |
| MDC 服務條款與附錄 1 | <https://mozilladatacollective.com/terms>（Last Updated：October 28, 2026） |
| CC0 1.0 法律文字 | <https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt> |
| NTUML2021 卡片 | <https://huggingface.co/datasets/ky552/ML2021_ASR_ST> |
| Cohere Transcribe 2 卡片與 API | <https://huggingface.co/CohereLabs/cohere-transcribe-2.0>（`license: apache-2.0`） |
| whisper-large-v3、large-v3-turbo 卡片 | <https://huggingface.co/openai/whisper-large-v3>、<https://huggingface.co/openai/whisper-large-v3-turbo> |
| faster-whisper-large-v3-turbo 卡片 | <https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo> |
| r6 的資料摘要、標籤品質報告、評估結果 | 訓練機器上的 `mix_summary.json`、`quality-report.json`、`tables.md`、`pairdiff.md`、`scores.txt`（不在本 repo） |

## r7.1 的噪音與非語音（2026-12-21，#177）

r7.1（model card：[`models/whisper-turbo-zhtw-r7.1.md`](models/whisper-turbo-zhtw-r7.1.md)）的語音資料是 r6 的扣掉 NTUML2021 的 18 列，
授權與上一節相同，2026-12-17 維護者的決定照樣適用（Common Voice 25 照現況、NTUML2021 照舊、權重 Apache-2.0）。新加的是背景雜訊與非語音列用的**噪音池**：

- **只收公眾領域、CC0 與 CC BY**：3,719 段、12.34 小時（公眾領域／CC0 1,945 段、CC BY 1,774 段），來源是 FSD50K（逐段 CC0-1.0 或 CC-BY-3.0；NC 與 Sampling+ 在取樣時就排除）、
  MUSAN 的 noise 與 music、SONYC-Backgrounds（CC BY 4.0）、Speech Commands v0.02 的 `_background_noise_`（CC BY 4.0）。
- **MUSAN 依它自己的逐資料夾 LICENSE 判定**，不依 OpenSLR 頁面上整批的 CC BY 4.0：先訓練的 r7 的池裡有 126 段不符（121 段 CC BY-SA、4 段 CC BY-ND、
  1 段在 LICENSE 裡找不到），維護者決定（2026-12-21）拿掉它們重新訓練，就是 r7.1；r7 不發佈。
- **CC BY 的作者標示**：每一段的編號、來源、授權原文、標題、作者、網址列在 GitHub release `models-whisper-turbo-zhtw-r7.1` 的 `ATTRIBUTION.txt`；
  池本身（音訊）不散布。
- 459 列合成的非語音（靜音、抖動、白噪音、粉紅噪音）由程式產生，沒有第三方授權。

## r8.1 多了什麼（2026-12-26，#293）

r8.1（model card：[`models/whisper-turbo-zhtw-r8.1.md`](models/whisper-turbo-zhtw-r8.1.md)）的語音來源和噪音池與 r7.1 相同。
授權上有三件事不同。維護者 2026-12-26 決定照實寫出來並公開。

1. **挑詞用的 CC BY-SA 4.0 資料**：CC-CEDICT（2026-12-21 的檔案），和中文維基百科的詞頻（2026-12-01 的 dump）。
   它們只決定哪些詞放進訓練用的詞表。詞表裡 3,211 個不同的詞，都在我們自己的逐字稿或詞彙檔裡。
   這樣算不算衍生作品，不能保證。
2. **NTUML2021 用得更多**：從 2,982 列增加到 4,366 列。詞表和前文也取自它全部 17,779 段的逐字稿。
   授權仍然只有上傳者寫的 MIT，講課人沒有確認。
3. **Claude 寫的文字**：322 個術語，和兩張修正標籤的表（1,742 筆用字、156 筆大小寫）。

## 出處（2026-12-12 讀取）

| 內容 | 位置 |
|---|---|
| BreezyVoice 論文（引文：摘要與第 1 節、§3.2.2、§4） | <https://arxiv.org/abs/2501.17790> |
| BreezyVoice 模型卡、檔案與 LFS 雜湊 | <https://huggingface.co/MediaTek-Research/BreezyVoice>（`api/models/.../tree/main`） |
| CosyVoice-300M 的檔案與 LFS 雜湊 | <https://huggingface.co/FunAudioLLM/CosyVoice-300M>（`api/models/.../tree/main`） |
| Common Voice 鏡像卡片 | <https://huggingface.co/datasets/fsicoli/common_voice_17_0>（`license: cc0-1.0`）；轉寫檔 `transcript/zh-TW/*.tsv` 與 `clip_durations.tsv`（上表候選的筆數與小時都由它們算出） |
| Common Voice 官方資料集的搬遷說明 | <https://huggingface.co/datasets/mozilla-foundation/common_voice_17_0> |
| CC0 1.0 法律文字 | <https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt> |
| NTUML2021 卡片與論文 | <https://huggingface.co/datasets/ky552/ML2021_ASR_ST>；<https://arxiv.org/abs/2401.00273> |
| whisper-large-v3、v2、turbo 模型卡 | <https://huggingface.co/openai/whisper-large-v3>（`license: apache-2.0`）等 |
| 候選 TTS 與語料的授權欄位 | `hexgrad/Kokoro-82M`（apache-2.0）、`coqui/XTTS-v2`（other）、`suno/bark`（mit）、`google/fleurs`（cc-by-4.0）的 Hugging Face 卡片 |
| r3.2 的資料組成 | `docs/models/whisper-turbo-zhtw-r3.2.md`「訓練資料」、`docs/PLAN-breeze-turbo-pilot.md`「Round 3」 |
