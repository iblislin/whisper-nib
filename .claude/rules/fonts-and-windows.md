---
paths:
  - "assets/fonts/**"
  - "src/whispernib/font_check.py"
  - "src/whispernib/selftest.py"
  - "src/whispernib/ui/**/*.py"
  - "packaging/windows/ci.py"
  - "pyproject.toml"
---

# Fonts, and what only the real Windows shows (maintainer, 2026-12-27)

0.5.0-rc.1 ended on Windows at the first tick on 「逐字稿」 (#483). fomantic-qt drew the check with a WOFF
file. Qt loads only TrueType and OpenType as application fonts; on Linux WOFF loads all the same, on Windows
it does not. It was the second time: fomantic-qt 0.3.0 had WOFF2 files.

No test saw it. The tests on Windows ran with `offscreen`, which has another font engine, and the self-test of
the frozen program never painted a ticked box.

1. **A font file of ours is TrueType or OpenType**, never WOFF or WOFF2.
2. **A widget of the library that the program uses for the first time is painted on the real platform of
   Windows before a release**, in each of its states. Its place is `font_check.py`, which the self-test of the
   frozen program starts with `QT_QPA_PLATFORM=windows`. The tests with `offscreen` do not count for this.
3. **A new check has to be red once** with the fault that it is for, here with fomantic-qt 0.25.0.
4. **"The program did not end" is no proof.** On one Windows it ended, on another only the box was missing.
   Look at what was painted and at the log.
5. **The list of what to try on a real Windows names each page and each kind of control that is new**, also
   the small ones. A tick was not on the list of rc.1; the maintainer found it by accident.

The library has its own rule: `.claude/rules/fonts-and-windows.md` in fomantic-qt.
