# WhisperWriter logo

A microphone whose stand ends in a pen nib, white line art on Fomantic UI's PRIMARY blue
(`#2185D0`) rounded square. © 2026 Iblis Lin, Apache-2.0 (see `LICENSE`). **This logo
replaces upstream WhisperWriter's** (savbell/whisper-writer), whose `ww-logo.png` /
`ww-logo.ico` it overwrites under the same file names.

| file | what | edit? |
|---|---|---|
| `logo.svg` | large artwork, Phosphor-Thin strokes (8 on a 256 grid), for 48 px and up | **source** |
| `logo-small.svg` | simplified artwork for 16-32 px: strokes 24, solid nib, no breather hole or slit | **source** |
| `../ww-logo.png` | 256 px, from `logo.svg` (window icon; tray icon while idle) | generated |
| `../ww-logo.ico` | 16, 20, 24, 32 px from `logo-small.svg`; 48, 64, 128, 256 px from `logo.svg` (executable and MSI icon) | generated |

Both SVGs are paths only (no text, no fonts), so they render the same everywhere.

`logo.svg` is also read **at run time**: the recording indicator's Transcribing badge shows its
glyph without the blue square, engraved into the grey label (`src/icons.py`
`engraved_logo_pixmap`, which drops the path with `id="background"` and crops the view to the
bounds of the group with `id="glyph"`, so keep both ids).

After editing either one, regenerate:

```sh
python assets/logo/make_logo.py --sheet /some/dir   # needs rsvg-convert and magick
```

`--sheet` also writes `logo-ico-sheet.png`: every ICO entry at 100 % and as a 150 % display
shows it, on light and dark backgrounds, for review. `tests/test_assets.py` checks the
generated files against the sources (sizes, and which artwork each ICO entry came from).
