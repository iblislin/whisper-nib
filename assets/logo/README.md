# WhisperNib logo

A microphone whose stand ends in a pen nib, **carved into a pale blue (`#DFF0FF`) rounded
square and lit from above** (rc.5 "C2-high", chosen 2026-12-06, issue #3). © 2026 Iblis Lin,
Apache-2.0 (see `LICENSE`). **This logo replaces upstream WhisperWriter's**
(savbell/whisper-writer). Upstream's logo files used the old `ww-` prefix; this repository's
are `whispernib-logo.png` and `whispernib-logo.ico` (renamed on 2026-12-09).

| file | what | edit? |
|---|---|---|
| `logo.svg` | large artwork, Phosphor-Thin strokes (8 on a 256 grid), for 24 px and up; the FLAT view (glyph in the floor colour `#4A8CC8`) | **source** |
| `logo-small.svg` | simplified artwork for 16 and 20 px: strokes 24, solid nib, no breather hole or slit; flat | **source** |
| `make_logo.py` | enlarges the glyph 1.10, applies the engraving, writes the three files below | script |
| `../whispernib-logo.png` | 256 px, engraved, from `logo.svg` (window icon) | generated |
| `../whispernib-logo.ico` | 16 and 20 px flat from `logo-small.svg`; 24, 32, 48, 64, 128, 256 px engraved from `logo.svg` (executable and MSI icon; tray icon while idle) | generated |
| `whispernib-logo-large.png` | 512 px, the soft engraving, from `logo.svg` (the picture of the two READMEs; here and not in `assets/`, whose PNGs are all packaged with the app) | generated |

Both SVGs are paths only (no text, no fonts), so they render the same everywhere.

## The engraving

With M the glyph's alpha mask and S the same mask shifted **down** by d = half the stroke
(d = size / 64 px for the Thin stroke), composited at 4x the icon size and downscaled with a
smooth transform:

| layer | shape | colour |
|---|---|---|
| surface | the rounded square | `#DFF0FF` |
| highlight (drawn first) | S | `#FFFFFF` |
| floor | M | `#4A8CC8` |
| inner shadow | M and not S | `#24598C` |

So a horizontal stroke reads, top to bottom, shadow (its upper half), floor (its lower half)
and a white rim below. Vertical stems get no upper-wall shadow except at their caps, because
the offset runs along them. 16 and 20 px entries are flat floor colour on the surface (the
Thin groove would not show, and `logo-small.svg` has the heavier strokes). The weights follow
the house rule: Thin at 24 px and up, Regular-or-heavier below.

### The soft engraving of the large picture (#273)

Large, the hard edges between wall and floor and between rim and surface look cut out. There both
keep their full strength for d / 2 and then fade in a straight line over d: the mean of the
engraving above over shifts from 0.5 d to 1.5 d (`make_logo.soft_image`). The light may come from
another side, in degrees from straight above, positive from the left; the shift then goes that way:

```sh
python assets/logo/make_logo.py --large /some/file.png --light 30
```

`logo.svg` is also read **at run time**: the recording indicator's Transcribing badge shows its
glyph without the square, engraved into the grey label (`src/whisperwriter/icons.py`
`engraved_logo_pixmap`, which drops the path with `id="background"` and crops the view to the
bounds of the group with `id="glyph"`, so keep both ids). The badge uses the glyph at its own
size (not the 1.10 enlargement) and its own two-pass engraving, in the label's greys.

The status page logo's easter egg (#75) spins the pen nib: `logo.svg` holds the nib, its
breather hole and slit in a group with `id="nib"` (no attributes, so it draws exactly as the bare
paths did; keep the id). `icons._logo_split` cuts the glyph into the microphone and that group at
run time, takes the rotation centre from QtSvg's `boundsOnElement("nib")` (centre of the group's
bounding box, then the 1.10 enlargement applied), and paints the nib under a `QTransform` that
turns it about the VERTICAL axis through that centre (the microphone stands upright, so its Z
axis is the screen's up-down line; the nib narrows to edge-on and widens again, mirrored from
behind), in perspective: `icons.LOGO_SPIN_PERSPECTIVE` = 1024 grid units of eye distance (4 logo
widths, Qt's own default for a 256 px picture), scaled with the logo so every size and screen
ratio looks the same.
Nested groups: both `make_logo.py` and `icons.py` find the glyph group's closing tag by nesting,
not by the first `</g>`.

After editing either SVG, or the colours in `make_logo.py`, regenerate:

```sh
~/venv/whisper-nib-314/bin/python assets/logo/make_logo.py --sheet /some/dir   # needs PySide6 and magick
```

`--sheet` also writes `logo-ico-sheet.png`: every ICO entry at 100 % and as a 150 % display
shows it, on light and dark backgrounds, for review. The script first measures that the
shifted mask sits exactly d lower (a control; it fails otherwise).
`tests/test_assets.py` checks the generated files against the sources and the C2-high colours
and geometry.
