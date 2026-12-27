# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
i18n (rc.4 wave F): English source strings, a zh_TW translation, the language choice.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_i18n
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so the window would stay alive and each later theme restyle would
    walk it again."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

from whispernib import i18n  # noqa: E402


class LanguageChoice(unittest.TestCase):
    """C: QLocale.system().uiLanguages() decides under `auto`; the setting overrides it."""

    def test_traditional_chinese_tags_pick_zh_tw(self):
        for tags in (['zh-Hant-TW', 'zh-TW', 'zh-Hant', 'zh'], ['zh-HK'], ['zh-Hant'],
                     ['zh-TW'], ['zh-MO'], ['zh_TW']):
            with self.subTest(tags=tags):
                self.assertEqual(i18n.choose_language('auto', tags), 'zh_TW')

    def test_simplified_chinese_and_others_pick_english(self):
        for tags in (['zh-CN'], ['zh-Hans-CN', 'zh-CN'], ['zh-SG'], ['zh'], ['en-US'],
                     ['ja-JP'], ['de-DE', 'zh-TW'], []):
            with self.subTest(tags=tags):
                self.assertEqual(i18n.choose_language('auto', tags), 'en')

    def test_only_the_first_preference_counts(self):
        self.assertEqual(i18n.choose_language('auto', ['en-US', 'zh-Hant-TW']), 'en')
        self.assertEqual(i18n.choose_language('auto', ['zh-Hant-TW', 'en-US']), 'zh_TW')

    def test_the_setting_overrides_the_system(self):
        self.assertEqual(i18n.choose_language('zh_TW', ['en-US']), 'zh_TW')
        self.assertEqual(i18n.choose_language('en', ['zh-Hant-TW']), 'en')

    def test_missing_or_unknown_setting_means_auto(self):
        self.assertEqual(i18n.choose_language(None, ['zh-TW']), 'zh_TW')
        self.assertEqual(i18n.choose_language('fr', ['zh-TW']), 'zh_TW')

    def test_default_reads_qlocale_ui_languages(self):
        from unittest import mock
        fake = mock.Mock()
        fake.uiLanguages.return_value = ['zh-Hant-TW']
        with mock.patch.object(i18n.QLocale, 'system', return_value=fake):
            self.assertEqual(i18n.choose_language('auto'), 'zh_TW')
        fake.uiLanguages.return_value = ['zh-CN']
        with mock.patch.object(i18n.QLocale, 'system', return_value=fake):
            self.assertEqual(i18n.choose_language('auto'), 'en')


TRANSLATIONS = os.path.join(REPO, 'translations')
ZH_TS = os.path.join(TRANSLATIONS, 'whispernib_zh_TW.ts')
EN_TS = os.path.join(TRANSLATIONS, 'whispernib_en.ts')
PLACEHOLDER = re.compile(r'\{[a-z_]+\}|%n|%\d')
FILE_PATTERN = re.compile(r'\(\*[^)]*\)')      # a file filter's pattern group, e.g. (*.yaml *.yml)


def ts_messages(path):
    """[(context, source, [translations], attributes)] of a .ts file."""
    root = ET.parse(path).getroot()
    out = []
    for context in root.iter('context'):
        name = context.find('name').text
        for message in context.iter('message'):
            tr = message.find('translation')
            forms = [f.text or '' for f in tr.findall('numerusform')] if message.get('numerus') \
                else [tr.text or '']
            out.append((name, message.find('source').text, forms, dict(tr.attrib)))
    return out


class A_Catalogue(unittest.TestCase):
    """A: the zh_TW catalogue is complete and consistent, and the .qm is built from it."""

    def test_control_the_catalogue_is_read(self):
        self.assertGreater(len(ts_messages(ZH_TS)), 300)

    def test_no_unfinished_or_empty_translation(self):
        bad = [(c, s) for c, s, forms, attrs in ts_messages(ZH_TS)
               if attrs.get('type') in ('unfinished', 'vanished', 'obsolete')
               or not all(f.strip() for f in forms)]
        self.assertEqual(bad, [])

    def test_english_plural_forms_are_complete(self):
        messages = ts_messages(EN_TS)
        self.assertGreaterEqual(len(messages), 4)     # control
        bad = [(c, s) for c, s, forms, attrs in messages
               if attrs.get('type') == 'unfinished' or len(forms) != 2
               or not all(f.strip() for f in forms)]
        self.assertEqual(bad, [])

    def test_every_translation_keeps_the_placeholders(self):
        # {name} for str.format and %n for plurals: a lost or renamed one breaks the message
        bad = []
        for context, source, forms, _attrs in ts_messages(ZH_TS):
            want = sorted(set(PLACEHOLDER.findall(source)))
            for form in forms:
                if sorted(set(PLACEHOLDER.findall(form))) != want:
                    bad.append((context, source, form))
        self.assertEqual(bad, [])

    def test_a_file_pattern_keeps_its_ascii_parentheses(self):
        # Qt reads a file filter's patterns only between ASCII '(' and ')': a full-width （ ）
        # in a translation hides every pattern from the file dialog (#490, Windows).
        bad, found = [], 0
        for context, source, forms, _attrs in ts_messages(ZH_TS):
            want = FILE_PATTERN.findall(source)
            if not want:
                continue
            found += 1
            for form in forms:
                if FILE_PATTERN.findall(form) != want:
                    bad.append((context, source, form))
        self.assertGreaterEqual(found, 5)     # control: the file filters were found
        self.assertEqual(bad, [])

    def test_the_committed_qm_is_current(self):
        # The .qm is what the app loads; lrelease of the committed .ts must give the same bytes.
        import subprocess
        import tempfile
        for ts in (ZH_TS, EN_TS):
            with tempfile.TemporaryDirectory() as tmp:
                out = os.path.join(tmp, 'out.qm')
                code = ('import sys; from PySide6.scripts.pyside_tool import lrelease; '
                        "sys.argv[0] = 'lrelease'; sys.exit(lrelease())")
                subprocess.run([sys.executable, '-c', code, '-silent', ts, '-qm', out],
                               check=True, capture_output=True)
                with open(out, 'rb') as f:
                    built = f.read()
            with open(os.path.splitext(ts)[0] + '.qm', 'rb') as f:
                self.assertEqual(f.read(), built, ts)

    def test_the_generated_config_strings_are_current(self):
        sys.path.insert(0, os.path.join(REPO, 'tools'))
        import update_translations
        with open(update_translations.CONFIG_STRINGS, encoding='utf-8') as f:
            self.assertEqual(f.read(), update_translations.config_strings(),
                             'run tools/update_translations.py')

    def test_the_two_previous_text_settings_share_one_phrase_and_differ_in_scope(self):
        # #52: model_options.local.condition_on_previous_text (in a take) and
        # recording_options.use_previous_context (continuous mode, previous segment) are one
        # idea at two scopes, so their titles differ only in the parenthesised scope.
        from whispernib import config_models
        paths = (('model_options', 'local', 'condition_on_previous_text'),
                 ('recording_options', 'use_previous_context'))
        catalogue = {(c, s): forms for c, s, forms, _a in ts_messages(ZH_TS)}
        self.assertGreater(len(catalogue), 300)           # control: the catalogue was read
        en_titles, zh_titles = [], []
        for path in paths:
            model, name = config_models.section_of(path)
            title = model.model_fields[name].title
            en_titles.append(title)
            zh_titles.append(catalogue[('config:' + '.'.join(path), title)][0])
        for titles, prefix, scopes in (
                (en_titles, 'Use previous text as context (',
                 ('in a take)', 'previous segment)')),
                (zh_titles, '以前文作為上下文（', ('同一段錄音內）', '連續模式的前一段）'))):
            self.assertEqual(titles[0], prefix + scopes[0])
            self.assertEqual(titles[1], prefix + scopes[1])
            self.assertNotEqual(titles[0], titles[1])

    def test_every_config_field_title_and_description_is_translated(self):
        from whispernib import config_models
        contexts = {c for c, *_ in ts_messages(ZH_TS)}
        shown = [k for k in config_models.setting_paths()
                 if (config_models.field_meta(k).get('in_window') is not False)]
        self.assertGreater(len(shown), 50)    # control
        missing = ['config:' + '.'.join(k) for k in shown
                   if 'config:' + '.'.join(k) not in contexts]
        self.assertEqual(missing, [])


class D_RenderedLanguage(unittest.TestCase):
    """D: a rendered widget shows Chinese under zh_TW and English under en."""

    def tearDown(self):
        i18n.uninstall()

    def build(self, language):
        from i18n_support import use_language
        from test_settings_widgets import patched_config
        from whispernib.ui import app_window as aw
        use_language(language)
        patched_config(self)
        w = aw.AppWindow()
        self.addCleanup(dispose, w)
        return w

    def texts(self, w):
        tabs = [w.tabs.tabText(i) for i in range(w.tabs.count())]
        buttons = {b.objectName(): b.text() for b in w.findChildren(Button) if b.objectName()}
        return tabs, buttons, w.tabs.headers()[0].text()

    def test_zh_tw(self):
        tabs, buttons, state = self.texts(self.build('zh_TW'))
        self.assertEqual(tabs[:7],      # rc.8 item 9, #14, #224
                         ['狀態', '修正', '詞庫', '逐字稿', '診斷', '關於', '模型'])
        self.assertEqual(buttons['settings_ok_button'], '確定')
        self.assertEqual(state, '設定')       # the dividing header over the settings tabs

    def test_en(self):
        tabs, buttons, state = self.texts(self.build('en'))
        self.assertEqual(tabs[:7], ['Status', 'Correction', 'Dictionary', 'Transcripts',
                                    'Diagnostics', 'About', 'Model options'])
        self.assertEqual(buttons['settings_ok_button'], 'OK')
        self.assertEqual(state, 'Settings')

    def test_config_field_titles_follow_the_language(self):
        w = self.build('zh_TW')
        self.assertEqual(w.settings['model_options.use_api'].label, '辨識方式')    # #59
        self.assertEqual(w.settings['misc.ui_language'].label, '介面語言')
        i18n.uninstall()
        w = self.build('en')
        self.assertEqual(w.settings['model_options.use_api'].label, 'Recognition')

    def test_qt_standard_texts_come_from_qtbase(self):
        from i18n_support import use_language
        loaded = use_language('zh_TW')
        self.assertIn('qtbase', loaded)
        self.assertEqual(i18n.translate('QPlatformTheme', 'Cancel'), '取消')

    def test_a_change_of_the_language_leaves_no_translator_behind(self):
        # #317: each one keeps its whole file in memory on Windows
        from i18n_support import use_language
        from PySide6.QtCore import QTranslator
        count = lambda: (APP.sendPostedEvents(None, QEvent.Type.DeferredDelete),
                         len(APP.findChildren(QTranslator)))[1]
        i18n.uninstall()
        before = count()
        for language in ('zh_TW', 'en', 'zh_TW'):
            loaded = use_language(language)
            self.assertEqual(count(), before + len(loaded))
        i18n.uninstall()
        self.assertEqual(count(), before)


class E_Plurals(unittest.TestCase):
    """E: counts use %n plurals: one form in Chinese, singular / plural in English."""

    def tearDown(self):
        i18n.uninstall()

    def test_source_without_a_catalogue_still_counts(self):
        self.assertEqual(i18n.translate('settings_widgets', '%n word(s)', '', 3), '3 word(s)')

    def test_english(self):
        from i18n_support import use_language
        use_language('en')
        self.assertEqual(i18n.translate('settings_widgets', '%n word(s)', '', 1), '1 word')
        self.assertEqual(i18n.translate('settings_widgets', '%n word(s)', '', 2), '2 words')
        self.assertEqual(i18n.translate('widgets', '%n item(s)', '', 0), '0 items')

    def test_zh_tw(self):
        from i18n_support import use_language
        use_language('zh_TW')
        self.assertEqual(i18n.translate('settings_widgets', '%n word(s)', '', 1), '共 1 個詞')
        self.assertEqual(i18n.translate('settings_widgets', '%n rule(s)', '', 12), '共 12 條規則')

    def test_a_list_editor_shows_its_count(self):
        from i18n_support import use_language
        from whispernib.ui.settings_widgets import make_list_editor
        use_language('en')
        editor = make_list_editor('ordered')
        editor.set_text('alpha')
        self.assertEqual(editor.count_label.text(), '1 word')
        editor.set_text('alpha, beta')
        self.assertEqual(editor.count_label.text(), '2 words')
        use_language('zh_TW')
        editor = make_list_editor('replacements')
        editor.set_text('a=>b, c=>d, e=>f')
        self.assertEqual(editor.count_label.text(), '共 3 條規則')


class SentencesOneAfterTheOther(unittest.TestCase):
    def tearDown(self):
        i18n.uninstall()

    def test_english_has_a_blank_between_them(self):
        from i18n_support import use_language
        for language in ('en', None):
            with self.subTest(language=language):
                use_language(language) if language else i18n.uninstall()
                self.assertEqual(i18n.join_sentences(['One.', 'Two…', 'Three?', 'Four.']),
                                 'One. Two… Three? Four.')

    def test_chinese_has_none(self):
        from i18n_support import use_language
        use_language('zh_TW')
        self.assertEqual(i18n.join_sentences(['一。', '二…', '三？', '四！', '五。']), '一。二…三？四！五。')

    def test_a_chinese_heading_does_not_run_into_the_text(self):
        from i18n_support import use_language
        use_language('zh_TW')
        self.assertEqual(i18n.join_sentences(['更新沒有成功', '安裝的版本不變。']), '更新沒有成功 安裝的版本不變。')

    def test_an_empty_part_is_left_out(self):
        self.assertEqual(i18n.join_sentences([None, 'One.', '', 'Two.']), 'One. Two.')
        self.assertEqual(i18n.join_sentences(part for part in ()), '')

    def test_the_notification_about_two_missing_files(self):
        from types import SimpleNamespace
        from unittest import mock
        from i18n_support import use_language
        from whispernib import main
        use_language('zh_TW')
        host = SimpleNamespace(notify=mock.Mock())
        main._notify_missing_files(host, ['server_path', 'vad_model_path'])
        said = host.notify.call_args.args[1]
        self.assertGreater(said.count('。'), 1, 'control: more than one sentence')
        self.assertNotIn('。 ', said)


class ApplyAtStart(unittest.TestCase):
    def tearDown(self):
        i18n.uninstall()

    def test_apply_installs_the_chosen_language(self):
        from unittest import mock
        with mock.patch.object(i18n, 'translations_dirs', return_value=[TRANSLATIONS]):
            self.assertEqual(i18n.apply('zh_TW'), 'zh_TW')
            self.assertEqual(i18n.translate('main', 'Settings'), '設定')
            self.assertEqual(i18n.apply('en'), 'en')
            self.assertEqual(i18n.translate('main', 'Settings'), 'Settings')

    def test_the_bundle_translations_folder_is_searched(self):
        self.assertEqual(i18n.translations_dirs(), [TRANSLATIONS])


if __name__ == '__main__':
    unittest.main()
