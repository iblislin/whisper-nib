<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# r3.2 訓練資料的授權與託管計畫（2026-12-12，#74 第 2 步）

這份文件回答兩個問題：r3.2 配方用的每一份資料**授權是什麼、能不能再散布、要不要標示來源**；以及因此
**哪些可以放進公開的 Hugging Face 資料集、哪些要讓 notebook 自己去原處下載**。所有授權文字都在 2026-12-12
重新讀過原文（出處附在最後）；查不到的寫「未能確認」。**這不是法律意見**，公開發佈由維護者決定；本次沒有上傳任何東西。

## 結論

1. **可以放進公開資料集**：合成語音 `synth4`（5,818 段去重後的句子，扣掉含個資樣式的幾筆）與 Common Voice zh-TW
   的 train（7,113 段）和 dev 的 300 段。整份以 **ODC-By 1.0** 發佈（因為句子來自 FineWeb2）；Common Voice 的部分另外是 **CC0**。
2. **不放，改由 notebook 從原處下載**：NTUML2021（臺大機器學習課程錄音，3,000 段）。卡片寫 MIT，但那是上傳者的聲明，
   講課人與標註者的權利沒有確認，而且 notebook 從原處抓只要 5 到 15 分鐘，沒有必要轉發。
3. **不需要使用者重新產生任何東西**。（重新合成需要 BreezyVoice 的環境與 GPU：r3 的合成用 2 張 GPU 跑了約 4 小時，
   見 PLAN「Round 3 phase A/B」；不可能叫使用者做。）
4. **有兩件事要維護者決定**（見「待決問題」）：合成句子是網頁摘錄，第三方著作權不在 ODC-By 的範圍內；
   BreezyVoice 部分源自 CosyVoice，與 2026-12-11「不用 PRC 製造的權重」的規則要不要對齊。
5. 另有一個**事實錯誤要更正**：`openai/whisper-large-v3` 的 Hugging Face 模型卡寫的是 **Apache-2.0**，不是 MIT
   （turbo 才是 MIT）；`docs/model-lineage.md` 與 #74 的留言寫成 MIT。

## 授權表

| 資料 | 來源 | 授權（引用的原文） | 大小 | 可再散布？ | 標示要求 |
|---|---|---|---|---|---|
| **FineWeb2 `cmn_Hani` 的句子**（`synth4` 的文字與標註） | <https://huggingface.co/datasets/HuggingFaceFW/fineweb-2> | 「released under the permissive **ODC-By 1.0 license**」、「The use of this dataset is also subject to CommonCrawl's Terms of Use」（卡片）；`cardData.license` = `odc-by` | 5,818 句（8 到 60 字；從約 6,005 段合成時的句子去重） | **可以**，條件是 ODC-By §4.2：以同一授權散布、附授權全文或其 URI、保留著作權與授權聲明。**但 §2.4：「this License does not cover any rights (other than Database Rights or in contract) in individual Contents」**，也就是每個網頁自己的著作權不在授權內。Common Crawl 使用條款另要求「respect the copyrights and other applicable rights of third parties」並由使用者承擔風險 | 必須。ODC-By §4.3 的範例聲明：「Contains information from DATABASE NAME which is made available under the ODC Attribution License」（附資料庫與授權的超連結）。公開使用以這些資料訓練的模型時，也建議放同一句 |
| **BreezyVoice 合成的音訊**（`synth4` 的 wav） | 工具：<https://huggingface.co/MediaTek-Research/BreezyVoice>（MediaTek Research，台灣） | 模型卡 metadata `license: apache-2.0`；GitHub `mtkresearch/BreezyVoice` 的 LICENSE 為 Apache-2.0（API `spdx_id`）。模型卡寫「BreezyVoice is partially derived from CosyVoice」；CosyVoice 為 Apache-2.0（API `spdx_id`）。**兩個專案的 README 與授權檔都沒有針對「合成出來的音訊」另訂條款**（我搜過 licen／disclaim／consent／ethic／misuse／generated／synthetic／watermark／permission，BreezyVoice 沒有命中；CosyVoice 只有一段 Disclaimer：「for academic purposes only … If any content infringes on your rights, please contact us to request its removal」，針對的是它自己的範例） | 6,005 段、14.12 小時、156 種合成聲音（去重後 5,818 段、14.07 小時）；wav 約 1.6 GB | **可以**（沒有找到限制；Apache-2.0 本身不處理輸出的歸屬，這一點未能確認有任何明文授予，只是沒有限制） | 授權不要求。建議在資料集卡片致謝 BreezyVoice 與 CosyVoice |
| **合成用的聲音樣本**（speaker prompt，不散布） | Common Voice zh-TW train，每位說話者一段，共 156 段 | CC0（見下列） | 156 段 | 不放進資料集（只用來決定音色） | 無。但注意：合成聲音是這 156 位捐贈者聲音的複製（見「待決問題」） |
| **Common Voice 17.0 zh-TW train** | 鏡像 <https://huggingface.co/datasets/fsicoli/common_voice_17_0>（官方 `mozilla-foundation/common_voice_17_0` 已不在 Hugging Face 提供，卡片寫「exclusively available through Mozilla Data Collective」） | 鏡像卡片 `license: cc0-1.0`。CC0 1.0 法律文字：權利人「irrevocably and unconditionally waives, abandons, and surrenders」其著作權，並涵蓋「publicity and privacy rights pertaining to a person's image or likeness」 | 7,113 段、6.48 小時、175 位說話者；wav 約 747 MB | **可以**（CC0） | 不要求。資料集卡片仍致謝 Mozilla Common Voice；**說話者 id（`client_id` 雜湊）在打包時換成 `cv-0001`…**，不散布可回查的識別碼 |
| **Common Voice 17.0 zh-TW dev** | 同上 | 同上 | 4,982 段，**只取 300 段**（只用來記錄 dev loss；取法與組訓練資料時完全相同） | **可以**（CC0） | 同上 |
| **NTUML2021**（`ky552/ML2021_ASR_ST`） | <https://huggingface.co/datasets/ky552/ML2021_ASR_ST>（2021 年臺大機器學習課程錄音、中文轉寫與英文翻譯） | 卡片 YAML `dataset_info` 底下有 `license: mit`；Hugging Face API 的 `cardData.license` 是空的（所以頁面不顯示授權欄位）。卡片文字請使用者引用 Yang 等人（ICASSPW 2024）的論文；論文沒有寫授權條款 | train 共 17,779 段，13 個 parquet（合計 4.11 GB）；**r3.2 只用 3,000 段、1.82 小時（約 210 MB）** | **卡片說可以，但我們不轉發**：MIT 是上傳者自己的聲明，錄音是課程講者的講課內容，講者與標註者是否授權沒有向權利人確認 | 若使用：保留 MIT 聲明；引用論文 |
| **`openai/whisper-large-v3`**（基底權重，由 notebook 在訓練時從 Hugging Face 下載，不屬於資料） | <https://huggingface.co/openai/whisper-large-v3> | 模型卡 `license: apache-2.0`（`license:apache-2.0` 標籤）；**不是** MIT。GitHub 的 `openai/whisper` 程式碼庫是 MIT（LICENSE 檔首行「MIT License」、「Copyright (c) 2022 OpenAI」），兩處的說法不一致，權重以下載來源的模型卡為準 | 約 3 GB（fp16） | 本專案不散布它 | 散布衍生模型時依 Apache-2.0：附授權全文、保留著作權與 NOTICE、註明修改過 |

標「可以」的都是**授權文字上**沒有禁止；它不等於沒有任何風險，見「待決問題」。

## 託管計畫

1. **公開的 Hugging Face 資料集 `iblislin/whisper-turbo-zhtw-train-r32`**（名稱可改；2026-12-12 查詢時沒有同名資料集）：
   `synth4/`、`cv-zhtw/train/`、`cv-zhtw/dev/`，每個資料夾一份 `manifest.jsonl` 加數個約 400 MB 的 `wav-NNNNN.tar`（無損 FLAC，16 kHz 單聲道），
   外加 `README.md`（資料集卡片：授權、致謝、筆數、下架聯絡方式）、`SHA256SUMS`、`packaging-report.json`（只有筆數）。預估合計 1.2 到 1.5 GB（以打包腳本實測為準）。
2. **授權寫法**：整份 `license: odc-by`，卡片逐項說明；`cv-zhtw/` 另標 CC0，可單獨取用。卡片內含 ODC-By §4.3 的聲明句。
3. **notebook 從原處下載**：NTUML2021。`tools/gpu-train/fetch_ntuml_subset.py` 一次只下載 13 個 parquet 中的一個、只留需要的 3,000 段、立刻刪掉那個檔案，
   所以磁碟最多只多 320 MB；挑哪 3,000 段與 r3.2 完全相同（`random.Random(0).sample(range(17779), 3000)`，已與 r3.2 實際訓練資料的 3,000 段逐筆比對：索引集合與檔名都一致）。
4. **使用者要重新產生的**：無。使用者自己的錄音是選用，只留在他自己的雲端硬碟（見 notebook 第 6 步）。
5. **永遠不放**：維護者本人的錄音與標註（r4 的資料）、評估集（formosaspeech、本人評估集）、維護者的個人詞彙清單（`--hotwords-file`、`--terms-file`；notebook 改用中性的範例清單，所以它訓練出來的模型與 r3.2 在 prompt 詞彙上略有不同）。

## 打包流程（維護者在 GPU 機器上做，本次沒有執行）

```
# 需要 numpy 與 soundfile（訓練用的容器裡都有）；腳本只寫本機資料夾，沒有任何網路程式碼
python3 tools/gpu-train/package_dataset.py build \
  --synth4-manifest data/synth4/manifest.jsonl \
  --cv-train-manifest data/cv-zhtw/train/manifest.jsonl \
  --cv-dev-manifest data/cv-zhtw/dev/manifest.jsonl \
  --out /path/to/whisper-turbo-zhtw-train-r32
python3 tools/gpu-train/package_dataset.py verify /path/to/whisper-turbo-zhtw-train-r32
```

它做的事與原因：

* synth4：丟掉帶 `source` 欄位的 7,176 列（舊的單一說話者），去掉 CJK 字元間的空白，依文字去重（與 `build_train_mix_r4.py` 用同樣的函式），
  所以放出去的就是訓練資料混合時抽樣的那個集合；
* **含個資樣式的列預設不放**（e-mail、網址、電話、身分證字號；`--keep-flagged` 可關掉）。FineWeb2 只匿名化 e-mail 與公開 IP，卡片自己寫
  「it is very likely that some personable identifiable information (PII) will be present」；被排除的筆數寫在 `packaging-report.json`；
* Common Voice：`client_id` 換成 `cv-0001`…；dev 的 300 段用與組訓練資料相同的抽樣；
* 音訊存成 FLAC（無損，`verify` 會逐檔解碼並與原 wav 比對取樣值），分成約 400 MB 的 tar；tar 內容固定（同樣輸入得到同樣的位元組）；
* 輸出資料夾必須是空的，不會覆蓋任何東西。

審閱 `README.md` 與 `packaging-report.json` 之後，**由維護者親手**建立資料集並上傳（建議先建成 private，看過卡片再改 public）：

```
hf upload-large-folder iblislin/whisper-turbo-zhtw-train-r32 /path/to/whisper-turbo-zhtw-train-r32 --repo-type dataset
```

## 在這個 repo 裡的檢查（沒有用到真實資料）

* `tools/gpu-train/test_data_scripts.py`：用合成的小資料測打包（來源列的丟棄、去重、個資樣式、FLAC 無損、說話者匿名、
  dev 抽樣與組訓練資料一致、分片、位元組可重現、損壞偵測）、NTUML 的抽樣與檔名、以及**把打包結果解開後交給真正的
  `build_train_mix_r4.py`** 組出一份訓練資料；
* 抽樣的對照（不在測試裡，因為要用真實資料）：2026-12-12 在 GPU 機器上唯讀比對，r3.2 的訓練資料裡 3,000 段 NTUML 的索引集合
  等於 `random.Random(0).sample(range(17779), 3000)`，並且資料集的第 12623、13781、1326、2 列與 r3.2 的檔名對得上。

## 待決問題（要維護者決定）

1. **合成句子的第三方著作權。** ODC-By 只涵蓋資料庫，不涵蓋每個網頁自己的著作權（§2.4），Common Crawl 條款要求使用者尊重第三方著作權並承擔風險。
   放出去的是 8 到 60 字的短句摘錄，已做過文件層級的內容過濾，且有下架聯絡方式；但風險不是零。替代方案是不放 `synth4`（只剩 Common Voice 加 NTUML，
   約少六成資料，配方就不是 r3.2）。建議：放，並維持下架機制。
2. **BreezyVoice 源自 CosyVoice（阿里巴巴，PRC）。** 2026-12-11 的規則是「不使用 PRC 製造的權重，也不用它們的 fine-tune」；
   這裡散布的是 TTS 的**輸出**，不是權重，r3.2 與 r4 已經用過同樣的資料。要不要視為符合規則，請決定。
3. **`openai/whisper-large-v3` 的授權是 Apache-2.0，不是 MIT。** 請更正 `docs/model-lineage.md`（系譜圖與備註寫 MIT）與 #74 的留言；
   之後發佈訓練出來的模型時，要附 Apache-2.0 全文、保留著作權與 NOTICE、註明修改。
4. **聲音複製。** 156 種合成聲音是 156 位 Common Voice 捐贈者聲音的複製。CC0 已涵蓋肖像與隱私權的拋棄，授權上沒有問題；
   但捐贈者當初大概沒有想到會被拿去複製聲音。資料集卡片已說明「不帶任何可回查的識別碼」。若你覺得不妥，可只放真人錄音的部分。
5. **Common Voice 的鏡像。** 官方在 Hugging Face 的版本已移除，我們依賴第三方鏡像 `fsicoli/common_voice_17_0`；放進我們的資料集可以避免它哪天消失。
   Mozilla 現行條款（Data Collective）對它之前以 CC0 釋出的舊版本怎麼說，未能確認；CC0 的拋棄文字寫明不可撤回。
6. **NTUML2021 的授權確認。** 若日後想轉發它，需要先向權利人（課程講者與資料集作者）確認；目前不需要。

## 出處（2026-12-12 讀取）

| 內容 | 位置 |
|---|---|
| FineWeb2 卡片：授權、Common Crawl 條款、個資與下架 | <https://huggingface.co/datasets/HuggingFaceFW/fineweb-2/raw/main/README.md>（"Licensing Information"、"Personal and Sensitive Information and opt-out"） |
| ODC-By 1.0 全文（§2.4、§4.2、§4.3） | <https://opendatacommons.org/licenses/by/1-0/> |
| Common Crawl 使用條款 | <https://commoncrawl.org/terms-of-use> |
| BreezyVoice 模型卡、README、LICENSE | <https://huggingface.co/MediaTek-Research/BreezyVoice>、<https://github.com/mtkresearch/BreezyVoice> |
| CosyVoice 授權與 Disclaimer | <https://github.com/FunAudioLLM/CosyVoice> |
| Common Voice 鏡像卡片 | <https://huggingface.co/datasets/fsicoli/common_voice_17_0>（`license: cc0-1.0`） |
| Common Voice 官方資料集的搬遷說明 | <https://huggingface.co/datasets/mozilla-foundation/common_voice_17_0> |
| CC0 1.0 法律文字 | <https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt> |
| NTUML2021 卡片與論文 | <https://huggingface.co/datasets/ky552/ML2021_ASR_ST>；<https://arxiv.org/abs/2401.00273> |
| whisper-large-v3 模型卡 | <https://huggingface.co/openai/whisper-large-v3>（`license: apache-2.0`） |
| r3.2 的資料組成與舊的授權查證 | `docs/models/whisper-turbo-zhtw-r3.2.md`「訓練資料」、`docs/PLAN-breeze-turbo-pilot.md`「Round 3」 |
