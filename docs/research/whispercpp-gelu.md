<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #179 whisper.cpp 的 GELU 是 tanh 近似：對 r6 的 CER 有影響嗎？

狀態：**量測紀錄**（2026-12-20）。問題（#179，來自 #167 的 whisper.cpp 小實驗）：app 現在用的 stock whisper.cpp（v1.9.6）
在 encoder 與 decoder 裡用 `ggml_gelu`，那是 GELU 的 tanh 近似；Whisper 原本用的是精確（erf）GELU。把它換成
`ggml_gelu_erf`，**r6 的轉寫錯誤率**會不會變好？值不值得帶一個 patch？

**來源標記**：[M] = 本文的量測；[S] = 讀 whisper.cpp / ggml 程式碼得到的事實；[G] = **推測**，沒有量過。

## TL;DR

- **答案：不值得。** 在 r6（q8_0 與 f16）、CPU 與 Vulkan 兩種後端、643 段音訊（cv300、43 段長輸入、NTUML2021 中英夾雜 300 段）上，
  erf 與 tanh 的 CER 差距全部在 ±0.25 個百分點內，各組的 95 % 區間幾乎都包含 0（見 §3）[M]。四組設定合併的差距是
  **−0.05 個百分點**（區間 −0.12 … +0.02）：沒有可以主張的改善 [M]。
- **為什麼這麼小**：同一批 cv300 上，兩種 GELU 解碼出**同一串 token** 的片段，token 機率的對數平均只差 **+0.0005**
  （平均絕對值 0.0028）[M]。tanh 近似與 erf 的最大絕對差只有 4.7e-4（x = −2.7 附近）[M]；在 r6 這種整段 encoder 上，
  這個差距到不了文字。
- 文字有變動的片段約佔 3–4 %（每組 20–24 / 643），變好與變壞的片段數量接近（四組合計 24 好、17 壞、其餘 CER 不變）[M]。
- **只有一處看得到傾向**：NTUML2021 上四組都是 erf 略低（−0.14 … −0.19，CPU q8_0 持平），合併後 −0.12（區間 −0.25 … −0.01）。
  這是事後挑出來的子集，四組又不是獨立的，而且折算只有約 4–5 個字；不構成要帶 patch 的理由 [M]。
- **成本**：CPU 上 erf 每個請求慢約 **4 %**（q8_0 +3.8 %、f16 +4.4 %，三輪交錯量測一致）[M]；原因見 §5。Vulkan 上約 +6 %，但各輪重疊，
  不能算量到 [M]。
- **建議：app 的 stock 路徑不帶 patch。** 兩行（其實是四處）的修改附在 §2，需要時自行套用。block-causal 實驗 patch（#167）
  本來就預設 erf，那是另一個模型（blockcausal1），不受這個結論影響。

## 1. 這個近似在哪裡

whisper.cpp v1.9.6（`96ec4d9`，`packaging/linux/pins.env` 釘選的版本）的 `src/whisper.cpp` 有 4 處 `ggml_gelu` [S]：

| 位置 | 行 | 次數 |
|---|---|---|
| `whisper_build_graph_conv`（encoder 前面的兩層 1-D 卷積） | 2054、2059 | 各 1 次 |
| `whisper_build_graph_encoder`（每一層 encoder 的 MLP） | 2269 | 32 層，各 1 次 |
| `whisper_build_graph_decoder`（每一層 decoder 的 MLP） | 2850 | 4 層，各 1 次 |

`ggml_gelu` 的公式是 tanh 近似；`ggml_gelu_erf` 是精確公式 `0.5·x·(1 + erf(x/√2))`，CPU、CUDA、Vulkan、Metal 的後端
都支援（`GGML_UNARY_OP_GELU_ERF`）[S]。

CPU 後端還有一層：stock 的 `ggml_gelu` 在 CPU 上定義了 `GGML_GELU_FP16`，**不是直接算公式，而是把輸入四捨五入成 fp16，
查一張 65,536 項的表，結果也是 fp16**（`ggml/src/ggml-cpu/vec.h:46、1035–1046`；表在 `ggml-cpu.c:3898` 用 tanh 公式建立）。
`ggml_gelu_erf` 則是對每個元素呼叫 `erff` 的 fp32 純量迴圈（`vec.h:1058`）[S]。所以 CPU 上實際比較的是「tanh 公式加 fp16 查表」
與「fp32 的 erf」。

## 2. 兩個建置

兩個建置**只差**上表那 4 處 `ggml_gelu` → `ggml_gelu_erf`（`src/whisper.cpp`，+4 −4）：

```diff
--- a/src/whisper.cpp
+++ b/src/whisper.cpp
@@ -2054 +2054 @@ static struct ggml_cgraph * whisper_build_graph_conv(
-            cur = ggml_gelu(ctx0, cur);
+            cur = ggml_gelu_erf(ctx0, cur);
@@ -2059 +2059 @@ static struct ggml_cgraph * whisper_build_graph_conv(
-            cur = ggml_gelu(ctx0, cur);
+            cur = ggml_gelu_erf(ctx0, cur);
@@ -2269 +2269 @@ static struct ggml_cgraph * whisper_build_graph_encoder(
-            cur = ggml_gelu(ctx0, cur);
+            cur = ggml_gelu_erf(ctx0, cur);
@@ -2850 +2850 @@ static struct ggml_cgraph * whisper_build_graph_decoder(
-            cur = ggml_gelu(ctx0, cur);
+            cur = ggml_gelu_erf(ctx0, cur);
```

（等價於 `sed -i 's/ggml_gelu(ctx0, cur)/ggml_gelu_erf(ctx0, cur)/' src/whisper.cpp`；該檔只有這 4 處呼叫。）

| 建置 | 內容 |
|---|---|
| CPU | 在 AppImage 建置映像（Ubuntu 22.04、GCC 11）裡，`-DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_OPENMP=OFF -DBUILD_SHARED_LIBS=OFF`，Release；只建 `whisper-server` 與 `whisper-cli` |
| Vulkan | 本機 `-DGGML_VULKAN=ON`，Release，其餘預設（`GGML_NATIVE` 開） |

tanh 與 erf 兩個建置的原始碼樹來自同一個 commit，只差上面的 diff。

## 3. 量測設定與結果

**模型**：r6 的 ggml 檔，就是 app 預設下載的那個（`models-whisper-turbo-zhtw-r6` release）：`ggml-whisper-turbo-zhtw-r6-q8_0.bin`
（SHA-256 `6594ae9e…c368`）與 `ggml-whisper-turbo-zhtw-r6-f16.bin`（`57860c82…9445`），與 release 的 digest 相同 [M]。VAD 模型
`ggml-silero-v6.2.0.bin`（`2aa269b7…b6987`）。

**解碼**：用 `whisper-server`，每個請求的欄位照 `whispercpp_backend.build_request_fields` 在預設設定下送的（沒有 hotwords，
所以沒有 prompt、`max_context` 為 0）：`language=zh`、`beam_size=5`、`best_of=5`、`temperature=0` 加 0.2 的退階、
`suppress_nst=true`、`no_timestamps=false`、VAD 開（threshold 0.5、min speech 0 ms、min silence 2000 ms、speech pad 400 ms）、
`response_format=text`。server 啟動參數 `-t N -pp -vm <silero>`（CPU 加 `-ng`），flash attention 用預設（開）。兩個建置的所有選項相同。

**資料**：

| 集合 | 內容 |
|---|---|
| cv300 | Common Voice 17 zh-TW test 的 300 段（平均 3.75 s；2,401 字） |
| 長輸入 43 | cv300 同一批來源接成的 43 段 20–28 s 輸入（2,260 字） |
| NTUML2021 300 | NTUML2021（臺大「機器學習」課程錄音，中英夾雜）test split 的 300 段，隨機抽樣（3,672 字，195 個英文單字）。r6 的訓練資料只用 train split |

**計分**：CER 用專案評估一貫的規則：OpenCC `s2twp` 轉換、去掉所有標點與空白、轉小寫，
逐字計編輯距離，語料層級 CER = 總錯字 / 總參考字數。#176 的共用計分程式還沒進 main，所以沒有 MER 與詞彙指標；改附兩個依文字種類
切開的數字：**只算中文字**的 CER（兩邊都先丟掉非 CJK 字元），以及**英文單字錯誤率**（參考與輸出各自取出的英文／數字單字，逐單字編輯距離）。
信賴區間用 paired bootstrap：以片段為單位重抽樣 20,000 次，每次算 (erf − tanh) 的錯字數除以參考字數，取 2.5 與 97.5 百分位。

**可重複性**：同一個建置、同一個模型連續解碼兩次，Vulkan 全部 643 段文字完全相同；CPU 在 8 段長輸入上各重複 3 次，24 / 24 相同
（四個建置×精度組合都是）[M]。所以 tanh 與 erf 之間的差異是 GELU 造成的，不是執行間的雜訊。

### 3.1 CER（%），set × 後端 × 精度

「文字完全相同」是 tanh 與 erf 輸出的原始字串逐字相同的片段數。差距為 erf − tanh，負值代表 erf 較好，括號是 95 % 區間。

| 資料 | 後端 | 精度 | CER tanh | CER erf | erf − tanh（95 % 區間） | 文字完全相同 |
|---|---|---|---|---|---|---|
| cv300 | CPU | q8_0 | 5.16 | 5.16 | +0.00（−0.12 … +0.12） | 295 / 300 |
| cv300 | CPU | f16 | 5.00 | 5.04 | +0.04（+0.00 … +0.13） | 298 / 300 |
| cv300 | Vulkan | q8_0 | 5.16 | 5.16 | +0.00（−0.17 … +0.21） | 294 / 300 |
| cv300 | Vulkan | f16 | 5.00 | 5.08 | +0.08（+0.00 … +0.21） | 297 / 300 |
| 長輸入 43 | CPU | q8_0 | 7.30 | 7.08 | −0.22（−0.53 … +0.04） | 33 / 43 |
| 長輸入 43 | CPU | f16 | 7.17 | 7.26 | +0.09（−0.18 … +0.36） | 27 / 43 |
| 長輸入 43 | Vulkan | q8_0 | 7.12 | 7.12 | +0.00（−0.13 … +0.13） | 34 / 43 |
| 長輸入 43 | Vulkan | f16 | 7.12 | 7.17 | +0.04（−0.14 … +0.23） | 33 / 43 |
| NTUML2021 300 | CPU | q8_0 | 8.20 | 8.20 | +0.00（−0.32 … +0.43） | 292 / 300 |
| NTUML2021 300 | CPU | f16 | 8.17 | 8.03 | −0.14（−0.41 … +0.03） | 294 / 300 |
| NTUML2021 300 | Vulkan | q8_0 | 8.31 | 8.12 | −0.19（−0.51 … +0.03） | 293 / 300 |
| NTUML2021 300 | Vulkan | f16 | 8.22 | 8.06 | −0.16（−0.44 … +0.03） | 293 / 300 |
| 合計 643 | CPU | q8_0 | 7.08 | 7.02 | −0.06（−0.23 … +0.14） | 620 / 643 |
| 合計 643 | CPU | f16 | 6.98 | 6.96 | −0.02（−0.17 … +0.09） | 619 / 643 |
| 合計 643 | Vulkan | q8_0 | 7.08 | 7.00 | −0.08（−0.24 … +0.04） | 621 / 643 |
| 合計 643 | Vulkan | f16 | 7.00 | 6.96 | −0.04（−0.17 … +0.07） | 623 / 643 |

**2026-12-24 註記：NTUML2021 的 CER 約高 0.2 個百分點（合計約高 0.1），沒有重算。** 它的參考文字在字與字之間有空格，OpenCC 認不出詞，`s2twp` 只換了
模型的輸出，寫對的字也算錯；§3.2「只算中文字」的 CER 也一樣偏高（約 0.3），英文單字錯誤率不受影響。這批解碼的輸出沒有找到，0.2 是 r6 另一份輸出用修正後的
計分程式（`score_ctc.py`，commit 66310061 起）重算的差（8.61 → 8.39）。erf 與 tanh 兩邊同樣偏高，差距與結論應該不變 [G]。見
[`metrics-mer.md`](metrics-mer.md) §8。

q8_0 相對 f16 的差距（約 0.1 個百分點）本身和 GELU 的差距同一個量級，兩者都小到分不出來。

**四組合併**（每個片段取四組錯字差的平均，再用片段重抽樣）：cv300 +0.03（−0.04 … +0.13）、長輸入 −0.02（−0.17 … +0.12）、
NTUML2021 **−0.12（−0.25 … −0.01）**、全部 −0.05（−0.12 … +0.02）。四組用的是同一批片段，不獨立，這個區間比實際的可信度更窄。

**文字有變動的片段，變好還是變壞**（以每片段的錯字數比較）：

| 後端／精度 | 文字有變動 | erf 較好 | erf 較差 | 錯字數相同 |
|---|---|---|---|---|
| CPU q8_0 | 23 / 643 | 8 | 3 | 12 |
| CPU f16 | 24 / 643 | 4 | 5 | 15 |
| Vulkan q8_0 | 22 / 643 | 6 | 3 | 13 |
| Vulkan f16 | 20 / 643 | 6 | 6 | 8 |

### 3.2 依文字種類切開（NTUML2021 300 段）

| 後端 | 精度 | 只算中文字 CER tanh | erf | erf − tanh（95 % 區間） | 英文單字錯誤率（%）tanh → erf | 差距 |
|---|---|---|---|---|---|---|
| CPU | q8_0 | 6.13 | 5.85 | −0.27（−0.58 … −0.04） | 39.0 → 38.5 | −0.5（−1.7 … +0.0） |
| CPU | f16 | 5.74 | 5.66 | −0.08（−0.20 … +0.00） | 38.5 → 39.5 | +1.0（+0.0 … +2.7） |
| Vulkan | q8_0 | 5.85 | 5.74 | −0.12（−0.34 … +0.04） | 38.5 → 39.5 | +1.0（+0.0 … +2.7） |
| Vulkan | f16 | 5.82 | 5.66 | −0.16（−0.32 … −0.04） | 38.5 → 39.5 | +1.0（+0.0 … +2.7） |

195 個英文單字裡，tanh 與 erf 的差別是 1–2 個單字（例如 `gpt` → `gbt`、`financial` → `fine e`）；英文單字錯誤率在 38–39 % 是
r6 對這批課堂中英夾雜語料原本就有的水準，與 GELU 無關。

### 3.3 為什麼差這麼小：token 機率

用 `whisper-cli`（Vulkan、q8_0、同樣的解碼選項）對 cv300 各解碼一次，讀 `-ojf` 輸出的每個 token 的機率 `p`。300 段裡 294 段兩邊的 token
序列相同，這 2,123 個 token 上 [M]：

- log p 的平均差（erf − tanh）：**+0.0005**；平均絕對差 0.0028；中位數 0.00001。
- erf 機率較高的 token 佔 58.8 %，較低的 37.8 %。

也就是 erf 讓模型的信心**稍微**高一點，但幅度比 beam search 在兩個候選之間的差距小得多，只有在本來就接近平手的片段才會翻轉
（§3.1 的 20–24 段，多半是本來就聽不清楚的片段，例如「直奔富士山」→「直奔四世鄉」／「直奔自示箱」）。
對照 #167：block-causal encoder 的輸出相對 PyTorch 偏差 2.5–8.8 %（改 erf 後 0.1–0.5 %）。r6 整段 encoder 沒有量過輸出偏差，
但從上面的 token 機率看，它的偏差不會到達文字層級。

## 4. 速度

**CPU**（16 執行緒，AVX2 建置；兩個建置交錯執行 3 輪，每輪 8 段長輸入，排除每輪第一個請求，各 21 個請求；機器上沒有其他我的工作）[M]：

| 精度 | tanh 中位數 | erf 中位數 | 差 | 各輪中位數（tanh / erf） |
|---|---|---|---|---|
| q8_0 | 8.26 s | 8.57 s | **+3.8 %** | 8.22, 8.26, 8.26 / 8.60, 8.50, 8.58 |
| f16 | 9.74 s | 10.17 s | **+4.4 %** | 9.73, 9.77, 9.75 / 10.12, 10.21, 10.18 |

各輪的範圍完全不重疊，差距是真的。四個同時執行的完整評估（每個 16 執行緒）也一樣：全部 643 個請求的中位數 q8_0 10.85 → 11.28 s、
f16 12.28 → 12.90 s（+3.9 %、+5.0 %）[M]。原因（[S]/[G]）：stock 路徑是 fp16 查表，erf 路徑是每個元素一次 `erff`；GELU 只佔一次轉寫的一小部分，
所以整體慢 4 % 左右。

**Vulkan**（RTX 5060 Ti；兩個建置交錯執行 3 輪，每輪 20 段長輸入，排除每輪前 3 個請求；GPU 同時有其他工作，雜訊大）[M]：

| 精度 | tanh 中位數 | erf 中位數 | 各輪中位數（tanh / erf） |
|---|---|---|---|
| q8_0 | 0.788 s | 0.843 s | 0.73, 0.76, 0.90 / 0.72, 0.92, 0.95 |
| f16 | 0.725 s | 0.775 s | 0.70, 0.84, 0.68 / 0.69, 0.81, 0.84 |

erf 約慢 6–7 %，但各輪的範圍互相重疊（第 1 輪甚至 erf 較快），這個數字不能當結論。Vulkan 的 GELU 是 shader，沒有查表；GPU 上的差距預期更小 [G]。
GPU 記憶體：q8_0 約 1.2 GB（整張卡增加量，tanh 建置量到）。

## 5. 限制

- **只有一個模型**：r6。blockcausal1 的 encoder 另有結果（#167），這裡沒有量。
- **沒有 hotwords／prompt**：照 app 預設（hotwords 空）解碼。有 hotwords 時 `max_context` 與 prompt 會改變解碼路徑，這裡沒有量；
  但 §3.3 顯示 GELU 對 token 機率的影響只有 10⁻³ 的量級，沒有理由預期它與 prompt 有交互作用 [G]。
- **後端**：CPU 是 AVX2 建置（app 的發佈版用 `GGML_CPU_ALL_VARIANTS`，在支援的機器上走 AVX-512 或更新的核心，矩陣乘法的捨入會略有不同）；
  Vulkan 是有 cooperative matrix 的卡。#167 量到沒有 tensor core 的 GTX 1650 在 fp16 下 encoder 輸出自己就有 4–6 % 的誤差，
  那種卡上 GELU 的 4.7e-4 更不可能看得到。CUDA、Metal 沒有量。
- **精度**：只量 q8_0 與 f16。
- **統計**：643 段、NTUML2021 只有 3,672 字；±0.2 個百分點以內的差距分不出來。沒有做多重比較的校正，§3.1 的區間是各自的 95 %。
  NTUML2021 的子集傾向是看了結果之後才注意到的，應當視為假說，不是結果。
- **NTUML2021** 是從 test split 抽的 300 段（隨機種子 0）；其中有大量 1–2 秒的短句，英文單字只有 195 個。
- **計分**：沒有 MER 與詞彙指標（#176 未合併）。正規化後「台／臺」視為同一個字（`s2twp` 把台轉成臺）。

## 6. 建議

1. **不要把 patch 放進 `packaging/`。** 沒有可量到的準確度好處，CPU 上多花約 4 % 時間，而且每次升級 whisper.cpp 都要重新驗證 patch 還套得上。
   四處修改附在 §2，若之後有其他理由（例如換了一個對 GELU 更敏感的模型）可以直接套用。
2. 若將來要重新評估：換模型（blockcausal1、之後的 round）就要重量，因為這個結論來自 r6 的 token 機率對 GELU 不敏感，不能搬到別的權重上 [G]。
3. #167 的 block-causal 實驗 patch 維持預設 erf（`WHISPER_BLOCK_GELU_TANH=1` 才用 tanh），那裡的偏差是量到的。

## 7. 重現

```bash
# 兩個原始碼樹，都在 whisper.cpp v1.9.6（96ec4d9）；erf 樹套 §2 的 sed
git worktree add --detach ../gelu-tanh 96ec4d9
git worktree add --detach ../gelu-erf 96ec4d9
sed -i 's/ggml_gelu(ctx0, cur)/ggml_gelu_erf(ctx0, cur)/' ../gelu-erf/src/whisper.cpp
git -C ../gelu-erf diff --stat          # src/whisper.cpp | 8 ++++----

# CPU（容器內）與 Vulkan（本機）各建兩次
cmake -S ../gelu-$v -B build-cpu-$v -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON \
      -DGGML_F16C=ON -DGGML_OPENMP=OFF -DBUILD_SHARED_LIBS=OFF -DCMAKE_EXE_LINKER_FLAGS="-static-libstdc++ -static-libgcc"
cmake --build build-cpu-$v --target whisper-server whisper-cli
cmake -S ../gelu-$v -B build-vk-$v -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON && cmake --build build-vk-$v --target whisper-server

# 一個建置、一個模型：啟動 server，依序對每段音訊送 /inference（欄位見 §3）
whisper-server -m ggml-whisper-turbo-zhtw-r6-q8_0.bin --host 127.0.0.1 --port P -t 16 -pp -vm ggml-silero-v6.2.0.bin [-ng]
```

評估用的小程式（送請求、算 CER 與 paired bootstrap）是約 200 行的 Python，留在維護者本機，沒有進 repository；做法完全寫在 §3。
