# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Semantic gap inventory (rc.5 item 2, docs/semantic-gap.md, tools/semantic_gap.py).

The tool walks every window offscreen and the registry (tools/semantic_gap_elements.py) says what
each kind of widget is; these tests keep the two, and the committed document, from drifting:

- every walked widget is claimed by exactly one registry element, and every declared state
  agrees with the stylesheet rules that reach the live widgets (both directions);
- docs/semantic-gap.md is exactly what the tool renders now;
- the instrument itself works: the controls below FAIL when the registry is wrong, so an empty
  list of problems means something.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_gap
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import semantic_gap as gap  # noqa: E402
import semantic_gap_doc as doc  # noqa: E402
import semantic_gap_elements as reg  # noqa: E402

DOC = os.path.join(REPO, 'docs', 'semantic-gap.md')


class Walk(unittest.TestCase):
    """One walk for the whole class (it builds every window; a few seconds)."""

    @classmethod
    def setUpClass(cls):
        cls.saved_font, cls.saved_palette, cls.saved_sheet = APP.font(), APP.palette(), APP.styleSheet()
        cls.rows, cls.scenes = gap.walk_everything()
        cls.raw = gap.raw_widgets_in_source()

    @classmethod
    def tearDownClass(cls):
        APP.setStyleSheet(cls.saved_sheet)
        APP.setPalette(cls.saved_palette)
        APP.setFont(cls.saved_font)

    # -- the walk saw the app (controls: a walk that saw nothing would "agree" with anything) ----
    def test_the_walk_saw_every_window_and_state(self):
        self.assertGreater(len(self.rows), 500)
        for scene in ('main window / 狀態', 'main window / 診斷', 'main window / frame',
                      'correction popup', 'modal / confirm', 'modal / update download failed',
                      'modal over a window (dimmer)', 'eval tool / listen', 'eval tool / read',
                      'recording badge', 'tray menu', 'drop-down list (open)'):
            self.assertIn(scene, self.scenes)
            self.assertTrue([r for r in self.rows if r.scene == scene], scene)

    def test_every_settings_tab_is_a_scene(self):
        titles = {r.scene.split(' / ', 1)[1] for r in self.rows if r.scene.startswith('main window / ')}
        self.assertTrue({'模型', '錄音', '後處理', '其他', '更新', '關於', '診斷', '修正'} <= titles, titles)

    def test_the_walk_reports_states_for_widgets_it_knows_have_them(self):
        buttons = [r for r in self.rows if r.key() == 'QPushButton']
        self.assertTrue(buttons)
        self.assertTrue(all({'hover', 'focus', 'pressed', 'disabled'} <= r.states for r in buttons))
        self.assertTrue(any('item:hover' in r.sub_states for r in self.rows if r.key() == 'QListView'))

    def test_the_source_scan_finds_raw_widgets(self):
        classes = {cls for _path, _line, cls in self.raw}
        self.assertIn('QPushButton', classes)         # control: known to be created in src/whisperwriter/ui
        self.assertTrue(all(not path.startswith(('semantic_qt/', 'ui/widgets/')) for path, _l, _c in self.raw))

    # -- the registry against the walk ---------------------------------------------------------
    def test_registry_and_walk_agree(self):
        self.assertEqual(gap.problems(self.rows), [])

    def test_a_declared_state_the_stylesheet_lacks_is_reported(self):
        entries = [e._replace(states=dict(e.states, disabled=reg.Y)) if e.name == 'Scroll bar' else e
                   for e in reg.ELEMENTS]
        found = gap.problems(self.rows, entries)
        self.assertTrue(any('Scroll bar' in line and 'disabled=yes' in line for line in found), found)

    def test_a_missing_state_the_stylesheet_has_is_reported(self):
        entries = [e._replace(states=dict(e.states, focus=reg.N)) if e.name == 'Text input' else e
                   for e in reg.ELEMENTS]
        found = gap.problems(self.rows, entries)
        self.assertTrue(any('Text input' in line and 'focus=no' in line for line in found), found)

    def test_an_unclaimed_widget_is_reported(self):
        entries = [e for e in reg.ELEMENTS if e.name != 'Toggle']
        found = gap.problems(self.rows, entries)
        self.assertTrue(any('semantic_qt.Toggle' in line for line in found), found)

    def test_a_widget_claimed_twice_is_reported(self):
        dup = reg.element('Again', ['semantic_qt.Toggle'], status=reg.STYLED)
        found = gap.problems(self.rows, list(reg.ELEMENTS) + [dup])
        self.assertTrue(any('claimed by' in line for line in found), found)

    def test_every_state_loading_the_registry_claims_is_a_real_api(self):
        # `loading: yes` on the buttons is `set_loading`; the other elements do not claim it
        from whisperwriter import semantic_qt
        self.assertTrue(callable(semantic_qt.set_loading))
        claimed = [e.name for e in reg.ELEMENTS if e.states.get('loading') == reg.Y]
        self.assertEqual(claimed, ['Button (grey, primary, basic)'])

    def test_no_state_is_still_missing(self):
        missing = [(e.name, s) for e in reg.ELEMENTS for s, v in e.states.items() if v == reg.N]
        self.assertEqual(missing, [])

    def test_harness_rows_exist_in_fomantic_qt(self):
        if not os.path.isfile(gap.COVERAGE):
            self.skipTest('fomantic-qt is not on this machine')
        self.assertEqual(gap.harness_problems(reg.ELEMENTS), [])

    def test_the_harness_check_fails_for_a_row_that_does_not_exist(self):
        if not os.path.isfile(gap.COVERAGE):
            self.skipTest('fomantic-qt is not on this machine')
        bogus = reg.element('Bogus', [], status=reg.HARNESS, harness='no-such-row')
        self.assertTrue(gap.harness_problems([bogus]))

    # -- the document ------------------------------------------------------------------------
    @unittest.skipUnless(sys.platform.startswith('linux'),
                         'the document is rendered from a Linux walk (Windows-only widgets differ)')
    def test_the_committed_document_is_what_the_tool_renders(self):
        with open(DOC, encoding='utf-8') as f:
            committed = f.read()
        self.assertEqual(committed, doc.render(self.rows, self.scenes, self.raw),
                         'regenerate: tools/semantic_gap.py --doc docs/semantic-gap.md')

    def test_the_document_ends_with_counts_per_status(self):
        text = doc.render(self.rows, self.scenes, self.raw)
        self.assertIn('| after rc.5 |', text)
        self.assertIn('| start of rc.5 |', text)
        self.assertIn('## Deferred', text)

    def test_the_summary_counts_add_up(self):
        visual = [e for e in reg.ELEMENTS if e.status != reg.CONTAINER]
        after = doc.counts([e.status for e in visual] + [s for _n, _c, s, _w in reg.NON_TREE])
        before = doc.counts([doc.before_status(e) for e in visual] + [s for _n, _c, s, _w in reg.NON_TREE])
        self.assertEqual(sum(after), sum(before))
        self.assertGreater(before[2], after[2], 'rc.5 made nothing less plain')


class Scan(unittest.TestCase):
    def test_the_parser_reads_pseudo_states_and_sub_controls(self):
        kind, attrs, ident, states, sub = gap.parse_compound('QListWidget::item:hover')
        self.assertEqual((kind, sub, states), ('QListWidget', 'item', {'hover'}))
        kind, attrs, ident, states, sub = gap.parse_compound('QPushButton[semantic="primary"]:pressed')
        self.assertEqual((kind, attrs, states, sub), ('QPushButton', {'semantic': 'primary'}, {'pressed'}, ''))
        self.assertEqual(gap.parse_compound('QComboBox:on')[3], {'checked'})


if __name__ == '__main__':
    unittest.main()
