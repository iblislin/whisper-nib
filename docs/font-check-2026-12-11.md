# 字型檢查紀錄 2026-12-11（#50）

結論：21 個 scene × 2 種語言（zh-TW、en）× 2 種縮放（1.0、1.5）＝ 84 張圖逐張看過，**沒有找到由字型（Lato＋CJK fallback）造成的截斷或省略**。看到的截斷／省略共 5 類，全部在字型換掉之前的 baseline 就存在（或與字型無關），列在下面「非字型造成的項目」。這份紀錄補上 #50 驗收條件中唯一沒有交代的一點：「每個 scene 在 en 與 zh-TW、1.0 與 1.5 下檢查過截斷／省略，並與 baseline 對照」。

## 怎麼產生的

```
QT_QPA_PLATFORM=offscreen <fomantic-qt 0.3.0 的 python> tools/window_screenshots.py \
    --scale 1.0|1.5 --lang zh_TW|en --out <資料夾>
```

- `--lang` 是這次新增的選項（預設 `zh_TW`，行為不變；測試在 `tests/test_window_screenshots.py`）。`en` 時分頁名稱也是英文，所以檔名的頁面部分跟著變（`main-window--status`，不是 `main-window--狀態`）。
- 圖放在 `.claude/scratch/font-close/<lang>/<scale>/`（git 不追蹤，需要時用上面的指令重新產生）。
- 對照用的 baseline：`build/screens/baseline/`，只有 zh-TW，而且是 Lato 之前的字型；其中 Model options 頁後來改版過，不能直接比，能直接比的是 Diagnostics 與 form-field 兩個 scene。

## 逐 scene 結果

OK ＝ 沒有截斷、省略或重疊。編號指向下一節。

| Scene | zh 1.0 | zh 1.5 | en 1.0 | en 1.5 | 備註 |
|---|---|---|---|---|---|
| main window / 狀態（Status） | OK | OK | OK | OK | 下半部在捲動區外，見「範圍」 |
| main window / 修正（清單頁） | OK | OK | OK | OK | 清單內是 scene 的範例句 |
| main window / 修正（設定頁，第二個「修正」） | 項目 2 | 項目 2 | 項目 2 | 項目 2 | 錄音資料夾欄位 |
| main window / 逐字稿 | OK（項目 4） | OK（項目 4） | OK（項目 4） | OK（項目 4） | 按鈕圖示貼著文字 |
| main window / 診斷 | 項目 1 | 項目 1 | 項目 1 | 項目 1 | 環境變數名稱欄、「來源」欄 |
| main window / 關於 | OK | OK | OK | OK | 授權文字下半部在捲動區外 |
| main window / 模型 | 項目 2 | 項目 2 | 項目 2 | 項目 2 | 模型路徑欄位 |
| main window / 錄音 | OK | OK | OK | OK | 側欄「Recording options」粗體貼近右緣但完整 |
| main window / 後處理 | OK | OK | OK | OK | |
| main window / 其他 | 項目 2 | 項目 2 | 項目 2 | 項目 2 | 記錄資料夾欄位 |
| main window / 更新 | OK | OK | OK | OK | 「a warning」是 scene 的測試字串（項目 5） |
| correction popup | OK | OK | OK | OK | en 1.0「Confirm and replace the last paste」右緣 752/765 px，很緊但完整 |
| eval tool / listen | OK | OK | OK | OK | en 與 zh 內容相同（項目 5） |
| eval tool / read | OK | OK | OK | OK | en 與 zh 完全相同（項目 5） |
| form field and progress states | 項目 3 | 項目 3 | 項目 3 | 項目 3 | placeholder 被省略；baseline 也省略，且 baseline 的 chip「alp…」現在完整了 |
| modal / confirm | OK | OK | OK | OK | 標題與內容寫死中文（項目 5），en 與 zh 完全相同 |
| modal / over a window dimmer | 無文字 | 無文字 | 無文字 | 無文字 | 只有暗色遮罩，無可檢查的文字 |
| modal / update download | OK | OK | OK | OK | |
| modal / update download failed | OK | OK | OK | OK | 「connection reset」是原樣的錯誤文字，兩種語言都是英文 |
| recording badge | 無文字 | 無文字 | 無文字 | 無文字 | 脈動動畫停在第一格，畫面是空的灰底，無可檢查的文字 |
| tray menu | OK | OK | OK | OK | 選單項目寫死中文（項目 5），en 與 zh 完全相同 |

統計：84 張中，OK 或無文字可檢查 ＝ 64 張（含逐字稿頁 4 張，它只有項目 4 這個圖示間距的小問題）；其餘 20 張（5 個 scene × 4：診斷、修正設定頁、模型、其他、form-field）有項目 1 至 3 的截斷／省略。字型造成的：0 張。

## 非字型造成的項目

1. **Diagnostics 兩張表的長名稱被截斷。** 「環境變數」表的名稱欄（`WHISPER_REC…`、`OPENAI_API_K…`）與「設定值的來源」表的「來源」欄（`環境變數 WHISPER_REC…`）。欄寬由表格決定，字串比欄長；Lato 之前的 baseline（`main-window--診斷@1.0.png`）一模一樣。
2. **資料夾／路徑欄位的內容比欄位長。** 錄音資料夾（修正設定頁）、記錄資料夾（其他）、模型路徑（模型）。顯示的是「預設（目前：/home/…）」或「未指定：第一次使用時下載標準的 Whisper 模型…」這類長字串，任何字型都放不下。
3. **form-field scene 的 placeholder 被省略成「…」。** 欄位寬度由 scene 固定。baseline 同樣省略（「新增一個詞，按 E…」）；字型換掉之後 baseline 的 chip「alp…」反而變成完整的「alpha」，這是改善，不是退步。
4. **逐字稿頁的按鈕圖示貼著文字。** 圖示與文字之間沒有間距；與字型無關，是按鈕的圖示間距。
5. **en 下沒有翻譯的文字，是 scene 或工具本身的緣故。** eval tool 兩個 scene、modal / confirm、tray menu 的文字在 `tools/semantic_gap.py` 或工具裡直接寫成中文，所以 en 的圖與 zh-TW 位元相同（用 md5 確認：eval-tool-read、modal-confirm、modal-over-a-window-dimmer、recording-badge、tray-menu 相同；eval-tool-listen 只差臨時資料夾名稱）。更新頁的「a warning」、更新下載失敗的「connection reset」是範例字串。這些不是版面問題，但也代表 en 的這幾張圖沒有檢查到英文字型的實際表現。

## 範圍與限制

- 每張圖是視窗的自然大小；捲動區外的內容沒有渲染（Status 頁下半部的圖表、About 的授權全文、Diagnostics 的環境變數表後半、Model options 與 Post processing 的後半）。這些內容用的是同一組字型與元件，但「每個 scene 檢查過」在這裡的意思是「畫面上看得到的部分」。
- 只有 1.0 與 1.5 兩種縮放；工具另外支援 1.25、2.0。
- 看圖是人工逐張目視，沒有自動化的省略偵測。
- 字型本身（Lato 載入、CJK fallback 是哪一個字型）不在這份紀錄的範圍；這裡只看結果的版面。
