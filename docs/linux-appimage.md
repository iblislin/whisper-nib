# Linux AppImage（whisper.cpp Vulkan 版，#33）

日期：2026-12-15。把桌面版打包成**一個檔案**的 Linux 版：下載、`chmod +x`、執行，不必安裝。引擎與 Windows 版相同（whisper.cpp v1.9.6 ＋ Vulkan，[`windows-msi.md`](windows-msi.md)），不含 CUDA。原始碼安裝 ＋ systemd 照舊支援，而且完全不受影響。不在這裡做的：Wayland 支援（#49）、其他套件格式（#34）。

## 結論（TL;DR）

- `packaging/linux/build.sh --version X.Y.Z --out DIR` 在一個釘住版本的 Ubuntu 22.04 容器裡建出 `WhisperNib-X.Y.Z-x86_64.AppImage`，約 **105 MiB**（解開 313 MiB）。每個下載都釘版本與 SHA-256（`packaging/linux/pins.env`）。
- 需要 **glibc 2.35 以上**的 x86_64 發行版：Ubuntu 22.04、Debian 12、目前的 Fedora，以及更新的版本。RHEL 9 系（glibc 2.34）與更舊的不行。
- 在乾淨的 Ubuntu 22.04／24.04、Debian 12、Fedora 45 容器裡，裝上一般桌面本來就有的函式庫後，視窗、設定、本機 CPU 轉寫、API 模式轉寫都能用；X11 下從快捷鍵、錄音到貼上也走得完（[實測](#實測乾淨的系統)）。
- **X11 不必另外設定；Wayland 還不行**（快捷鍵與貼上要另外設定，#49）。真正的麥克風、顯示卡、系統匣要在真的桌面上驗證，步驟在[最後](#還沒證明的真的桌面要做的檢查)。
- 待維護者決定：更新的方式（建議用程式自己的更新功能，見[更新](#更新建議用程式自己的更新功能)）、要不要自動帶入原始碼安裝的設定（見[資料放哪裡](#設定模型錄音與記錄放哪裡)）。

## 建置的基底與最低 glibc

**選擇：`ubuntu:22.04`（釘 digest），最低 glibc 2.35。**

下限不是我們能選的，是 wheel 決定的。`poetry.lock` 裡 Linux x86_64 的 wheel 標籤：

| 元件 | wheel 的標籤 | 需要的 glibc |
|---|---|---|
| PySide6-Essentials、shiboken6 6.12.1 | `manylinux_2_34` | **2.34** |
| numpy 2.5.1 | `manylinux_2_27` | 2.27 |
| soundfile 0.14.0 | `manylinux_2_28` | 2.28 |
| 其餘（opencc、tokenizers、pydantic-core、cryptography …） | `manylinux2014` | 2.17 |
| Python 3.14.11（python-build-standalone） | | 2.17 |

所以比 2.34 舊的發行版（Ubuntu 20.04、Debian 11、RHEL 8）不管怎麼建都跑不了。在 2.34 的 AlmaLinux 9 上建可以多涵蓋 RHEL 9 系，但那不是桌面的主流，而且 Ubuntu 22.04 有兩個實際的好處：它是要支援的最舊系統，`libstdc++` 與 xcb 函式庫自然不會太新；套件庫有帶日期的 snapshot，`apt` 裝的東西也能釘住。建好的檔案實測最高要求 `GLIBC_2.35`（`libavformat`、whisper.cpp），`check_bundle.py` 超過就讓建置失敗。

**apt 的來源**是 `https://snapshot.ubuntu.com/ubuntu/<日期>`。2026-12-15 開發時這個服務有好幾個小時對大部分日期回 503，所以 `build.sh` 有 `--apt-base` 可以改用一般鏡像；用了會寫在 `build-manifest.txt` 的 `apt:` 那一行，**那樣的檔案不拿來發佈**。同一天稍晚服務恢復後，用 snapshot 從頭建置成功；它很慢，光是建置用的映像檔就下載了二十幾分鐘，所以 CI 快取這個映像檔。

**可重現**：原生部分不變時，同一個 commit 建兩次的 AppImage 逐位元組相同（實測）。

## Python 3.14 與凍結

**選擇：和 Windows 一樣用 PyInstaller 的 one-folder，Python 用 python-build-standalone（釘 SHA-256）。**

- Ubuntu 22.04 沒有 Python 3.14；python-build-standalone 有 3.14.11（和 Windows 版同一個版本，測試會比對）、附共享的 `libpython`（PyInstaller 需要），而且對 glibc 的要求很低。
- 另一個做法是把可搬移的 Python 整個放進 AppImage、不凍結。不選：程式的 `sys.frozen` 路徑（設定的位置、內附的引擎、預設設定）在 Windows 已經測得很完整，凍結可以直接沿用；不凍結就要多一套規則。
- **spec 與 Windows 的距離**：`packaging/linux/whispernib.spec` 不複製清單，而是執行 `packaging/windows/whisperwriter.spec` 在 `a = Analysis(` 之前的部分，取用它的 `datas`、`hiddenimports`、`excludes`，只換掉平台相關的幾項（pynput 的後端、keyring 的後端、evdev、Xlib、pynvml）。Windows 版加一個資料檔，這裡就自動有。`tests/test_linux_packaging.py` 釘住這個假設。
- Python 套件來自 `packaging/linux/requirements.txt`，由 `poetry.lock` 匯出（新的 `appimage` 群組，見 [`dev-setup.md`](dev-setup.md)）。只有 `evdev` 沒有 wheel，用鎖定的 setuptools 現場編譯。

## 哪些函式庫內附，哪些用系統的

原則：**跟系統的東西打交道的用系統的，一般桌面沒有的才內附。** 系統的清單在 `packaging/linux/linux_bundle_prune.py` 的 `HOST_LIBRARIES`；`check_bundle.py` 檢查每個 ELF 檔，需要的函式庫若兩邊都沒有，建置就失敗。

「一般桌面」不是猜的，是查官方映像檔的套件清單（Ubuntu 22.04.5 與 24.04.5.1 desktop 的 `.manifest`、Debian 12.15 GNOME live 的 `.packages`）：

| 套件 | Ubuntu 22.04 | Ubuntu 24.04 | Debian 12 | 處理 |
|---|---|---|---|---|
| libegl1、libgl1、libx11-6、libx11-xcb1、libwayland-*、libdbus-1-3、libglib2.0-0、libfontconfig1、libfreetype6、libgssapi-krb5-2、libasound2 | 有 | 有 | 有 | 用系統的 |
| libvulkan1、mesa-vulkan-drivers | 有 | 有 | 有 | 用系統的（要和驅動相配） |
| fuse3（`fusermount3`） | 有 | 有 | 有 | 用系統的 |
| **libfuse2** | 沒有 | 沒有 | 有 | 不需要（見下方 runtime） |
| **libxcb-cursor0** | 沒有 | 沒有 | 沒有 | 內附（Qt 的 xcb plugin 沒有它就起不來） |
| **libportaudio2** | 沒有 | 沒有 | 沒有 | 內附（自己編，只開 ALSA） |
| **xdotool、xclip、xsel** | 沒有 | 沒有 | 沒有 | 內附 xdotool 與 xsel |
| **ffmpeg** | 沒有 | 沒有 | 沒有 | 內附 |

缺了系統函式庫時使用者看到什麼：缺 Qt 需要的任何一個，程式在啟動時就結束，終端機上有 `ImportError: lib….so: cannot open shared object file`，從檔案管理員點兩下則什麼都沒有。所以上表的規則很重要；精簡的視窗管理員環境（沒有完整桌面）請照[實測](#實測乾淨的系統)那張表補套件。

### whisper.cpp

和 Windows 同一個 commit、同樣的 cmake 選項：`GGML_BACKEND_DL`、`GGML_CPU_ALL_VARIANTS`、`GGML_VULKAN`。Linux 上 GCC 編得出 14 個 CPU 變體，全部保留（每個約 1.2 MB）。

- **沒有 `libvulkan.so.1` 或沒有 Vulkan 驅動**：`libggml-vulkan.so` 載入失敗，whisper-server 改用 CPU，照常啟動。實測四個容器都是這個情況，記錄寫 `whisper.cpp: device CPU`。不會有錯誤訊息，「狀態」頁的運算裝置會顯示 CPU。
- 函式庫用 `$ORIGIN` 的 RPATH 找彼此，不靠 `LD_LIBRARY_PATH`。

### 聲音

PortAudio 19.7.0 只開 ALSA。系統的 ALSA 再經由它自己的 plugin 接到 PipeWire 或 PulseAudio（Ubuntu 22.04 有 `libasound2-plugins`，Ubuntu 24.04 與 Debian 12 有 `pipewire-alsa`），所以 `libasound` 一定要用系統的，內附的會找不到那些 plugin。

### 文字插入的工具

X11 的貼上靠 `xdotool` 與剪貼簿工具，標準桌面兩個都沒有，所以內附。

- xdotool 用 3.20211022.1 自己編：Ubuntu 22.04 套件庫的 3.20160805 沒有程式用到的 `getwindowclassname`。
- 剪貼簿內附 **xsel**（X11 授權）而不是 xclip（GPL-2.0）：專案到目前為止不隨附任何 GPL 的程式，沒有理由為它開例外。系統有 xclip 或 wl-copy 時，pyperclip 仍然優先用系統的。貼上之後要把使用者原本的剪貼簿放回去，讀取那一步原本只認得 `xclip`，所以 `input_simulation.py` 在凍結的 Linux 版、系統又沒有 xclip 時改用 xsel；原始碼安裝不變。

### FFmpeg

**選擇：內附，和 Windows 一樣是只能解碼的 LGPL 版本**（3.7 MB）。「逐字稿」頁需要它，而標準桌面沒有。元件清單與 `packaging/windows/build-ffmpeg.sh` 相同，測試會比對兩邊。

## 沒有放進去的，以及大小

| 沒有放 | 原因 |
|---|---|
| CUDA、faster-whisper（CTranslate2） | 超過 1 GB；要用 CUDA 的人用原始碼安裝 |
| 語音模型 | 0.9 GB；第一次啟動時「狀態」頁有「下載模型」按鈕，走 Windows 同一套下載與 SHA-256 檢查。VAD 模型（0.9 MB）有附 |
| Qt 的 GTK 主題、OpenGL、TLS plugin | 程式用不到（`linux_bundle_prune.py`） |

| 解開後 | 大小 |
|---|---|
| `_internal`（Python、Qt、套件、字型、圖示） | 228 MiB |
| `whisper.cpp`（其中 `libggml-vulkan.so` 39 MiB） | 58 MiB |
| 主程式 | 14 MiB |
| `ffmpeg`、`models`、`tools`、`licenses` | 6 MiB |
| **AppImage（zstd）** | **105 MiB** |

## AppImage 的 runtime

**選擇：`AppImage/type2-runtime` 20251108（靜態連結），不需要 libfuse2。** 舊的 runtime 需要 `libfuse.so.2`，Ubuntu 22.04 起預設沒有，這是 AppImage 最常見的「點了沒反應」。新的只需要系統的 `fusermount3`（fuse3 套件）。

- 四個發行版的容器只裝 `fuse3`、不裝 libfuse2，掛載都成功。
- 完全沒有 FUSE（容器、某些公司電腦）：`./WhisperNib-….AppImage --appimage-extract-and-run`，或設環境變數 `APPIMAGE_EXTRACT_AND_RUN=1`。解開到 `/tmp/appimage_extracted_<hash>`（313 MiB），**runtime 不會刪掉它**，第二次啟動會重用，重開機才清掉。
- 掛載點每次啟動都不同（`/tmp/.mount_…`），所以程式有三處要注意（`src/whisperwriter/appimage.py`）：
  1. **重新啟動**（設定視窗的「立即重新啟動」）要啟動 `$APPIMAGE` 這個檔案，不是掛載點裡的執行檔。
  2. **子程序不能繼承 runtime 的檔案描述子**。runtime 靠一條 pipe 判斷還有沒有人在用掛載點；修正前實測每重新啟動一次就多留一個掛載點，修正後只有一個。
  3. **子程序不能繼承 bundle 的 `LD_LIBRARY_PATH`、`QT_PLUGIN_PATH`**，否則 `xdg-open` 開的瀏覽器會載入我們的函式庫。

## 設定、模型、錄音與記錄放哪裡

| 內容 | 位置 |
|---|---|
| 設定 | `~/.config/WhisperNib/config.yaml`，第一次啟動時從內附的 `default-config.yaml` 複製，之後不覆蓋 |
| 錄音、`index.tsv` | `~/.config/WhisperNib/recordings/`，最多 500 段 |
| 模型 | `~/.config/WhisperNib/models/` |
| whisper-server 的記錄 | `~/.config/WhisperNib/logs/` |
| 程式的輸出 | 終端機，或桌面的工作階段記錄（`journalctl --user`） |
| API 金鑰 | Secret Service（GNOME Keyring、KWallet）；沒有時是只有自己能讀的檔案（0600） |

用過舊名稱的電腦沿用 `~/.config/WhisperWriter`（`app_paths.app_dir_candidates()`，與 Windows 同一條規則）。路徑照現況沒有看 `XDG_CONFIG_HOME`，改了會搬動原始碼安裝的資料，所以不動。

### 已經有原始碼安裝的人

原始碼安裝的設定在 `<repo>/src/config.yaml`，錄音在 `<repo>/recordings/`。**AppImage 兩者都不讀、不寫、不搬。**

| 資料 | 兩邊的關係 |
|---|---|
| 統計、視窗狀態、最近的錯誤、下載的模型、API 金鑰 | **共用**（原始碼安裝本來就放在 `~/.config/WhisperNib`） |
| 設定、錄音 | **各自一份** |
| 執行 | 同一個單一執行個體的鎖：其中一個在跑時啟動另一個，只會把跑著的那個叫到前面，不會兩個一起搶快捷鍵或寫同一個檔案 |

**不自動共用錄音的理由是怕弄丟資料**：內附的預設是只留 500 段，指到一個「全部保留」的資料夾，第一次清理就會刪掉舊錄音。也不自動共用設定：原始碼安裝多半設成 `ctranslate2`，AppImage 沒有這個引擎，使用者一改，每天在用的那一份也跟著變。

要換過去的人：在原始碼安裝的設定視窗「匯出設定」，在 AppImage「匯入設定」；想繼續用原來的錄音資料夾，**先**把「保留錄音」改成「不限」，再把「錄音資料夾」指過去。

> **待決定**：要不要在第一次啟動時偵測到原始碼安裝，就問使用者要不要帶入設定。建議先不做，等有人需要。

### 第一次啟動的預設設定

`tools/make_linux_default_config.py` 直接用 Windows 的預設（`tools/make_windows_default_config.py`：中性的詞彙、右 Ctrl、**連續模式**、whisper.cpp），再改兩處：`server_path` 沒有 `.exe`，去掉 Windows 專用的修正視窗快捷鍵。`input_backend` 明確釘在 `pynput`，不用 `auto`：`auto` 只要 import 得到 `evdev` 就選它，而一般使用者讀不到 `/dev/input`，結果是按什麼都沒反應。

## 快捷鍵與文字插入

| | X11 工作階段 | Wayland 工作階段（GNOME、KDE 的預設） |
|---|---|---|
| 快捷鍵 | **不必設定**（pynput，X RECORD） | 只有焦點在 XWayland 視窗時收得到。要全域：把自己加進 `input` 群組、重新登入、`input_backend` 改 `evdev` |
| 貼上 | **不必設定**（內附 xdotool、xsel） | 只貼得進 XWayland 視窗。其他要自己裝 `ydotool`／`dotool` 並改 `input_method` |
| 浮動標籤 | 正常 | 位置與置頂不受控（#49） |
| 視窗 | 正常 | 正常：Qt 用自己的 Wayland plugin（在無畫面的 weston 上實測視窗建得起來） |
| 完全沒有 XWayland（沒有 `DISPLAY`） | | **程式起不來**：`pynput` 在 import 時就要連 X。原始碼安裝也一樣，屬於 #49 |

Ubuntu 22.04／24.04 的登入畫面可以選「Ubuntu on Xorg」；較新的 GNOME（Fedora、Ubuntu 25.10 起）已經拿掉 X11 工作階段，那裡只有 Wayland（這一句是既有知識，沒有在這次測試中驗證）。

**行不通時的訊息**：目前**沒有**。Wayland 上按快捷鍵就是沒反應，這對新使用者最糟。#49 已經列了要做的事（偵測 `WAYLAND_DISPLAY`、預設改 `evdev`、`/dev/input` 讀不到時明說）；**建議 AppImage 對外宣傳之前先完成 #49 的這一項**，在那之前由 release notes 寫明「請用 X11 工作階段」。

## 輸入法、系統匣、檔案對話框

- **輸入法**：PySide6 的 Qt 只有 ibus 與 compose plugin。`AppRun` 沿用 `bin/whispernib` 的做法：`QT_IM_MODULE=fcitx` 時改走 ibus，並在 PATH 放一個 `ibus-daemon` 佔位檔（原因寫在 `bin/whispernib`）。
- **系統匣**：Qt 的 StatusNotifierItem。Ubuntu 內建 AppIndicator 擴充功能，看得到；**Debian 12 的 GNOME 映像檔沒有這個擴充功能，圖示不會出現**（Fedora 的 GNOME 也是，這是既有知識）。程式照常執行，再啟動一次 AppImage 就會把視窗叫出來。
- **檔案對話框**：`AppRun` 設 `QT_QPA_PLATFORMTHEME=xdgdesktopportal`（使用者設過就不動），用桌面自己的對話框；沒有 portal 時 Qt 退回內建的。

## 桌面項目、圖示、開機自動啟動

AppImage 內含 `whispernib.desktop` 與 256 px 圖示，AppImageLauncher、Gear Lever 這類工具會自動加到選單。不用那些工具的人自己放一個檔案（`Exec` 寫 AppImage 的絕對路徑），放在 `~/.local/share/applications/` 是選單項目，放在 `~/.config/autostart/` 是登入時自動啟動：

```ini
[Desktop Entry]
Type=Application
Name=WhisperNib
Exec=/home/you/Apps/WhisperNib.AppImage
Terminal=false
```

程式自己不寫這些檔案。把檔名的版本號拿掉，更新時直接覆蓋就不必改路徑。

## 更新：建議用程式自己的更新功能

這一步還沒做；目前「更新」頁會寫明 AppImage 要自己到 releases 頁下載。`models/variant.txt` 寫 `appimage`，更新程式因此絕不會去抓 MSI。

| | 程式自己的更新功能 | AppImage 的 zsync |
|---|---|---|
| 使用者要做的 | 按「更新」 | 另外裝 AppImageUpdate，或內附它的函式庫 |
| 下載量 | 整個檔案，105 MiB | 只有變動的區塊 |
| 穩定版／測試版 | 現成的 | 沒有對應；`gh-releases-zsync` 的 `latest` 只看正式 release，**本專案每個 release 都發成 prerelease**，會找不到 |
| 檢查 | 現成的 SHA-256 檢查 | zsync 自己的雜湊 |
| 要寫的 | 選對資產、換掉 `$APPIMAGE`（寫到旁邊、檢查、`rename`）、重新啟動（已有） | CI 產生 `.zsync`；改 release 的發佈方式 |

**建議：程式自己的更新功能。** 105 MiB 一次幾秒到一兩分鐘，省下的流量不值得多一個工具與另一套頻道規則。檔案所在資料夾不可寫時（例如放在 `/opt`），照現在這樣請使用者自己下載。

## 授權

`packaging/linux/linux_notices.py` 沿用 Windows 的 `notices.py`（每個鎖定的套件從自己的 metadata 取授權全文，缺一個建置就失敗），再加上只有 AppImage 才有的：PortAudio（MIT）、xdotool（BSD-3-Clause）、xsel（X11）、libgomp（GPL-3.0 ＋ GCC Runtime Library Exception）、AppImage runtime（MIT，靜態連結 LGPL 的 libfuse，附原始碼位置）、soundfile wheel 裡的 libsndfile（LGPL-2.1）、python-build-standalone 連進 Python 的函式庫（OpenSSL 等），以及每個從 Ubuntu 複製的函式庫（用 `dpkg -S` 找到套件，附它的 copyright 檔）。結果在 `usr/lib/whispernib/licenses/`，「關於」頁打得開。

Qt 與 FFmpeg 是 LGPL、動態連結、每個都是單獨的檔案。使用者可以 `--appimage-extract`、換掉函式庫、再執行 `squashfs-root/AppRun`。

## CI

`.github/workflows/linux-appimage.yml`，**自己一個 workflow**：

- 手動觸發：建置、檢查、在四個發行版的容器裡跑，留下 artifact，不發佈。
- `v*` tag：同上，再把檔案附到該 tag 的 release。`win-v*` 不觸發（那個鏡像只給舊的 Windows 更新程式）。
- **不會擋到也不會搶 Windows 的 release**：兩個 workflow 沒有相依；這個失敗，MSI 照發。`windows-msi.yml` 是先列出 release、再建立缺少的那個，如果這裡剛好在兩步之間建立，Windows 那一步就會失敗。所以這裡**從不建立 release**，只等別的 workflow 建好（最多 4.5 小時，逾時就單獨重跑這個 job），也從不改 release 的標題與說明，只碰自己的兩個資產。
- **檢查碼**：`SHA256SUMS.txt` 是 Windows 那個 job 的，每次由它自己的清單重寫並覆蓋，往裡面加一行會被蓋掉，而 Windows 的更新程式又把它當成「release 已經完整」的訊號。所以另外發 **`SHA256SUMS-linux.txt`**，與伺服器的 `SHA256SUMS-server.txt` 同一個做法，**最後上傳**，將來的 AppImage 更新功能也用它當完整的訊號。
- 原生部分（whisper.cpp、FFmpeg …，8 核約 10 分鐘）與建置用的容器映像檔以 `packaging/linux/` 相關檔案的雜湊快取，所以 snapshot 服務停擺時，快取還在就照樣能發佈。tag 的執行只讀得到 `main` 的快取：改過 `packaging/linux/` 之後在 `main` 手動跑一次。
- 這個 workflow 還沒有在 GitHub 上跑過（開發時不推送）；本機跑過的是它呼叫的 `build.sh` 與 `smoke/run.sh`，以及 `actionlint`。

## 實測：乾淨的系統

2026-12-15，這台機器上的容器，AppImage 是這個分支的建置。X server（Xvfb）在另一個容器，所以它帶的函式庫不會掩蓋缺少的東西。模型是 OpenAI 的 `ggml-base.bin`，音檔是 whisper.cpp 的 `jfk.wav`。

| 檢查 | Ubuntu 22.04 | Ubuntu 24.04 | Debian 12 | Fedora 45 |
|---|---|---|---|---|
| 空的容器（什麼都沒裝）：`--version` | 過 | 過 | 過 | 過 |
| 只裝 fuse3 的掛載模式 | 過 | 過 | 過 | 過 |
| 視窗、設定頁 | 過 | 過 | 過 | 過 |
| 本機模式（CPU）：快捷鍵 → 錄音 → 轉寫 → 貼上 | 過 | 過 | 過 | 過 |
| API 模式：同上，對本機的 whisper-server | 過 | 過 | 過 | 過 |

這張表由 `packaging/linux/smoke/run.sh` 產生，CI 跑的是同一支。另外手動測過：有 Secret Service（gnome-keyring）時金鑰存取成功；設定視窗的「立即重新啟動」換到新的掛載點、舊的消失。

「快捷鍵」是 `xdotool` 送出的 X11 按鍵，「錄音」是 ALSA 的 file plugin 播放音檔（經過內附的 PortAudio），貼上的目標是 xterm。它們證明整條路徑在 X11 上是通的，**不等於**真的鍵盤與麥克風。

空的容器缺的系統函式庫（以及補上的套件，全部都在上面的桌面清單裡）：

| 缺的 | Debian／Ubuntu 套件 | Fedora 套件 |
|---|---|---|
| libEGL.so.1、libGL.so.1 | libegl1、libgl1 | libglvnd-egl、libglvnd-glx |
| libX11.so.6、libX11-xcb.so.1、libxcb.so.1 | libx11-6、libx11-xcb1 | libX11、libX11-xcb、libxcb |
| libwayland-client.so.0、libwayland-cursor.so.0 | libwayland-client0、libwayland-cursor0 | libwayland-client、libwayland-cursor |
| libfontconfig.so.1、libfreetype.so.6 | libfontconfig1、libfreetype6 | fontconfig、freetype |
| libdbus-1.so.3 | libdbus-1-3 | dbus-libs |
| libglib-2.0.so.0、libgthread-2.0.so.0 | libglib2.0-0（24.04：libglib2.0-0t64） | 容器裡已有（glib2） |
| libgssapi_krb5.so.2 | libgssapi-krb5-2（22.04 的容器裡已有） | 容器裡已有（krb5-libs） |
| libasound.so.2 | libasound2（24.04：libasound2t64） | alsa-lib |
| libvulkan.so.1（只有 GPU 要） | libvulkan1 | vulkan-loader |
| 中文字型 | fonts-noto-cjk | google-noto-sans-cjk-fonts |

## 還沒證明的：真的桌面要做的檢查

容器證明不了下面這些。每項都從選單或檔案管理員啟動，不要從終端機：

1. **麥克風**：X11 工作階段，按右 Ctrl，講兩句，再按一次。文字要貼進原本的視窗。「錄製」頁的裝置清單要看得到麥克風。PipeWire 與 PulseAudio 各一台。
2. **快捷鍵**：焦點在瀏覽器、終端機、LibreOffice 時各按一次；按住 Shift 時也試。
3. **GPU**：有 Vulkan 驅動的電腦，「狀態」頁的運算裝置要是顯示卡名稱；AMD、Intel、NVIDIA 各一台。移掉驅動再啟動一次，要變成 CPU 而不是出錯。
4. **系統匣**：Ubuntu 看得到圖示、選單打得開；Debian／Fedora 的 GNOME 沒有圖示時，再啟動一次要叫出視窗。
5. **輸入法**：fcitx5 與 ibus 各一台，在修正視窗裡打中文。
6. **檔案對話框**：匯出設定，要是桌面自己的對話框。
7. **開瀏覽器**：「關於」頁的連結。開啟後結束 WhisperNib，`mount | grep mount_` 要是空的。
8. **VMware 虛擬機（#127 的第一個使用者）**：沒有 GPU，API 模式接 Windows 主機。登入時選「Ubuntu on Xorg」。
9. **Wayland**：確認現在的行為與上面的表一致，當作 #49 的起點。
