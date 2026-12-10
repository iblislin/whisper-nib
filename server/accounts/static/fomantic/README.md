# Vendored Fomantic-UI 2.9.4

The account service's web pages follow Fomantic-UI 2.9.4, the same pinned version the desktop
app's `fomantic-qt` ports (decided 2026-12-10, `.claude/rules/ui-design.md`, "Web pages").
This folder is served by the service itself at `/static/fomantic/`; nothing is fetched from a
CDN or from Google Fonts.

| File | What it is |
|---|---|
| `fomantic.css` | the minified `reset`, `site`, `container`, `header`, `segment`, `button`, `input`, `form`, `table`, `label`, `message` and `menu` components of the npm package `fomantic-ui` 2.9.4, concatenated in that order (each keeps its own MIT licence comment) |
| `fonts/LatoLatin-*.woff2` | the four Latin faces of Lato that `site.css` names (regular, bold, italic, bold italic) |
| `LICENSE-Fomantic-UI.md` | Fomantic-UI's MIT licence |
| `LICENSE-Lato-OFL.txt` | Lato's SIL Open Font License 1.1 and copyright notice |

No Fomantic JavaScript is shipped: the pages work without JavaScript and the Content Security
Policy allows none.

It is generated, not edited. From the repository root, with the unpacked package at `PACKAGE`:

    python tools/vendor_fomantic_css.py PACKAGE

The script keeps only the four Latin-subset Lato `@font-face` rules (woff2 only, `url()` rewritten
to `fonts/…`), drops the full-family faces and the woff fallbacks, and refuses to write a result
that has an `@import`, an absolute URL outside a comment, or a `url()` that is not one of the
shipped fonts. `tests/test_accounts.py` (`VendoredCssTest`) checks the same on the committed file.
