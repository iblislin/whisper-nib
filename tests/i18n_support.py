# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Test helper (rc.4 wave F): run a test module with the zh_TW translation installed.

The interface's source strings are English; many tests written before wave F pin the zh-TW
wording a user sees. Such a module calls `zh_tw_module(globals())` once at import: it gets a
setUpModule / tearDownModule pair that installs translations/whisperwriter_zh_TW.qm (the
committed catalogue) for the module's tests only, so the zh-TW assertions keep checking what
a zh_TW user sees -- now through the translation -- and other modules still see English.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
TRANSLATIONS = os.path.join(REPO, 'translations')


def use_language(language):
    """Install `language`'s translators (from the repo's translations/); needs a Q*Application."""
    from PySide6.QtWidgets import QApplication
    from whisperwriter import i18n
    app = QApplication.instance() or QApplication(sys.argv)
    loaded = i18n.install(language, app, [TRANSLATIONS])
    if 'whisperwriter' not in loaded:
        raise RuntimeError(f'translations/whisperwriter_{language}.qm did not load')
    return loaded


def back_to_source():
    from whisperwriter import i18n
    i18n.uninstall()


def zh_tw_module(namespace):
    """Give a test module setUpModule / tearDownModule that run it under zh_TW."""
    previous_setup = namespace.get('setUpModule')
    previous_teardown = namespace.get('tearDownModule')

    def setUpModule():  # noqa: N802
        use_language('zh_TW')
        if previous_setup:
            previous_setup()

    def tearDownModule():  # noqa: N802
        if previous_teardown:
            previous_teardown()
        back_to_source()

    namespace['setUpModule'] = setUpModule
    namespace['tearDownModule'] = tearDownModule
