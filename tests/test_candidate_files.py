# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#534: a file of the list of candidates is missing from the installation, or damaged, and the 「修正」 page says so.

The files are looked at once, by the worker that reads them (`CandidateEngine.faults`); the page only shows what that
worker met. A source checkout, where a tool fetches the model, says nothing.
"""
import io
import os
import sys

import sandboxed  # noqa: E402,F401
import contextlib
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

import test_char_ngram  # noqa: E402  (puts tools/ on the path)
import build_char_ngram  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
from test_correction_popup import cp  # noqa: E402
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui.app_window import CorrectionPage  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])
zh_tw_module(globals())
LEXICON = hc.shipped_lexicon_path()
D, M = hc.DICTIONARY, hc.MODEL
AGAIN = '請重新安裝同一版 WhisperNib。'
TEXTS = {
    (M,): '候選字的排序會比較不準。有一個檔案不見了或已損壞，' + AGAIN,
    (D,): '候選清單第一次打開會比較慢，也可能需要網路。有一個檔案不見了或已損壞，' + AGAIN,
    (D, M): '候選清單會比較慢，排序也比較不準。有兩個檔案不見了或已損壞，' + AGAIN,
}


class Installation(unittest.TestCase):
    """An installed program in a folder of its own; its files are taken away or damaged there."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lexicon = os.path.join(folder.name, 'lexicon.bin')
        self.model = os.path.join(folder.name, 'model.ngram')
        self.own = os.path.join(folder.name, 'own')
        shutil.copy(LEXICON, self.lexicon)
        arpa = os.path.join(folder.name, 'model.arpa')
        with open(arpa, 'w', encoding='utf-8') as f:
            f.write(test_char_ngram.ARPA)
        build_char_ngram.build(arpa, self.model, test_char_ngram.DUMP, say=lambda *a: None)
        self.frozen = True
        environ = {k: v for k, v in os.environ.items() if k != hc.LM_ENV}
        for patch in (mock.patch.object(hc, 'shipped_lexicon_path', lambda: self.lexicon),
                      mock.patch.object(hc, 'model_path', lambda: self.model),
                      mock.patch.object(hc, 'dictionary_dir', lambda: self.own),
                      mock.patch.object(hc, 'ensure_cedict', side_effect=AssertionError('a download')),
                      mock.patch.dict(os.environ, environ, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def damage(self, path):
        with open(path, 'r+b') as f:
            f.truncate(os.path.getsize(path) // 2)

    def made_before(self):
        """The dictionary that an earlier start made on this computer."""
        os.makedirs(self.own)
        shutil.copy(LEXICON, os.path.join(self.own, hc.LEXICON_FILE))

    def engine(self):
        # (only here: an installed program has its icons elsewhere too)
        with mock.patch('whispernib.app_paths.is_frozen', lambda *_: self.frozen):
            engine = hc.default_engine()
        engine._source = engine._taught_source = None       # the person's own words need settings, and are not meant

        def close():
            for part in (engine.lexicon, getattr(engine.ranker, 'model', None)):
                if part is not None:
                    part.close()
        self.addCleanup(close)
        return engine

    def warmed(self):
        engine = self.engine()
        with contextlib.redirect_stdout(io.StringIO()):
            engine.warm()
        return engine


class WhatTheWorkerMeets(Installation):
    def test_nothing_while_both_are_in_order(self):
        engine = self.warmed()
        self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))

    def test_the_model(self):
        for way in (self.damage, os.remove):
            with self.subTest(way.__name__):
                way(self.model)
                self.assertEqual(self.warmed().faults, {M})

    def test_the_dictionary_although_one_was_made_here_before(self):
        self.made_before()
        for way in (self.damage, os.remove):
            with self.subTest(way.__name__):
                way(self.lexicon)
                engine = self.warmed()
                self.assertEqual(engine.faults, {D})
                self.assertIsNotNone(engine.lexicon, 'control: the list works')

    def test_both_gone_and_nothing_made_before(self):
        """Then `warm` may load nothing, for it would download."""
        os.remove(self.lexicon)
        os.remove(self.model)
        engine = self.warmed()
        self.assertEqual((engine.faults, engine.lexicon), ({D, M}, None))

    def test_a_model_whose_damage_only_a_list_meets(self):
        engine = self.warmed()
        with mock.patch.object(engine.ranker, 'rank', side_effect=hc.DamagedModel('made up')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(engine.suggest('問提', 0, 2))
        self.assertEqual(engine.faults, {M})

    def test_nothing_in_a_source_checkout(self):
        self.frozen = False
        self.made_before()
        os.remove(self.lexicon)
        os.remove(self.model)
        self.assertEqual(self.warmed().faults, frozenset())

    def test_a_model_that_the_variable_names_is_no_part_of_the_installation(self):
        with mock.patch.dict(os.environ, {hc.LM_ENV: self.model}), \
                mock.patch.object(hc, 'model_path', lambda: self.model + '.none'):
            self.assertEqual(self.warmed().faults, frozenset())


class WhatThePageSays(Installation):
    def page(self, engine):
        recordings = tempfile.TemporaryDirectory()
        self.addCleanup(recordings.cleanup)
        with mock.patch.object(cpn, 'default_candidate_engine', lambda: engine), \
                mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': recordings.name}):
            page = CorrectionPage(cp.CorrectionState())
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(page)
        self.addCleanup(close_and_delete, area)
        self.addCleanup(lambda: cpn._candidate_pool().submit(int).result(20))
        area.resize(900, 1000)
        return area, page

    def shown(self, engine):
        area, page = self.page(engine)
        with contextlib.redirect_stdout(io.StringIO()):
            area.show()
            cpn._candidate_pool().submit(int).result(20)
        APP.processEvents()
        return page

    def test_the_text_for_each_fault(self):
        self.made_before()
        for gone, text in TEXTS.items():
            with self.subTest(gone):
                engine = self.engine()
                with mock.patch.object(hc, 'model_path', lambda: self.model + '.none' * (M in gone)), \
                        mock.patch.object(hc, 'shipped_lexicon_path', lambda: self.lexicon + '.none' * (D in gone)):
                    page = self.shown(engine)
                self.assertTrue(page.files_message.isVisible())
                self.assertEqual(page.files_message.text(), text)

    def test_nothing_and_no_height_while_all_is_well(self):
        page = self.shown(self.engine())
        self.assertFalse(page.files_message.isVisible())
        usual = page.heightForWidth(900)
        page.files_message.setText('x')
        page.files_message.show()
        self.assertGreater(page.heightForWidth(900), usual, 'control')
        page.files_message.hide()
        page.layout().removeWidget(page.files_message)
        self.assertEqual(page.heightForWidth(900), usual, 'as without it')

    def test_the_message_does_not_make_the_smallest_window_higher(self):
        whole = self.shown(self.engine())
        os.remove(self.model)
        page = self.shown(self.engine())
        self.assertTrue(page.files_message.isVisible())
        self.assertEqual(page.usual_height(777), whole.usual_height(777))

    def test_the_files_are_looked_at_once_however_often_the_page_is_opened(self):
        os.remove(self.model)
        engine = self.engine()
        with mock.patch.object(engine, 'warm', wraps=engine.warm) as warm, \
                mock.patch.object(hc, 'missing_files', side_effect=AssertionError('looked')):
            page = self.shown(engine)
            for _ in range(3):
                page.hide()
                page.show()
                APP.processEvents()
            cpn._candidate_pool().submit(int).result(20)
        self.assertEqual(warm.call_count, 1)
        self.assertTrue(page.files_message.isVisible())

    def test_what_another_window_met_is_said_at_the_next_opening(self):
        engine = self.engine()
        page = self.shown(engine)
        self.assertFalse(page.files_message.isVisible())
        page.hide()
        engine.fault(M)
        page.show()
        self.assertTrue(page.files_message.isVisible())

    def test_what_a_list_meets_is_said_at_once(self):
        engine = self.engine()
        page = self.shown(engine)
        page.panel.edit.setPlainText('問提')
        with mock.patch.object(engine.ranker, 'rank', side_effect=hc.DamagedModel('made up')), \
                contextlib.redirect_stdout(io.StringIO()):
            page.panel.ask_candidates(0)
            cpn._candidate_pool().submit(int).result(20)
        assert_within(self, lambda: APP.processEvents() or page.files_message.isVisible(), 'the message')


if __name__ == '__main__':
    unittest.main()
