<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 個人模型：用自己的修正訓練

你的[修正](guide-correction.md)不會馬上改變目前的模型。程式先把它們存成標註。
標註夠多之後，可以訓練一個更懂你的聲音和用詞的模型。

訓練由你自己的 coding agent 執行，例如 Claude Code。程式附有一份「訓練 skill」，是給它的說明書。

## 需要什麼

- 標註過的錄音，約 40 分鐘以上。
- 另外錄的評估集。它用來檢查新模型有沒有比較好。
- 顯示卡。測試過的是 NVIDIA。
- 沒有顯示卡，可以用 Colab 或 Kaggle 的 notebook。

維護者用約 40 分鐘的標註訓練過。他自己的評估集，字元錯誤率從 5.98% 降到 4.07%。
這只是一個人的結果，不是保證。

## 開始訓練

用 Claude Code 的人：

1. 打開「修正」頁。
2. 按「安裝到 Claude Code」。
3. 開一個新的 Claude Code 工作階段。
4. 對它說「用我的修正訓練個人模型」。

用其他 coding agent 的人：

1. 打開「修正」頁。
2. 按「下載訓練 skill」，存成 zip。不需要網路。
3. 解壓縮，把 `whisper-personal-training` 資料夾放進 agent 的 skills 資料夾。
4. 對它說「用我的修正訓練個人模型」。

skill 會先檢查標註、評估集和顯示卡，再問你要在哪裡訓練：

- 這台電腦。
- 你自己的遠端主機。
- Colab 或 Kaggle 的 notebook，見 [Colab 訓練說明](colab-training.md)。

## 錄音會去哪裡

錄音和標註只留在你自己的電腦或主機。
選 notebook 才會上傳，而且 skill 會先告訴你。

## 使用新的模型

skill 會比較新模型和目前的模型，然後把新模型裝好。**它不會自動切換。**

1. 打開「設定 › 模型」。
2. 在「模型路徑」選新的模型。
3. 按「套用」。

用同樣的方法可以切回原來的模型。

更新與移除 skill 的方法，和[伺服器架設 skill](guide-api.md#更新與移除-skill) 相同。
