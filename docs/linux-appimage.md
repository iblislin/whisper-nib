# Linux AppImage（whisper.cpp Vulkan 版，#33）

日期：2026-12-15。把桌面版打包成**一個檔案**的 Linux 版：下載、`chmod +x`、執行，不必安裝。引擎與 Windows 版相同（whisper.cpp v1.9.6 ＋ Vulkan，[`windows-msi.md`](windows-msi.md)），不含 CUDA。原始碼安裝 ＋ systemd 照舊支援，而且完全不受影響。不在這裡做的：完整的 Wayland 支援（#49）、其他套件格式（#34）。2026-12-16 起隨 0.3.3 發佈（程式內更新、資料分開存放、Wayland 的說明是那天的決定）。

## 結論（TL;DR）

- `packaging/linux/build.sh --version X.Y.Z --out DIR` 在一個釘住版本的 Ubuntu 22.04 容器裡建出 `WhisperNib-X.Y.Z-x86_64.AppImage`，約 **105 MiB**（解開 313 MiB）。每個下載都釘版本與 SHA-256（`packaging/linux/pins.env`）。
- 需要 **glibc 2.35 以上**的 x86_64 發行版：Ubuntu 22.04、Debian 12、目前的 Fedora，以及更新的版本。RHEL 9 系（glibc 2.34）與更舊的不行。
- 在乾淨的 Ubuntu 22.04／24.04、Debian 12、Fedora 45 容器裡，裝上一般桌面本來就有的函式庫後，視窗、設定、本機 CPU 轉寫、API 模式轉寫都能用；X11 下從快捷鍵、錄音到貼上也走得完（[實測](#實測乾淨的系統)）。
- **X11 不必另外設定。Wayland 要看桌面**：KDE Plasma 允許一次之後每個程式都能口述；GNOME 48 以上要在「設定 › 錄音 › Wayland」把快捷鍵和貼上各設定一次；sway 與 Hyprland 要在設定檔寫一行，才能在 Wayland 程式前面開始錄音，見[那一節](#wayland-什麼能用什麼不能用)；程式第一次在 Wayland 啟動時會說一次。
- **程式自己更新**：檢查、確認、下載、檢查 SHA-256、替換檔案、重新啟動、回報結果，頻道與 Windows 版相同（[更新](#更新)）。
- **資料與原始碼安裝分開**，全部在 `~/.config/WhisperNib-AppImage`（[資料放哪裡](#設定模型錄音與記錄放哪裡)）。
- 真正的麥克風、顯示卡、系統匣要在真的桌面上驗證，步驟在[最後](#還沒證明的真的桌面要做的檢查)。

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

編的是 fork（#168、#208）：v1.9.6 加 `packaging/whisper.cpp/patches/` 的 patch 系列，`build-native.sh` 用 `git am` 套用，並要求結果的 tree hash 等於 `pins.env` 的 `WHISPER_CPP_PATCHED_TREE`。patch 檔進了 `build.sh` 的快取 key 與 workflow 的 cache key，換 patch 會重建。`whisper-server` 旁的 `fork.txt` 記錄用了哪些 patch。AppImage 只帶 `whisper-server` 與函式庫；patch 的測試程式（`whisper-stream-*`，`--api-test` 用）只在 `WCPP_TEST_PROGRAMS=1` 時建、不進 AppImage。從原始碼執行的人用 `tools/build-whispercpp-fork.sh`（只跑這一步，見 [`whispercpp-backend.md`](whispercpp-backend.md)）。

- **沒有 `libvulkan.so.1` 或沒有 Vulkan 驅動**：`libggml-vulkan.so` 載入失敗，whisper-server 改用 CPU，照常啟動。實測四個容器都是這個情況，記錄寫 `whisper.cpp: device CPU`。不會有錯誤訊息，「狀態」頁的運算裝置會顯示 CPU。
- 函式庫用 `$ORIGIN` 的 RPATH 找彼此，不靠 `LD_LIBRARY_PATH`。

### 聲音

PortAudio 19.7.0 只開 ALSA。系統的 ALSA 再經由它自己的 plugin 接到 PipeWire 或 PulseAudio（Ubuntu 22.04 有 `libasound2-plugins`，Ubuntu 24.04 與 Debian 12 有 `pipewire-alsa`），所以 `libasound` 一定要用系統的，內附的會找不到那些 plugin。

### 文字插入的工具

X11 的貼上靠 `xdotool` 與剪貼簿工具，標準桌面兩個都沒有，所以內附。

- xdotool 用 3.20211022.1 自己編，比 Ubuntu 22.04 套件庫的 3.20160805 新。它的 `getwindowclassname` 有錯，程式不再用它（#140，見[下面](#wayland-什麼能用什麼不能用)）。
- 剪貼簿內附 **xsel**（X11 授權）而不是 xclip（GPL-2.0）：專案到目前為止不隨附任何 GPL 的程式，沒有理由為它開例外。系統有 xclip 或 wl-copy 時，pyperclip 仍然優先用系統的。貼上之後要把使用者原本的剪貼簿放回去，讀取那一步原本只認得 `xclip`，所以 `input_simulation.py` 在凍結的 Linux 版、系統又沒有 xclip 時改用 xsel；原始碼安裝不變。

### FFmpeg

**選擇：內附，和 Windows 一樣是只能解碼的 LGPL 版本**（3.7 MB）。「逐字稿」頁需要它，而標準桌面沒有。元件清單與 `packaging/windows/build-ffmpeg.sh` 相同，測試會比對兩邊。

## 沒有放進去的，以及大小

| 沒有放 | 原因 |
|---|---|
| CUDA | 超過 1 GB；NVIDIA 顯示卡用 Vulkan |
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
- 掛載點每次啟動都不同（`/tmp/.mount_…`），所以程式有三處要注意（`src/whispernib/appimage.py`）：
  1. **重新啟動**（設定視窗的「立即重新啟動」）要啟動 `$APPIMAGE` 這個檔案，不是掛載點裡的執行檔。
  2. **子程序不能繼承 runtime 的檔案描述子**。runtime 靠一條 pipe 判斷還有沒有人在用掛載點；修正前實測每重新啟動一次就多留一個掛載點，修正後只有一個。
  3. **子程序不能繼承 bundle 的 `LD_LIBRARY_PATH`、`QT_PLUGIN_PATH`**，否則 `xdg-open` 開的瀏覽器會載入我們的函式庫。

## 設定、模型、錄音與記錄放哪裡

**全部在一個自己的資料夾**（維護者決定，2026-12-16）：`~/.config/WhisperNib-AppImage`，設了絕對路徑的 `XDG_CONFIG_HOME` 就在它下面。試用 AppImage 不會讀、改或搬動原始碼安裝的任何東西。

| 內容 | `~/.config/WhisperNib-AppImage/` 裡 |
|---|---|
| 設定 | `config.yaml`，第一次啟動時從內附的 `default-config.yaml` 複製，之後不覆蓋 |
| 錄音、標註（`index.tsv`） | `recordings/`，最多 500 段 |
| 模型 | `models/` |
| whisper-server 的記錄 | `logs/` |
| 統計、視窗狀態、最近的錯誤、自訂設定檔（profiles） | 各自的檔案、`profiles/` |
| 更新的記錄 | `updates/` |
| 程式的輸出 | 終端機，或桌面的工作階段記錄（`journalctl --user`） |

移除：刪掉 AppImage 檔案與這個資料夾；在 Wayland 設定過錄音快捷鍵的話，還有 `~/.local/share/applications/io.github.iblislin.whispernib.desktop`。

### 和原始碼安裝共用什麼

| | 共用？ | 原因 |
|---|---|---|
| 設定、錄音、標註、模型、記錄、統計 | **分開** | 上面的決定。程式碼：`app_paths.is_appimage_build()`；`AppRun` 另外清掉 `WHISPER_RECORDINGS_DIR`、`WHISPERWRITER_PROFILE` 等變數，shell 的啟動檔裡設了也不會把它帶進原始碼安裝的資料夾 |
| API 金鑰（Secret Service） | **分開** | 項目名稱是 `WhisperNib-AppImage`，原始碼安裝是 `WhisperNib`。共用的話，在試用的 AppImage 按「清除金鑰」就會刪掉每天在用的那一把。沒有 Secret Service 時是資料夾裡的 `credentials.json`（0600） |
| 單一執行個體的鎖、本機 socket | **共用** | 兩個程式聽同一個快捷鍵，每次口述就會錄兩次、貼兩次，所以不論哪一種，同一時間只跑一個。檔案在 `~/.config/WhisperWriter/whisperwriter-<uid>-<主機>.lock`、`.lock.wait` 與 `.sock`（[`single-instance-design.md`](single-instance-design.md) §5.1、§6.4），只有這三個檔案會出現在原始碼安裝也用的資料夾 |
| 自動啟動 | 沒有東西可共用 | 程式不寫自動啟動項目。兩邊都設了自動啟動時，先拿到鎖的那個執行 |
| `~/.claude/skills` 的伺服器架設 skill | 共用 | 那是使用者的 Claude Code 的資料夾，只有按下按鈕才會寫 |

**原始碼安裝正在執行時開啟 AppImage**：不會像平常的第二次啟動那樣把對方的視窗叫出來（那會讓人以為那就是 AppImage，然後改到每天在用的設定），而是說明另一個正在執行、要先結束它。程式從鎖的持有者看對方是不是同一種程式（同一份文件 §6.6），所以對方**還在啟動**時也立刻知道，不會等兩分鐘，對舊版的原始碼安裝也有效。反過來，AppImage 正在執行時啟動原始碼安裝，行為不變：把執行中的那個叫到前面。

要換過去的人：在原始碼安裝的設定視窗「匯出設定」，在 AppImage「匯入設定」；想繼續用原來的錄音資料夾，**先**把「保留錄音」改成「不限」，再把「錄音資料夾」指過去（內附的預設只留 500 段，直接指過去，第一次清理就會刪掉舊錄音）。

### 第一次啟動的預設設定

`tools/make_linux_default_config.py` 直接用 Windows 的預設（`tools/make_windows_default_config.py`：中性的詞彙、右 Ctrl、**連續模式**、whisper.cpp），再改兩處：`server_path` 沒有 `.exe`，去掉 Windows 專用的修正視窗快捷鍵。`input_backend` 明確釘在 `pynput`，不用 `auto`：`auto` 只要 import 得到 `evdev` 就選它，而一般使用者讀不到 `/dev/input`，結果是按什麼都沒反應。

## 快捷鍵與文字插入

X11 工作階段**不必設定**：快捷鍵走 pynput（X RECORD），貼上走內附的 xdotool 與 xsel。

<a name="wayland"></a>

### Wayland 什麼能用什麼不能用

維護者決定（2026-12-16）：寫明限制後發佈，完整支援是 #49。**X11 工作階段沒有這些限制。** 下表是 2026-12-16 與 12-17（0.3.4 的程式）的實測，有兩種環境：

- **真的桌面**：虛擬機裡安裝好、登入過的 Fedora 45（KDE、GNOME）與 Arch Linux（sway、Hyprland），鍵盤事件由虛擬的 USB 鍵盤送出，桌面的詢問有人回答，貼上的文字從目標視窗讀回來。
- **容器**：真的合成器、無畫面模式，鍵盤事件由合成器的虛擬鍵盤協定送出。沒有人能回答桌面的詢問，所以不會問的才測得出來。

| | KDE Plasma 6.8.4（真的桌面） | GNOME 51.2（真的桌面） | GNOME 46，Ubuntu 24.04（容器，0.3.3） | sway 1.12、Hyprland 0.57.2（真的桌面） |
|---|---|---|---|---|
| 程式的快捷鍵，前景是 X11 程式 | 能用 | 能用 | 能用 | 能用 |
| 程式的快捷鍵，前景是 Wayland 程式 | **能用**（右 Ctrl） | 設定之後**能用**（[見下](#快捷鍵由桌面提供)） | 收不到 | sway 收不到；Hyprland 設定之後**能用** |
| [綁定的指令](#把錄音綁在桌面自己的快捷鍵上)，前景是 Wayland 程式 | 沒有測，也不需要 | **能用** | 沒有測 | **能用** |
| 貼進 X11 程式 | 允許之後能用 | 允許之後能用 | 能用，不詢問 | 能用，不詢問 |
| 貼進 Wayland 程式 | **允許之後能用** | **允許之後能用** | 不行 | **能用，不詢問** |
| 還會再詢問嗎 | 勾選「總是允許」之後不會，重新開機也不會；沒勾選就每次登入問一次 | 約十分鐘沒有貼上，或螢幕鎖定、重新登入之後 | | 從不 |
| 原本複製的內容 | 放回 | 放回，但詢問的那一次例外（見下） | 沒有測 | 放回 |
| 狀態標籤 | 能用，不搶焦點 | 能用，不搶焦點 | 能用 | 能用，不搶焦點（sway 的容器） |
| 視窗、設定、本機辨識 | 能用 | 能用 | 能用 | 能用 |

COSMIC 與其他桌面沒有測。

- **貼上鍵**在 Wayland 工作階段一律是 Shift+Insert，文字同時放在剪貼簿與主要選取區（按中鍵貼上的那一份），因為不知道最前面是哪個程式。
- **Sway 與 Hyprland 的貼上**：按鍵走合成器的 virtual-keyboard 協定，剪貼簿走 data-control 協定，兩者都不會詢問。Hyprland 在前景是 X11 程式時，主要選取區會變成空的；那是 Hyprland 自己的問題，不經過 WhisperNib 也會發生。
- **GNOME 詢問的那一次貼上**：對話框還開著時，程式已經把原本複製的內容放回剪貼簿，所以按「分享」之後補進去的可能是那份舊的內容。打開修正視窗按 Enter，就會把口述的文字再貼一次。0.3.3 也是這樣。

- **麥克風**：錄音走 ALSA → PipeWire，與顯示協定無關，測試用音檔代替，真的麥克風要在真的桌面上驗證。
- **KWin 的快捷鍵**：KWin 預設把修飾鍵（Ctrl、Alt …）也送給 XWayland（系統設定的 Legacy X11 App Support），所以預設的右 Ctrl 在哪裡都收得到；改成一般按鍵就不一定。
- **KDE 的貼上**：第一次會跳出「xdotool 希望控制輸入裝置」。按「允許」之後，等著的那一次貼上會補進去。「總是允許宣稱是 xdotool 的應用程式」記在 `kwinrc` 的 `XwaylandEisNoPromptApps`，它放行的是**任何**自稱 xdotool 的程式，可以在系統設定收回。
- **KDE 的剪貼簿**：原本的內容若是 Wayland 程式複製的，而前景也是 Wayland 程式，X11 這邊讀到的剪貼簿是空的；0.3.3 因此放不回去。0.3.4 起用 data-control 協定直接問 KWin，放得回去。GNOME 沒有這個協定，但從 X11 這邊讀得到。
- **忙碌的程式（#267）**：貼上鍵送出後，程式等到有人讀走文字才放回原本的內容，最多等 3.4 秒。Wayland 不會說是哪個程式讀的，所以沒有人讀時也會放回，不會通知。有剪貼簿管理程式時，啟動後的前兩次貼上仍然是固定約 0.4 秒。
- **GNOME 在按「設定」之前不送貼上鍵（#180）**：程式在 GNOME 上、RemoteDesktop 權限還沒設定時，不再用 xdotool 貼上，文字留在剪貼簿（不放回原本的內容），並說明要到「設定 › 錄音 › Wayland」按「設定」。原因是下面這一條：那個對話框會在口述中途跳出，按鍵與文字都會遺失，而且程式無法知道 Xwayland 當下有沒有許可（`docs/wayland-design.md` 第 8 節）。
- **GNOME 51 的 Xwayland 與 xdotool**（#180 之前的行為）：它用 `-enable-ei-portal` 啟動 Xwayland，xdotool 的按鍵因此要經過 XDG 的「遠端桌面」portal。對話框的標題是「遠端桌面」，不會寫是哪個程式要求的，也沒有「記住」可以選：打開「允許遠端互動」，再按「分享」，等著的那一次貼上會補進去，上方列會出現橘色的分享圖示。Xwayland 在 xdotool 最後一次使用的十分鐘後收回許可（`xwayland-xtest.c` 的 `disconnect_timer`），所以會再問。GNOME 46 的容器裡沒有這個步驟；哪一版開始的沒有查。
- **沒有類別的視窗（#140）**：前景是 Wayland 程式時，KDE 給 X11 的焦點視窗沒有 `WM_CLASS`，內附的 xdotool 讀它的類別會當掉（`getwindowclassname`，4.20251130.1 才修好）。`window_class()` 現在自己用 python-xlib 讀，讀不到就當成不認識的程式，用預設的 Ctrl+V。
- **視窗為什麼走 XWayland**：`AppRun` 在 Wayland 工作階段把 `QT_QPA_PLATFORM` 設成 `xcb`（使用者設過就不動）。用 Qt 自己的 Wayland plugin 實測（sway），狀態標籤出現在畫面正中央、蓋住文字，**還搶走焦點，之後結束錄音的快捷鍵就收不到了**；走 XWayland 時整段口述完全正常。代價是非整數倍的縮放下，文字可能稍微模糊。
- **走 XWayland 的代價（#236）**：同一個工作階段裡的其他 X11 程式，讀得到你在 WhisperNib 視窗裡打的字，例如「設定」裡的 API 金鑰（sway、KWin、GNOME 都實測過）。X11 工作階段本來就是這樣；你在其他原生 Wayland 程式裡打的字不受影響。「診斷」頁的「程式的視窗」會寫目前走哪一種。
- **想暫時改用原生 Wayland 視窗**：用 `QT_QPA_PLATFORM=wayland ~/Apps/WhisperNib.AppImage` 啟動，其他程式就讀不到。但狀態標籤會搶走焦點，口述的文字可能貼不上，全螢幕的程式也會蓋住標籤，所以只適合用來輸入金鑰，之後請照平常的方式重新啟動。為什麼還不能兩者兼得，見 [`research/wayland-windows.md`](research/wayland-windows.md)。
- **完全沒有 XWayland**（沒有 `DISPLAY`）：程式起不來，`AppRun` 會用一句話說明（終端機與桌面通知），不再是一段 traceback。
- **自己設定快捷鍵**：把自己加進 `input` 群組、重新登入，把 `input_backend` 改成 `evdev`，快捷鍵就不受限。這代表你執行的任何程式都讀得到所有按鍵。貼上要另外裝 `ydotool` 或 `dotool` 並改 `input_method`。這次沒有測試這條路。

<a name="快捷鍵由桌面提供"></a>

#### 快捷鍵由桌面提供（GlobalShortcuts portal）

「設定 › 錄音 › Wayland」的「錄音快捷鍵」會寫這個桌面收不收得到按鍵，收不到時按「設定」（#49）。這時程式會：

1. 把自己加進應用程式選單：寫一個 `~/.local/share/applications/io.github.iblislin.whispernib.desktop`，因為桌面只把快捷鍵交給它認得的程式。已經有同名的檔案（你自己放的，或套件裝的）就用那一個，不會改它。只有按「設定」時才寫；AppImage 搬了位置，下次啟動時會更新裡面的路徑。
2. 請桌面給快捷鍵。桌面會問一次，之後重新啟動程式也不再問。在程式裡換了按鍵，要再按一次「設定」。
3. 如果之前已經允許貼上，桌面會再問一次貼上的許可，因為許可是記在程式名稱底下，而桌面之前不知道名稱。

| 桌面 | 做法 | 按住錄音 |
|---|---|---|
| GNOME 48 以上 | 按「設定」，在「新增鍵盤快捷鍵」視窗按「加入」。之後可以按「到系統設定更改」 | **單獨的右 Ctrl 不行**：GNOME 不回報放開，所以按一下開始、再按一下結束。F9 這類一般按鍵可以 |
| KDE Plasma | 右 Ctrl 這類修飾鍵不必設定；其他按鍵按「設定」，在視窗裡按確定 | 可以 |
| Hyprland | 按「設定」，再把畫面上那一行 `hl.bind("Control_R", hl.dsp.global("io.github.iblislin.whispernib:dictate"))` 加進 `hyprland.lua` | 可以 |
| sway、GNOME 47 以前、AlmaLinux 10 | 桌面沒有提供，用下一節的指令；畫面上會列出要寫的那一行 | sway 用一般按鍵可以 |

2026-12-23 用 AppImage 在虛擬機的真桌面上測過：GNOME 51.2（Fedora 45）、50.1（Ubuntu 26.04）、49.10（Fedora 43）、48.7（Debian 13）、KDE 6.8.4、Hyprland 0.57.2 與 sway 1.12。AlmaLinux 10.3 的 GNOME 沒有這個 portal，畫面會列出指令，綁好之後能用。各桌面的差異與出處在 [`research/wayland-shortcuts.md`](research/wayland-shortcuts.md)。X11 工作階段與 Windows 完全不經過這裡。

**F13 在 GNOME 與 KDE 上不能用**：一般的鍵盤對應裡 F13 是「Tools」鍵，這兩個桌面都用它開啟系統設定。桌面照樣會答應把它交給 WhisperNib，但按下去收不到，所以畫面上會寫這個鍵是桌面自己在用的。請改用 F14 到 F18 或右 Ctrl；送出 F13 的腳踏板，請改設成其中一個。Print Screen 也一樣，桌面用它擷取螢幕畫面。在桌面的設定裡把那個鍵空出來的人，按一下它，畫面就會改成可以使用。

滑鼠按鍵、只有兩個修飾鍵的組合、沒有分左右的單一修飾鍵（`ctrl`）沒辦法交給桌面，畫面上會說明。組合鍵裡的修飾鍵不分左右。

#### 把錄音綁在桌面自己的快捷鍵上

`WhisperNib.AppImage --record toggle` 讓執行中的程式開始錄音，再執行一次就結束；`--record start` 與 `--record stop` 只做其中一件事。它不會啟動第二份程式，送出一個字就結束。這個指令從 0.3.4 開始有。螢幕鎖定時不會開始錄音，但可以結束正在錄的；文字留在剪貼簿，等你解鎖。從原始碼安裝的話，把 AppImage 的路徑換成 `bin/whispernib`。

下面的路徑請換成你放 AppImage 的地方。錄音快捷鍵如果和程式裡設定的是同一個鍵，只會算一次。

**Sway**，`~/.config/sway/config`：

```
bindsym Control_R exec ~/Apps/WhisperNib.AppImage --record toggle
```

想按住說話、放開結束，用一個不是修飾鍵的鍵：

```
bindsym --no-repeat F9 exec ~/Apps/WhisperNib.AppImage --record start
bindsym --release F9 exec ~/Apps/WhisperNib.AppImage --record stop
```

**Hyprland**，`~/.config/hypr/hyprland.lua`：

```lua
hl.bind("Control_R", hl.dsp.exec_cmd("~/Apps/WhisperNib.AppImage --record toggle"))
```

還在用舊格式 `hyprland.conf` 的版本：`bind = , Control_R, exec, ~/Apps/WhisperNib.AppImage --record toggle`（這一行沒有測過）。

**GNOME**：設定 → 鍵盤 → 檢視與自訂快捷鍵 → 自訂快捷鍵，加入一個，指令寫完整路徑，例如 `/home/you/Apps/WhisperNib.AppImage --record toggle`，再按你要的鍵。

**KDE Plasma**：系統設定 → 鍵盤 → 快捷鍵 → 新增 → 指令，同樣寫完整路徑。預設的右 Ctrl 在 KDE 不必這樣設定就能用。

**程式裡的說明**：AppImage 第一次在 Wayland 工作階段啟動、引擎就緒之後，顯示一個不擋操作的小視窗，說明 KDE、GNOME 與其他桌面各能做什麼、詢問時要按哪裡，關掉就不再出現（`wayland_notice.py`，記在 `ui-state.json`）。X11 的使用者與原始碼安裝不會看到。release notes 與 [`guide-linux.md`](guide-linux.md) 寫同樣的內容。

## 輸入法、系統匣、檔案對話框

- **輸入法**：PySide6 的 Qt 只有 ibus 與 compose plugin。`AppRun` 沿用 `bin/whispernib` 的做法：`QT_IM_MODULE=fcitx` 時改走 ibus，並在 PATH 放一個 `ibus-daemon` 佔位檔（原因寫在 `bin/whispernib`）。
- **系統匣**：Qt 的 StatusNotifierItem。Ubuntu 內建 AppIndicator 擴充功能，看得到；**Debian 12 的 GNOME 映像檔沒有這個擴充功能，圖示不會出現**（Fedora 的 GNOME 也是，這是既有知識）。程式照常執行，再啟動一次 AppImage 就會把視窗叫出來。
- **檔案對話框**：`AppRun` 設 `QT_QPA_PLATFORMTHEME=xdgdesktopportal`（使用者設過就不動），用桌面自己的對話框；沒有 portal 時 Qt 退回內建的。

## 桌面項目、圖示、開機自動啟動

AppImage 內含 `whispernib.desktop` 與 256 px 圖示，AppImageLauncher、Gear Lever 這類工具會自動加到選單。這個檔名不必和快捷鍵用的程式 id 一樣：桌面認的是程式自己告訴它的 id，以及按「設定」時寫的那個檔案。不用那些工具的人自己放一個檔案（`Exec` 寫 AppImage 的絕對路徑），放在 `~/.local/share/applications/` 是選單項目，放在 `~/.config/autostart/` 是登入時自動啟動：

```ini
[Desktop Entry]
Type=Application
Name=WhisperNib
Exec=/home/you/Apps/WhisperNib.AppImage
Terminal=false
```

程式不會主動寫這些檔案，更新也不會改變 AppImage 的路徑。唯一的例外：在 Wayland 按下錄音快捷鍵的「設定」時，它會寫 `~/.local/share/applications/io.github.iblislin.whispernib.desktop`（[原因](#快捷鍵由桌面提供)）。

## 更新

**選擇：程式自己的更新功能，不用 zsync**（維護者決定，2026-12-16）。和 Windows 版同一套檢查、頻道（穩定版／測試版）、「更新」頁上的詢問、下載進度與取消（0.3.4 起不再開別的視窗，#144），也一樣先等使用者手上的事做完；不同的只有安裝那一步，因為程式就是一個檔案。整個檔案 105 MiB，省下的流量不值得多一個工具與另一套頻道規則；`gh-releases-zsync` 的 `latest` 也只看正式 release，本專案的 release 都是 prerelease。

`updater.py` 找 release、下載、檢查；`appimage_update.py` 換檔案，它的說明文字寫了每一步的理由：

1. 下載到 AppImage 旁邊的隱藏檔 `.<檔名>.update`，用 `SHA256SUMS-linux.txt` 檢查，寫進磁碟，設成可執行。
2. 用 `--version` 執行新檔案一次。在這台電腦跑不起來的檔案（`noexec` 的磁碟、沒有 FUSE）在替換**之前**就會發現。
3. 舊檔案多一個名字 `<檔名>.previous`，新檔案再改名蓋過去：檔名在任何一刻都存在，斷電也是。
4. 舊程式放掉一切（快捷鍵、鎖、whisper-server），啟動新版，**等它回報**才結束。新版回報時刪掉 `.previous`，並顯示「已更新到 …」。
5. 新版還沒回報就以錯誤結束：舊檔案換回來、重新啟動，並說明。新版既不回報也不結束（電腦很慢）時，三分鐘後舊程式自己結束，不去終止新版，`.previous` 留著；這時要退回，把 `.previous` 改回原名即可。
6. 舊檔案換不回來時（例如資料夾變成唯讀），直接啟動 `.previous`（#401）。它會說出自己的位置，請使用者刪除新檔案，再把它改回原名。改好以前，每次啟動都會再說一次，也不檢查更新；手動檢查時會說同一句話。
7. 舊版重新啟動後，負責更新的程式會再看最多 20 秒（#401）。舊版以錯誤結束或不能啟動時，它會跳出視窗說明，然後才結束。

**檔名不變**，即使裡面有版本號：選單、自動啟動、捷徑與 AppImageLauncher 的項目都指著那個路徑。檔名有舊版本號時，更新後的通知會說明；在意的人把檔名的版本號拿掉。

| 情況 | 行為 |
|---|---|
| 資料夾不能寫（`/opt`、唯讀的磁碟） | 不下載，說明原因，連到下載頁。**絕不要求提高權限** |
| 執行期間檔案被改名，或在同一個磁碟搬走 | 跟著檔案走（開著的檔案，核心知道它現在的路徑），更新與「立即重新啟動」都用新的位置 |
| 執行期間檔案被刪除、搬到別的磁碟，或被另一個檔案取代 | 不更新，請使用者重新開啟要用的檔案 |
| 透過捷徑（symlink）啟動 | 替換捷徑指向的檔案，捷徑不動 |
| 沒有 FUSE、`--appimage-extract-and-run` | 一樣能更新；新版也用解開的方式啟動。舊的 `/tmp/appimage_extracted_*` 要到重新開機才清掉（runtime 的行為） |
| 自己用 `--appimage-extract` 解開來執行的 | 沒有檔案可以替換：說明，並連到下載頁 |
| 磁碟滿、取消下載、檢查碼不符 | 什麼都不留下，繼續用目前的版本。需要的空間是兩份檔案加 256 MiB |
| 更新途中使用者又點了一次 | 新版還在啟動：等它好了把視窗帶到前面（等超過 1.5 秒會有系統通知）。比新版更早拿到鎖：檔案已經是新版，那一次啟動就是新版，由它回報 |
| 電腦上有兩份 AppImage | 鎖讓同一時間只有一個在跑；更新記錄寫明是哪個檔案的，另一份不會去動它 |
| 用 systemd 服務啟動（自己寫的 unit） | 主程序結束時 systemd 會一併終止新版，要自己重新啟動服務。桌面的自動啟動項目不受影響（`ExitType=cgroup`） |

`models/variant.txt` 寫 `appimage`，所以它只認得 `WhisperNib-<版本>-x86_64.AppImage` 與 `SHA256SUMS-linux.txt`，絕不會抓 MSI；已發佈的 Windows 版（0.1.3 到 0.3.2 的每一個 tag，用它們自己的程式碼試過）看到多了這兩個檔案的 release，選的東西完全不變。

## 授權

`packaging/linux/linux_notices.py` 沿用 Windows 的 `notices.py`（每個鎖定的套件從自己的 metadata 取授權全文，缺一個建置就失敗），再加上只有 AppImage 才有的：Qt 的函式庫本身（LGPL-3.0，原始碼在 download.qt.io；PySide6 自己的項目只指到 Qt for Python 的原始碼）、ICU、PortAudio（MIT）、xdotool（BSD-3-Clause）、xsel（X11）、libgomp（GPL-3.0 ＋ GCC Runtime Library Exception）、AppImage runtime（MIT，靜態連結 LGPL 的 libfuse，附原始碼位置）、soundfile wheel 裡的 libsndfile（LGPL-2.1）、python-build-standalone 連進 Python 的函式庫（OpenSSL 等），以及每個從 Ubuntu 複製的函式庫（用 `dpkg -S` 找到套件，附它的 copyright 檔）。結果在 `usr/lib/whispernib/licenses/`，「關於」頁打得開。**每個函式庫都要有人提到**：裡面任何一個 `.so` 若沒有項目涵蓋，建置就失敗（`unnamed_libraries()`，2026-12-16 用它找出漏掉的 ICU）。

Qt 與 FFmpeg 是 LGPL、動態連結、每個都是單獨的檔案。使用者可以 `--appimage-extract`、換掉函式庫、再執行 `squashfs-root/AppRun`。

## CI

`.github/workflows/linux-appimage.yml`，**自己一個 workflow**：

- 手動觸發：建置、檢查、在四個發行版的容器裡跑，留下 artifact，不發佈。artifact 在建置完就上傳，發行版的檢查沒過時它仍然在，但 release 不會用它。
- 四個發行版各一個 job（`fail-fast: false`），測的是 `build` job 做出來的那一個檔案：`build` 輸出它的 SHA-256，每個 smoke job 和 release job 用之前都先核對。`smoke-gate` job 要四個發行版都留下「這個 SHA-256 通過」的紀錄才會綠（matrix 少一個項目時，matrix 本身是綠的），release 需要它。
- `v*` tag：同上，再把檔案附到該 tag 的 release。`win-v*`（0.3.0 以前的舊名稱）不觸發。
- **不會擋到也不會搶 Windows 的 release**：兩個 workflow 沒有相依；這個失敗，MSI 照發。`windows-msi.yml` 是先列出 release、再建立缺少的那個，如果這裡剛好在兩步之間建立，Windows 那一步就會失敗。所以這裡**從不建立 release**，只等別的 workflow 建好（最多 4.5 小時，逾時就單獨重跑這個 job），也從不改 release 的標題與說明，只碰自己的兩個資產。
- **檢查碼**：`SHA256SUMS.txt` 是 Windows 那個 job 的，每次由它自己的清單重寫並覆蓋，往裡面加一行會被蓋掉，而 Windows 的更新程式又把它當成「release 已經完整」的訊號。所以另外發 **`SHA256SUMS-linux.txt`**，與伺服器的 `SHA256SUMS-server.txt` 同一個做法，**最後上傳**，AppImage 的更新功能也用它當完整的訊號：Windows 那一半先發佈時，Linux 使用者要等這個檔案出現才會看到新版。
- 原生部分（whisper.cpp、FFmpeg …，8 核約 10 分鐘）與建置用的容器映像檔以 `packaging/linux/` 相關檔案和 patch 的雜湊快取（基底映像檔的 digest 寫在 `Dockerfile` 裡），所以 snapshot 服務停擺時，快取還在就照樣能發佈。
- **快取由 `main` 填**（#241）：tag 的執行只讀得到自己和 `main` 的快取，所以 tag 不存任何快取。`main` 的 push 改到快取 key 的輸入時，以及每週一、四（GitHub 會丟掉 7 天沒被讀過的快取），只做填快取的部分：原生部分、smoke 用的模型、每個發行版的映像檔。
- **smoke 的映像檔**只保留一個 ISO 週，key 另外包含基底映像檔當下的 digest 和 `smoke/Dockerfile`、`smoke/run.sh` 的雜湊：檢查的對象仍然是「乾淨映像檔加上發行版當下的函式庫」。在 runner 上建一個映像檔要 20 秒到數分鐘（Fedora 的 dnf 量過 4 到 8 分鐘），載入快取約 5 到 8 秒。
- 時間（2026-12-22 在 GitHub 的 runner 上，手動觸發，不含附加到 release 的約 30 秒）：快取齊全時整個約 7 分鐘（runner 合計約 14 分鐘）；完全沒有快取時約 17 分鐘（合計約 25 分鐘），大部分是原生部分（量過 8 到 22 分鐘，依 runner 而定）。改之前（四個系統在同一個 job 依序跑）：快取齊全 10.4 分鐘（`v0.3.6-rc.1`），原生部分沒有快取 16.5 到 19 分鐘。快取一週約 1.5 GB。

## 實測：乾淨的系統

2026-12-15，這台機器上的容器，AppImage 是這個分支的建置。X server（Xvfb）在另一個容器，所以它帶的函式庫不會掩蓋缺少的東西。模型是 OpenAI 的 `ggml-base.bin`，音檔是 whisper.cpp 的 `jfk.wav`。

| 檢查 | Ubuntu 22.04 | Ubuntu 24.04 | Debian 12 | Fedora 45 |
|---|---|---|---|---|
| 空的容器（什麼都沒裝）：`--version` | 過 | 過 | 過 | 過 |
| 只裝 fuse3 的掛載模式 | 過 | 過 | 過 | 過 |
| 視窗、設定頁 | 過 | 過 | 過 | 過 |
| 本機模式（CPU）：快捷鍵 → 錄音 → 轉寫 → 貼上 | 過 | 過 | 過 | 過 |
| API 模式：同上，對本機的 whisper-server | 過 | 過 | 過 | 過 |
| 系統沒有 FFmpeg：用內附的那一份，把一個檔案轉寫到底（#509，2026-12-28 加入） | 過 | 過 | 過 | 過 |
| 自己更新到較新的版本；換回無法啟動的版本（掛載與解開各一次） | 過 | 過 | 過 | 過 |
| 更新途中使用者再點一次：最後只有一個新版在跑 | 過 | 過 | 過 | 過 |
| 原始碼安裝還在啟動時開 AppImage：立刻說明，不等待 | 過 | 過 | 過 | 過 |
| 原始碼安裝的資料（設定、統計、錄音、profile）完全沒有被碰到 | 過 | 過 | 過 | 過 |

這張表由 `packaging/linux/smoke/run.sh` 產生，CI 跑的是同一支（2026-12-16 在 GitHub 上四個都過）。另外手動測過：有 Secret Service（gnome-keyring）時金鑰存取成功；設定視窗的「立即重新啟動」換到新的掛載點、舊的消失。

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

### 啟動時間

同一台電腦、同一個設定（whisper.cpp、沒有模型）、私有的 Xvfb，六次的中位數，檔案已經在快取裡；2026-12-16。時間從按下啟動算到那一行記錄，包括掛載或解開。

| | 系統匣 | 視窗 |
|---|---|---|
| AppImage（FUSE 掛載） | 1.4 s | 2.3 s |
| AppImage（解開過，再次啟動） | 1.4 s | 2.2 s |
| 原始碼安裝 | 0.9 s | 1.6 s |

第一次解開（`--appimage-extract-and-run`）約多 1.5 秒。硬碟上還沒讀過的第一次啟動沒有測。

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
9. **Wayland**：GNOME、KDE、Hyprland 與 sway 已經在虛擬機的真桌面上測過（[上面的表](#wayland-什麼能用什麼不能用)）。還沒測的：真的電腦。
10. **更新**：用兩個真的 release（第一個 `-rc`，頻道 `beta`），放在 `~/Applications`，從「更新」頁更新；用檔案管理員啟動的、用自動啟動項目啟動的、用 AppImageLauncher 整合過的各一次。更新後選單項目還能開。
11. **原始碼安裝正在執行時開 AppImage**：要看到「另一個 WhisperNib 已經在執行」，而不是原始碼安裝的視窗。
