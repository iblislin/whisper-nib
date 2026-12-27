<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Linux：AppImage

安裝步驟在 [README](../README.md#linux)。這一頁是細節。

AppImage 是一個可以直接執行的檔案。它不必安裝，也不需要 root 權限。

## 需要什麼

- x86_64 的電腦。
- Ubuntu 22.04、Debian 12、Fedora 或更新的版本。其他系統要有 glibc 2.35 以上。
- 建議：有 Vulkan 驅動的顯示卡。沒有就用處理器，比較慢。

系統沒有 FUSE 時，用這個指令開啟：

```sh
./WhisperNib-<版本>-x86_64.AppImage --appimage-extract-and-run
```

要核對下載的檔案：

1. 從[最新版本的下載頁](https://github.com/iblislin/whisper-nib/releases/latest)取得 `SHA256SUMS-linux.txt`。
2. 把它放在 AppImage 的旁邊。
3. 執行 `sha256sum -c SHA256SUMS-linux.txt`。

想在終端機設成可執行，用 `chmod +x WhisperNib-*.AppImage`。
只用 API 模式的話，不需要下載模型。

## X11 和 Wayland

Linux 桌面有兩種工作階段：X11 和 Wayland。它決定程式能不能收到快捷鍵，能不能貼上文字。

- **X11**：沒有限制，不必設定。
- **Wayland**：看你的桌面，見下面各節。

桌面有提供 X11 的話，請在登入畫面選它。Ubuntu 22.04 與 24.04 的名稱是「Ubuntu on Xorg」。

### KDE Plasma

用預設的快捷鍵，在每個程式裡都能口述。第一次貼上文字時，KDE 會詢問：

1. 勾選「總是允許宣稱是 xdotool 的應用程式」。
2. 按「允許」。

之後不會再問。貼上之後，你原本複製的內容會放回剪貼簿。

### GNOME 48 以上

到「設定 › 錄音 › Wayland」設定一次。先設定錄音快捷鍵：

1. 在「錄音快捷鍵」旁邊按「設定」。
2. 在「新增鍵盤快捷鍵」視窗按「加入」。

再設定貼上：

1. 在「貼到其他程式」旁邊按「設定」。
2. 在「遠端桌面」視窗打開「允許遠端互動」。
3. 保留「記住此選擇」的勾選，再按「分享」。

設定好之前有兩個限制：

- 只有使用 X11 的程式在最前面時，才收得到快捷鍵。
- 文字不會自動貼上。它留在剪貼簿，請自己按 Ctrl+V。

GNOME 不會回報放開單獨的右 Ctrl。錄音模式選「按住錄音」時，請按一下開始，再按一下結束。

### Sway 與 Hyprland

貼上不必設定，也不會詢問。快捷鍵要在桌面的設定檔加一行：

1. 打開「設定 › 錄音 › Wayland」。
2. 用 Hyprland 的話，先按「設定」。
3. 把畫面上的那一行加進桌面的設定檔。

### 其他桌面

其他桌面沒有測過。快捷鍵沒有作用時，可以在桌面的設定把這個指令綁到一個鍵上：

```sh
/home/you/Applications/WhisperNib-版本-x86_64.AppImage --record toggle
```

- 請換成你的 AppImage 的完整路徑。只寫檔名沒有作用。
- 「設定 › 錄音 › Wayland」有時會直接寫出這一行。按旁邊的「複製」就好。
- 從程式裡更新後，檔名不變，指令不用改。

每執行一次，就開始或結束錄音，見[詳細說明](linux-appimage.md#把錄音綁在桌面自己的快捷鍵上)。

### 不能用的鍵

GNOME 與 KDE 不能用 F13，許多腳踏板送出的就是這個鍵。請改用 F14 到 F18。

各桌面的實測結果，見 [`linux-appimage.md`](linux-appimage.md#wayland-什麼能用什麼不能用)。

## 資料放在哪裡

設定、模型、錄音與記錄都在 `~/.config/WhisperNib-AppImage`。
它和從原始碼安裝的版本分開，不會動到那邊的設定與錄音。
兩種版本不能同時執行，因為它們會搶同一個快捷鍵。

## 移除

1. 刪除 AppImage 檔案。
2. 刪除 `~/.config/WhisperNib-AppImage`。
3. 在 Wayland 設定過錄音快捷鍵的話，再刪除 `~/.local/share/applications/io.github.iblislin.whispernib.desktop`。

## 想用 NVIDIA 的 CUDA

AppImage 在 NVIDIA 顯示卡上用 Vulkan，不需要 CUDA。
一定要用 CUDA 的話，自己建 whisper.cpp 的 CUDA 版，再[從原始碼安裝](dev-setup.md)。
