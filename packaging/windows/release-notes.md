**WhisperWriter zh-TW @VERSION@（Windows 測試版）**：按一下快捷鍵說話，轉寫好的繁體中文（中英夾雜）會直接貼進目前的視窗。模型與語音辨識都在本機執行（whisper.cpp + Vulkan），不需要網路。

> 這是**未簽章的測試版**，也**還沒有在實際的 AMD 或 Intel 顯示晶片上測試過**（CI 只驗證了 CPU 路徑）。遇到問題請從系統匣選單選「**開啟記錄資料夾**」，把裡面的檔案（`%APPDATA%\WhisperWriter\logs`）傳回來。

## 0.1.5 更新內容

- 「啟用 Win+Q」的說明改寫得更清楚：需要的是重新載入「檔案總管」（Windows 的桌面和工作列），**不是重新開機**；工作列和桌面圖示會消失一兩秒再出現，螢幕可能閃一下，其他程式不受影響，只有已開啟的檔案總管資料夾視窗會被關閉。

## 0.1.4 更新內容

- 移除 Intel 顯示卡使用 q8_0 時建議改用 f16 的提醒；兩種模型在 Iris Xe 上都已確認可用。（0.1.2 的提醒依據的是 whisper.cpp 的舊問題 #3047，該問題在我們使用的版本之前就已修正；q8_0 已於 2026-12-03 在真的 Iris Xe 筆電上確認轉寫正確。）
- 萬一某個量化模型在某張顯示卡上轉寫出亂碼：可以設定環境變數 `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1` 當緩解辦法，並把 `logs` 資料夾傳回來。
- 其餘行為與 0.1.3 相同（Intel 上自動關閉 flash attention、顯示晶片出錯時改用 CPU、記錄檔都沒變）。

## 0.1.3 更新內容：程式內更新

- **從 0.1.2 或更早的版本：這一次請手動安裝 0.1.3**（直接執行新的 MSI，設定會保留）。舊版本沒有更新功能，所以不會收到通知。
- **之後的新版本會在程式裡提示**：程式啟動後與每 24 小時會檢查一次，有新版本時跳出通知「有新版本 X.Y.Z 可以更新」，系統匣選單多出「**更新到 X.Y.Z…**」。**按下並確認之前不會下載任何東西。**
- 確認後會下載與目前相同模型版本（q8_0 或 f16）的 MSI（f16 約 1.6 GB，會先檢查磁碟空間，下載中可以取消），核對 SHA-256 後，程式自動結束、安裝新版本（不需要系統管理員權限，只會看到安裝進度列），再自動重新開啟，並告訴你是否更新成功。更新失敗時會維持目前的版本。
- 系統匣選單新增「**檢查更新**」，隨時可以手動檢查。不想讓程式自動檢查：把設定 `updates.auto_check` 改成 `false`（設定視窗的 Updates 分頁也可以改）。
- 檢查與下載會連到 GitHub（`api.github.com`），只有在檢查更新時才會連網路；語音辨識仍然完全在本機進行。

## 0.1.2 更新內容：Intel 內建顯示晶片（Iris Xe 等）

- ~~用 Intel 內建顯示晶片的人請裝 f16 版本、並在 Intel ＋ q8_0 時跳通知~~：**0.1.4 已更正並移除**，q8_0 與 f16 在 Iris Xe 上都可以用（見上方 0.1.4）。
- **Intel 顯示晶片上自動關閉 flash attention**：它是 Intel 顯示晶片上程式當掉（`vk::DeviceLostError`）的主要嫌疑，而且在這類晶片上反而比較慢（whisper.cpp #3537）。這個行為由設定 `model_options.whispercpp.flash_attn` 控制：`auto`（預設，Intel 關、其他開）、`on`、`off`；設定視窗的 whispercpp 區段也可以改。
- **顯示晶片出錯時自動改用 CPU**：如果語音辨識程式在顯示晶片上當掉，程式會改用 CPU 重新轉寫剛才那段聽寫，並跳出通知「GPU 發生錯誤，已改用 CPU（較慢）。請把 %APPDATA%\WhisperWriter\logs 傳給開發者」。之後到程式重新開啟前都會用 CPU（比較慢）。CPU 也失敗的話會跳「轉寫失敗」通知。
- **新的記錄檔**：`%APPDATA%\WhisperWriter\logs\whisper-server.log`（約 2 MB 換一個檔，最多保留三個），記錄用了哪一張顯示晶片、各種設定、每次轉寫的**字數**與時間，**不含轉寫出來的文字**。系統匣選單新增「**開啟記錄資料夾**」。
- **遇到問題時請傳回**：整個 `logs` 資料夾，再加上一句描述（什麼時候、做了什麼、看到什麼通知）。如果轉寫結果是亂碼，也請說明是 q8_0 還是 f16 版本。`whisperwriter.log` 含有轉寫文字，**不用**傳。
- 從 0.1.1 升級：直接安裝新的 MSI 即可，設定會保留（舊設定檔沒有 `flash_attn` 時就是 `auto`）。要從 q8_0 換成 f16，直接安裝 f16 的 MSI，會自動取代 q8_0。

## 0.1.1 更新內容

- **關閉視窗不再結束程式**：按主視窗的 × 只會把視窗收到系統匣（第一次會跳通知），程式繼續執行；要結束請用系統匣圖示選單的「Exit」。在系統匣圖示上連按兩下可以重新開啟主視窗。
- **設定視窗改成一般的 Windows 視窗**：有標題列、可以最小化、最大化、拖曳改變大小，高度會配合螢幕（125％～150％縮放也放得下），每個分頁內容太長時可以捲動，下方的按鈕一直看得到。新增「**關閉**」按鈕，按 Esc 或標題列的 × 也一樣。
- **關閉設定視窗時只在有變更時才詢問**：沒有改任何設定就直接關閉；有改動而尚未儲存時才會問「設定有變更尚未儲存，要放棄變更並關閉嗎？」。
- 從 0.1.0 升級：直接安裝新的 MSI 即可，設定會保留。

## 下載哪一個

| 檔案 | 模型 | 大小 | 說明 |
|---|---|---|---|
| `WhisperWriter-zhTW-@VERSION@-q8_0.msi` | breeze-turbo r3.2 q8_0 | @SIZE_q8_0@ | 檔案小、較快；AMD／NVIDIA 獨立顯示卡**建議先裝這個** |
| `WhisperWriter-zhTW-@VERSION@-f16.msi` | breeze-turbo r3.2 f16 | @SIZE_f16@ | 準確度略好（在作者自己的 295 段聽寫上 CER 4.49% 對 5.01%），需要多約 0.7 GB 顯示記憶體 |

**兩個只能擇一安裝**：它們是同一個產品的兩種模型版本，安裝其中一個會自動取代另一個（設定會保留）。

`SHA256SUMS.txt` 是各檔案的 SHA-256，可在 PowerShell 用 `Get-FileHash .\檔名.msi` 核對。`whisper-nib-@VERSION@-src.zip` 是這個版本（commit `@COMMIT@`）的完整原始碼（GPL-3.0）。

## 系統需求

- Windows 10 或 11，64 位元。
- 支援 Vulkan 的顯示卡與驅動程式：AMD、NVIDIA、Intel 皆可（例如 AMD Radeon RX 9070 XT、Intel Iris Xe）。驅動程式請用顯示卡廠商的最新版。q8_0 與 f16 在 Intel Iris Xe 上都已確認可用。
- 沒有可用的 Vulkan 顯示卡時會自動改用 CPU，可以用但**很慢**（一句話可能要數秒到數十秒）。
- 麥克風。

## 安裝

1. 按兩下 MSI。如果出現「Windows 已保護您的電腦」（SmartScreen，因為安裝檔沒有數位簽章），請按「**其他資訊**」，再按「**仍要執行**」。
2. 不需要系統管理員權限：程式裝在 `%LOCALAPPDATA%\Programs\WhisperWriter-zhTW`，開始功能表會出現「**WhisperWriter zh-TW**」。
3. 安裝程式不會修改登錄檔或其他程式的設定。

## 第一次執行

- 從開始功能表開啟「WhisperWriter zh-TW」。第一次啟動會建立設定檔 `%APPDATA%\WhisperWriter\config.yaml`，然後載入模型（幾秒到幾十秒）。
- 出現主視窗後按 **Start** 開始監聽快捷鍵，主視窗會自動隱藏，程式留在系統匣（工作列右下角的圖示，可能要先點「顯示隱藏的圖示」那個 ^ 箭頭）。按主視窗或設定視窗的關閉鈕都**不會結束程式**，要結束請從系統匣選單選「Exit」。系統匣圖示會顯示目前狀態：麥克風＝錄音中、鉛筆＝轉寫中；連按兩下圖示可以開啟主視窗。
- 系統匣圖示的選單有：主視窗、修正最近的聽寫、設定（Open Settings）、「啟用 Win+Q」、「開啟記錄資料夾」、「檢查更新」（有新版本時還有「更新到 X.Y.Z…」）、結束（Exit）。

## 快捷鍵

- **聽寫：右邊的 Ctrl 鍵**。按一下開始錄音，說完再按一下，轉寫結果會貼進目前的視窗（透過剪貼簿貼上）。
- **修正視窗：Win+Q**。Windows 預設把 Win+Q 給「搜尋」用，所以多數電腦第一次啟動時會自動改用 **Ctrl+Alt+Q**，並跳出通知告訴你目前用的是哪一組。
- **想改回 Win+Q**：系統匣選單 →「**啟用 Win+Q**」。它會在登錄檔 `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced` 的 `DisabledHotkeys` 加入 `Q`（保留原本已有的字母，不需要系統管理員權限），再詢問要不要重新載入「檔案總管」（Windows 的桌面和工作列；不是重新開機，桌面會閃一下），同意後重新載入並改用 Win+Q。之後 **Windows 搜尋請改用 Win+S**。
- 快捷鍵可以在設定檔改：聽寫鍵是 `recording_options.activation_key`，修正視窗是 `correction_popup.hotkey`。

## 設定、熱詞與自動替換

- 設定檔：`%APPDATA%\WhisperWriter\config.yaml`（用記事本開啟即可，存檔用 UTF-8）。改完後從系統匣選「Exit」再重新開啟程式。也可以用系統匣的「Open Settings」視窗修改（存檔後程式會自動重新啟動，但設定檔裡的註解會被清掉）。
- **熱詞**：`model_options.common.hotwords`，以逗號分隔，最重要的放最前面。辨識器會偏向這些詞；whisper.cpp 最多只用 223 個 token，太長時後面的詞會被忽略。
- **自動替換**：`post_processing.replacements`，格式是 `錯的=>對的, ...`，用來修正辨識器固定聽錯的詞。完整規則見原始碼 zip 裡的 `docs/replacements-dsl.md`（例如 `~cloud code=>Claude Code` 前面的 `~` 表示不分大小寫、空白可有可無）。
- 預設內容是作者自己使用的熱詞與替換規則，請依自己的用語增刪。
- 想回到出廠設定：刪掉 `config.yaml`，下次啟動會重新建立。
- 想強制用 CPU（例如顯示卡驅動有問題時）：把 `model_options.whispercpp.use_gpu` 改成 `false`。

## 錄音與紀錄檔

- 為了讓修正視窗能列出最近的聽寫，程式會把最近 500 段錄音（每段約 0.4 MB）存在 `%APPDATA%\WhisperWriter\recordings`，只存在這台電腦上。不需要的話把 `misc.save_recordings` 改成 `0`（修正視窗就不會有內容）。
- `%APPDATA%\WhisperWriter\whisperwriter.log` 是程式的紀錄檔，**包含轉寫出來的文字**。
- `%APPDATA%\WhisperWriter\logs\` 是語音辨識程式（whisper-server）的紀錄檔，**不含轉寫文字**，回報問題時傳這個資料夾。

## 解除安裝

- 「設定」→「應用程式」→「已安裝的應用程式」→「WhisperWriter zh-TW (q8_0)」或「(f16)」→「解除安裝」。
- 設定、錄音與紀錄檔留在 `%APPDATA%\WhisperWriter`，要完全清除請手動刪除這個資料夾。
- 如果用過「啟用 Win+Q」而想把 Win+Q 還給 Windows 搜尋：在上面那個登錄檔位置把 `DisabledHotkeys` 裡的 `Q` 刪掉（其他字母保留；只有 `Q` 的話可以刪掉整個值），再重新啟動檔案總管。

## 已知限制

- 沒有數位簽章（SmartScreen 會警告，見上方安裝步驟）。
- 尚未在實際的 AMD 顯示卡上測試（Intel Iris Xe 只有同事的一台真機確認 q8_0 可用）；Vulkan 路徑的速度與記憶體用量都還沒量過。Intel 上關閉 flash attention 是否真的避免當機，要等實際使用回報（q8_0 已在真的 Iris Xe 筆電上確認轉寫正確）。
- 如果在載入模型的階段（程式剛開啟時）顯示晶片就出錯，程式不會自動改用 CPU，會無法啟動；這時請把 `model_options.whispercpp.use_gpu` 改成 `false`，並傳回 `logs` 資料夾。CI 只在沒有顯示卡的雲端 Windows 上驗證了：安裝、CPU 轉寫、繁體轉換、程式結束時一併關閉 whisper-server。
- CPU 模式很慢。
- 介面多數是英文（沿用上游 WhisperWriter）。
