<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 訓練資料的授權與託管計畫（2026-12-12，#74 第 2 步）

這份文件回答三個問題：新訓練用哪些資料、每一份**授權是什麼、能不能再散布、要不要標示來源**；
**哪些放進公開的 Hugging Face 資料集、哪些由 notebook 自己去原處下載**；以及**為什麼不再用合成語音**。
授權文字在 2026-12-12 重新讀過原文（出處附在最後）；查不到的寫「未能確認」。**這不是法律意見**；公開發佈由維護者決定，本次沒有上傳任何東西。

## 結論

1. **從 2026-12-12 起，新訓練的資料只用真人語音**：Common Voice 17.0 zh-TW（CC0：train 7,113 段、dev 多出來的 4,682 段、未驗證 `other` 中通過回讀檢查的 29,302 段）加 NTUML2021 的 3,000 段，共 44,097 筆。
   **BreezyVoice 合成的語音（`synth4`）不再使用**：不在公開資料集、不在 notebook、不在 #74 的 large-v3 teacher 訓練裡。
   原因見下一節：BreezyVoice 的產生器包含 CosyVoice（阿里巴巴，PRC）釋出的權重，落在「不使用 PRC 製造的權重」的規則底下（維護者 2026-12-11 的規則、2026-12-12 的決定）。
   已經發佈的 r3.2、r4 維持發佈，模型卡加註說明（不在這份文件處理）。
2. **公開資料集只放 Common Voice zh-TW**（train、dev 的 300 段、dev-extra、通過檢查的 other，CC0，約 2.0 GB）。「公開並附下架管道」已獲維護者同意；整份標 CC0，卡片附下架聯絡方式。
3. **NTUML2021 不放，由 notebook 從原處下載**：卡片寫 MIT，但那是上傳者的聲明，講課人與標註者的權利沒有確認，而且 notebook 從原處抓只要 5 到 15 分鐘。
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
3. **notebook 從原處下載**：NTUML2021。`tools/gpu-train/fetch_ntuml_subset.py` 一次只下載 13 個 parquet 中的一個、只留需要的 3,000 段、立刻刪掉那個檔案，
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
