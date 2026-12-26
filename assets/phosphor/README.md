# Phosphor Icons

Every SVG here comes unmodified from
[`@phosphor-icons/core`](https://github.com/phosphor-icons/core) 2.1.1 (MIT, see `LICENSE`):
`<name>.svg` from its `assets/regular/`, `<name>-thin.svg` from its `assets/thin/`.

Weight rule (`.claude/rules/ui-design.md`): **Thin at 24 physical px and above, Regular
below, never Fill.** Thin strokes are 8/256 of the icon, so at 16 px they fall to 0.5 px and
render as faint grey. `src/whisperwriter/icons.py` (`icon(name, logical_px, color=None)`) picks the weight
from logical size x devicePixelRatio and renders the SVG at that ratio; new code should use it.

| icon | used by |
|---|---|
| `microphone` | tray icon while recording, status window |
| `pencil-simple` | tray icon while transcribing, status window; correction popup list: edited (blue) |
| `record` | recording indicator: Recording (white, pulsing) |
| `snowflake` | recording indicator, 20 to 30 December: Recording, in half of the takes, in place of `record` (#82) |
| `warning-circle` | recording indicator: Error |
| `play` | correction popup: play button |
| `pause` | correction popup: pause button |
| `arrow-up` | correction popup: shortcut table keycap |
| `arrow-down` | correction popup: shortcut table keycap |
| `check` | correction popup: 標註 button |
| `arrows-clockwise` | recording indicator notice: a correction replaced the last paste |
| `copy` | recording indicator notice: a correction was pasted as a new dictation |
| `check-circle` | correction popup list: accepted (green) |
| `x-circle` | correction popup list: excluded (red) |
| `question` | correction popup list: weak label (grey) |
| `x` | close button of a frameless window (status window; `src/whisperwriter/ui/window_base.py`) |
| `gear-six` | tray menu: 設定 (opens the window) |
| `folder-open` | tray menu: 開啟記錄資料夾; 逐字稿 page: the icon-only button joined to 「匯出字幕」 that opens the export folder (#122) |
| `download-simple` | tray menu: 下載並更新 (shown once an update is found) |
| `power` | tray menu: 結束 |
| `pencil-simple` / `arrows-clockwise` (again) | tray menu: 修正最近的口述 / 檢查更新 |
| `cpu` | main window tab column: 模型 |
| `microphone` (again) | main window tab column: 錄音 |
| `magic-wand` | main window tab column: 後處理 |
| `pencil-simple` (again) | main window tab column: 修正視窗 (and, from rc.5 item 5, the 修正 page) |
| `dots-three-circle` | main window tab column: 其他 |
| `arrows-clockwise` (again) | main window tab column: 更新 |
| `info` | main window tab column: 關於 |
| `stethoscope` | main window tab column: 診斷 |
| `arrow-square-out` | 修正 page: the 「以浮動視窗開啟」 button (rc.6 item 18d) |
| `gauge` | main window tab column: 狀態 (rc.5 item 21) |
| `subtitles` | tray menu: 逐字稿; main window tab column: 逐字稿 (#14) |
| `eye` | settings: the 「預覽」 button beside the status window position (0.2.1 #34) |
| `microphone` (again) | settings: the label before the sound-device dropdown (0.2.1 #33) |
| `file-arrow-up` | 逐字稿 page: the drop zone's large icon (#98) |
| `tray-arrow-up` | Settings > 其他: the 「匯出」 button of the 「設定檔」 field (#237) |
| `tray-arrow-down` | Settings > 其他: the 「匯入」 button of the 「設定檔」 field (#237) |
| `plus` | 逐字稿 page: the 「加入檔案」 button of the add / delete group (#103) |
| `trash` | 逐字稿 page: the red 「刪除」 button of the add / delete group (#103) |
| `pencil-simple` (again) | 修正 page toolbar: the 修正過 stat's icon, the list's edit icon in the same blue (#105) |
| `check-circle` (again) | 修正 page toolbar: the 完全正確 stat's icon, the list's accept icon in the same green (#105) |
| `tag` | 修正 page toolbar: the 已標註 stat's icon, neutral grey (#105; `check` is the 標註 button and `check-circle` is 完全正確, so neither reads as "labelled") |
| `clock` | 修正 page toolbar: the 錄音總長 stat's icon, neutral grey (#105) |
| `microphone-slash` | correction view: a record's right-click menu 「這段沒有說話」, and the list's status of such a record (blue) (#186) |
| `arrow-counter-clockwise` | correction view: a record's right-click menu, the undo entries 「取消「這段沒有說話」」 and 「用於訓練」 (#186) |
| `x-circle` (again) | correction view: a record's right-click menu 「不要用於訓練」 (#186) |
| `trash` (again) | correction view: a record's right-click menu 「刪除這筆的聲音與文字」 (#186) |
| `book-open-text` | main window tab column: 詞庫 (#224) |
| `magnifying-glass` | 詞庫 page: the label before the search box (#224) |
| `prohibit` | 詞庫 page: the 「封鎖」 button (#224) |
| `plus` / `check` / `trash` / `arrow-counter-clockwise` (again) | 詞庫 page: 「加入」 and each suggested hotword / 「解除封鎖」 / 「移除」 / 「復原」 (#224) |
| `stop` | evaluation tool: 「停止」 while it records; 「錄音」 has `record`, 「播放」 / 「重播」 `play` (#450) |
| `x` (again) | model list: cancel a download that runs or waits (#450) |
| `check` (again) | model list: use this model (#450) |

(The indicator's Transcribing icon is the app logo's glyph from `assets/logo/logo.svg`,
engraved into the label by `icons.engraved_logo_pixmap`, not a Phosphor icon.)

## Rendered PNGs

`../microphone.png` and `../pencil.png` were the tray icon's pictures; since #77 the tray draws its
own (`src/whisperwriter/tray_icon.py`) and nothing loads these two files any more (they are still
bundled and pinned by `tests/test_assets.py`; removing them is a separate clean-up). They were
loaded by file name at 16-32 logical px, so they are rendered from the **Regular** SVG at 32 px, with `@2x` files
at 64 px that Qt picks automatically on a 2x screen:

```sh
rsvg-convert -w 32 -h 32 assets/phosphor/microphone.svg    -o assets/microphone.png
rsvg-convert -w 64 -h 64 assets/phosphor/microphone.svg    -o assets/microphone@2x.png
rsvg-convert -w 32 -h 32 assets/phosphor/pencil-simple.svg -o assets/pencil.png
rsvg-convert -w 64 -h 64 assets/phosphor/pencil-simple.svg -o assets/pencil@2x.png
```

Up to 0.2.0-rc.3 these two PNGs were 512 px renders of the Fill weight
(`microphone-fill.svg`, `pencil-simple-fill.svg`, since removed). Those in turn replaced
upstream icons whose source and licence were never recorded.

## Adding an icon

Copy both weights from the 2.1.1 package unmodified, e.g.

```sh
cp package/assets/regular/plus.svg   assets/phosphor/plus.svg
cp package/assets/thin/plus-thin.svg assets/phosphor/plus-thin.svg
```

and add a row to the table above. `tests/test_assets.py` checks that both weights exist for
every icon listed here.
