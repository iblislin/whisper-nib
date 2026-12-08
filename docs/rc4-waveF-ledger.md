# rc.4 wave F (i18n): test list and TDD ledger

Scope: `docs/rc4-plan.md` → Wave 4 — F, plus the parent's item list (5 items). English source
strings, a `zh_TW` translation, `misc.ui_language` (auto / zh_TW / en). The list was written
before the first cycle; entries are names, not assertions. Red = the test's first run before
the implementation; green = the module, then the full suite
(`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'`).

## Decisions taken in this wave

- **Mechanism**: `src/whisperwriter/i18n.py` — `translate(context, text, disambiguation, n)` is
  `QCoreApplication.translate`; `QT_TRANSLATE_NOOP(context, text)` marks a text defined before a
  translator exists (module constants, the config models' reasons) and the caller translates it
  where it is shown. pyside6-lupdate finds both by name; measured on PySide6 6.12.1 that it reads
  `translate("ctx", "text")`, `x.translate(...)`, `QT_TRANSLATE_NOOP(...)`, numerus `n`, and that
  it does NOT read an alias (`tr = QCoreApplication.translate; tr('c', 't')` lands in context
  `''`) and takes an f-string's raw text — so no aliases and no f-strings inside a translator;
  placeholders are `str.format` names (`{path}`).
- **Contexts**: one per module (`app_window`, `settings_window`, `semantic_qt`, ...); the config
  models' titles and descriptions one per field, `config:<dotted path>`, tabs `config:tabs`. Those
  live in pydantic `Field(...)`, which lupdate cannot read, so `tools/update_translations.py`
  generates `src/whisperwriter/i18n_config_strings.py` (NOOP marks, never imported) from the models.
- **semantic_qt** stays self-contained: it calls `QCoreApplication.translate('semantic_qt', ...)`
  directly instead of importing `i18n`.
- **Language choice**: the setting when it is `zh_TW` / `en`; under `auto` the FIRST entry of
  `QLocale.system().uiLanguages()`: a Traditional Chinese tag (zh-Hant-*, zh-TW, zh-HK, zh-MO)
  gives zh_TW, anything else (zh-CN, zh-Hans-*, bare zh, en-US, ...) English. Only the first
  entry, so `['en-US', 'zh-Hant-TW']` (English preferred) is English.
- **Plurals**: `translate(ctx, '%n word(s)', '', n)`; zh_TW has one form (「共 %n 個詞」); English
  gets `whisperwriter_en.ts` made with `lupdate -pluralonly` (1 word / 2 words). Without any
  catalogue Qt still substitutes `%n` ("3 word(s)").
- **Applied once at start** (`main.py`, right after the config loads, before any window or
  menu exists); saving the settings already restarts the app, so a change applies then.
- **Field titles are translated too** (the dispatch: titles and descriptions per field), so the
  zh-TW reasons and notices name fields by their zh titles (「使用 API」, 「錄音模式」, 「設定 → 修正視窗」)
  where the rc.3/E wording named the English title; option values stay the stored words.
- **Tests that pin zh-TW wording** run under the zh_TW catalogue (`tests/i18n_support.py`,
  `zh_tw_module(globals())`, installed per module and removed after it), so they keep checking
  what a zh_TW user sees; English-only behaviour is pinned under no catalogue (the default).
- **Out of scan**: `src/whisperwriter/evalset/ui.py` (the Linux-only eval-set labelling tool, run from
  `bin/whisper-evalset`, not in the MSI) stays zh-TW only; allow-listed with its reason.

## Test list

### C — language choice (tests/test_i18n.py LanguageChoice)
- C1 zh-Hant-TW / zh-HK / zh-Hant / zh-TW / zh-MO / zh_TW → zh_TW
- C2 zh-CN / zh-Hans-CN / zh-SG / zh / en-US / ja-JP / [] → en
- C3 only the first preference counts
- C4 the setting overrides the system; unknown / None means auto
- C5 the default reads QLocale.system().uiLanguages() (patched)
- C6 apply() installs the chosen catalogue (ApplyAtStart); the bundle's translations/ is searched
- C7 main installs the language before the window (test_window_lifecycle)

### S — the setting
- S1 `misc.ui_language`: Literal auto / zh_TW / en, default auto, explicit title
  (test_config_models / test_settings_models parity lists: 53 settings + the unknown key)

### A — the catalogue (tests/test_i18n.py A_Catalogue)
- A1 no unfinished / vanished / empty translation in whisperwriter_zh_TW.ts
- A2 English plural forms complete (whisperwriter_en.ts)
- A3 every translation keeps the source's placeholders ({name}, %n)
- A4 the committed .qm equals lrelease of the committed .ts
- A5 src/whisperwriter/i18n_config_strings.py is current with the models
- A6 every config field shown in the window has its own context in the catalogue

### B — no untranslated text (tests/test_i18n_coverage.py)
- B1 no literal / f-string / literal-bound constant reaches a text setter, a widget
  constructor, notify, Modal / Message without translate(); allow-list with reasons, stale
  entries fail; a control on a known call and a planted literal
- B2 no Han literal outside a translator, a docstring or a config Field(title=, description=);
  allow-list (endonyms, a regex class, the OpenCC probe), stale entries fail; control

### D — rendered language (tests/test_i18n.py D_RenderedLanguage)
- D1 the app window under zh_TW: tabs 模型 … 關於 / 診斷, 儲存, 暫停, 正在監聽
- D2 the same under en: Model options … About / Diagnostics, Save, Pause, Listening
- D3 config field titles follow the language
- D4 qtbase_zh_TW.qm loads (Qt's own standard texts)

### E — plurals (tests/test_i18n.py E_Plurals)
- E1 without a catalogue `%n` is still substituted
- E2 English 1 word / 2 words / 0 items
- E3 zh_TW 共 1 個詞 / 共 12 條規則
- E4 a list editor's count label in both languages

### P — packaging
- P1 the spec bundles whisperwriter_*.qm and qtbase_zh_TW.qm into translations/, and i18n
- P2 the workflow compiles the translations after the locked install, before PyInstaller

## Ledger

| # | test(s) | red | green |
|---|---|---|---|
| C1–C5 | LanguageChoice (6) | ImportError: no module i18n | 6 OK |
| S1 | K1/F1/G1/H1 parity tests | 6 failures (54 != 53, missing misc.ui_language) | 159 OK (config + settings modules) |
| A1–A6, D, E, C6 | A_Catalogue, D_RenderedLanguage, E_Plurals, ApplyAtStart | catalogue absent (tool not yet run) | 31 OK with test_i18n_coverage |
| B1/B2 | test_i18n_coverage (8) | 29 setter findings / 1 Han finding (scan too wide: pydantic Field, role args) | 8 OK after narrowing the scan, every finding fixed or allow-listed |
| zh pins | 19 existing modules under zh_tw_module | 73 failures + 16 errors | see full-suite rows below |
| P1/P2 | test_windows_ci (2 new) | 2 failures | 25 OK (with test_licensing) |
| C7 | QuitPolicy.test_the_interface_language_is_installed_before_the_window | — (added with the fix of 3 errors: ConfigManager not initialized under the stubbed launch) | OK |

Full-suite results are in the report (rc4-F-report.md), pasted verbatim.
