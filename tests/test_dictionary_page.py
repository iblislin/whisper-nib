# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: the 「詞庫」 page (whisperwriter.ui.dictionary_page): what the table shows, that every button
does something or says what is missing, that a change can be undone, that a suggested hotword goes into
the settings form only by a click, and that the page fits the narrowest window in both languages.

Every word is synthetic.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_dictionary_page
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import json
import tempfile
import threading
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_app_window import build  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import personal_dictionary as pd  # noqa: E402
from whisperwriter import i18n, prompt_budget  # noqa: E402
from whisperwriter.ui import dictionary_page as dp  # noqa: E402

TRANSLATIONS = [os.path.join(REPO, 'translations')]


class FakeTokenizer:
    """One token per character."""

    def encode(self, text, add_special_tokens):
        return types.SimpleNamespace(ids=text[1:])


class FakeHotwords:
    def __init__(self, words=()):
        self.now, self.sent, self.opened = list(words), True, 0

    def words(self):
        return tuple(self.now)

    def context(self):
        return {'sent': self.sent, 'model_dir': None, 'model_name': None}

    def accept(self, word):
        self.now.append(word)

    def open(self):
        self.opened += 1


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.hotwords = FakeHotwords(['Kafka'])
        self.dictionary = pd.PersonalDictionary(
            os.path.join(self.root, 'personal-dictionary.json'), lambda: self.root,
            vocabulary=lambda: ['Kafka'])
        patch = mock.patch.object(prompt_budget, 'tokenizer_for', return_value=FakeTokenizer())
        self.tokenizer_for = patch.start()
        self.addCleanup(patch.stop)

    def corrections(self, *pairs, times=1):
        with open(os.path.join(self.root, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            for n, (draft, text) in enumerate(pairs * times):
                f.write(json.dumps({'wav': f'{n}.wav', 'action': 'edit', 'draft': draft,
                                    'corrected': text, 'ts': '2026-12-01T12:00:00+00:00'}) + '\n')

    def page(self):
        page = dp.DictionaryPage(self.dictionary, self.hotwords)
        self.addCleanup(self.drop, page)
        page.resize(900, 700)
        page.show()
        self.answered(page)
        return page

    @staticmethod
    def drop(page):
        page._executor.shutdown(wait=True)
        page.close()
        page.deleteLater()
        APP.processEvents()

    def answered(self, page):
        assert_within(self, lambda: page.answer is not None and page.answer.number == page._asked,
                      'the answer to the newest request')

    def words(self, page):
        """The words of the table, in its order."""
        return [page.table.cell(row, 0) for row in range(page.table.row_count())]

    def assertWords(self, page, *words):
        """These words and no others, in any order."""
        self.assertEqual(sorted(self.words(page)), sorted(words))

    def said(self, page):
        return page.message.text()

    def choose(self, page, word):
        row = self.words(page).index(word)
        QTest.mouseClick(page.table, Qt.LeftButton,
                         pos=page.table.cell_rect(row, 0).center().toPoint())
        self.assertEqual(page.chosen().text, word)

    def click(self, page, button):
        button.click()
        self.answered(page)


class TheTable(Case):
    def test_a_row_says_the_word_where_it_comes_from_and_its_use(self):
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        page = self.page()
        self.assertEqual([[page.table.cell(row, c) for c in range(4)] for row in range(2)],
                         [['Claude', '修正（2）', '2', '2026-12-01'],
                          ['Kafka', '自訂詞彙', '0', '']])
        self.assertEqual([b.text() for b in page.view.buttons], ['使用中（2）', '已封鎖（0）'])

    def test_an_empty_dictionary_says_how_words_get_here(self):
        self.dictionary._vocabulary = tuple
        page = self.page()
        self.assertTrue(page.table.isHidden())
        self.assertFalse(page.empty.isHidden())
        self.assertIn('還沒有詞', page.empty.text())

    def test_the_search_ignores_capitals_and_says_when_nothing_matches(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        page.search.setText('KAF')
        self.assertEqual(self.words(page), ['Kafka'])
        page.search.setText('zzz')
        self.assertTrue(page.table.isHidden())
        self.assertEqual(page.empty.text(), '沒有符合「zzz」的詞。')
        page.search.setText('')
        self.assertWords(page, 'Claude', 'Kafka')
        self.assertTrue(page.empty.isHidden())

    def test_a_long_dictionary_shows_more_on_demand(self):
        for n in range(dp.ROWS * 2 + 5):
            self.dictionary.add(f'Word{n}')
        page = self.page()
        seen = []
        while not page.more_button.isHidden():
            seen.append((len(self.words(page)), page.more_button.text()))
            page.more_button.click()
        self.assertEqual(seen, [(20, '顯示更多（還有 26 個）'), (40, '顯示更多（還有 6 個）')])
        self.assertEqual(len(self.words(page)), 46)

    def test_a_wide_word_is_cut_and_whole_in_its_tooltip(self):
        long = 'a-very-long-product-name-that-goes-on'
        self.dictionary.add(long)
        page = self.page()
        row = next(r for r, w in enumerate(self.words(page)) if w.startswith('a-very'))
        self.assertTrue(self.words(page)[row].endswith('…'))
        self.assertEqual(page.table.tooltip(row, 0), long)

    def test_the_chosen_word_stays_chosen_when_the_table_changes(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.choose(page, 'Kafka')
        page.new_word.setText('Aaa')
        self.click(page, page.add_button)
        self.assertEqual(page.chosen().text, 'Kafka')
        self.assertEqual(page.table.active_row(), self.words(page).index('Kafka'))
        page.search.setText('Aaa')
        self.assertIsNone(page.chosen())

    def test_a_visit_that_brings_nothing_new_does_not_lay_the_table_out(self):
        page = self.page()
        with mock.patch.object(page.table, 'set_rows') as set_rows:
            page.refresh()
            self.answered(page)
            set_rows.assert_not_called()
            page.new_word.setText('Aaa')        # the control: a change does
            self.click(page, page.add_button)
            set_rows.assert_called_once()


class ChangesByHand(Case):
    def test_add(self):
        page = self.page()
        page.new_word.setText('  Nginx   Plus ')
        QTest.keyClick(page.new_word.field, Qt.Key_Return)
        self.answered(page)
        self.assertIn('Nginx Plus', self.words(page))
        self.assertEqual(self.said(page), '已加入「Nginx Plus」。')
        self.assertEqual(page.new_word.text(), '')

    def test_add_says_what_is_missing_or_why_not(self):
        self.dictionary.block('Redis')
        page = self.page()
        asked = page._asked
        for typed, said in (('', '請先輸入'), ('Kafka', '已經在詞庫裡'), ('redis', '已被封鎖')):
            page.new_word.setText(typed)
            page.add_button.click()
            self.assertIn(said, self.said(page))
            self.assertFalse(page.message.isHidden())
        self.assertEqual(page._asked, asked)
        page.new_word.setText('KAFKA')          # another spelling is a change
        self.click(page, page.add_button)
        self.assertEqual(self.words(page), ['KAFKA'])

    def test_the_buttons_are_never_grey_and_ask_for_a_word(self):
        page = self.page()
        for button in (page.block_button, page.remove_button):
            self.assertTrue(button.isEnabled())
            page.message.hide()
            button.click()
            self.assertEqual(self.said(page), '請先在表格裡選一個詞。')
            self.assertFalse(page.message.isHidden())
            self.assertTrue(page.undo_button.isHidden())

    def test_block_undo_and_unblock(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.choose(page, 'Claude')
        self.click(page, page.block_button)
        self.assertEqual(self.words(page), ['Kafka'])
        self.assertEqual(page.view.buttons[1].text(), '已封鎖（1）')
        self.assertFalse(page.undo_button.isHidden())
        self.click(page, page.undo_button)
        self.assertWords(page, 'Claude', 'Kafka')
        self.assertEqual(self.dictionary.hands.read(), ())
        self.assertTrue(page.message.isHidden())

        self.choose(page, 'Claude')
        self.click(page, page.block_button)
        page.view.buttons[1].click()
        self.assertEqual(self.words(page), ['Claude'])
        self.assertTrue(page.block_button.isHidden() and page.remove_button.isHidden())
        self.choose(page, 'Claude')
        self.click(page, page.unblock_button)
        self.assertEqual(page.empty.text(), '沒有封鎖任何詞。')
        page.view.buttons[0].click()
        self.assertWords(page, 'Claude', 'Kafka')
        self.assertTrue(page.unblock_button.isHidden())

    def test_remove_and_undo(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.choose(page, 'Claude')
        self.click(page, page.remove_button)
        self.assertEqual(self.words(page), ['Kafka'])
        self.click(page, page.undo_button)
        self.assertWords(page, 'Claude', 'Kafka')

    def test_a_hotword_is_not_removed_here_but_the_page_shows_where(self):
        page = self.page()
        self.choose(page, 'Kafka')
        asked = page._asked
        page.remove_button.click()
        self.assertEqual(page._asked, asked)
        self.assertIn('自訂詞彙', self.said(page))
        self.assertFalse(page.open_button.isHidden())
        page.open_button.click()
        self.assertEqual(self.hotwords.opened, 1)

    def test_a_file_that_cannot_be_changed_is_said_in_words(self):
        page = self.page()
        with open(self.dictionary.hands.path, 'w') as f:
            json.dump({'format': 99}, f)
        page.new_word.setText('Nginx')
        self.click(page, page.add_button)
        self.assertIn('較新版', self.said(page))
        self.assertEqual(page.message.variant(), 'warning')
        self.assertEqual(self.words(page), ['Kafka'])

    def test_a_change_that_could_not_be_made_is_said(self):
        from PySide6.QtCore import QLockFile
        page = self.page()
        other = QLockFile(self.dictionary.hands.path + '.lock')
        self.assertTrue(other.tryLock(0))
        self.addCleanup(other.unlock)
        self.dictionary.hands.LOCK_MS = 0
        page.new_word.setText('Nginx')
        self.click(page, page.add_button)
        self.assertIn('另一個 WhisperNib', self.said(page))
        self.assertTrue(page.undo_button.isHidden())
        self.assertWords(page, 'Kafka')

    def test_an_error_is_logged_without_its_text(self):
        page = self.page()
        with mock.patch.object(pd, 'suggest_vocabulary', side_effect=KeyError('Secretword')), \
                self.assertLogs('dictionary_page', 'ERROR') as logged:
            page.refresh()
            self.answered(page)
        self.assertNotIn('Secretword', str(logged.output))
        self.assertIn('無法讀取', self.said(page))


class Suggestions(Case):
    def suggested(self, page):
        return [b.text() for b in page.suggestion_buttons if not b.isHidden()]

    def test_a_word_goes_into_the_setting_only_by_a_click(self):
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用Redis寫'), times=2)
        page = self.page()
        self.assertEqual(self.suggested(page), ['Claude', 'Redis'])
        self.assertIn(f'5 / {prompt_budget.PROMPT_CAP} 個 token', page.suggestions_note.text())
        self.assertEqual(self.hotwords.now, ['Kafka'])
        self.click(page, page.suggestion_buttons[0])
        self.assertEqual(self.hotwords.now, ['Kafka', 'Claude'])
        self.assertEqual(self.suggested(page), ['Redis'])
        self.assertIn('按「套用」', page.accepted.text())
        self.assertFalse(page.accepted.isHidden())

    def test_why_there_is_nothing_to_suggest(self):
        self.assertIn('目前沒有建議', self.page().suggestions_note.text())
        self.hotwords.now = ['x' * prompt_budget.PROMPT_CAP]
        self.assertIn('放不下更多詞', self.page().suggestions_note.text())
        self.hotwords.sent = False
        self.assertIn('api.openai.com', self.page().suggestions_note.text())
        self.hotwords.sent = True
        self.tokenizer_for.side_effect = prompt_budget.TokenizerUnavailable(
            prompt_budget.REASON_NO_FILE)
        note = self.page().suggestions_note.text()
        self.assertIn('無法計算', note)
        self.assertNotIn('No Whisper', note)


class TheWorker(Case):
    def test_the_page_dropped_during_a_read_dies_at_once(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Slow:
            problem = None

            def entries(self):
                started.set()
                release.wait(20)
                return ()
        page = dp.DictionaryPage(Slow(), self.hotwords)
        executor = page._executor
        self.addCleanup(executor.shutdown, wait=True)
        page.show()
        self.assertTrue(started.wait(10))
        gone = []
        page.destroyed.connect(lambda *_: gone.append(1))
        del page
        gc.collect()
        self.assertFalse(release.is_set())
        self.assertEqual(gone, [1])

    def test_nothing_is_read_before_the_page_is_shown(self):
        asked = []
        page = dp.DictionaryPage(lambda: asked.append(1) or self.dictionary, self.hotwords)
        self.addCleanup(self.drop, page)
        APP.processEvents()
        self.assertEqual((asked, page._asked), ([], 0))
        page.show()
        self.answered(page)
        self.assertEqual(asked, [1])


class InTheWindow(Case):
    def window(self):
        window = build(self)
        page = window.dictionary_page
        page.set_dictionary(self.dictionary)
        window.show()
        self.addCleanup(window.hide)
        window.tabs.setCurrentIndex(window.dictionary_index)
        self.answered(page)
        return window, page

    def test_an_accepted_word_is_an_edit_of_the_form_like_any_other(self):
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        window, page = self.window()
        setting = window.settings[dp.HOTWORDS]
        before = list(setting.peek())
        page.suggestion_buttons[0].click()
        self.assertEqual(setting.peek(), before + ['Claude'])
        self.assertIn(dp.HOTWORDS, [getattr(s, 'path', s) for s in window.unapplied_settings()])
        page.accepted.findChildren(dp.Button)[0].click()
        area = window.tabs.currentWidget()
        self.assertTrue(area.isAncestorOf(setting.field))
        self.answered(page)

    def test_the_page_fits_the_narrowest_window_in_both_languages(self):
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用OpenTelemetry寫'), times=3)
        self.dictionary.add('W' * 60)
        self.dictionary.add('Claude')
        self.dictionary._vocabulary = lambda: ['Kafka', 'Claude']   # three origins in one cell
        for language in ('en', 'zh_TW'):
            i18n.install(language, APP, TRANSLATIONS)
            window, page = self.window()
            window.resize(window.minimumWidth(), 700)
            APP.processEvents()
            page._change_chosen('block')
            page.suggestion_buttons[0].click()
            self.answered(page)
            viewport = window.tabs.currentWidget().viewport()
            self.assertGreater(page.table.row_count(), 2)
            self.assertLessEqual(page.minimumSizeHint().width(), viewport.width(), language)
            for label in page.findChildren(QLabel):
                if label.isVisible():
                    right = label.mapTo(viewport, QPointF(label.width(), 0)).x()
                    self.assertLessEqual(right, viewport.width(), language)


if __name__ == '__main__':
    unittest.main()
