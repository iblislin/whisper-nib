# Model card：whisper-turbo-zhtw r3.2（`ggml-whisper-turbo-zhtw-r3.2-*.bin`）

本文件說明 Windows 安裝版內附、以及 GitHub release `models-whisper-turbo-zhtw-r3.2` 提供的語音辨識模型。
這個模型原名 **breeze-turbo r3.2**（檔名 `ggml-breeze-turbo-r32-*.bin`，release `models-r32`），2026-12 改名，
見下方「舊名稱」一節與 issue #42。數字與事實都附上
本 repo 裡的出處；查不到的寫「未能確認」。本文件不是法律意見。

## 一句話

r3.2 是在 OpenAI 的 `openai/whisper-large-v3-turbo` 上，用 LoRA 微調（fine-tuning）、再合併回基底並轉成
whisper.cpp 格式的台灣華語聽寫模型。**它不是 MediaTek 的 Breeze-ASR-25，也不是從 Breeze-ASR-25 衍生的，
與 MediaTek Research 沒有任何關係。** 舊名稱裡的「breeze」指的是訓練資料的做法：仿照 Breeze-ASR-25
公開的配方，用 MediaTek 的 BreezyVoice 文字轉語音（TTS, text-to-speech）模型合成訓練語音；Breeze-ASR-25
本身只在評估時當作比較基準（baseline）。這個名稱容易讓人誤以為是 Breeze-ASR-25 的衍生模型，所以改名為
whisper-turbo-zhtw（#42）。

- 出處：`docs/IDEA-breeze-on-large-v3.md` 第 24 行（「以 `large-v3-turbo` 為基底，套用 Breeze 的 TTS 合成資料配方」）、
  第 3 行（走的是「路線 A（直接微調 turbo）」，沒有用 Breeze-ASR-25 的輸出當標籤）；
  `docs/PLAN-breeze-turbo-pilot.md` 第 10–11 行（「Fine-tune `openai/whisper-large-v3-turbo` with LoRA on
  Breeze-style data, evaluate it against turbo and Breeze-ASR-25」）。

## 檔案

| 檔案 | 內容 |
|---|---|
| `ggml-whisper-turbo-zhtw-r3.2-f16.bin` | 合併後的模型，whisper.cpp ggml 格式，f16 |
| `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin` | 同一個模型的 q8_0 量化版（Windows 完整安裝版內附的就是這個） |

兩個檔案與舊 release `models-r32` 裡的 `ggml-breeze-turbo-r32-f16.bin`、`ggml-breeze-turbo-r32-q8_0.bin`
位元組完全相同（sha256 分別為 `dbe073bb…f054f9`、`b671fe55…31898a`；CI 的 `ci.py fetch-models` 每次建置都核對）。

舊 release `models-r32` 的說明寫的是：「r3.2 = LoRA on whisper-large-v3-turbo, merged, converted with
whisper.cpp v1.9.6 (96ec4d9)」。下面的評估數字量的是同一輪訓練合併後的 CTranslate2 float16 版（faster-whisper 用），
其 `model.bin` 的 sha256 為 `587fffeef71e3c206a8fb61768440556c979f70ab43ed4d1561c33b2a2cd9f11`（`profiles/whisper-turbo-zhtw-r3.2.yaml`
檔頭記錄前 8 碼 `587fffee`）。ggml 檔與 CT2 檔出自同一輪合併權重，這是 release 說明與
`docs/whispercpp-backend.md` 第 15 行的記載；兩種格式之間沒有可以互相核對的雜湊，未逐位元確認。同一個 release 裡的 `ggml-silero-v6.2.0.bin` 是另一個模型（Silero VAD，
voice activity detection），不屬於本文件，授權見文末。

## 授權

| 項目 | 授權 | 出處（2026-12-07 查證） |
|---|---|---|
| 基底模型 `openai/whisper-large-v3-turbo` | MIT（Copyright (c) 2022 OpenAI） | Hugging Face 模型卡 metadata `license: mit`：<https://huggingface.co/openai/whisper-large-v3-turbo>；著作權行取自 OpenAI Whisper 的 LICENSE：<https://github.com/openai/whisper/blob/main/LICENSE> |
| **r3.2 權重本身** | **Apache-2.0**（維護者 2026-12-07 決定，與本 repo 程式碼同一授權；基底模型的 MIT 著作權聲明 Copyright (c) 2022 OpenAI 一併保留） | 本 repo 的 `LICENSE`（Apache-2.0 全文） |

在維護者決定之前，散布這個模型時至少要附上基底模型的 MIT 授權全文與上面的著作權行（MIT 的條件），以及下面
「訓練資料」一節各資料集要求的出處標示。

## 微調方式

出處：`docs/PLAN-breeze-turbo-pilot.md` 的「Round 3.1」「Round 3.2」兩節，以及 `tools/gpu-train/pipeline_r4.sh`
（第 10–16 行寫明 round 4 等於 round 3.2 原樣、再加上維護者自己的錄音；不加時就是 round 3.2 的設定）。

r3.2 實際使用的三支腳本都在 `tools/gpu-train/`：`build_train_mix_r31.py`（組訓練資料；round 3.2 沿用 round 3.1
的版本、未改）、`train_lora_r32.py`（LoRA 訓練）、`merge_and_convert.sh`（合併權重並轉成 CT2）。
這三支是從遠端 GPU 機器原樣收回，只加授權檔頭、並把機器型號改成中性寫法。`build_train_mix_r31.py` 還會匯入
`clean_labels.py` 與 `label_norm_r31.py`、`train_lora_r32.py` 還會用到 `deadline_util.py`；這三個輔助模組也已收進
`tools/gpu-train/`（檔頭授權與內部名稱的處理同上，內容沒有改動邏輯）。唯一不在 repo 裡的是維護者個人的兩份詞彙清單
（`--hotwords-file`、`--terms-file`，或環境變數 `WW_HOTWORDS_FILE`、`WW_TERMS_FILE`）；它們的格式與用法寫在
`tools/gpu-train/README.md`，沒有提供時 `train_lora_r32.py` 會在啟動時報錯並停止。

- **方法**：LoRA，rank 32、alpha 64、dropout 0.05（`tools/gpu-train/pipeline_r4.sh` 第 364 行），每一輪都從
  `openai/whisper-large-v3-turbo` 重新開始訓練（PLAN「Round 3.1」：「fresh from `openai/whisper-large-v3-turbo`」），
  不是接續前一輪的權重；2 張 GPU 的 DDP，1,793 步（PLAN「Round 3 results」、`pipeline_r4.sh` 第 11 行）。
- **合併與轉換**：訓練完把 LoRA 合併進基底模型（`pipeline_r4.sh` 第 401–418 行的 `merge_and_convert.sh`），
  再用 whisper.cpp v1.9.6 轉成 ggml（release `models-r32` 的說明）。轉成 ggml 所用的確切指令不在本 repo 裡，未能確認；CT2 的轉換在 `tools/gpu-train/merge_and_convert.sh`。
- **r3.1 起的標籤修正**：標籤明確帶 `<|zh|><|transcribe|>` 前綴；約 50 % 的樣本用含時間戳記的標籤；
  標點正規化（不留連續標點、`！` 改成 `。`）並在訓練前檢查；約 30 % 的樣本把 2–3 段合成語音接成一段多句的樣本。
- **r3.2 再加上的**：約 50 % 的樣本在 decoder 輸入放一段不計 loss 的 `<|startofprev|>` 提示詞：一半是技術詞彙
  清單（包含維護者實際使用的 hotwords，順序與子集隨機），一半是另一個訓練樣本的文字。目的是讓模型在 faster-whisper
  把 hotwords 放進這個位置時不會失常（PLAN「Round 3.1 — measured on the user's own recordings」與
  「Round 3.2 — prompt-conditioned training」）。

## 訓練資料

> **資料來源說明（2026-12-12 補註）。** 這個模型的訓練資料含有 **BreezyVoice 合成的語音**（下表第一、二列）。BreezyVoice 的產生器包含
> CosyVoice（阿里巴巴，PRC）釋出的權重：論文（arXiv 2501.17790 §3.2.2）寫「We train only the LLM」，而它的 `flow.pt`、`hift.pt`、`speech_tokenizer_v1.onnx`、
> `campplus.onnx` 與 `FunAudioLLM/CosyVoice-300M` 的同名檔案 sha256 完全相同。下表說「兩處都沒有對合成出來的音訊另訂條款」仍然成立（授權文字上沒有限制），
> 但這代表模型權重雖然是從非 PRC 的 `whisper-large-v3-turbo` 微調而來，訓練資料有一部分是用 PRC 製造的權重產生的。
> **2026-12-12 起訓練的新模型不再使用合成語音**；這個已發佈的版本維持不變。細節見 [`../train-data-licences.md`](../train-data-licences.md) 與
> [`../model-lineage.md`](../model-lineage.md)。

r3.2 用的資料組合與 r3 相同（PLAN「Round 3.1」：「same mix」；「Round 3 results」稽核了組成）。

| 資料 | 用量 | 用途 | 授權（2026-12-07 查證） |
|---|---|---|---|
| 合成語音（synthetic speech）：FineWeb2 `cmn_Hani` 的文字，經 `MediaTek-Research/BreezyVoice` 合成 | 5,818 段（合成時共 6,005 段、14.12 小時，156 種聲音） | 訓練 | 文字：FineWeb2 為 ODC-By 1.0，並受 Common Crawl 使用條款約束（<https://huggingface.co/datasets/HuggingFaceFW/fineweb-2>）。TTS：BreezyVoice 的程式碼與權重皆為 Apache-2.0（<https://github.com/mtkresearch/BreezyVoice>、<https://huggingface.co/MediaTek-Research/BreezyVoice>）；兩處都沒有對合成出來的音訊另訂條款 |
| 上一列合成時用的聲音樣本（speaker prompt） | 156 段，每位說話者一段，取自 Common Voice zh-TW train | 只用來決定合成語音的音色 | 同下一列，CC0-1.0 |
| Common Voice 17.0 zh-TW train（`fsicoli/common_voice_17_0` 鏡像，官方版已不提供 zh-TW） | 7,113 段、175 位說話者、6.48 小時 | 訓練 | CC0-1.0（<https://huggingface.co/datasets/fsicoli/common_voice_17_0>） |
| Common Voice 17.0 zh-TW dev | 300 段 | 訓練時的 dev loss | CC0-1.0 |
| NTUML2021（`ky552/ML2021_ASR_ST`，臺大 2021 年機器學習課程錄音） | 抽 3,000 段 | 訓練（中英夾雜） | 資料集卡片寫 MIT（<https://huggingface.co/datasets/ky552/ML2021_ASR_ST>）；見下方「注意」 |

- 合成文字在使用前先做了文件層級的內容過濾（PLAN「Clean corpus and resumed synthesis」「Refilter done」）。
  r3 的合成語音（`synth4`）用的是哪一份過濾後的句子庫，PLAN「Round 3」一節沒有寫明，未能逐字確認；
  資料來源（FineWeb2 `cmn_Hani`）是確定的。
- **維護者自己的口述錄音（the maintainer's own dictation recordings）沒有用來訓練 r3.2**
  （`tools/gpu-train/pipeline_r4.sh` 第 10–16 行：加入它們的是 round 4）。這些錄音只用於私下評估、只記錄計數，不散布。
- 注意：NTUML2021 的 MIT 寫在資料集卡片 YAML 的 `dataset_info` 底下，Hugging Face 因此沒有把它當成資料集的
  授權欄位顯示（API 的 `license` 為空）；卡片的文字是上傳者的聲明。錄音本身是課程講者的講課內容，上傳者
  與講者的關係以卡片引用的論文為據，未另外向權利人確認。論文是 Yang et al.,
  “Investigating Zero-Shot Generalizability on Mandarin-English Code-Switched ASR and Speech-to-text
  Translation of Recent Foundation Models with Self-Supervision and Weak Supervision”, ICASSPW 2024
  （<https://arxiv.org/abs/2401.00273>，DOI 10.1109/ICASSPW62465.2024.10626762）。作者包含該課程的講者
  Hung-yi Lee（李宏毅）。論文第 2.2 節說明 NTUML2021 是作者團隊自己整理、釋出的語料，內容是課程錄音、
  中文轉寫，以及由 20 多位雙語標註者完成的英文翻譯，並以腳註連到上述 Hugging Face 資料集。論文本身沒有寫
  語料的授權條款（2026-12-07 查閱）。

## 評估

數字取自 `profiles/whisper-turbo-zhtw-r3.2.yaml` 檔頭與 PLAN「Round 3.2 results」。條件：CTranslate2 fp16（合併後、
轉 ggml 之前的同一個模型）、faster-whisper、beam 5、不開 VAD、含時間戳記解碼；各 300 段；CER（字元錯誤率，
character error rate）在雙方都做 OpenCC `s2twp`、去掉標點與空白後計算。

| 模型 | formosaspeech CER（不加 hotwords） | Common Voice zh-TW test CER（不加 hotwords） |
|---|---|---|
| **r3.2** | **26.71 %** | **6.75 %** |
| r3 | 25.84 % | 6.50 % |
| 基底 large-v3-turbo | 24.56 % | — |

> **註（2026-12-25，數字的寫法）：** 各模型寫數字的方式不同，會影響 CER。數字統一成同一種寫法之後，formosaspeech 是 r3.2 26.06 %、r3 24.87 %、基底 24.10 %；r3.2 比基底高 1.97 [+0.63, +3.40] 個百分點。Common Voice 上 r3.2 不變。
> 這次重算時，統一寫法之前的 formosaspeech 數字也略低：r3.2 是 26.63（上表 26.71）、基底 24.48（24.56）、r3 25.59（25.84）。很可能是計分用的 OpenCC 版本不同，沒有證實。

- `MediaTek-Research/formosaspeech` 是評估專用，從未拿來訓練。它本身沒有寫授權（資料集卡片只寫衍生自
  <https://scidm.nchc.org.tw/dataset/grandchallenge>），本專案只在評估時下載使用，不散布。
  它的上游資料集是國家實驗研究院科技政策研究與資訊中心（科政中心）在 SciDM 上發布的「科技大擂台_測試資料集
  Formosa Language Understanding Dataset (FLUD)」，以「政府資料開放授權條款第 1 版」（OGL-TW-1.0，
  <https://data.gov.tw/license>）釋出。這是 SciDM API `package_show?id=grandchallenge` 的 `license_id`，
  2026-12-07 查閱。MediaTek 重新包裝的這一版是否沿用同樣的條款，它沒有寫，所以未能確認。
- 比較基準（不同一輪量測，條件見 PLAN「Morning report」「Round 3 results」）：Breeze-ASR-25 在 formosaspeech
  22.07 %（不加提示詞）、在 Common Voice zh-TW test 7.87 %（加提示詞）。Breeze-ASR-25 的授權是 Apache-2.0
  （<https://huggingface.co/MediaTek-Research/Breeze-ASR-25>），本專案不散布它。
  **註（2026-12-25）：** 數字統一成同一種寫法之後，Breeze-ASR-25 是 21.54 % 與 6.58 %。所以在 Common Voice 上，r3.2（6.75 %，不加提示詞）和它看不出差異：+0.17 [−1.22, +1.51]；在 formosaspeech 上 r3.2 比它高 4.52 [+3.34, +5.70]。
- 加上 hotwords 時，formosaspeech 這種約 50 秒的長音檔 CER 會升到 42.96 %，基底 turbo 也一樣（24.56 % → 41.14 %），
  這是 hotwords 機制在長音訊上的問題，不是這次訓練造成的；短音檔（Common Voice）幾乎不受影響（6.62 %）。
- r3.2 在 formosaspeech 上沒有贏過基底 turbo；它的價值在標點（turbo 不加提示詞幾乎不加標點）、以及消除了
  r3 的亂碼字元（U+FFFD）與重複標點：300 段中 U+FFFD 0 行、重複標點 4 行（r3 分別是 17、72）。
- whisper.cpp 的 ggml 版與 CTranslate2 版的辨識結果是否逐字相同，沒有在公開資料集上量過；`docs/whispercpp-backend.md`
  的量測用的是維護者自己的標註錄音（不公開）。

## 已知限制

- 在公開的長篇真實語音（formosaspeech）上，CER 比基底 turbo 高約 2 個百分點（數字統一寫法之後也是）；Common Voice 上對基底的優勢有一部分
  是同來源（in-domain）的效果（PLAN「Round 3 results」），對 Breeze-ASR-25 則看不出優勢。
- 訓練資料以合成語音與朗讀語音為主，真實的口語、口音與嘈雜環境的代表性有限。
- 長音檔（超過 30 秒）加上很長的 hotwords 清單時，可能出現重複迴圈或寫出英文（任何 turbo 模型都會）。
- 會加標點，標點風格學自合成文字與 Common Voice，未必符合每個人的習慣。
- 只針對繁體中文（台灣華語）與中英夾雜；其他語言沒有評估。
- 還沒有用不偏向任何模型的標註集，量測維護者自己聲音上的表現（PLAN「Round 3.1 — measured on the user's own
  recordings」說明了現有標註集為何偏向 r3）。

## 同一個 release 的 Silero VAD

`ggml-silero-v6.2.0.bin` 是 Silero VAD v6.2 的 whisper.cpp 格式。授權 MIT（Copyright (c) 2020-present Silero Team），
出處 <https://github.com/snakers4/silero-vad/blob/v6.2/LICENSE>（2026-12-07 查證）。

## 舊名稱

2026-12 以前，這個模型叫 **breeze-turbo r3.2**。改名只改名稱，權重一個位元都沒有變。舊名稱永久有效：

| 舊 | 新 | 說明 |
|---|---|---|
| `ggml-breeze-turbo-r32-q8_0.bin`、`ggml-breeze-turbo-r32-f16.bin` | `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin`、`-f16.bin` | 模型資料夾裡已有舊檔名的檔案照常載入、在「下載模型」視窗顯示為已下載，不會再下載一次；不需要改檔名 |
| GitHub release `models-r32` | `models-whisper-turbo-zhtw-r3.2` | 舊 release 永遠保留不動，已安裝的 0.2.0 從那裡下載模型 |
| 設定值 `model_path: models/ggml-breeze-turbo-r32.bin` | `models/ggml-whisper-turbo-zhtw.bin` | 兩者都表示「沒有指定模型」，不需要改設定檔 |
| profile `breeze-turbo-r32`（Linux 原始碼版） | `whisper-turbo-zhtw-r3.2` | 舊名稱是指向新檔的 symlink |
| 本文件的舊路徑 `docs/models/breeze-turbo-r32.md` | 本文件 | 舊路徑留著一份轉介短文（0.2.0 的「關於」頁連到那裡） |
