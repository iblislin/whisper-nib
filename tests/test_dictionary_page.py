# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: the 「詞庫」 page (whispernib.ui.dictionary_page): the words with the switch that puts them into the
hotwords, the replacements, that each change is stored at once and can be undone, that every button
does something or says why not, and that the page fits the narrowest window in both languages.

The configuration is a real file in a temporary folder; every word is synthetic.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_dictionary_page
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import itertools
import json
import math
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

from PySide6.QtCore import QEvent, QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea  # noqa: E402
from fomantic_qt import table as fomantic_table  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_model_overrides import HOTWORDS, MODEL_PATH, R32, WITH_R32, Case as ConfigCase, at, deep # noqa: E402
from wait_support import assert_within, picture_at_rest, wait_for, wait_out_timers  # noqa: E402
import test_bopomofo_taught  # noqa: E402
from whispernib import bopomofo_taught as bt  # noqa: E402
from whispernib import config_models, i18n  # noqa: E402
from whispernib import input_method_words as imw  # noqa: E402
from whispernib import personal_dictionary as pd  # noqa: E402
from whispernib import model_details, prompt_budget, server_details, simulate, utils, word_lists  # noqa: E402
from whispernib.ui import app_window, bopomofo_block, dictionary_page as dp, motion, prepared_page  # noqa: E402
from whispernib.ui.stylesheet import NOTE_LEVEL  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402
from whispernib.ui.widgets.inputs import TextInput  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

TRANSLATIONS = [os.path.join(REPO, 'translations')]
OFFERED = '候選清單可以提供這些詞。'     # the tooltip of a number of words
RULES = word_lists.REPLACEMENTS


class FakeTokenizer:
    """One token per character."""

    def encode(self, text, add_special_tokens):
        return types.SimpleNamespace(ids=text[1:])


SERVER = 'http://10.0.0.5:9000/v1'      # it says nothing, unless a test makes it


def lists(hotwords, rules=()):
    return {'schema_version': config_models.SCHEMA_VERSION,
            'model_options': {'common': {'hotwords': list(hotwords)}},
            'post_processing': {'replacements': list(rules)}}


class Case(ConfigCase):
    HOTWORDS = ('Kafka',)
    RULES = ('Darker=>Docker',)

    def setUp(self):
        super().setUp()
        self.context = {'model': {'use_api': True, 'base_url': SERVER, 'api_model': 'm', 'model_path': None},
                        'model_dir': None, 'model_name': None, 'leading_space': True}
        self.dictionary = pd.PersonalDictionary(
            self.path('personal-dictionary.json'), lambda: self.tmp,
            vocabulary=lambda: ConfigManager.get_config_value(*HOTWORDS))
        patch = mock.patch.object(prompt_budget, 'tokenizer_for', return_value=FakeTokenizer())
        self.tokenizer_for = patch.start()
        self.addCleanup(patch.stop)

    def start(self, *data, profile=''):
        self.data = deep(WITH_R32,lists(self.HOTWORDS, self.RULES), *data)
        return self.load(self.data, profile)

    def corrections(self, *pairs, times=1):
        with open(self.path('corrections.jsonl'), 'w', encoding='utf-8') as f:
            for n, (draft, text) in enumerate(pairs * times):
                f.write(json.dumps({'wav': f'{n}.wav', 'action': 'edit', 'draft': draft,
                                    'corrected': text, 'ts': '2026-12-01T12:00:00+00:00'}) + '\n')

    def page(self, *data, profile='', **options):
        self.start(*data, profile=profile)
        page = dp.DictionaryPage(self.dictionary, lambda: self.context, **options)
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
        return [page.table.cell(row, 1) for row in range(page.table.row_count())]

    def assertWords(self, page, *words):
        self.assertEqual(sorted(self.words(page)), sorted(words))

    def told(self):
        """The hotwords in the file and in force."""
        stored = at(self.saved(), HOTWORDS)
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), stored)
        return stored

    def switch(self, page, word):
        return page.switches[self.words(page).index(word)]

    def assertSwitches(self, page, *on):
        self.assertEqual({w for w in self.words(page) if self.switch(page, w).isChecked()}, set(on))

    def choose(self, page, word):
        row = self.words(page).index(word)
        QTest.mouseClick(page.table, Qt.LeftButton,
                         pos=page.table.cell_rect(row, 1).center().toPoint())
        self.assertEqual(page.chosen().text, word)

    def click(self, page, button):
        self.assertFalse(button.isHidden())
        button.click()
        self.answered(page)

    def said(self, page):
        return page.strip.text()


class BeforeTheFirstVisit(Case):
    """#409: the page is prepared with its rows in quiet moments; the first visit is then like a later one."""
    HOTWORDS = tuple(f'Word{n:02d}' for n in range(12))

    def early(self, shown=True):
        self.start()
        page = dp.DictionaryPage(self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        page.resize(900, 700)
        page.ask_early()
        assert_within(self, lambda: page._early_answer is not None, 'the early answer')
        self.assertIsNone(page.answer)
        if shown:
            with mock.patch.object(page, '_switch', side_effect=page._switch) as made:
                self.pieces = len(list(page.show_early()))
            self.assertEqual(made.call_count, len(self.HOTWORDS), 'each switch is made once')
        return page

    def test_the_words_are_there_and_the_visit_builds_no_row(self):
        page = self.early()
        self.assertGreater(self.pieces, 4)
        self.assertWords(page, *self.HOTWORDS)
        self.assertSwitches(page, *self.HOTWORDS)
        page.show()
        with mock.patch.object(page, '_switch') as made, mock.patch.object(page, '_lay_rows') as laid:
            self.answered(page)
        self.assertEqual((made.call_count, laid.call_count), (0, 0))

    def test_a_word_added_in_between_is_there_after_the_answer_and_the_choice_stays(self):
        page = self.early()
        self.dictionary.add('Zebra')
        page.show()
        self.assertNotIn('Zebra', self.words(page), 'the control: the old rows until the worker has answered')
        self.choose(page, 'Word05')
        self.answered(page)
        self.assertWords(page, 'Zebra', *self.HOTWORDS)
        self.assertEqual(page.chosen().text, 'Word05')
        self.assertEqual(self.words(page)[page.table.active_row()], 'Word05')

    def test_a_visit_before_the_rows_are_shown_is_an_ordinary_one(self):
        for pieces in range(4):
            page = self.early(shown=False)
            work = page.show_early()
            for _ in range(pieces):
                next(work)
            page.show()
            self.answered(page)
            for _ in work:                  # the queue goes on
                pass
            self.assertWords(page, *self.HOTWORDS)
            self.assertSwitches(page, *self.HOTWORDS)
            self.assertEqual(len(page.switches), len(self.HOTWORDS), pieces)

    def test_the_scrolled_part_is_as_tall_as_what_is_in_it(self):
        """#494: the words came to a hidden page, the scroll area did not hear of it, and the list was cut."""
        self.HOTWORDS = tuple(f'Word{n:02d}' for n in range(30))
        self.start()
        page = dp.DictionaryPage(self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        room = QSize(700, 600)
        page.resize(room)
        page.ask_early()
        assert_within(self, lambda: page._early_answer is not None, 'the early answer')
        # as AppWindow._prepare does it
        for work in (prepared_page.pieces(page, room), page.show_early(), prepared_page.pieces(page, room)):
            list(work)
        page.show()
        self.answered(page)
        APP.processEvents()
        part = page.area.widget()
        self.assertGreater(len(self.words(page)), 10, 'the control: more words than fit')
        layout = part.layout()
        need = max(layout.totalHeightForWidth(part.width()), layout.totalMinimumSize().height())
        self.assertGreaterEqual(part.height(), need)
        self.assertGreater(page.area.verticalScrollBar().maximum(), 0)
        self.assertFalse(page.more_button.geometry().intersects(page.table.geometry()))

    def test_words_that_come_after_the_user_has_left_are_not_cut(self):
        """#494: the same for a page that was opened and left before the answer."""
        page = self.page()
        page.resize(700, 600)
        APP.processEvents()
        for n in range(30):
            self.dictionary.hands.change(f'Word{n:02d}', 'added')
        page.hide()
        page.refresh()
        self.answered(page)
        page.show()
        self.answered(page)
        APP.processEvents()
        part = page.area.widget()
        need = max(part.layout().totalHeightForWidth(part.width()), part.layout().totalMinimumSize().height())
        self.assertGreaterEqual(part.height(), need)

    def test_an_answer_that_has_not_come_yet_is_not_waited_for(self):
        self.start()
        page = dp.DictionaryPage(self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        page.ask_early()
        self.assertEqual(list(page.show_early()), [])
        page.show()
        self.answered(page)
        self.assertWords(page, *self.HOTWORDS)

    def test_it_looks_like_a_page_that_was_not_prepared(self):
        page = self.early()
        page.show()
        self.answered(page)
        prepared = picture_at_rest(self, page)
        page.hide()
        self.assertEqual(picture_at_rest(self, self.page()), prepared)


class TheTable(Case):
    def test_a_row_says_the_word_where_it_comes_from_and_its_use(self):
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        page = self.page()
        self.assertEqual([[page.table.cell(row, c) for c in range(1, 5)] for row in range(2)],
                         [['Claude', '修正（2）', '2', '2026-12-01'], ['Kafka', '自己加入', '0', '']])
        self.assertSwitches(page, 'Kafka')
        self.assertEqual([b.text() for b in page.view.buttons],
                         ['全部（2）', '提示模型（1）', '不收錄（0）'])

    def test_the_views(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.dictionary.block('Redis')
        page.visit()
        self.answered(page)
        shown = []
        for button in page.view.buttons:
            button.click()
            shown.append(sorted(self.words(page)))
        self.assertEqual(shown, [['Claude', 'Kafka'], ['Kafka'], ['Redis']])

    def test_an_empty_view_says_how_words_get_here(self):
        self.HOTWORDS = ()
        page = self.page()
        self.assertTrue(page.table.isHidden())
        said = []
        for button in page.view.buttons:
            button.click()
            said.append(page.empty.text()[:6])
        self.assertEqual(said, ['還沒有詞。你', '沒有任何詞提', '沒有不收錄的'])

    def test_the_search_ignores_capitals_and_says_when_nothing_matches(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        page.word_box.setText('KAF')
        self.assertEqual(self.words(page), ['Kafka'])
        page.word_box.setText('zzz')
        self.assertTrue(page.table.isHidden())
        self.assertEqual(page.empty.text(), '沒有「zzz」。按「加入」就加進清單。')
        page.word_box.setText('')
        self.assertWords(page, 'Claude', 'Kafka')
        self.assertTrue(page.empty.isHidden())

    def test_a_long_dictionary_shows_more_on_demand(self):
        for n in range(dp.ROWS * 2 + 5):
            self.dictionary.hands.change(f'Word{n}', 'added')
        page = self.page()
        seen = []
        while not page.more_button.isHidden():
            seen.append((len(self.words(page)), page.more_button.text()))
            page.more_button.click()
        self.assertEqual(seen, [(20, '顯示更多（還有 26 個）'), (40, '顯示更多（還有 6 個）')])
        self.assertEqual(len(self.words(page)), 46)

    def test_a_wide_word_is_cut_and_whole_in_its_tooltip(self):
        long = 'a-very-long-product-name-that-goes-on'
        self.dictionary.hands.change(long, 'added')
        page = self.page()
        row = next(r for r, w in enumerate(self.words(page)) if w.startswith('a-very'))
        self.assertTrue(self.words(page)[row].endswith('…'))
        self.assertEqual(page.table.tooltip(row, 1), long)

    def test_a_visit_that_brings_nothing_new_does_not_lay_the_table_out(self):
        page = self.page()
        with mock.patch.object(page.table, 'set_rows', wraps=page.table.set_rows) as set_rows:
            page.visit()
            self.answered(page)
            set_rows.assert_not_called()
            page.word_box.setText('Aaa')        # the control: a change does
            self.click(page, page.add_button)
            set_rows.assert_called()

    def test_a_narrow_page_keeps_each_row_on_one_line(self):
        self.corrections(('用瑞迪斯寫', '用OpenTelemetry寫'), times=3)
        self.dictionary.hands.change('OpenTelemetry', 'added')
        page = self.page()
        self.choose(page, 'OpenTelemetry')
        row = self.words(page).index('OpenTelemetry')
        table, origin = page.table, page.table.cell(row, 2)
        self.assertIn('、', origin)             # two origins
        beside = page.width() - page._room()
        whole, less = table.natural_width(), table.natural_width() - table.column_max_content(4)
        height = table.cell_rect(row, 2).height()
        for room, columns, cut in ((whole + 1, 5, False), (whole - 1, 4, False), (less + 1, 4, False),
                                   (less - 30, 4, True), (less - 31, 4, True), (whole + 1, 5, False)):
            page.resize(math.ceil(room + beside), 700)
            APP.processEvents()
            self.assertEqual(table.column_count(), columns, room)
            self.assertEqual(table.cell(row, 2) != origin, cut, room)
            self.assertEqual(table.tooltip(row, 2), origin)     # whole there
            self.assertEqual(table.cell_rect(row, 2).height(), height, room)
            self.assertEqual(table.active_row(), row)
            self.assertLessEqual(table.natural_width(), page.area.viewport().width())

    def test_one_layout_for_all_the_rows_that_a_width_cuts(self):
        self.corrections(*((f'用瑞迪斯{n}寫', f'用Redis{n:02d}寫') for n in range(12)), times=3)
        for n in range(12):
            self.dictionary.hands.change(f'Redis{n:02d}', 'added')
        page = self.page()
        table, count = page.table, len(self.words(page))
        whole = [table.cell(row, 2) for row in range(count)]
        self.assertGreater(sum('、' in text for text in whole), 10)
        beside, (wide, less) = page.width() - page._room(), page._widths
        cells = page._cells

        def layouts(work):
            APP.processEvents()
            with mock.patch.object(fomantic_table, 'layout', wraps=fomantic_table.layout) as made, \
                    mock.patch.object(table, 'set_headers', wraps=table.set_headers) as filled:
                work()
                APP.processEvents()
            self.assertLessEqual(made.call_count, filled.call_count + 2)    # and those of the resize
            return filled.call_count

        def to(room):
            return layouts(lambda: page.resize(math.ceil(room + beside), 700))

        def shown():
            texts = [table.cell(row, 2) for row in range(count)]
            self.assertEqual([table.tooltip(row, 2) for row in range(count)], whole)
            return texts
        self.assertEqual((to(wide + 5), shown()), (0, whole))
        self.assertEqual((to(less + 5), table.column_count(), shown()), (1, 4, whole))
        self.assertEqual(to(less - 10), 1)
        cut = shown()
        self.assertGreater(sum(text.endswith('…') for text in cut), 10)
        self.assertEqual((to(less - 30), shown() != cut), (1, True))        # narrower
        self.assertEqual((to(less + 5), shown()), (1, whole))               # wider: whole again
        to(less - 10)

        def one_row(entry):
            word, origins, uses, when = cells(entry)
            return word, origins, '99' if entry.text == 'Redis03' else uses, when
        with mock.patch.object(page, '_cells', one_row):
            self.assertEqual(layouts(page._show_table), 2)      # all the columns to measure, then the fit
        self.assertEqual(table.cell(self.words(page).index('Redis03'), 3), '99')
        self.assertEqual(shown(), cut)

    def test_a_word_that_stays_keeps_its_switch_and_the_focus(self):
        self.dictionary.hands.change('Grafana', 'added')
        page = self.page()
        page.activateWindow()
        kafka, grafana = self.switch(page, 'Kafka'), self.switch(page, 'Grafana')
        kafka.setFocus()
        self.assertTrue(kafka.hasFocus())
        with mock.patch.object(page, '_switch', wraps=page._switch) as made:
            self.dictionary.hands.change('Aaa', 'added')
            page.visit()
            self.answered(page)
            self.assertWords(page, 'Aaa', 'Grafana', 'Kafka')
            self.assertEqual([call.args[0].text for call in made.call_args_list], ['Aaa'])
            self.assertIs(self.switch(page, 'Kafka'), kafka)
            self.assertIs(self.switch(page, 'Grafana'), grafana)
            self.assertEqual([page.table.cell(row, 0) for row in range(3)], page.switches)
            self.assertSwitches(page, *self.told())
            self.assertIn('Kafka', self.told())
            page.word_box.setText('Kaf')
            self.assertWords(page, 'Kafka')
            APP.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertFalse(isValid(grafana))
            self.assertIs(self.switch(page, 'Kafka'), kafka)
            made.reset_mock()
            page.word_box.setText('')
            self.assertEqual(sorted(call.args[0].text for call in made.call_args_list), ['Aaa', 'Grafana'])
        kafka.click()                               # it still says its own word
        self.answered(page)
        self.assertNotIn('Kafka', self.told())
        self.assertSwitches(page, *self.told())

    def test_another_width_keeps_the_switches_and_the_focus(self):
        page = self.page()
        page.activateWindow()
        table, switches = page.table, list(page.switches)
        tips = [table.header_tooltip(column) for column in range(4)]
        switches[0].setFocus()
        self.assertTrue(switches[0].hasFocus())
        whole, beside = table.natural_width(), page.width() - page._room()
        for room, columns in ((whole - 1, 4), (whole + 1, 5)):
            page.resize(math.ceil(room + beside), 700)
            APP.processEvents()
            self.assertEqual(table.column_count(), columns)
            self.assertEqual(page.switches, switches)
            self.assertIs(table.cell(0, 0), switches[0])
            self.assertTrue(switches[0].hasFocus())
            self.assertEqual([table.header_tooltip(column) for column in range(4)], tips)

    def test_what_a_column_means_is_in_its_title_and_each_switch(self):
        page = self.page()
        self.assertIn('先告訴模型', page.table.header_tooltip(0))
        switch = self.switch(page, 'Kafka')
        self.assertEqual(switch.accessibleDescription(), page.table.header_tooltip(0))
        self.assertIn('Kafka', switch.accessibleName())
        self.assertIn('223', page.bar.toolTip())
        self.assertEqual(page.bar.accessibleDescription(), page.bar.toolTip())


class TheSwitch(Case):
    def test_on_and_off_and_back(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        order = self.words(page)
        heard = []
        page.listsChanged.connect(lambda: heard.append(1))
        self.switch(page, 'Claude').click()
        self.assertEqual(self.told(), ['Kafka', 'Claude'])
        self.assertIn('Claude', self.said(page))
        self.assertEqual(page.view.buttons[1].text(), '提示模型（2）')
        self.switch(page, 'Kafka').click()
        self.assertEqual(self.told(), ['Claude'])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka', 'Claude'])          # at its old place
        self.assertSwitches(page, 'Kafka', 'Claude')
        self.assertTrue(page.undo_button.isHidden())
        self.assertEqual(self.words(page), order)
        self.assertEqual(len(heard), 3)

    def test_a_word_only_the_hotwords_named_stays_when_it_is_switched_off(self):
        page = self.page()
        self.switch(page, 'Kafka').click()
        self.answered(page)
        self.assertEqual(self.told(), [])
        self.assertIn('不再提示', self.said(page))
        self.assertFalse(page.undo_button.isHidden())
        page.hide()
        page.show()
        self.answered(page)
        self.assertEqual(self.words(page), ['Kafka'])
        self.assertSwitches(page)

    def test_the_knob_is_where_the_switch_says(self):
        """Set with the signals blocked, a switch was blue with its knob at the left."""
        for word in ('Kafka', 'Nginx'):
            self.dictionary.hands.change(word, 'added')
        page = self.page()
        rest = {on: self.knob(dp.Toggle('', on)) for on in (False, True)}
        self.assertNotEqual(rest[False], rest[True])

        def check(where):
            for word in ('Kafka', 'Nginx'):
                switch = self.switch(page, word)
                assert_within(self, lambda: self.knob(switch) == rest[switch.isChecked()],
                              f'{word} is drawn as it is {where}')
        check('at first')
        self.write(deep(self.data, lists(['Nginx'], self.RULES)))
        page.visit()
        self.answered(page)
        self.assertSwitches(page, 'Nginx')
        check('after an outside change')
        self.assertEqual(self.told(), ['Nginx'])        # shown, not stored again

    @staticmethod
    def knob(switch):
        """Where the knob is painted now (fomantic-qt's last track)."""
        return round(switch.tracks()[-1].value, 3)

    def test_the_order_stays_until_the_next_visit(self):
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用Redis寫'))
        page = self.page()
        order = self.words(page)
        self.switch(page, order[-1]).click()        # it weighs more now
        page.refresh()
        self.answered(page)
        self.assertEqual(self.words(page), order)
        page.hide()
        page.show()
        self.answered(page)
        self.assertNotEqual(self.words(page), order)

    def test_the_keyboard_switches_too(self):
        page = self.page()
        switch = self.switch(page, 'Kafka')
        self.assertNotEqual(switch.focusPolicy(), Qt.NoFocus)
        QTest.keyClick(switch, Qt.Key_Space)
        self.assertEqual(self.told(), [])

    def test_a_word_that_does_not_fit_and_a_word_for_it(self):
        full = 'x' * (prompt_budget.PROMPT_CAP - len('Kafka, , ab'))
        self.HOTWORDS = ('Kafka', full, 'ab')
        self.dictionary.hands.change('Nginx', 'added')
        self.corrections(('用卡夫卡寫', '用Kafka寫'))          # used, so the last to be given up
        page = self.page()
        self.switch(page, 'Nginx').click()
        self.assertEqual(self.told(), ['Kafka', full, 'ab'])
        self.assertFalse(self.switch(page, 'Nginx').isChecked())
        self.assertIn('「Nginx」放不下', self.said(page))
        # "ab" is unused as well, but its room is not enough
        self.assertEqual([b.text() for b in page.swap_buttons if not b.isHidden()], [full, 'Kafka'])
        self.click(page, page.swap_buttons[1])
        self.assertEqual(self.told(), [full, 'ab', 'Nginx'])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka', full, 'ab'])

    def test_a_word_given_up_stays_in_the_dictionary_and_a_failed_swap_changes_nothing(self):
        self.HOTWORDS = tuple(c * 53 for c in 'abcd')
        self.dictionary.hands.change('Kubernetes', 'added')
        page = self.page()
        self.switch(page, 'Kubernetes').click()
        offered = [b for b in page.swap_buttons if not b.isHidden()]
        self.assertEqual([b.text() for b in offered], list(self.HOTWORDS[:dp.SWAPS]))
        with mock.patch.object(word_lists, 'tell', side_effect=OSError('x')):
            self.click(page, offered[0])
        self.assertIn('無法寫入', self.said(page))
        self.assertEqual(self.told(), list(self.HOTWORDS))
        self.switch(page, 'Kubernetes').click()
        self.click(page, offered[0])
        self.assertEqual(self.told(), [*self.HOTWORDS[1:], 'Kubernetes'])
        page.refresh()                          # the sources name the word no longer
        self.answered(page)
        self.assertEqual(len(self.words(page)), 5)
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), list(self.HOTWORDS))
        page.undo()                             # once
        self.assertEqual(self.told(), list(self.HOTWORDS))

    def test_no_word_alone_makes_enough_room(self):
        self.HOTWORDS = tuple(f'w{n:02d}' for n in range(44))
        self.dictionary.hands.change('Kubernetes', 'added')
        page = self.page()
        page.word_box.setText('Kubernetes')
        self.switch(page, 'Kubernetes').click()
        self.assertIn('先關掉幾個', self.said(page))
        self.assertTrue(all(b.isHidden() for b in page.swap_buttons))

    def test_the_switch_of_an_excluded_word_includes_it_again(self):
        self.dictionary.hands.change('Redis', 'blocked', ('red iss',))
        page = self.page()
        page.view.buttons[2].click()
        self.switch(page, 'Redis').click()
        self.answered(page)
        self.assertEqual(self.told(), ['Kafka', 'Redis'])
        self.assertEqual(self.said(page), '「Redis」現在會提示模型。')
        self.assertTrue(page.table.isHidden())          # it left the excluded view
        self.assertEqual([(h.state, h.readings) for h in self.dictionary.hands.read()],
                         [('added', ('red iss',))])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka'])
        self.assertEqual([h.state for h in self.dictionary.hands.read()], ['blocked'])
        self.assertEqual(self.words(page), ['Redis'])

    def test_a_swap_for_an_excluded_word_includes_it(self):
        self.HOTWORDS = tuple(c * 53 for c in 'abcd')
        self.dictionary.hands.change('Kubernetes', 'blocked')
        page = self.page()
        page.view.buttons[2].click()
        self.switch(page, 'Kubernetes').click()
        self.click(page, page.swap_buttons[0])
        self.assertEqual(self.told(), [*self.HOTWORDS[1:], 'Kubernetes'])
        self.assertIn('不再提示', self.said(page))
        self.assertIn(('Kubernetes', 'added'),
                      [(h.text, h.state) for h in self.dictionary.hands.read()])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), list(self.HOTWORDS))
        self.assertIn(('Kubernetes', 'blocked'),
                      [(h.text, h.state) for h in self.dictionary.hands.read()])

    def test_an_excluded_word_goes_back_out_when_the_dictionary_cannot_be_written(self):
        self.dictionary.hands.change('Redis', 'blocked')
        page = self.page()
        page.view.buttons[2].click()
        with mock.patch.object(self.dictionary.hands, 'change',
                               side_effect=pd.HandFileError('io')):
            self.switch(page, 'Redis').click()
            self.answered(page)
            self.answered(page)
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertEqual(self.told(), ['Kafka'])
        self.assertTrue(page.undo_button.isHidden())

    def test_an_excluded_word_stays_told_when_neither_file_can_take_it_back(self):
        self.dictionary.hands.change('Redis', 'blocked')
        page = self.page()
        page.view.buttons[2].click()
        with mock.patch.object(self.dictionary.hands, 'change',
                               side_effect=pd.HandFileError('io')):
            self.switch(page, 'Redis').click()
            with mock.patch.object(ConfigManager, 'change_list', side_effect=OSError('x')):
                self.answered(page)
        self.assertEqual(self.said(page), '模型現在會被提示「Redis」，但詞庫沒能重新收錄它。')
        self.assertEqual(self.told(), ['Kafka', 'Redis'])

    def test_typing_an_excluded_word_offers_to_bring_it_back(self):
        self.dictionary.hands.change('Redis', 'blocked')
        page = self.page()
        asked = page._asked
        page.word_box.setText('REDIS')          # the dictionary's comparison: the same word
        self.assertFalse(page.add_button.isEnabled())
        self.assertEqual(page.add_button.kind, 'default')       # off, and not the main action
        self.assertEqual(self.said(page), '「Redis」目前設為不收錄。')
        QTest.keyClick(page.word_box.field, Qt.Key_Return)
        self.assertEqual(page._asked, asked)    # Enter adds nothing that is there
        self.click(page, page.include_button)
        self.assertEqual(self.said(page), '詞庫重新收錄「Redis」。')
        self.assertEqual(page.word_box.text(), '')
        self.assertWords(page, 'Kafka', 'Redis')
        self.assertEqual(self.told(), ['Kafka'])
        self.click(page, page.undo_button)
        self.assertWords(page, 'Kafka')
        self.assertEqual([(h.text, h.state) for h in self.dictionary.hands.read()],
                         [('Redis', 'blocked')])

    def test_without_a_tokenizer_nothing_is_refused_and_the_line_says_why(self):
        self.tokenizer_for.side_effect = prompt_budget.TokenizerUnavailable(
            prompt_budget.REASON_NO_FILE)
        self.dictionary.hands.change('y' * 90, 'added')
        self.HOTWORDS = ('x' * 200,)
        page = self.page()
        self.assertIn('無法計算', page.bar.line())
        self.assertNotIn('No Whisper', page.bar.line())
        next(s for s in page.switches if not s.isChecked()).click()
        self.assertEqual(len(self.told()), 2)


class HeldWorker(Case):
    """What the tests of #447 share: two added words, and a worker that an event of the test holds."""
    HOTWORDS = ('Kafka',)

    def setUp(self):
        super().setUp()
        self.dictionary.add('Redis')
        self.dictionary.add('Vim')

    def held(self, page):
        """The worker does nothing more until the event is set."""
        release = threading.Event()
        self.addCleanup(release.set)        # before `drop`, which joins the worker
        page._executor.submit(release.wait, 60)
        return release

    def visit_held(self, page):
        release = self.held(page)
        page.hide()
        page.show()
        return release

    def done(self, page, release):
        """Let the worker go, and wait until nothing is on its way."""
        release.set()

        def idle():
            job = page._executor.submit(lambda: None)
            wait_for(job.done)
            APP.processEvents()
            return page.answer.number == page._asked and not getattr(page, '_including', None)
        assert_within(self, idle, 'the answers to all that was asked')

    def excluded(self):
        return sorted(h.text for h in self.dictionary.hands.read() if h.state == pd.BLOCKED)

    def assertNotBoth(self, told, excluded):
        self.assertEqual(sorted(self.told()), sorted(told))
        self.assertEqual(self.excluded(), sorted(excluded))

    def stale(self, word='Redis'):
        """The page shows `word` switched off; it has been excluded elsewhere since."""
        page = self.page()
        self.dictionary.block(word)
        release = self.visit_held(page)
        self.assertFalse(self.switch(page, word).isChecked(), 'the control: the old row')
        return page, release

    def turns(self, switch):
        """The states the switch goes through from now on."""
        seen = []
        switch.toggled.connect(seen.append)
        return seen

class AClickBeforeTheAnswer(HeldWorker):
    """#447: a visit shows the old rows until the worker has answered. Whatever is clicked meanwhile, no
    word ends up told to the model and excluded."""

    def test_switching_on_a_word_excluded_elsewhere_includes_it(self):
        page, release = self.stale()
        switch = self.switch(page, 'Redis')
        turns = self.turns(switch)
        switch.click()
        self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])
        self.assertEqual(turns, [True], 'one turn, and it stays')
        self.assertIs(self.switch(page, 'Redis'), switch, 'the row did not go away and come back')
        self.click(page, page.undo_button)
        self.done(page, release)
        self.assertNotBoth(['Kafka'], ['Redis'])

    def test_the_row_stays_between_the_two_answers(self):
        page, release = self.stale()
        switch = self.switch(page, 'Redis')
        second = threading.Event()
        self.addCleanup(second.set)
        real = self.dictionary.include_excluded

        def later(word):
            second.wait(60)
            return real(word)
        with mock.patch.object(self.dictionary, 'include_excluded', side_effect=later):
            switch.click()
            release.set()
            assert_within(self, lambda: page.answer.number == page._asked, 'the answer to the visit')
            self.assertIn('Redis', self.words(page))
            self.assertIs(self.switch(page, 'Redis'), switch)
            second.set()
            self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])

    def test_an_answer_that_comes_at_once_turns_a_switch_once(self):
        page = self.page()
        switch = self.switch(page, 'Redis')
        turns = self.turns(switch)
        asked = page._asked
        switch.click()
        self.done(page, threading.Event())
        self.assertEqual(turns, [True])
        self.assertEqual(page._asked, asked, 'nothing to include: the rows are not read again')
        self.assertNotBoth(['Kafka', 'Redis'], [])

    def test_undo_before_the_answer(self):
        page, release = self.stale()
        self.switch(page, 'Redis').click()
        page.undo_button.click()
        self.done(page, release)
        self.assertNotBoth(['Kafka'], ['Redis'])

    def test_undo_takes_back_only_what_the_click_did(self):
        page = self.page()
        ConfigManager.change_list(HOTWORDS, lambda words: words + ['Redis'])    # told elsewhere
        release = self.visit_held(page)
        self.switch(page, 'Redis').click()
        page.undo_button.click()
        self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])

    def test_excluding_after_switching_on(self):
        page, release = self.visit_both()
        self.switch(page, 'Redis').click()
        self.choose(page, 'Redis')
        page.exclude_button.click()
        self.done(page, release)
        self.assertNotBoth(['Kafka'], ['Redis'])

    def visit_both(self):
        page = self.page()
        return page, self.visit_held(page)

    def test_switching_on_after_excluding(self):
        page, release = self.visit_both()
        self.choose(page, 'Redis')
        page.exclude_button.click()
        self.switch(page, 'Redis').click()
        self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])

    def test_undo_of_a_switching_off_after_excluding(self):
        page, release = self.visit_both()
        self.switch(page, 'Kafka').click()
        self.choose(page, 'Kafka')
        page.exclude_button.click()
        page.undo_button.click()            # still the switching off: the exclusion has no answer yet
        self.done(page, release)
        self.assertNotBoth(['Kafka'], [])

    def test_switching_off_a_word_excluded_elsewhere_leaves_it_excluded(self):
        page = self.page()
        ConfigManager.change_list(HOTWORDS, lambda words: [])
        self.dictionary.block('Kafka')
        release = self.visit_held(page)
        self.switch(page, 'Kafka').click()
        self.done(page, release)
        self.assertNotBoth([], ['Kafka'])

    def test_switching_on_a_word_whose_line_was_taken_out_elsewhere(self):
        page = self.page()
        self.dictionary.restore('Redis')        # deleted elsewhere: no line, and no source names it
        release = self.visit_held(page)
        self.switch(page, 'Redis').click()
        self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])

    def respell(self, page, word):
        page.word_box.setText(word)
        page.add()

    def test_excluding_after_a_new_spelling(self):
        page, release = self.visit_both()
        self.respell(page, 'KAFKA')
        self.choose(page, 'Kafka')
        page.exclude_button.click()
        self.done(page, release)
        self.assertNotBoth([], ['Kafka'])

    def test_a_new_spelling_after_excluding(self):
        page, release = self.visit_both()
        self.choose(page, 'Kafka')
        page.exclude_button.click()
        self.respell(page, 'KAFKA')
        self.done(page, release)
        # the old rows still have the word, so Enter adds nothing: it stays excluded and not told
        self.assertNotBoth([], ['Kafka'])

    def test_a_swap_for_a_word_excluded_elsewhere(self):
        self.HOTWORDS = tuple(c * 53 for c in 'abcd')
        page = self.page()
        self.dictionary.block('Redis')
        release = self.visit_held(page)
        self.switch(page, 'Redis').click()
        old = page.swap_buttons[0].text()
        page.swap_buttons[0].click()
        self.done(page, release)
        self.assertNotBoth([w for w in self.HOTWORDS if w != old] + ['Redis'], [])
        self.click(page, page.undo_button)
        self.done(page, release)
        self.assertNotBoth(list(self.HOTWORDS), ['Redis'])

    def test_a_word_that_cannot_be_included_is_not_told(self):
        page, release = self.stale()
        with mock.patch.object(self.dictionary.hands, 'change', side_effect=pd.HandFileError('io')):
            self.switch(page, 'Redis').click()
            self.done(page, release)
        self.assertNotBoth(['Kafka'], ['Redis'])
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertTrue(page.undo_button.isHidden())
        self.assertFalse(page._including)


class TheListOfOneModelAndAnExclusion(HeldWorker):
    """#447: the switch 「only for this model」 and its undo bring in a list that was made earlier. An
    exclusion is newer than that list: the word does not come in. A word that was told after it was
    excluded is not excluded any more, and stays."""
    HOTWORDS = ('Kafka', 'Redis')
    BOTH = ['Kafka', 'Redis']

    def own_page(self):
        return self.page({'model_overrides': {R32: lists(self.BOTH)}})

    def click_and_wait(self, page, button):
        button.click()
        self.done(page, threading.Event())

    def in_use(self):
        return ConfigManager.get_config_value(*HOTWORDS)

    def own(self):
        return at(self.saved().get('model_overrides', {}).get(R32, {}), HOTWORDS)

    def everywhere(self):
        return at(self.saved(), HOTWORDS)

    def test_switching_it_on(self):
        page = self.page()
        self.dictionary.hands.change('Redis', pd.BLOCKED)     # both already, as an older version could
        self.click_and_wait(page, page.scope)
        self.assertEqual((self.own(), self.in_use()), (['Kafka'], ['Kafka']))
        self.assertEqual(self.excluded(), ['Redis'])

    def test_switching_it_off(self):
        page = self.own_page()
        self.dictionary.block('Redis')
        self.click_and_wait(page, page.scope)
        self.assertEqual((self.everywhere(), self.in_use()), (['Kafka'], ['Kafka']))
        self.assertEqual(self.excluded(), ['Redis'])

    def test_the_undo_of_switching_it_on(self):
        page = self.page()
        self.click_and_wait(page, page.scope)
        self.dictionary.block('Redis')
        self.click_and_wait(page, page.undo_button)
        self.assertEqual((self.everywhere(), self.in_use()), (['Kafka'], ['Kafka']))
        self.assertEqual(self.excluded(), ['Redis'])

    def test_the_undo_of_switching_it_off(self):
        page = self.own_page()
        self.click_and_wait(page, page.scope)
        self.dictionary.block('Redis')
        self.click_and_wait(page, page.undo_button)
        self.assertEqual((self.own(), self.in_use()), (['Kafka'], ['Kafka']))
        self.assertEqual(self.excluded(), ['Redis'])

    def test_a_word_told_after_it_was_excluded_comes_in(self):
        page = self.own_page()
        self.choose(page, 'Redis')
        self.click_and_wait(page, page.exclude_button)
        page.view.buttons[2].click()
        self.click_and_wait(page, self.switch(page, 'Redis'))
        self.click_and_wait(page, page.scope)
        self.assertIn('Redis', self.in_use())
        self.click_and_wait(page, page.undo_button)
        self.assertIn('Redis', self.in_use())
        self.assertEqual(self.excluded(), [])

    def test_a_word_switched_on_before_the_dictionary_answered_stays(self):
        page = self.own_page()
        self.dictionary.block('Redis')
        release = threading.Event()
        self.addCleanup(release.set)
        page._executor.submit(release.wait, 60)
        page.scope.click()
        page.hide()
        page.show()
        self.switch(page, 'Redis').click()      # twice: whatever it showed, the last click wins
        self.switch(page, 'Redis').click()
        on = self.switch(page, 'Redis').isChecked()
        self.done(page, release)
        self.assertEqual('Redis' in self.in_use(), on)
        self.assertEqual(self.excluded(), [] if on else ['Redis'])


class AnIncludeOnAnOldRow(HeldWorker):
    """#447: 「Include again」 on a row that was included elsewhere meanwhile takes nothing back."""

    def test_the_word_added_elsewhere_stays_added(self):
        self.dictionary.block('Redis')
        page = self.page()
        page.view.buttons[2].click()
        self.dictionary.add('Redis')
        release = self.visit_held(page)
        self.choose(page, 'Redis')
        page.include_button.click()
        self.done(page, release)
        self.assertIn(('Redis', pd.ADDED), [(h.text, h.state) for h in self.dictionary.hands.read()])
        self.click(page, page.undo_button)
        self.assertIn(('Redis', pd.ADDED), [(h.text, h.state) for h in self.dictionary.hands.read()])


class UndoWithAnswersOnTheirWay(HeldWorker):
    """#447: 「復原」 of quick clicks. Kafka is only among the hotwords, Redis only in the dictionary's file."""

    def states(self):
        return {h.text: h.state for h in self.dictionary.hands.read()}

    def excluded_page(self):
        """The excluded words, Redis among them."""
        self.dictionary.block('Redis')
        page = self.page()
        page.view.buttons[2].click()
        return page

    def include(self, page):
        self.choose(page, 'Redis')
        page.include_button.click()

    def test_a_word_included_and_told_at_once_is_not_lost(self):
        page = self.excluded_page()
        release = self.held(page)
        self.include(page)
        self.switch(page, 'Redis').click()
        self.done(page, release)
        self.assertNotBoth(['Kafka', 'Redis'], [])
        self.click(page, page.undo_button)
        self.done(page, release)
        self.assertNotBoth(['Kafka'], [])
        self.assertEqual(self.states().get('Redis'), pd.ADDED)

    def test_the_undo_of_an_older_click_does_not_come_back(self):
        page = self.excluded_page()
        first = self.held(page)
        self.include(page)
        asked = page._asked
        second = self.held(page)
        self.switch(page, 'Redis').click()
        first.set()
        assert_within(self, lambda: page.answer.number == asked, 'the answer to the first click')
        self.assertTrue(page.undo_button.isHidden(), 'it would not know of the second click')
        self.assertEqual(self.said(page), '「Redis」現在會提示模型。')
        self.done(page, second)
        self.assertNotBoth(['Kafka', 'Redis'], [])
        self.click(page, page.undo_button)
        self.done(page, second)
        self.assertNotBoth(['Kafka'], [])

    def test_a_second_click_on_the_same_action_does_not_empty_the_undo(self):
        page = self.page()
        release = self.held(page)
        self.choose(page, 'Kafka')
        page.exclude_button.click()
        page._exclude()                 # the same row again, before the answer
        self.done(page, release)
        self.assertNotBoth([], ['Kafka'])
        self.click(page, page.undo_button)
        self.done(page, release)
        self.assertNotBoth(['Kafka'], [])

    def test_an_undo_that_the_file_does_not_take_leaves_the_word_excluded(self):
        page = self.page()
        self.choose(page, 'Kafka')
        self.click(page, page.exclude_button)
        with mock.patch.object(self.dictionary.hands, 'change', side_effect=pd.HandFileError('io')):
            page.undo_button.click()
            self.done(page, threading.Event())
        self.assertNotBoth([], ['Kafka'])
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))

    def test_a_word_switched_off_before_the_undo_was_answered_is_not_lost(self):
        page = self.page()
        self.choose(page, 'Kafka')
        self.click(page, page.exclude_button)
        release = self.held(page)
        page.undo_button.click()
        page._quiet('Kafka')            # what the switch of an old row calls
        self.done(page, release)
        self.assertNotBoth([], [])
        self.assertEqual(self.states().get('Kafka'), pd.ADDED)


class TheBar(Case):
    def test_the_colour_and_the_words(self):
        cap = prompt_budget.PROMPT_CAP
        for used, colour, line in (
                (167, 'primary', f'提示模型：167 / {cap} 個 token'),       # 74.9 %
                (168, 'orange', f'提示模型：168 / {cap} 個 token'),
                (200, 'orange', f'提示模型：200 / {cap} 個 token'),        # 89.7 %
                (201, 'red', '快滿了，只剩 22'),
                (221, 'red', '快滿了，只剩 2'),
                (222, 'red', '放不下了：先關掉幾個'),
                (230, 'red', '超過 7')):
            with self.subTest(used):
                self.HOTWORDS = ('x' * used,)
                page = self.page()
                self.assertEqual(page.bar.color(), colour)
                (self.assertEqual if colour != 'red' else self.assertIn)(line, page.bar.line())
                self.assertEqual(page.bar.accessibleName(), page.bar.line())

    def said(self, **members):
        """The server says this about its model (#383)."""
        self.details = model_details.unknown('m')._replace(**members)
        patch = mock.patch.object(server_details, 'details', lambda base_url, model: self.details)
        patch.start()
        self.addCleanup(patch.stop)

    def test_words_that_are_not_sent(self):
        self.context['model']['base_url'] = 'https://api.openai.com/v1'
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        page = self.page()
        self.assertIn('不用這些詞', page.bar.line())
        self.assertEqual(page._suggested, [], 'nothing is suggested to a model that takes no words')
        self.HOTWORDS = ('x' * 215,)        # the list is there for the next model too
        page = self.page()
        self.dictionary.hands.change('y' * 9, 'added')
        page.refresh()
        self.answered(page)
        self.switch(page, 'y' * 9).click()
        self.assertEqual(self.told(), ['x' * 215])

    def test_control_the_same_words_are_suggested_to_one_that_takes_them(self):
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        self.assertEqual(self.page()._suggested, ['Claude'])

    def test_the_limit_that_the_server_says(self):
        self.said(word_list=model_details.WordList(20, 'whisper_tokens', 'end'))
        self.HOTWORDS = ('x' * 11,)
        page = self.page()
        self.assertEqual(page.bar.line(), '提示模型：10 / 20 個 token')     # as sent: no space counts
        self.assertIn('最多能收 20 個 token', page.bar.toolTip())
        self.dictionary.hands.change('y' * 9, 'added')
        page.refresh()
        self.answered(page)
        self.switch(page, 'y' * 9).click()
        self.assertEqual(self.told(), ['x' * 11], 'it does not fit')

    def test_characters(self):
        self.said(word_list=model_details.WordList(20, 'characters'))
        for word, line in (('四個字啊', '提示模型：4 / 20 個字'), ('x' * 18, '快滿了，只剩 2 個'),
                           ('x' * 20, '放不下了：先關掉幾個'), ('x' * 25, '超過 5 個')):
            with self.subTest(word):
                self.HOTWORDS = (word,)
                page = self.page()
                self.assertIn(line, page.bar.line())
                self.assertIn('最多能收 20 個字', page.bar.toolTip())
        self.tokenizer_for.assert_not_called()

    def test_an_answer_that_comes_while_the_page_is_open(self):
        self.said()
        page = self.page()
        self.assertIn('/ 223', page.bar.line())
        self.details = self.details._replace(word_list=model_details.WordList(20, 'characters'))
        page._server_relay.send('serverAnswered')
        assert_within(self, lambda: '/ 20 個字' in page.bar.line(), 'the new limit')
        self.assertIn(page._server_relay, set(server_details._told))


class TheRoomWithoutExcludedWords(Case):
    """#507: the engines leave an excluded word out of a stored list that names it, so the page counts
    the room without it."""
    LONG = 'y' * 200
    HOTWORDS = ('Kafka', LONG)

    def setUp(self):
        super().setUp()
        self.dictionary.block(self.LONG)

    def test_the_bar(self):
        page = self.page()
        self.assertIn(f'提示模型：5 / {prompt_budget.PROMPT_CAP} 個 token', page.bar.line())
        self.assertEqual(self.told(), list(self.HOTWORDS), 'the stored list stays')

    def test_there_is_room_for_another_word(self):
        page = self.page()
        page.word_box.setText('z' * 100)
        page.add()
        self.answered(page)
        # by the switch's word: the table cuts a long one
        self.click(page, next(s for s in page.switches if s.property('word') == 'z' * 100))
        self.assertEqual(self.told(), [*self.HOTWORDS, 'z' * 100])
        self.assertIn(f'提示模型：107 / {prompt_budget.PROMPT_CAP} 個 token', page.bar.line())


class AnExcludedWordInTheStoredList(Case):
    """#507: a word that the stored list names and the dictionary excludes is not sent, so the page does
    not show it as told. Showing the page changes nothing in the list."""
    HOTWORDS = ('Kafka', 'Redis')

    def setUp(self):
        super().setUp()
        self.dictionary.add('Redis')
        self.dictionary.block('Redis')

    def redis(self, page):
        """The switch of Redis, in the view of the excluded words."""
        page.view.buttons[2].click()
        return self.switch(page, 'Redis')

    def states(self):
        return [h.state for h in self.dictionary.hands.read() if h.text == 'Redis']

    def test_it_is_not_shown_as_told(self):
        page = self.page()
        self.assertEqual(page.view.buttons[1].text(), dp.tr(dp.TOLD).format(count='1'))
        page.view.buttons[1].click()
        self.assertWords(page, 'Kafka')
        self.assertFalse(self.redis(page).isChecked())
        self.assertEqual(self.told(), ['Kafka', 'Redis'], 'the stored list stays')

    def test_included_again_the_switch_says_what_the_list_says(self):
        page = self.page()
        self.redis(page)
        self.choose(page, 'Redis')
        self.click(page, page.include_button)
        page.view.buttons[1].click()
        self.assertSwitches(page, 'Kafka', 'Redis')
        self.assertEqual(self.told(), ['Kafka', 'Redis'])

    def test_switching_it_on_and_back_leaves_the_stored_list(self):
        page = self.page()
        self.click(page, self.redis(page))
        assert_within(self, lambda: not page.undo_button.isHidden(), 'the way back')
        self.assertEqual((self.states(), self.told()), ([pd.ADDED], ['Kafka', 'Redis']))
        self.click(page, page.undo_button)
        self.assertEqual((self.states(), self.told()), ([pd.BLOCKED], ['Kafka', 'Redis']))

    def test_a_dictionary_that_does_not_take_it_leaves_the_stored_list(self):
        page = self.page()
        switch = self.redis(page)
        with mock.patch.object(pd.PersonalDictionary, 'add', side_effect=pd.HandFileError('io')):
            self.click(page, switch)
        self.assertEqual(self.told(), ['Kafka', 'Redis'])

    def test_the_other_pages_hear_that_another_list_is_sent(self):
        page = self.page()
        heard = []
        page.listsChanged.connect(lambda: heard.append(1))
        self.redis(page)
        self.choose(page, 'Redis')
        self.click(page, page.include_button)
        self.assertTrue(heard)


class ChangesOfTheDictionary(Case):
    def test_add_is_attached_to_the_field(self):
        """`ui action input` (#276): one bar, no gap, the same height; Tab goes text, then button."""
        page = self.page()
        field, button = page.word_box, page.add_button
        self.assertIs(field.action(), button)
        self.assertEqual(field.action_side(), 'right')
        self.assertEqual(button.x(), round(field.field_rect().right()))
        self.assertEqual(button.geometry().right() + 1, field.width())
        self.assertEqual((button.y(), button.height()), (0, field.height()))
        self.assertEqual(button.corners, (False, True, True, False))
        self.assertEqual(button.accessibleName() or button.text(), '加入')
        page.activateWindow()
        field.setText('Vim')            # the button is off with nothing to add (#481), and Tab skips it
        field.field.setFocus()
        QTest.keyClick(field.field, Qt.Key_Tab)
        self.assertIs(APP.focusWidget(), button)

    def test_add(self):
        page = self.page()
        page.word_box.setText('  Nginx   Plus ')
        QTest.keyClick(page.word_box.field, Qt.Key_Return)
        self.answered(page)
        self.assertEqual(self.words(page)[0], 'Nginx Plus')         # where it is seen
        self.assertSwitches(page, 'Kafka')
        self.assertIn('已加入「Nginx Plus」', self.said(page))
        self.assertEqual(page.word_box.text(), '')
        self.click(page, page.undo_button)
        self.assertWords(page, 'Kafka')

    def test_add_says_what_is_missing_or_why_not(self):
        page = self.page()
        asked = page._asked
        for typed, said in (('', '請先輸入'), ('a,b', '逗號'), ('Kafka', '已經在清單裡')):
            page.word_box.setText(typed)
            QTest.keyClick(page.word_box.field, Qt.Key_Return)
            self.assertIn(said, self.said(page))
        self.assertEqual(page._asked, asked)
        page.word_box.setText('KAFKA')          # another spelling: there already, with a way to change it
        self.assertFalse(page.add_button.isEnabled())
        self.assertEqual(self.said(page), '「KAFKA」已經在清單裡，寫法是「Kafka」。')
        self.click(page, page.respell_button)
        self.assertEqual(self.words(page), ['KAFKA'])

    def test_the_strip_follows_the_chosen_word(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.assertEqual(self.said(page), '在表格裡選一個詞，就能設為不收錄。')
        self.assertTrue(page.exclude_button.isHidden())
        self.choose(page, 'Claude')
        self.assertIn('Claude', self.said(page))
        self.assertFalse(page.exclude_button.isHidden())
        self.assertEqual(page.exclude_button.accessibleDescription(), self.said(page))
        self.choose(page, self.words(page)[0])
        QTest.keyClick(page.table, Qt.Key_Down)
        self.assertIn(self.words(page)[1], self.said(page))
        page.word_box.setText('zzz')
        self.assertIsNone(page.chosen())
        self.assertIn('選一個詞', self.said(page))
        page.word_box.setText('')
        page.view.buttons[2].click()
        self.assertEqual(self.said(page), '在表格裡選一個詞，就能重新收錄。')
        page.view.buttons[0].click()
        self.assertEqual(self.said(page), '已選「Claude」')    # it was only out of view

    def test_excluding_a_told_word_takes_both_and_undo_gives_both_back(self):
        self.HOTWORDS = ('Kafka', 'Claude', 'Vim')
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.choose(page, 'Claude')
        self.click(page, page.exclude_button)
        self.assertWords(page, 'Kafka', 'Vim')
        self.assertEqual(self.told(), ['Kafka', 'Vim'])
        self.assertEqual(self.said(page), '詞庫不再收錄「Claude」，也不再提示模型。')
        self.click(page, page.undo_button)
        self.assertWords(page, 'Claude', 'Kafka', 'Vim')
        self.assertEqual(self.told(), ['Kafka', 'Claude', 'Vim'])
        self.assertEqual(self.dictionary.hands.read(), ())

    def test_exclude_and_include_again(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.choose(page, 'Claude')
        self.click(page, page.exclude_button)
        self.assertEqual(self.said(page), '詞庫不再收錄「Claude」。')
        page.view.buttons[2].click()
        self.assertEqual(page.view.buttons[2].text(), '不收錄（1）')
        self.choose(page, 'Claude')
        self.assertTrue(page.exclude_button.isHidden())
        self.click(page, page.include_button)
        self.assertEqual(page.empty.text(), '沒有不收錄的詞。')
        page.view.buttons[0].click()
        self.assertWords(page, 'Claude', 'Kafka')

    def rc_1_file(self):
        for word, state in (('Added', 'added'), ('Blocked', 'blocked'), ('Removed', 'removed'),
                            ('Kafka', 'removed')):          # Kafka: told again since
            self.dictionary.hands.change(word, state)

    def test_a_file_of_rc_1(self):
        self.rc_1_file()
        page = self.page()
        with open(self.dictionary.hands.path, encoding='utf-8') as f:
            before = f.read()
        self.assertWords(page, 'Added', 'Kafka')
        page.view.buttons[2].click()
        self.assertWords(page, 'Blocked', 'Removed')
        with open(self.dictionary.hands.path, encoding='utf-8') as f:
            self.assertEqual(f.read(), before)              # reading rewrites nothing
        self.choose(page, 'Removed')
        self.click(page, page.include_button)
        self.assertIn(('Removed', 'added'), self.states())
        self.click(page, page.undo_button)
        self.assertIn(('Removed', 'blocked'), self.states())    # no `removed` is written
        self.assertWords(page, 'Blocked', 'Removed')

    def test_a_removed_word_that_is_told_stays_in_the_dictionary_when_switched_off(self):
        self.corrections(('用卡夫卡寫', '用Kafka寫'))      # a correction names it too
        self.rc_1_file()
        page = self.page()
        self.switch(page, 'Kafka').click()
        self.answered(page)
        self.assertWords(page, 'Added', 'Kafka')
        self.assertIn(('Kafka', 'added'), self.states())
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka'])

    def restart(self):
        """What the program reads at its next start: the configuration and the dictionary's file."""
        ConfigManager._instance = None
        self.load(self.path('config.yaml'))
        self.dictionary = pd.PersonalDictionary(
            self.path('personal-dictionary.json'), lambda: self.tmp,
            vocabulary=lambda: ConfigManager.get_config_value(*HOTWORDS))
        page = dp.DictionaryPage(self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        page.resize(900, 700)
        page.show()
        self.answered(page)
        return page

    def test_a_removed_line_of_a_told_word_counts_as_included(self):
        self.dictionary.hands.change('Kafka', 'removed')
        page = self.page()
        self.assertWords(page, 'Kafka')
        self.assertSwitches(page, 'Kafka')
        page.view.buttons[2].click()
        self.assertWords(page)

    def test_a_told_word_excluded_is_still_out_after_a_restart(self):
        self.HOTWORDS = ('Kafka', 'Vim')            # Kafka with a `removed` line of rc.1 as well
        self.dictionary.hands.change('Kafka', 'removed')
        page = self.page()
        for word in self.HOTWORDS:
            self.choose(page, word)
            self.click(page, page.exclude_button)
        page = self.restart()
        self.assertEqual(self.told(), [])
        self.assertEqual(sorted(self.states()), [('Kafka', 'blocked'), ('Vim', 'blocked')])
        self.assertWords(page)
        page.view.buttons[2].click()
        self.assertWords(page, 'Kafka', 'Vim')
        self.assertSwitches(page)

    def block_and_unblock(self, page, word):
        self.choose(page, word)
        self.click(page, page.exclude_button)
        page.view.buttons[2].click()
        self.choose(page, word)
        self.click(page, page.include_button)
        self.assertEqual(self.said(page), f'詞庫重新收錄「{word}」。')
        self.assertFalse(page.undo_button.isHidden())

    def show_all(self, page):
        page.view.buttons[0].click()        # a new view takes the offer of 「復原」 away

    def states(self):
        return [(h.text, h.state) for h in self.dictionary.hands.read()]

    def test_unblocking_a_word_added_by_hand_keeps_it(self):
        self.dictionary.hands.change('Zanzibar', 'added')
        page = self.page()
        self.block_and_unblock(page, 'Zanzibar')
        self.show_all(page)
        self.assertWords(page, 'Kafka', 'Zanzibar')
        self.assertEqual(self.states(), [('Zanzibar', 'added')])

    def test_unblocking_a_former_hotword_keeps_it(self):
        page = self.page()
        self.block_and_unblock(page, 'Kafka')
        self.show_all(page)
        self.assertWords(page, 'Kafka')
        self.assertSwitches(page)           # the model is told again only by the switch
        self.assertEqual(self.told(), [])

    def test_unblocking_a_word_used_too_seldom_to_be_named_keeps_it(self):
        self.corrections(('寫', '用Kafka寫'))       # one text: below the threshold
        page = self.page()
        self.block_and_unblock(page, 'Kafka')
        self.show_all(page)
        self.assertWords(page, 'Kafka')

    def test_unblocking_a_hand_added_word_below_the_threshold_keeps_it(self):
        """Used, but in too few texts for a source to name it: without its line it would be gone."""
        with open(self.path('corrections.jsonl'), 'w', encoding='utf-8') as f:
            for n in range(pd.MIN_TEXTS - 1):
                f.write(json.dumps({'wav': f'{n}.wav', 'action': 'accept', 'corrected': '用Zanzibar寫',
                                    'ts': f'2026-12-0{n + 1}T12:00:00+00:00'}) + '\n')
        self.dictionary.hands.change('Zanzibar', 'added')
        page = self.page()
        entry = next(e for e in page.answer.entries if e.text == 'Zanzibar')
        self.assertEqual((entry.uses, entry.corrections, entry.origins),
                         (pd.MIN_TEXTS - 1, 0, (pd.USER,)))
        self.block_and_unblock(page, 'Zanzibar')
        self.show_all(page)
        self.assertWords(page, 'Kafka', 'Zanzibar')
        self.assertEqual(self.states(), [('Zanzibar', 'added')])

    def test_unblocking_a_word_a_correction_names_leaves_no_line(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        self.block_and_unblock(page, 'Claude')
        self.show_all(page)
        self.assertWords(page, 'Claude', 'Kafka')
        self.assertEqual(self.states(), [])

    def test_undo_of_unblock_blocks_again(self):
        page = self.page()
        self.block_and_unblock(page, 'Kafka')
        self.click(page, page.undo_button)
        self.show_all(page)
        self.assertWords(page)
        self.assertEqual(self.states(), [('Kafka', 'blocked')])

    def test_the_menu_has_the_same_actions(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        self.dictionary.hands.change('Redis', 'blocked')
        page = self.page()

        def opened(word):
            row = self.words(page).index(word)
            with mock.patch.object(page.menu, 'popup') as popup:
                page.table.customContextMenuRequested.emit(
                    page.table.cell_rect(row, 2).center().toPoint())
            popup.assert_called_once()
            self.assertEqual(page.chosen().text, word)
            return {name for name, action in page.menu_actions.items() if action.isVisible()}
        self.assertEqual(opened('Claude'), {'tell', 'exclude'})
        page.menu_actions['tell'].trigger()
        self.assertEqual(self.told(), ['Kafka', 'Claude'])
        self.assertEqual(opened('Claude'), {'quiet', 'exclude'})
        page.menu_actions['quiet'].trigger()
        self.assertEqual(self.told(), ['Kafka'])
        page.menu_actions['exclude'].trigger()
        self.answered(page)
        self.assertWords(page, 'Kafka')
        page.view.buttons[2].click()
        self.assertEqual(opened('Redis'), {'tell', 'include'})
        page.menu_actions['include'].trigger()
        self.answered(page)
        self.assertEqual(opened('Claude'), {'tell', 'include'})
        page.menu_actions['tell'].trigger()
        self.answered(page)
        self.assertEqual(self.told(), ['Kafka', 'Claude'])
        self.assertTrue(page.table.isHidden())

    def test_the_menu_key_takes_the_chosen_row(self):
        page = self.page()
        with mock.patch.object(page.menu, 'popup') as popup:
            page.table.customContextMenuRequested.emit(QPoint(-1, -1))
            popup.assert_not_called()
            self.choose(page, 'Kafka')
            page.table.customContextMenuRequested.emit(QPoint(-1, -1))
            popup.assert_called_once()

    def test_a_dictionary_that_cannot_be_changed_gives_the_hotword_back(self):
        from PySide6.QtCore import QLockFile
        self.HOTWORDS = ('Kafka', 'Vim')
        page = self.page()
        other = QLockFile(self.dictionary.hands.path + '.lock')
        self.assertTrue(other.tryLock(0))
        self.addCleanup(other.unlock)
        self.dictionary.hands.LOCK_MS = 0
        self.choose(page, 'Kafka')
        self.click(page, page.exclude_button)
        self.assertIn('另一個 WhisperNib', self.said(page))
        self.assertEqual(self.told(), ['Kafka', 'Vim'])
        self.assertSwitches(page, 'Kafka', 'Vim')
        self.assertTrue(page.undo_button.isHidden())

    def test_a_dictionary_of_a_newer_version_is_said(self):
        with open(self.path('personal-dictionary.json'), 'w') as f:
            json.dump({'format': 99}, f)
        page = self.page()
        self.assertIn('較新版', self.said(page))
        self.assertEqual(self.words(page), ['Kafka'])

    def test_an_error_is_logged_without_its_text(self):
        page = self.page()
        self.choose(page, 'Kafka')
        with mock.patch.object(self.dictionary, 'entries', side_effect=KeyError('Secretword')), \
                self.assertLogs('dictionary_page', 'ERROR') as logged:
            page.refresh()
            self.answered(page)
        self.assertNotIn('Secretword', str(logged.output))
        self.assertIn('無法讀取', self.said(page))


class TheConfiguration(Case):
    def test_why_a_change_was_not_stored(self):
        self.corrections(('用cloud寫', '用Claude寫'))
        page = self.page()
        for error, said in ((utils.ConfigReadOnlyError('x'), '較新版'),
                            (utils.ConfigUnreadableError('x'), '無法讀取'), (OSError('x'), '無法寫入')):
            with mock.patch.object(ConfigManager, 'change_list', side_effect=error):
                self.switch(page, 'Claude').click()
                self.assertIn(said, self.said(page))
                self.assertFalse(self.switch(page, 'Claude').isChecked())
                self.assertTrue(page.undo_button.isHidden())
                self.choose(page, 'Kafka')
                asked = page._asked
                page.exclude_button.click()
                self.assertEqual(page._asked, asked)        # the dictionary is left alone too
        self.assertEqual(self.told(), ['Kafka'])

    def test_a_profiles_words_are_shown_and_locked(self):
        self.write(deep(lists(['Work'], ['w=>k'])), 'profiles/work.yaml')
        page = self.page(profile='work')
        self.assertFalse(page.profile_words.isHidden())
        self.assertIn('work', page.profile_words.text())
        self.assertFalse(page.profile_rules.isHidden())
        self.assertFalse(page.rules.isEnabled())
        self.assertSwitches(page, 'Work')
        before = self.saved()
        self.choose(page, 'Work')
        for act in (self.switch(page, 'Work').click, page.exclude_button.click,
                    page.scope.click):
            page.strip.say('')
            act()
            self.answered(page)
            self.assertIn('work', self.said(page))
            self.assertEqual('「Work」' in self.said(page), act != page.scope.click)
            self.assertSwitches(page, 'Work')
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.dictionary.hands.read(), ())

    def test_a_list_for_this_model_only(self):
        page = self.page()
        self.assertFalse(page.scope.isChecked())
        page.scope.click()
        page.word_box.setText('Vim')
        self.click(page, page.add_button)
        self.switch(page, 'Vim').click()
        saved = self.saved()
        self.assertEqual(at(saved, HOTWORDS), ['Kafka'])
        self.assertEqual(at(saved['model_overrides'][R32], HOTWORDS), ['Kafka', 'Vim'])
        page.scope.click()
        self.assertNotIn('model_overrides', self.saved())
        self.assertSwitches(page, 'Kafka')
        self.click(page, page.undo_button)
        self.assertEqual(at(self.saved()['model_overrides'][R32], HOTWORDS), ['Kafka', 'Vim'])
        self.assertTrue(page.scope.isChecked())
        page.scope.click()
        page.scope.click()
        self.click(page, page.undo_button)
        self.assertNotIn('model_overrides', self.saved())
        self.assertFalse(page.scope.isChecked())

    def test_an_outside_change_is_shown_when_the_window_is_looked_at_again(self):
        page = self.page()
        heard = []
        page.listsChanged.connect(lambda: heard.append(1))      # the links of the other pages count
        self.write(deep(self.data, lists(['Vim'], ['x=>y'])))
        QApplication.sendEvent(page, QEvent(QEvent.WindowActivate))
        self.answered(page)
        self.assertSwitches(page, 'Vim')
        self.assertEqual(page.rules.value(), ['x=>y'])
        self.assertEqual(heard, [1])

    def test_a_word_only_the_models_own_list_named_stays(self):
        page = self.page({'model_overrides': {R32: lists(['Kafka', 'Zed'])}})
        self.assertTrue(page.scope.isChecked())
        page.scope.click()
        self.answered(page)
        page.refresh()                          # the sources name the word no longer
        self.answered(page)
        self.assertSwitches(page, 'Kafka')
        self.assertWords(page, 'Kafka', 'Zed')

    def test_no_list_of_its_own_without_a_known_model(self):
        page = self.page()
        with mock.patch.object(ConfigManager, 'get_scope', return_value=('global', None, None)):
            page.scope.click()
        self.assertEqual(self.said(page), dp.tr(dp.NO_MODEL))
        self.assertFalse(page.scope.isChecked())
        self.assertNotIn('model_overrides', self.saved())


class AWordThatCannotBeKept(Case):
    """A word that only the hotwords name is switched off and the dictionary's file cannot be
    written: nothing has happened."""
    HOTWORDS = ('Vim', 'Kafka', 'Zed')

    def unwritable(self, *states):
        """The dictionary's file cannot be written (for these states only, when given)."""
        change = self.dictionary.hands.change

        def broken(text, state, *args, **kwargs):
            if not states or state in states:
                raise pd.HandFileError('io')
            return change(text, state, *args, **kwargs)
        return mock.patch.object(self.dictionary.hands, 'change', side_effect=broken)

    def read_only_config(self):
        return mock.patch.object(ConfigManager, 'change_list', side_effect=OSError('x'))

    def assertPutBack(self, page):
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertTrue(page.undo_button.isHidden())
        self.assertEqual(self.told(), list(self.HOTWORDS))

    def test_the_switch_goes_back_on_and_the_word_to_its_place(self):
        page = self.page()
        order = self.words(page)
        with self.unwritable():
            self.switch(page, 'Kafka').click()
            self.answered(page)
        self.assertPutBack(page)
        self.assertEqual(self.words(page), order)
        self.assertSwitches(page, *self.HOTWORDS)

    def test_a_swap_goes_back_whole(self):
        self.HOTWORDS = tuple(c * 53 for c in 'abcd')
        self.dictionary.hands.change('Kubernetes', 'added')
        page = self.page()
        self.switch(page, 'Kubernetes').click()
        with self.unwritable():
            self.click(page, page.swap_buttons[1])
        self.assertPutBack(page)
        self.assertEqual({s.property('word') for s in page.switches if s.isChecked()},
                         set(self.HOTWORDS))        # the table cuts words this long

    def test_the_switch_for_one_model_goes_back_with_its_list(self):
        own = ['Zed', 'Qux', 'Kafka']
        page = self.page({'model_overrides': {R32: lists(own)}})
        with self.unwritable():
            page.scope.click()
            self.answered(page)
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertTrue(page.scope.isChecked())
        self.assertEqual(at(self.saved()['model_overrides'][R32], HOTWORDS), own)
        self.assertSwitches(page, *own)

    def test_the_configuration_cannot_be_written_back_either(self):
        page = self.page()
        with self.unwritable():
            self.switch(page, 'Kafka').click()
            with self.read_only_config():
                self.answered(page)
        self.assertEqual(self.said(page),
                         '模型不再被提示「Kafka」，詞庫裡也沒有它。要保留的話請重新加入。')
        self.assertTrue(page.undo_button.isHidden())
        self.assertEqual(self.told(), ['Vim', 'Zed'])

    def test_a_word_switched_on_again_meanwhile_is_left_as_it_is(self):
        page = self.page()
        with self.unwritable():
            self.switch(page, 'Kafka').click()
            self.switch(page, 'Kafka').click()
            self.answered(page)
        self.assertEqual(self.told(), ['Vim', 'Zed', 'Kafka'])
        self.assertIn('現在會提示模型', self.said(page))
        self.assertFalse(page.undo_button.isHidden())

    def test_a_second_switching_off_meanwhile_is_taken_back_once(self):
        page = self.page()
        with self.unwritable():
            for _ in range(3):              # off, on, off
                self.switch(page, 'Kafka').click()
            self.answered(page)
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertEqual(self.told(), ['Vim', 'Zed', 'Kafka'])

    def test_a_word_blocked_meanwhile_is_not_told_again(self):
        page = self.page()
        with self.unwritable('added'):
            self.switch(page, 'Kafka').click()
            self.choose(page, 'Kafka')
            self.click(page, page.exclude_button)
        self.assertEqual(self.said(page), '詞庫不再收錄「Kafka」。')
        self.assertEqual(self.told(), ['Vim', 'Zed'])
        self.assertEqual([(h.text, h.state) for h in self.dictionary.hands.read()],
                         [('Kafka', 'blocked')])

    def test_the_list_of_one_model_chosen_meanwhile_is_not_touched(self):
        page = self.page()
        with self.unwritable():
            self.switch(page, 'Kafka').click()
            page.scope.click()
            self.answered(page)
        self.assertIn('詞庫裡也沒有它', self.said(page))
        self.assertEqual(at(self.saved()['model_overrides'][R32], HOTWORDS), ['Vim', 'Zed'])
        self.assertEqual(at(self.saved(), HOTWORDS), ['Vim', 'Zed'])


class ANewSpelling(Case):
    """Typing a word the model is told with other capitals changes what the model is told."""
    HOTWORDS = ('Vim', 'Github', 'Zed')
    CHANGED = '「GitHub」的寫法改好了，提示模型的詞也一起改了。'

    def type(self, page, word, answers=True):
        page.word_box.setText(word)
        page.respell_button.click()
        if answers:
            self.answered(page)

    def spellings(self, page):
        page.view.buttons[0].click()
        return sorted(self.words(page))

    def test_the_hotword_is_replaced_at_its_place_and_undo_brings_both_back(self):
        self.dictionary.hands.change('Github', 'added')
        page = self.page()
        self.type(page, 'GitHub')
        self.assertEqual(self.told(), ['Vim', 'GitHub', 'Zed'])
        self.assertEqual(self.said(page), self.CHANGED)
        self.assertEqual(page.word_box.text(), '')
        self.assertSwitches(page, 'Vim', 'GitHub', 'Zed')
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Vim', 'Github', 'Zed'])
        self.assertEqual(self.spellings(page), ['Github', 'Vim', 'Zed'])

    def test_a_word_only_the_hotwords_named(self):
        page = self.page()
        self.type(page, 'GitHub')
        self.assertEqual(self.told(), ['Vim', 'GitHub', 'Zed'])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Vim', 'Github', 'Zed'])
        self.assertEqual(self.dictionary.hands.read(), ())

    def test_two_capitals_in_the_list_become_one_at_the_first_place(self):
        self.HOTWORDS = ('Github', 'Vim', 'GITHUB')
        page = self.page()
        self.type(page, 'GitHub')
        self.assertEqual(self.told(), ['GitHub', 'Vim'])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Github', 'Vim', 'GITHUB'])

    def test_a_word_that_is_not_told_changes_in_the_dictionary_only(self):
        self.dictionary.hands.change('Redis', 'added')
        page = self.page()
        self.type(page, 'REDIS')
        self.assertEqual(self.told(), list(self.HOTWORDS))
        self.assertEqual(self.spellings(page), ['Github', 'REDIS', 'Vim', 'Zed'])
        self.assertIn('打開它的開關', self.said(page))

    def test_a_profiles_word_is_not_changed(self):
        self.write(deep(lists(['Github'])), 'profiles/work.yaml')
        page = self.page(profile='work')
        before = self.saved()
        self.type(page, 'GitHub')
        self.assertIn('work', self.said(page))
        self.assertEqual(self.saved(), before)
        self.assertEqual(self.dictionary.hands.read(), ())
        self.assertEqual(page.word_box.text(), 'GitHub')

    def test_a_configuration_that_cannot_be_written_changes_nothing(self):
        page = self.page()
        with mock.patch.object(ConfigManager, 'change_list',
                               side_effect=utils.ConfigReadOnlyError('x')):
            self.type(page, 'GitHub')
        self.assertIn('較新版', self.said(page))
        self.assertEqual(self.told(), list(self.HOTWORDS))
        self.assertEqual(self.dictionary.hands.read(), ())
        self.assertEqual(page.word_box.text(), 'GitHub')

    def test_a_spelling_that_does_not_fit_is_refused(self):
        filler = 'x' * (prompt_budget.PROMPT_CAP - len(', git hub'))
        self.HOTWORDS = (filler, 'git hub')
        self.dictionary.hands.change('git hub', 'added')
        page = self.page()
        self.type(page, 'Git hub')              # as long: fits
        self.assertEqual(self.told(), [filler, 'Git hub'])
        self.write(deep(self.data, lists([filler + 'y', 'git hub'], self.RULES)))
        page.visit()
        self.answered(page)
        before = self.saved()
        with mock.patch.object(page, '_count', side_effect=lambda text: len(text) + text.count('H')):
            self.type(page, 'git Hub')
        self.assertIn('放不下', self.said(page))
        self.assertEqual(self.saved(), before)
        self.assertTrue(all(b.isHidden() for b in page.swap_buttons))

    def unwritable(self):
        return mock.patch.object(self.dictionary.hands, 'change',
                                 side_effect=pd.HandFileError('io'))

    def test_the_hotword_goes_back_when_the_dictionary_cannot_be_written(self):
        page = self.page()
        with self.unwritable():
            self.type(page, 'GitHub')
            self.answered(page)
        self.assertIn('詞庫檔案，這次沒有儲存', self.said(page))
        self.assertTrue(page.undo_button.isHidden())
        self.assertEqual(self.told(), list(self.HOTWORDS))

    def test_neither_file_can_take_it_back(self):
        page = self.page()
        with self.unwritable():
            self.type(page, 'GitHub', answers=False)
            with mock.patch.object(ConfigManager, 'change_list', side_effect=OSError('x')):
                self.answered(page)
        self.assertEqual(self.said(page), '模型現在用「GitHub」這個寫法，但詞庫沒能改成這個寫法。')
        self.assertEqual(self.told(), ['Vim', 'GitHub', 'Zed'])

    def test_a_word_switched_off_meanwhile_stays_off(self):
        self.dictionary.hands.change('Github', 'added')
        page = self.page()
        with self.unwritable():
            self.type(page, 'GitHub', answers=False)
            self.switch(page, 'Github').click()
            self.answered(page)
        self.assertEqual(self.told(), ['Vim', 'Zed'])
        self.assertIn('不再提示', self.said(page))     # the newer action's sentence stays
        self.assertFalse(page.undo_button.isHidden())


class UndoAfterAnotherModel(Case):
    """「復原」 takes back a change of the list the model used then, never of another one."""
    OWN = ('Kafka', 'Claude')

    def switched_off(self, **over):
        page = self.page(over)
        self.switch(page, 'Claude' if over else 'Kafka').click()
        self.answered(page)
        self.assertFalse(page.undo_button.isHidden(), 'there is something to take back')
        return page

    def own_list(self):
        return self.switched_off(model_overrides={R32: lists(self.OWN)})

    def other_model(self):
        ConfigManager.set_config_value('/models/ggml-some-other-model.bin', *MODEL_PATH)
        ConfigManager.save_config()

    def test_it_is_gone_when_the_page_comes_back(self):
        page = self.own_list()
        self.other_model()
        page.hide()
        page.show()
        self.answered(page)
        self.assertTrue(page.undo_button.isHidden())
        self.assertNotIn('Claude', self.said(page))

    def test_pressed_before_the_page_saw_the_change_it_touches_nothing(self):
        page = self.own_list()
        self.other_model()
        page.undo_button.click()
        self.answered(page)
        self.assertEqual(self.told(), ['Kafka'])
        self.assertNotIn('已復原', self.said(page))
        self.assertTrue(page.undo_button.isHidden())

    def test_two_models_of_one_list_keep_it(self):
        page = self.switched_off()
        self.other_model()
        page.hide()
        page.show()
        self.answered(page)
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka'])

    def test_a_rule_is_of_every_model(self):
        page = self.page({'model_overrides': {R32: lists(self.OWN)}})
        page.show_tab('rules')
        page.rules.remove_row(0)
        page.rules.flush()
        self.other_model()
        page.hide()
        page.show()
        self.answered(page)
        page.show_tab('words')
        page.show_tab('rules')
        page.undo_button.click()
        self.answered(page)
        self.assertEqual(at(self.saved(), RULES), list(self.RULES))


class TheRules(Case):
    RULES = ('Darker=>Docker', '~git lab=>GitLab')

    def rules_page(self, **options):
        page = self.page(**options)
        page.show_tab('rules')
        self.assertIs(page.stack.currentWidget(), page.rules.parentWidget())
        return page

    def stored(self):
        return at(self.saved(), RULES)

    def add(self, page, wrong, right):
        for (_, edit), text in zip(page.rules.add_inputs, (wrong, right)):
            edit.setText(text)
        page.rules.add_button.click()
        page.rules.flush()

    def test_each_change_is_stored_and_can_be_undone(self):
        page = self.rules_page()
        self.assertEqual(self.said(page), '每次改動都會立刻儲存，也可以復原。')
        self.add(page, 'cooper', 'Kubernetes')
        self.assertEqual(self.stored(), [*self.RULES, 'cooper=>Kubernetes'])
        self.assertEqual(self.said(page), '已儲存規則。')
        page.rules.remove_row(0)
        page.rules.flush()
        self.assertEqual(self.stored(), ['~git lab=>GitLab', 'cooper=>Kubernetes'])
        self.click(page, page.undo_button)
        self.assertEqual(self.stored(), [*self.RULES, 'cooper=>Kubernetes'])
        self.assertEqual(page.rules.value(), self.stored())

    def test_a_wrong_rule_is_not_stored_and_not_taken_away(self):
        page = self.rules_page()
        page.rules.set_cell(1, 0, '')
        page.rules.flush()
        self.assertEqual(self.stored(), list(self.RULES))
        self.assertIn('沒有儲存', self.said(page))
        page.visit()
        self.assertEqual(page.rules.rows()[1][0], '')
        page.rules.set_cell(1, 0, 'gitlab')
        page.rules.flush()
        self.assertEqual(self.stored(), ['Darker=>Docker', '~gitlab=>GitLab'])

    def test_a_rule_that_could_not_be_stored_goes_back(self):
        page = self.rules_page()
        with mock.patch.object(ConfigManager, 'change_list', side_effect=OSError('x')):
            page.rules.remove_row(0)
            page.rules.flush()
        self.assertIn('無法寫入', self.said(page))
        self.assertEqual(page.rules.value(), list(self.RULES))

    def test_the_list_takes_the_height_of_the_page(self):
        self.RULES = tuple(f'wrong{n}=>right{n}' for n in range(35))
        page = self.rules_page()
        APP.processEvents()
        heights = []
        for height in (600, 900):
            page.resize(900, height)
            APP.processEvents()
            heights.append(page.rules.view.height())
            below = page.rules.view.mapTo(page, QPoint(0, page.rules.view.height())).y()
            self.assertLess(page.strip.y() - below, 20)
        self.assertGreater(heights[1], heights[0] + 250)
        self.assertLess(page.rules.add_button.mapTo(page, QPoint()).y(),
                        page.rules.view.mapTo(page, QPoint()).y())
        self.assertEqual(page.rules.count_label.text(), '共 35 條規則')

    def test_the_columns_say_what_they_mean(self):
        page = self.rules_page()
        tips = [page.rules.view.headerItem().toolTip(c) for c in range(3)]
        self.assertTrue(all(tips))
        self.assertEqual([edit.accessibleDescription() for _, edit in page.rules.add_inputs], tips[:2])
        self.assertEqual(page.rules.add_toggles[2].accessibleDescription(), tips[2])


class Suggestions(Case):
    def suggested(self, page):
        return [b.text() for b in page.suggestion_buttons if not b.isHidden()]

    def test_one_click_tells_the_model(self):
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用Redis寫'), times=2)
        page = self.page()
        self.assertEqual(self.suggested(page), ['Claude', 'Redis'])
        self.assertEqual(self.told(), ['Kafka'])
        self.click(page, page.suggestion_buttons[0])
        self.assertEqual(self.told(), ['Kafka', 'Claude'])
        self.assertEqual(self.suggested(page), ['Redis'])
        self.click(page, page.undo_button)
        self.assertEqual(self.suggested(page), ['Claude', 'Redis'])

    def test_its_title_is_a_label_that_says_what_it_is_for(self):
        """#460: no dividing header, whose line would take in the table below."""
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        page = self.page()
        title = page.suggestions.findChild(QLabel, 'dictionary_suggestions_title')
        self.assertEqual(title.text(), dp.tr(dp.SUGGESTIONS))
        self.assertEqual((title.toolTip(), title.accessibleDescription()), (dp.tr(dp.SUGGESTIONS_TIP),) * 2)
        self.assertEqual(page.suggestions.findChildren(DividingHeader), [])

    def test_nothing_is_suggested_for_a_profiles_list(self):
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        self.write(lists(['Work']), 'profiles/work.yaml')
        self.assertEqual(self.suggested(self.page(profile='work')), [])

    def test_a_visit_that_brings_nothing_new_counts_no_tokens(self):
        """#489: each count runs on the GUI thread, one for each word that could be suggested."""
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用Redis寫'), times=2)
        with mock.patch.object(prompt_budget, 'length_in', side_effect=prompt_budget.length_in) as counted:
            page = self.page()
            self.assertGreater(counted.call_count, 0, 'the control: the first look counts')
            counted.reset_mock()
            page.hide()
            page.show()
            self.answered(page)
            self.assertEqual(counted.call_count, 0)
            self.assertEqual(self.suggested(page), ['Claude', 'Redis'])
            self.click(page, page.suggestion_buttons[1])
            self.assertGreater(counted.call_count, 0, 'a list not counted before: counted now')
            self.assertEqual(self.suggested(page), ['Claude'])

    def test_another_tokenizer_counts_again(self):
        """#489: the counts are those of one model."""
        self.corrections(('用cloud寫', '用Claude寫'), times=2)
        page = self.page()
        before = page.bar.line()

        class Twice(FakeTokenizer):
            def encode(self, text, add_special_tokens):
                return types.SimpleNamespace(ids=text[1:] * 2)

        self.tokenizer_for.return_value = Twice()
        page.refresh()
        self.answered(page)
        self.assertNotEqual(page.bar.line(), before)

    def test_nothing_to_suggest_takes_no_room(self):
        page = self.page()
        self.assertTrue(page.suggestions.isHidden())

    def test_a_narrow_page_shows_one_row_and_the_rest_on_demand(self):
        words = [f'Word{c}' for c in 'ABCDEFGHIJ']
        self.corrections(*((f'用{n}號寫', f'用{word}寫') for n, word in enumerate(words)), times=2)
        page = self.page()
        eight = self.suggested(page)
        self.assertEqual(len(eight), dp.SUGGESTED)
        self.assertTrue(page.more_suggestions.isHidden())
        page.resize(500, 700)
        APP.processEvents()
        few = self.suggested(page)
        self.assertEqual(few, eight[:len(few)])
        self.assertIn(len(few), range(1, 7))
        self.assertEqual(page.more_suggestions.text(), f'更多（{8 - len(few)}）')
        first, more = page.suggestion_buttons[0], page.more_suggestions
        self.assertEqual(more.y(), first.y())                   # one row, and full
        self.assertGreater(more.geometry().right() + first.width() + page._gap, page._room())
        more.click()
        self.assertEqual(self.suggested(page), eight)
        self.assertIs(page.focusWidget(), page.suggestion_buttons[len(few)])    # the first new one
        self.assertTrue(page.more_suggestions.isHidden())
        self.click(page, page.suggestion_buttons[0])            # the ninth moves up
        self.assertEqual(self.suggested(page)[:7], eight[1:])
        self.assertEqual(len(self.suggested(page)), 8)
        page.hide()
        page.show()
        self.answered(page)
        self.assertEqual(len(self.suggested(page)), len(few))
        page.resize(900, 700)
        self.assertEqual(len(self.suggested(page)), 8)

    def test_no_button_for_the_rest_when_one_row_holds_them(self):
        self.corrections(('用零號寫', '用Vim寫'), ('用一號寫', '用Go寫'), times=2)
        page = self.page()
        page.resize(500, 700)
        self.assertEqual(len(self.suggested(page)), 2)
        self.assertTrue(page.more_suggestions.isHidden())


class WordsOfTheInputMethod(Case):
    """The row for the words taught to Chewing (#439): the switch, and at the right end how many there are."""

    def setUp(self):
        super().setUp()
        self.file = self.path(os.path.join('v4', 'user_dict.csv'))
        self.taught = imw.ChewingWords(lambda: ConfigManager.get_config_value(*imw.SETTING), lambda: [self.file])

    def put(self, text='雲杉筆,ㄩㄣˊ ㄕㄢ ㄅㄧˇ,0\n湛予禾,ㄓㄢˋ ㄩˇ ㄏㄜˊ,0\n湛,ㄓㄢˋ,0\n'):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        with open(self.file, 'w', encoding='utf-8') as f:
            f.write(text)

    def says(self, page, text, detail='', level='normal'):
        state = page.taught_block.state
        self.assertEqual((state.text(), state.toolTip(), state.property(NOTE_LEVEL)), (text, detail, level))

    def test_off_it_says_nothing_and_opens_nothing(self):
        self.put()
        with mock.patch.object(imw, 'open_shared', side_effect=AssertionError('opened')):
            page = self.page(taught=self.taught)
            self.assertFalse(page.taught_block.isHidden())
            self.assertFalse(page.taught.isChecked())
            self.says(page, '')

    def test_a_click_reads_it_and_stores_the_choice_at_once(self):
        self.put()
        page = self.page(taught=self.taught)
        changed = []
        page.listsChanged.connect(lambda: changed.append(1))
        page.taught.click()
        self.says(page, '讀取中')
        self.answered(page)
        self.says(page, '2 個詞', OFFERED)
        switch = QAccessible.queryAccessibleInterface(page.taught)
        self.assertEqual(switch.text(QAccessible.Text.Name), '直接讀取新酷音的詞')
        self.assertTrue(switch.text(QAccessible.Text.Description).startswith('2 個詞 ' + OFFERED))
        self.assertIs(at(self.saved(), imw.SETTING), True)
        self.assertEqual(changed, [], 'the lists of the settings pages did not change')
        shown = ' '.join(label.text() for label in page.findChildren(QLabel))
        self.assertNotIn('雲杉筆', shown, 'how many, never which')
        self.assertNotIn('雲杉筆', ' '.join(self.words(page)))
        page.taught.click()
        self.says(page, '')
        self.answered(page)
        self.says(page, '')
        self.assertIs(at(self.saved(), imw.SETTING), False)

    def test_who_has_no_chewing_does_not_see_it(self):
        page = self.page(taught=self.taught)
        self.assertTrue(page.taught_block.isHidden())
        self.put()
        page.refresh()
        self.answered(page)
        self.assertFalse(page.taught_block.isHidden(), 'control')

    def test_switched_on_it_stays_in_view_whatever_is_found(self):
        page = self.page({'misc': {'input_method_words': True}}, taught=self.taught)
        self.assertEqual((page.taught_block.isHidden(), page.taught.isChecked()), (False, True))
        self.says(page, '0 個詞', '這台電腦沒有新酷音的詞庫。')
        for text, said in (('湛,ㄓㄢˋ,0\n', ('0 個詞', '新酷音的詞庫裡還沒有可以提供的詞。')),
                           ('雲杉筆\n', ('格式不明', 'WhisperNib 看不懂這一版新酷音的詞庫。', 'error'))):
            self.put(text)
            page.refresh()
            self.answered(page)
            self.says(page, *said)
        with mock.patch.object(imw, 'read_words', side_effect=OSError()):
            self.put()
            page.refresh()
            self.answered(page)
            self.says(page, '無法讀取', '剛才讀不到新酷音的詞庫。', 'error')

    def test_without_the_candidate_list_there_is_no_switch(self):
        self.put()
        self.assertTrue(self.page().taught_block.isHidden())

    def test_a_page_that_is_prepared_early_has_it_before_the_visit_is_answered(self):
        """#409: and the preparation opens the file only while the switch is on."""
        self.put()
        for on, said in ((False, ''), (True, '2 個詞')):
            with self.subTest(on=on):
                self.start({'misc': {'input_method_words': on}})
                page = dp.DictionaryPage(self.dictionary, lambda: self.context, taught=self.taught)
                self.addCleanup(self.drop, page)
                page.resize(900, 700)
                with mock.patch.object(imw, 'open_shared', wraps=imw.open_shared) as opened:
                    page.ask_early()
                    assert_within(self, lambda: page._early_answer is not None, 'the early answer')
                    list(page.show_early())
                    self.assertEqual(opened.called, on)
                self.assertEqual(
                    (page.taught_block.isHidden(), page.taught.isChecked(), page.taught_block.state.text()),
                    (False, on, said))
                self.assertIs(ConfigManager.get_config_value(*imw.SETTING), on, 'shown, not switched')

    def test_a_file_that_cannot_be_written_leaves_the_switch_as_it_was(self):
        self.put()
        page = self.page(taught=self.taught)
        with mock.patch.object(ConfigManager, 'save_config', side_effect=PermissionError()):
            page.taught.click()
        self.assertFalse(page.taught.isChecked())
        self.assertIs(ConfigManager.get_config_value(*imw.SETTING), False)
        self.assertEqual(page.strip.text(), dp.tr(dp.CONFIG_IO))


class TaughtDirectly(Case):
    """The switch that reads the file of Microsoft Bopomofo itself (#439). Invented words; no Windows."""

    TITLE = '直接讀取微軟注音的詞'

    def setUp(self):
        super().setUp()
        self.file = self.path('TCEUDP.UPT')
        self.read, self.person, self.tool = [], True, False

        def guarded(path, size):
            self.read.append(path)
            with open(path, 'rb') as f:
                return f.read(size + 1)
        for owner, name, value in ((bt, 'offered_here', lambda: True), (bt, 'place', lambda: self.file),
                                   (bt, 'read_guarded', guarded), (bt, 'tool_runs', lambda: self.tool),
                                   (bt, 'of_the_person', lambda: self.person), (bopomofo_block, 'LATER_MS', 20)):
            patch = mock.patch.object(owner, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.direct = bt.TaughtDirectly(bt.file_in_use)
        self.addCleanup(self.join)

    def join(self):
        for thread in threading.enumerate():
            if thread.name == bt._OwnFile.THREAD:
                thread.join(20)

    def put(self, data):
        with open(self.file, 'wb') as f:
            f.write(data)
        os.utime(self.file, (1, 1))

    def block(self, on=None, **more):
        page = self.page({} if on is None else {'misc': {'bopomofo_direct': on}}, direct=self.direct, **more)
        return page, page.bopomofo_direct

    def says(self, block, text, detail='', level='normal'):
        assert_within(self, lambda: (block.state.text(), block.state.toolTip()) == (text, detail), text + detail)
        self.assertEqual(block.state.property(NOTE_LEVEL), level)

    def test_off_opens_nothing_and_on_reads(self):
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        page, block = self.block()
        self.assertEqual((block.switch.isChecked(), block.switch.text()), (False, self.TITLE))
        self.assertIn('不會改動它', block.switch.toolTip())
        self.says(block, '')
        self.assertEqual((self.direct.terms(), self.read), ((), []))
        block.switch.click()
        self.assertIs(at(self.saved(), bt.SETTING), True)
        self.says(block, '2 個詞', OFFERED)
        self.assertEqual((len(self.direct.terms()), len(self.read)), (2, 1))
        shown = ' '.join(label.text() for label in page.findChildren(QLabel)) + ' '.join(self.words(page))
        for term in self.direct.terms():
            self.assertNotIn(term.text, shown, 'how many, never which')
        block.switch.click()
        self.assertIs(at(self.saved(), bt.SETTING), False)
        self.says(block, '')
        self.assertEqual((self.direct.terms(), len(self.read)), ((), 1))
        self.assertFalse(block._timer.isActive())

    def test_what_it_says_when_there_are_none(self):
        page, block = self.block(on=True)
        self.says(block, '0 個詞', '微軟注音裡還沒有可以提供的詞。')
        self.person = False
        block.look()
        self.says(block, '帳號不同', 'WhisperNib 是用別的 Windows 帳號執行的，所以不會讀取這些詞。')
        self.assertTrue(block.switch.isChecked(), 'the choice of the person stays')

    def test_it_is_read_by_itself_when_the_tool_is_closed(self):
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        self.tool = True
        page, block = self.block(on=True)
        self.says(block, '暫時無法讀取', '現在還不能讀取，等一下會再試。')
        self.assertEqual(self.read, [])
        self.tool = False
        self.says(block, '2 個詞', OFFERED)
        self.assertFalse(block._timer.isActive(), 'and then it rests')

    def test_a_form_that_is_not_known_and_a_fault_are_errors(self):
        self.put(b'something else')
        page, block = self.block(on=True)
        self.says(block, '格式不明', 'WhisperNib 不認得這一版微軟注音存放詞的格式。', 'error')
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        with mock.patch.object(bt, 'read_guarded', side_effect=OSError()):
            block.look()
            self.says(block, '無法讀取', '讀不到微軟注音的詞。', 'error')

    STATES = 'none', 'reading', 'read', 'waiting', 'other account', 'unreadable', 'unknown'

    def test_every_state_has_its_words(self):
        for kind, count in itertools.product(self.STATES, (0, 3)):
            text, detail, _level = bopomofo_block.direct_says(bt.State(kind, count), True)
            self.assertTrue(text)
            self.assertNotIn('{', text + detail)
            self.assertEqual(bopomofo_block.direct_says(bt.State(kind, count), False), ('', '', 'normal'))

    def test_words_that_were_left_out_or_are_held_are_told_in_the_tooltip(self):
        for state, said in ((bt.State('read', 5, 2),
                             ('5 個詞', OFFERED + '有 2 個詞的讀音無法辨認，沒有使用。', 'normal')),
                            (bt.State('waiting', 5),
                             ('暫時無法讀取', '現在還不能讀取，等一下會再試。先用上次讀到的 5 個詞。', 'normal')),
                            (bt.State('unreadable', 5),
                             ('無法讀取', '讀不到微軟注音的詞。先用上次讀到的 5 個詞。', 'error'))):
            self.assertEqual(bopomofo_block.direct_says(state, True), said)
        self.addCleanup(i18n.install, 'zh_TW', APP, TRANSLATIONS)
        i18n.install('en', APP, TRANSLATIONS)
        self.assertEqual([bopomofo_block.direct_says(bt.State('read', n), True)[0] for n in (0, 1, 2)],
                         ['0 words', '1 word', '2 words'])

    def test_a_screen_reader_gets_the_title_and_what_stands_at_the_right_end(self):
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        page, block = self.block(on=True)
        self.says(block, '2 個詞', OFFERED)
        switch = QAccessible.queryAccessibleInterface(block.switch)
        self.assertEqual(switch.text(QAccessible.Text.Name), self.TITLE)
        self.assertTrue(switch.state().checked)
        self.assertTrue(switch.text(QAccessible.Text.Description).startswith('2 個詞 ' + OFFERED))
        self.assertIn('不會改動它', switch.text(QAccessible.Text.Description))
        block.say('無法讀取', '讀不到微軟注音的詞。', 'error')
        self.assertTrue(switch.text(QAccessible.Text.Description).startswith('無法讀取 讀不到微軟注音的詞。'))

    def test_without_the_source_there_is_no_switch(self):
        self.assertIsNone(self.page().bopomofo_direct)

    def test_a_setting_that_can_not_be_stored_stays_as_it_was(self):
        page, block = self.block()
        with mock.patch.object(ConfigManager, 'save_config', side_effect=PermissionError()):
            block.switch.click()
        self.assertFalse(block.switch.isChecked())
        self.assertEqual(page.strip.text(), dp.tr(dp.CONFIG_IO))
        with mock.patch.object(ConfigManager, 'profile_setting', return_value='work'):
            block.switch.click()
        self.assertFalse(block.switch.isChecked())
        self.assertIn('work', page.strip.text())

    def test_while_it_is_off_the_file_is_not_watched(self):
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        self.tool = True            # asked again and again, while it is on
        page, block = self.block(on=True)
        assert_within(self, block._timer.isActive, 'control: the block asks again')
        block.switch.click()
        assert_within(self, lambda: not block._timer.isActive(), 'the block rests')
        with mock.patch.object(bt.os, 'stat', wraps=os.stat) as stat:
            APP.sendEvent(page, QEvent(QEvent.WindowActivate))
            wait_out_timers(self, 20)
        self.assertNotIn(mock.call(self.file), stat.mock_calls)
        self.assertFalse(block._timer.isActive())

    def hang(self, *_):
        self.release.wait(120)
        raise bt.NotNow

    def hanging(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)       # before `join`
        self.put(test_bopomofo_taught.WRITTEN_BY_WINDOWS)
        return mock.patch.object(bt, 'read_guarded', self.hang)

    def test_a_reading_that_hangs_does_not_hold_up_the_window(self):
        waits, real_wait, gui = [], threading.Event.wait, threading.current_thread()

        def wait(event, timeout=None):
            if threading.current_thread() is gui:
                waits.append(event)
            return real_wait(event, timeout)
        with self.hanging():
            with mock.patch.object(threading.Event, 'wait', wait):
                page, block = self.block(on=True)
                self.says(block, '讀取中')
                APP.sendEvent(page, QEvent(QEvent.WindowActivate))
                self.assertTrue(self.direct.busy(), 'control: it still hangs')
                look = self.direct._file._ended
                self.assertNotIn(look, waits, 'the window does not wait for the look at all')
                self.direct._file._late = False
                self.direct.terms()
                self.assertIn(look, waits, 'control: a wait would be seen')
            self.assertEqual(self.words(page), ['Kafka'], 'the other words are there')

    def test_a_hidden_page_does_not_go_on_asking(self):
        with self.hanging(), mock.patch.object(bopomofo_block, 'SOON_MS', 1), \
                mock.patch.object(bopomofo_block, 'LATER_MS', 1):
            page, block = self.block(on=True)
            assert_within(self, lambda: block._asked > bopomofo_block.SOON + 3, 'control: it goes on asking')
            page.hide()
            assert_within(self, lambda: not block._timer.isActive(), 'the end of the questions')

    def test_a_page_that_is_dropped_while_the_file_hangs_dies(self):
        self.start({'misc': {'bopomofo_direct': True}})
        with self.hanging():
            page = dp.DictionaryPage(self.dictionary, lambda: self.context, direct=self.direct)
            self.addCleanup(page._executor.shutdown, wait=True)
            page.show()
            assert_within(self, self.direct.busy, 'the look')
            gone = []
            page.destroyed.connect(lambda *_: gone.append(1))
            del page
            gc.collect()
            self.assertEqual(gone, [1])
            self.assertTrue(self.direct.busy(), 'control')


class OneBox(Case):
    """#481: one box searches and adds."""
    HOTWORDS = ('GitHub',)

    def put(self, page, text):
        page.word_box.setText(text)

    def enter(self, page):
        QTest.keyClick(page.word_box.field, Qt.Key_Return)

    def marked(self, page):
        row = page.table.active_row()
        return None if row is None else page.table.cell(row, 1)

    def test_one_box_with_the_add_button_at_its_end(self):
        page = self.page()
        boxes = [w for w in page.area.findChildren(TextInput) if w.isVisible()]
        self.assertEqual(boxes, [page.word_box])
        self.assertIs(page.word_box.action(), page.add_button)
        self.assertEqual(page.word_box.field.placeholderText(), '搜尋或加入詞')
        self.assertEqual(page.word_box.field.accessibleName(), '搜尋或加入詞')

    def test_nothing_in_the_box(self):
        page = self.page()
        self.assertFalse(page.add_button.isEnabled())
        self.assertEqual(page.add_button.toolTip(), '請先輸入要加入的詞。')
        self.assertEqual(page.word_box.field.accessibleDescription(), '')

    def test_a_part_of_a_word_filters_and_can_still_be_added(self):
        page = self.page()
        self.put(page, 'git')
        self.assertWords(page, 'GitHub')
        self.assertTrue(page.add_button.isEnabled())
        self.assertEqual(page.add_button.kind, 'default')
        self.assertEqual(page.add_button.toolTip(), '把「git」加進詞庫。')
        self.assertEqual(page.word_box.field.accessibleDescription(), '找到 1 個詞')
        self.click(page, page.add_button)
        self.assertEqual(self.words(page), ['git', 'GitHub'])      # the whole list, the new word first
        self.assertEqual(page.word_box.text(), '')
        self.assertEqual(self.marked(page), 'git')
        self.click(page, page.undo_button)
        self.assertWords(page, 'GitHub')

    def test_the_word_that_is_there_is_marked_and_not_added_again(self):
        self.HOTWORDS = ('GitHub', 'GitHub Actions')
        page = self.page()
        asked = page._asked
        self.put(page, ' github ')
        self.assertEqual(self.marked(page), 'GitHub')
        self.assertEqual(self.words(page)[0], 'GitHub')            # the exact one first
        self.put(page, 'GitHub')
        self.assertFalse(page.add_button.isEnabled())
        self.assertEqual(self.said(page), '「GitHub」已經在清單裡。')
        self.assertFalse(page.exclude_button.isHidden())
        self.enter(page)
        self.assertEqual(page._asked, asked)
        self.put(page, 'GitH')
        self.assertIsNone(self.marked(page))                       # the mark goes with the word
        self.assertTrue(page.add_button.isEnabled())

    def test_something_that_is_nowhere(self):
        page = self.page()
        self.put(page, 'Kafka')
        self.assertTrue(page.table.isHidden())
        self.assertEqual(page.empty.text(), '沒有「Kafka」。按「加入」就加進清單。')
        self.assertEqual(page.add_button.kind, 'primary')
        self.assertEqual(page.word_box.field.accessibleDescription(), '找到 0 個詞')
        self.enter(page)
        self.answered(page)
        self.assertEqual(self.words(page)[0], 'Kafka')
        self.assertTrue(page.empty.isHidden())
        self.assertIn('已加入「Kafka」', self.said(page))
        self.assertFalse(page.undo_button.isHidden())

    def test_a_word_hidden_by_the_kind_is_named(self):
        self.dictionary.hands.change('Redis', 'added')
        page = self.page()
        page.view.buttons[1].click()            # the words the model is told
        self.put(page, 'Redis')
        self.assertTrue(page.table.isHidden())
        self.assertTrue(page.empty.isHidden())                     # never 「沒有」 for a word there
        self.assertEqual(self.said(page), '「Redis」已經在清單裡，但這個分類沒有顯示。')
        self.assertFalse(page.add_button.isEnabled())
        page.show_all_button.click()
        self.assertEqual(page.view.value(), 'all')
        self.assertEqual(self.marked(page), 'Redis')

    def test_a_new_word_is_seen_although_the_kind_hid_it(self):
        page = self.page()
        page.view.buttons[1].click()
        self.put(page, 'Zig')
        self.enter(page)
        self.answered(page)
        self.assertEqual(page.view.value(), 'all')
        self.assertEqual(self.marked(page), 'Zig')

    def test_full_width_letters_are_another_word_as_the_dictionary_says(self):
        page = self.page()
        self.put(page, 'ＧｉｔＨｕｂ')
        self.assertEqual(pd.key_of('ＧｉｔＨｕｂ') == pd.key_of('GitHub'), page.add_button.isEnabled() is False)


class OneWordInTheStrip(Case):
    """The word in the box and a clicked row: sentence, mark and buttons are about one word, the newer wish."""
    HOTWORDS = ()

    def two(self, state='blocked'):
        self.dictionary.hands.change('Git', state)
        self.dictionary.hands.change('GitHub', 'added')
        return self.page()

    def assertAbout(self, page, word, *shown):
        """The sentence, the mark and the chosen word are `word`; `shown`: the buttons of the strip."""
        self.assertIn(f'「{word}」', self.said(page))
        row = page.table.active_row()
        self.assertEqual(None if row is None else page.table.cell(row, 1), word)
        self.assertEqual(page.chosen().text, word)
        buttons = {'include': page.include_button, 'exclude': page.exclude_button,
                   'respell': page.respell_button, 'elsewhere': page.show_all_button}
        self.assertEqual({name for name, b in buttons.items() if not b.isHidden()}, set(shown))

    def state(self):
        return {h.text: h.state for h in self.dictionary.hands.read()}

    def test_a_click_takes_over_from_the_excluded_word_in_the_box(self):
        page = self.two()
        page.word_box.setText('Git')
        self.assertIn('「Git」', self.said(page))       # the control: before the click the box speaks
        self.choose(page, 'GitHub')
        self.assertAbout(page, 'GitHub', 'exclude')
        self.click(page, page.exclude_button)
        self.assertEqual(self.state(), {'Git': 'blocked', 'GitHub': 'blocked'})
        self.assertEqual(page.word_box.text(), 'Git')

    def test_a_click_takes_over_from_a_word_that_is_in_the_list(self):
        page = self.two('added')
        page.word_box.setText('Git')
        self.choose(page, 'GitHub')
        self.assertAbout(page, 'GitHub', 'exclude')

    def test_a_click_takes_over_from_the_offer_of_a_spelling(self):
        page = self.two('added')
        page.word_box.setText('git')
        self.assertFalse(page.respell_button.isHidden())
        self.choose(page, 'GitHub')
        self.assertAbout(page, 'GitHub', 'exclude')
        self.choose(page, 'Git')                        # its own row: the offer is back
        self.assertAbout(page, 'Git', 'respell')

    def test_a_click_takes_over_from_a_word_of_another_kind(self):
        self.HOTWORDS = ('GitHub',)
        page = self.two('added')
        page.view.buttons[1].click()                    # the words the model is told
        page.word_box.setText('Git')
        self.assertFalse(page.show_all_button.isHidden())
        self.choose(page, 'GitHub')
        self.assertAbout(page, 'GitHub', 'exclude')

    def test_another_kind_hides_the_clicked_row_and_the_word_in_the_box_is_back(self):
        page = self.two()
        page.word_box.setText('Git')
        self.choose(page, 'GitHub')
        page.view.buttons[2].click()                    # the excluded ones: GitHub is not among them
        self.assertAbout(page, 'Git', 'include')
        self.click(page, page.include_button)
        self.assertEqual(self.state(), {'GitHub': 'added', 'Git': 'added'})

    def test_an_answer_of_the_worker_does_not_undo_the_click(self):
        page = self.two()
        page.word_box.setText('Git')
        self.choose(page, 'GitHub')
        page.refresh()                                  # a visit, or the server has answered
        self.answered(page)
        self.assertAbout(page, 'GitHub', 'exclude')

    def test_enter_speaks_of_the_word_in_the_box_again(self):
        page = self.two()
        page.word_box.setText('Git')
        self.choose(page, 'GitHub')
        QTest.keyClick(page.word_box.field, Qt.Key_Return)
        self.assertIn('「Git」', self.said(page))
        self.assertFalse(page.include_button.isHidden())
        self.assertEqual(page.chosen().text, 'Git')


class Glow(Case):
    """#482: the row that was just added lights up once (fomantic-qt's `Table.glow_row`)."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patch.start()
        self.addCleanup(patch.stop)

    def glowing(self, page):
        return [page.table.cell(row, 1) for row in range(page.table.row_count())
                if page.table.glow_animation(row) is not None]

    def add(self, page, word):
        page.word_box.setText(word)
        QTest.keyClick(page.word_box.field, Qt.Key_Return)
        self.answered(page)

    def test_the_added_row_and_no_other(self):
        page = self.page()
        self.assertEqual(self.glowing(page), [], 'the control: nothing at a visit')
        self.add(page, 'Zig')
        self.assertEqual(self.glowing(page), ['Zig'])

    def test_not_with_less_motion(self):
        self.reduced.return_value = True
        page = self.page()
        self.add(page, 'Zig')
        self.assertEqual(self.glowing(page), [])

    def test_not_for_a_word_that_was_taken_back_from_the_excluded_ones(self):
        self.dictionary.hands.change('Redis', 'blocked')
        page = self.page()
        page.view.buttons[2].click()
        self.choose(page, 'Redis')
        self.click(page, page.include_button)
        self.assertEqual(self.glowing(page), [])


class ACommonWordThatSoundsTheSame(HeldWorker):
    """#570: 「友人」 sounds like 「有人」. With the dictionary that comes with the program."""
    TWIN = '「友人」和常用的「有人」同音，可能會寫錯。'

    def words(self, page):
        cells = [page.table.cell(row, 1) for row in range(page.table.row_count())]
        return [getattr(cell, 'word', cell) for cell in cells]

    def sign(self, page, word='友人'):
        """The words of the sign in the row of `word`, for the mouse; '' without a sign."""
        row = self.words(page).index(word)
        signed = isinstance(page.table.cell(row, 1), dp.SignedWord)
        self.assertEqual(page.table.tooltip(row, 1), self.TWIN if signed else word)
        self.assertEqual(self.TWIN in self.switch(page, word).accessibleDescription(), signed)
        if signed:
            self.assertEqual(page.table.cell(row, 1).accessibleDescription(), self.TWIN)
        return page.table.tooltip(row, 1) if signed else ''

    def test_a_word_that_is_added_is_added_and_the_strip_names_the_common_one(self):
        page = self.page()
        page.word_box.setText('友人')
        page.add()
        self.answered(page)
        self.assertEqual(self.said(page), '已加入「友人」。要提示模型，打開它的開關。' + self.TWIN)
        self.assertFalse(page.undo_button.isHidden())
        self.assertEqual(self.sign(page), '', 'the model is not told it')
        self.switch(page, '友人').click()
        self.assertEqual(self.said(page), '「友人」現在會提示模型。' + self.TWIN, 'at once, not after the worker')
        self.assertFalse(page.undo_button.isHidden())
        self.assertEqual(self.told(), ['Kafka', '友人'])
        self.assertEqual(self.sign(page), self.TWIN)
        self.assertEqual(self.sign(page, 'Kafka'), '')

    def test_the_sign_stays_with_the_word_as_long_as_the_model_is_told(self):
        self.HOTWORDS = ('Kafka', '友人')
        page = self.page()
        self.assertEqual(self.sign(page), self.TWIN)
        self.assertNotIn(self.TWIN, self.said(page))
        row = self.words(page).index('友人')
        height = page.table.cell_rect(row, 1).height()
        switch = self.switch(page, '友人')
        switch.click()
        self.assertEqual(self.sign(page), '')
        self.assertEqual(page.table.cell_rect(row, 1).height(), height, 'the sign makes no row higher')
        self.assertEqual(self.said(page), '「友人」不再提示模型。')
        self.assertIs(self.switch(page, '友人'), switch, 'the row keeps its switch, and with it the focus')
        self.answered(page)
        page.undo_button.click()
        self.assertEqual(self.sign(page), self.TWIN)

    def test_a_click_on_the_signed_word_chooses_its_row(self):
        self.HOTWORDS = ('Kafka', '友人')
        page = self.page()
        row = self.words(page).index('友人')
        cell = page.table.cell(row, 1)
        middle = cell.mapTo(page, cell.rect().center())
        self.assertIs(page.childAt(middle), page.table, 'the mouse goes through it, also for the tooltip')
        self.choose(page, '友人')

    def test_switched_on_and_off_quickly_the_notice_is_that_of_the_last_click(self):
        self.dictionary.add('友人')
        page = self.page()
        release = self.held(page)
        switch = self.switch(page, '友人')
        switch.click()
        switch.click()
        self.assertEqual((self.said(page), self.sign(page)), ('「友人」不再提示模型。', ''))
        self.done(page, release)
        self.assertEqual((self.said(page), self.sign(page)), ('「友人」不再提示模型。', ''))
        release = self.held(page)
        for _ in range(3):
            switch.click()
        self.done(page, release)
        self.assertEqual((self.said(page), self.sign(page)), ('「友人」現在會提示模型。' + self.TWIN, self.TWIN))

    def test_a_suggestion_that_is_accepted(self):
        self.corrections(('youren來訪', '友人來訪'), times=2)
        page = self.page()
        button = next(b for b in page.suggestion_buttons if b.text() == '友人')
        self.click(page, button)
        self.assertEqual(self.said(page), '「友人」現在會提示模型。' + self.TWIN)
        self.assertEqual(self.sign(page), self.TWIN)

    def test_an_excluded_word_that_is_brought_back(self):
        self.dictionary.block('友人')
        page = self.page()
        page.word_box.setText('友人')
        self.click(page, page.include_button)
        self.assertEqual(self.said(page), '詞庫重新收錄「友人」。' + self.TWIN)
        self.assertEqual(self.sign(page), '')
        self.dictionary.block('友人')
        page.visit()
        self.answered(page)
        page.view.buttons[2].click()
        self.switch(page, '友人').click()       # told and included in one click: the answer says it
        self.answered(page)
        self.assertEqual(self.said(page), '「友人」現在會提示模型。' + self.TWIN)

    def test_a_swap(self):
        self.HOTWORDS = ('x' * 222,)
        self.dictionary.add('友人')
        page = self.page()
        self.switch(page, '友人').click()
        self.click(page, page.swap_buttons[0])
        self.assertEqual(self.said(page), f'「友人」現在會提示模型，「{"x" * 222}」不再提示。' + self.TWIN)

    def test_without_the_dictionary_there_is_no_notice_and_no_error(self):
        def damaged():
            raise dp.same_sound.LexiconError('damaged')
        for lexicon in (lambda: None, damaged):
            self.dictionary.hands.change('友人', None)
            page = self.page(sounds=dp.same_sound.SameSound(lexicon))
            page.word_box.setText('友人')
            page.add()
            self.answered(page)
            self.assertEqual(self.said(page), '已加入「友人」。要提示模型，打開它的開關。')
            self.switch(page, '友人').click()
            self.assertEqual((self.said(page), self.sign(page)), ('「友人」現在會提示模型。', ''))

    def test_the_look_up_runs_on_the_worker(self):
        threads = set()

        class Sounds:
            def twins(self, words):
                threads.add(threading.current_thread())
                return {}
        page = self.page(sounds=Sounds())
        page.word_box.setText('友人')
        page.add()
        self.answered(page)
        self.switch(page, '友人').click()
        self.assertEqual(threads, set(page._executor._threads))


class TheWorker(Case):
    def test_the_page_dropped_during_a_read_dies_at_once(self):
        self.start()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        class Slow:
            problem = None

            def entries(self):
                started.set()
                release.wait(20)
                return ()
        page = dp.DictionaryPage(Slow(), lambda: self.context)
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
        self.start()
        asked = []
        page = dp.DictionaryPage(lambda: asked.append(1) or self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        APP.processEvents()
        self.assertEqual((asked, page._asked), ([], 0))
        page.show()
        self.answered(page)
        self.assertEqual(asked, [1])


class InTheWindow(Case):
    def window(self):
        window = app_window.AppWindow()
        self.addCleanup(window.deleteLater)
        page = window.dictionary_page
        page.set_dictionary(self.dictionary)
        window.show()
        self.addCleanup(window.hide)
        window.tabs.setCurrentIndex(window.dictionary_index)
        self.answered(page)
        return window, page

    def test_the_switch_for_the_input_method_needs_no_developer_mode(self):
        self.start()
        self.assertFalse(simulate.dev_mode())
        window = app_window.AppWindow()
        self.addCleanup(window.deleteLater)
        self.assertIs(window.dictionary_page._taught, imw.default_words())

    def test_the_switch_for_bopomofo_is_there_on_windows_only(self):
        self.start()
        self.assertFalse(simulate.dev_mode())
        for windows in (True, False):
            with mock.patch.object(bt, 'offered_here', return_value=windows):
                window = app_window.AppWindow()
            self.addCleanup(window.deleteLater)
            self.assertIs(window.dictionary_page.bopomofo_direct is not None, windows)

    def test_the_links_open_their_tabs_and_count(self):
        self.start()
        window, page = self.window()
        for path, tab, text in (('model_options.common.hotwords', 0, '（1 個詞）'),
                                ('post_processing.replacements', 1, '（1 條規則）')):
            window.tabs.setCurrentIndex(0)
            link = window.links[path]
            self.assertIn(text, link.button.text())
            self.assertNotIn(path, window.settings)
            link.button.click()
            self.assertEqual(window.tabs.currentIndex(), window.dictionary_index)
            self.assertEqual(page.tabs.active_index(), tab)
        self.assertEqual(page.tabs.accessibleName(), '固定替換，第 2 個分頁，共 2 個')
        self.answered(page)
        page.show_tab('words')
        self.switch(page, 'Kafka').click()
        self.assertIn('（0 個詞）', window.links['model_options.common.hotwords'].button.text())

    def test_unsaved_edits_of_other_pages_stay_unsaved_and_apply_keeps_the_words(self):
        self.start()
        window, page = self.window()
        toggle = window.settings['misc.print_to_terminal'].widget
        toggle.setChecked(not toggle.isChecked())
        self.switch(page, 'Kafka').click()
        self.assertTrue(window.has_unsaved_changes())
        self.assertNotEqual(at(self.saved(), ('misc', 'print_to_terminal')), toggle.isChecked())
        with mock.patch('whispernib.ui.settings_window.credentials'):
            window.apply_settings()
        self.assertEqual(at(self.saved(), ('misc', 'print_to_terminal')), toggle.isChecked())
        self.assertEqual(self.told(), [])
        self.click(page, page.undo_button)
        self.assertEqual(self.told(), ['Kafka'])
        window.reset_settings()                     # 還原: the words are saved, so they stay
        self.assertEqual(self.told(), ['Kafka'])

    def test_what_an_input_method_has_stands_at_the_right_end_of_its_row(self):
        """On one line with the title at the smallest width, in both languages, whatever there is to say."""
        patch = mock.patch.object(bt, 'offered_here', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(i18n.install, 'zh_TW', APP, TRANSLATIONS)
        said = {}
        for language in ('en', 'zh_TW'):
            i18n.install(language, APP, TRANSLATIONS)
            self.start()
            window, page = self.window()
            window.resize(window.minimumWidth(), 700)
            page.taught_block.show()
            chewing = [dp.chewing_says(imw.State(kind, 100_000), True) for kind in ('read', *dp.CHEWING)]
            direct = [bopomofo_block.direct_says(bt.State(kind, 100_000), True) for kind in TaughtDirectly.STATES]
            for row, says in ((page.taught_block, chewing), (page.bopomofo_direct, direct)):
                row._timer.stop() if row is page.bopomofo_direct else None
                height = row.height()
                for text, detail, level in says:
                    with self.subTest(language=language, text=text):
                        row.say(text, detail, level)
                        APP.processEvents()
                        state, switch = row.state, row.switch
                        self.assertEqual(state.text(), text, 'not shortened')
                        self.assertEqual(row.height(), height, 'one line')
                        end = state.mapTo(page, QPoint(state.width(), 0)).x()
                        self.assertEqual(end, page.word_box.mapTo(page, QPoint(page.word_box.width(), 0)).x())
                        self.assertTrue(state.alignment() & Qt.AlignRight)
                        begins = end - state.fontMetrics().horizontalAdvance(text)
                        self.assertGreater(begins, switch.mapTo(page, switch.box_rect().topRight()).x())
                        self.assertAlmostEqual(state.geometry().center().y(), switch.geometry().center().y(), delta=3)
                        said[language, text] = level
            row.say('長' * 200, '為什麼。', 'error')
            APP.processEvents()
            self.assertTrue(row.state.text().endswith('…'), row.state.text())
            self.assertEqual(row.state.toolTip(), '長' * 200 + ' 為什麼。')
            self.assertEqual(row.state.accessibleName(), '長' * 200)
            self.assertLessEqual(row.width(), page.width())
        self.assertGreaterEqual(len(said), 12, 'control')

    def test_the_page_fits_the_narrowest_window_in_both_languages(self):
        self.HOTWORDS = ('Claude', 'W' * 60)
        self.RULES = tuple(f'wrong{n}=>right{n}' for n in range(35))
        self.corrections(('用cloud寫', '用Claude寫'), ('用瑞迪斯寫', '用OpenTelemetry寫'), times=3)
        self.dictionary.hands.change('Claude', 'added')
        patch = mock.patch.object(bt, 'offered_here', return_value=True)       # the switch of #439 too
        patch.start()
        self.addCleanup(patch.stop)
        for language in ('en', 'zh_TW'):
            i18n.install(language, APP, TRANSLATIONS)
            self.start()
            window, page = self.window()
            window.resize(1200, 700)
            APP.processEvents()
            self.assertEqual(page.table.column_count(), 5, language)
            window.resize(window.minimumWidth(), 700)
            APP.processEvents()
            outer = window.tabs.currentWidget()
            self.assertIsInstance(outer, QScrollArea)
            for tab in dp.TABS:
                page.show_tab(tab)
                APP.processEvents()
                self.assertLessEqual(page.minimumSizeHint().width(), outer.viewport().width(),
                                     (language, tab))
            self.assertLessEqual(page.area.widget().minimumSizeHint().width(),
                                 page.area.viewport().width(), language)
            page.show_tab('words')
            self.assertEqual(outer.verticalScrollBar().maximum(), 0)    # the strip is in view
            page._no_room('OpenTelemetry')
            APP.processEvents()
            self.assertLessEqual(page.strip.label.width(), page.width(), language)
            window.resize(1200, 700)
            APP.processEvents()
            self.assertEqual(page.table.column_count(), 5, language)


if __name__ == '__main__':
    unittest.main()
