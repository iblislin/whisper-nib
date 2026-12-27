# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The user interface's language (rc.4 wave F).

Source strings are English; `translations/whispernib_zh_TW.ts` carries the zh_TW
translation (maintained with pyside6-lupdate, compiled to .qm by pyside6-lrelease, both
through tools/update_translations.py). Every user-visible string goes through `translate()`
(or `QT_TRANSLATE_NOOP()` where it is defined before a translator can exist, translated where
it is shown); lupdate finds both by name, so the context and the text must be literals.

The language: the `misc.ui_language` setting (auto / zh_TW / en); under `auto` the first of
QLocale.system().uiLanguages() decides -- any Traditional Chinese tag (zh-Hant-*, zh-TW, zh-HK,
zh-MO) gives zh_TW, anything else (Simplified Chinese included) English. Python's `locale`
module is not consulted: Qt's list is what Windows' display-language setting produces.
"""
import os

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

# The rule itself lives where the second launch's early notification can reach it without Qt (#138).
from whispernib.language_tags import is_traditional_chinese  # noqa: F401 -- re-exported

LANGUAGES = ('zh_TW', 'en')
CATALOG = 'whispernib'


def translate(context, text, disambiguation=None, n=-1):
    """QCoreApplication.translate: `text` in the installed language (itself when none is)."""
    return QCoreApplication.translate(context, text, disambiguation, n)


def QT_TRANSLATE_NOOP(context, text):  # noqa: N802 -- the name lupdate looks for
    """Mark `text` for lupdate without translating it now (translate it where it is shown)."""
    return text


def choose_language(setting, ui_languages=None):
    """'zh_TW' or 'en': the setting when it names one, else the system's first UI language."""
    if setting in LANGUAGES:
        return setting
    if ui_languages is None:
        ui_languages = QLocale.system().uiLanguages()
    ui_languages = list(ui_languages)
    if ui_languages and is_traditional_chinese(ui_languages[0]):
        return 'zh_TW'
    return 'en'


def translations_dirs():
    """Where our .qm files (and the bundled qtbase_*.qm) are: <bundle>/translations."""
    from whispernib import app_paths
    return [os.path.join(app_paths.bundle_dir(), 'translations')]


_installed = []
_catalogues = {}
_language = None


def current_language():
    """The language install() put in ('zh_TW' / 'en'), or None (English source texts)."""
    return _language


def join_sentences(parts):
    """Translated sentences one after the other, as the installed language writes them: a blank between
    two of them, but none after the end of a Chinese one. A Chinese part that has no such end (a
    heading) keeps the blank, or the two would run together. An empty part is left out."""
    joined = ''
    for part in filter(None, parts):
        close = not joined or (_language == 'zh_TW' and joined.endswith(('。', '！', '？', '…')))
        joined += part if close else ' ' + part
    return joined


def translate_in(language, context, text, directories=None):
    """`text` in `language` ('zh_TW' / 'en'), whichever language is installed now.

    For a decision that must hold in every language (does a row of labels fit?): the
    catalogue is read on its own, never installed. A text the catalogue lacks, and every text
    of a language without one, is returned as it is (English source)."""
    key = (language, tuple(directories or ()))
    translator = _catalogues.get(key)
    if translator is None:
        translator = QTranslator()
        locale = QLocale(language)
        for directory in list(directories or translations_dirs()):
            if translator.load(locale, CATALOG, '_', directory):
                break
        _catalogues[key] = translator
    return translator.translate(context, text) or text


def install(language, app=None, directories=None):
    """Install the translators for `language` ('zh_TW' / 'en') on the application.

    Ours (whispernib_<lang>.qm: the translation, or for English only the plural forms) and
    Qt's own qtbase_<lang>.qm for the standard texts of Qt's widgets (from our translations
    folder, which the MSI ships, else Qt's). Replaces whatever an earlier call installed.
    Returns the names of the catalogues that loaded.
    """
    global _language
    app = app or QCoreApplication.instance()
    uninstall(app)
    _language = language
    directories = list(directories or translations_dirs())
    locale = QLocale(language)
    loaded = []
    qt_dirs = directories + [QLibraryInfo.path(QLibraryInfo.TranslationsPath)]
    for catalog, dirs in ((CATALOG, directories), ('qtbase', qt_dirs)):
        for directory in dirs:
            translator = QTranslator(app)
            if translator.load(locale, catalog, '_', directory):
                app.installTranslator(translator)
                _installed.append(translator)
                loaded.append(catalog)
                break
            translator.deleteLater()        # nothing to read here; the application would keep it
    return loaded


def uninstall(app=None):
    """Remove every translator install() put in (back to the English source strings)."""
    global _language
    _language = None
    app = app or QCoreApplication.instance()
    while _installed:
        translator = _installed.pop()
        if app is not None:
            app.removeTranslator(translator)
        # The application is its parent and would keep it, with the whole file (on Windows Qt reads
        # it into memory: 360 KB for each change to Chinese, #317).
        translator.deleteLater()


def apply(setting, app=None):
    """Pick the language for the `ui_language` setting and install it; returns the language."""
    language = choose_language(setting)
    install(language, app)
    return language
