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

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_gap
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)
from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)

import semantic_gap as gap  # noqa: E402
import semantic_gap_doc as doc  # noqa: E402
import semantic_gap_elements as reg  # noqa: E402

DOC = os.path.join(REPO, 'docs', 'semantic-gap.md')

# A one-module package for the source scan: one raw QLabel, created in a method.
PANEL = (
    'from PySide6.QtWidgets import QLabel\n'
    '\n'
    '\n'
    'class Panel:\n'
    '    def build(self):\n'
    '        return QLabel("a")\n'
)


def write_panel(root, text):
    """Write `text` as ui/panel.py under `root` and return its path."""
    os.makedirs(os.path.join(root, 'ui'), exist_ok=True)
    path = os.path.join(root, 'ui', 'panel.py')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


class Walk(unittest.TestCase):
    """One walk for the whole class (it builds every window; a few seconds)."""

    @classmethod
    def setUpClass(cls):
        cls.saved_font, cls.saved_palette, cls.saved_sheet = APP.font(), APP.palette(), APP.styleSheet()
        cls.rows, cls.scenes = gap.walk_everything()
        cls.raw = gap.raw_widgets_in_source()

    @classmethod
    def tearDownClass(cls):
        set_style_sheet(APP, cls.saved_sheet)
        APP.setPalette(cls.saved_palette)
        APP.setFont(cls.saved_font)

    # -- the walk saw the app (controls: a walk that saw nothing would "agree" with anything) ----
    def test_the_walk_saw_every_window_and_state(self):
        self.assertGreater(len(self.rows), 500)
        for scene in ('main window / 狀態', 'main window / 診斷', 'main window / frame',
                      'correction popup', 'modal / confirm', 'updates page / question',
                      'updates page / download', 'updates page / download failed',
                      'modal over a window (dimmer)', 'eval tool / listen', 'eval tool / read',
                      'recording badge', 'tray menu'):
            self.assertIn(scene, self.scenes)
            self.assertTrue([r for r in self.rows if r.scene == scene], scene)

    def test_every_settings_tab_is_a_scene(self):
        titles = {r.scene.split(' / ', 1)[1] for r in self.rows if r.scene.startswith('main window / ')}
        self.assertTrue({'模型', '錄音', '後處理', '其他', '更新', '關於', '診斷', '修正'} <= titles, titles)

    def test_the_walk_reports_states_for_widgets_it_knows_have_them(self):
        buttons = [r for r in self.rows if r.key() == 'widgets._TabButton[vtab]']      # a raw button
        self.assertTrue(buttons)
        self.assertTrue(all({'hover', 'focus', 'pressed', 'disabled'} <= r.states for r in buttons))

    def test_the_source_scan_finds_raw_widgets(self):
        classes = {cls for _path, _scope, cls in self.raw}
        self.assertIn('QLabel', classes)              # control: known to be created in src/whisperwriter/ui
        self.assertTrue(all(not path.startswith(('ui/widgets/',)) for path, _s, _c in self.raw))

    def test_the_scan_names_the_class_and_method_of_a_call(self):
        with tempfile.TemporaryDirectory() as root:
            write_panel(root, PANEL)
            self.assertEqual(gap.raw_widgets_in_source(package=root),
                             [('ui/panel.py', 'Panel.build', 'QLabel')])

    def test_a_blank_line_above_a_call_leaves_the_document_unchanged(self):
        with tempfile.TemporaryDirectory() as root:
            path = write_panel(root, PANEL)
            before = gap.raw_widgets_in_source(package=root)
            with open(path, 'w', encoding='utf-8') as f:
                f.write('\n' + PANEL)                  # every line of the file moves down by one
            after = gap.raw_widgets_in_source(package=root)
        self.assertEqual(before, [('ui/panel.py', 'Panel.build', 'QLabel')])   # control: a call was found
        self.assertEqual(after, before)
        self.assertEqual(doc.render(self.rows, self.scenes, after),
                         doc.render(self.rows, self.scenes, before))

    def test_each_place_is_listed_once_sorted_and_every_call_is_counted(self):
        raw = [('ui/b.py', '', 'QLabel'),
               ('ui/a.py', 'Panel.build', 'QLabel'),
               ('ui/a.py', 'Panel.build', 'QLabel'),
               ('ui/a.py', 'Panel.build', 'QLabel')]
        text = doc.render(self.rows, self.scenes, raw)
        row = next(line for line in text.splitlines() if line.startswith('| `QLabel` |'))
        self.assertIn('| `QLabel` | 4 |', row)                      # control: all four calls counted
        self.assertTrue(row.endswith('| ui/a.py Panel.build, ui/b.py |'), row)

    def test_the_source_scan_section_names_no_line_numbers(self):
        text = doc.render(self.rows, self.scenes, self.raw)
        section = text.split('## Source scan', 1)[1].split('## Deferred', 1)[0]
        self.assertIn('QLabel', section)               # control: the section has its table
        self.assertNotRegex(section, r'\.py:\d')

    # -- the registry against the walk ---------------------------------------------------------
    def test_registry_and_walk_agree(self):
        self.assertEqual(gap.problems(self.rows), [])

    def test_a_declared_state_the_stylesheet_lacks_is_reported(self):
        entries = [e._replace(states=dict(e.states, disabled=reg.Y)) if e.name == 'Scroll bar' else e
                   for e in reg.ELEMENTS]
        found = gap.problems(self.rows, entries)
        self.assertTrue(any('Scroll bar' in line and 'disabled=yes' in line for line in found), found)

    def test_a_missing_state_the_stylesheet_has_is_reported(self):
        name = 'Plain line edit (list and chip editors)'     # a row the stylesheet draws
        entries = [e._replace(states=dict(e.states, focus=reg.N)) if e.name == name else e
                   for e in reg.ELEMENTS]
        found = gap.problems(self.rows, entries)
        self.assertTrue(any(name in line and 'focus=no' in line for line in found), found)

    def test_an_unclaimed_widget_is_reported(self):
        entries = [e for e in reg.ELEMENTS if e.name != 'Toggle']
        found = gap.problems(self.rows, entries)
        self.assertTrue(any('fomantic_qt.checkbox.Checkbox' in line for line in found), found)

    def test_a_widget_claimed_twice_is_reported(self):
        dup = reg.element('Again', ['fomantic_qt.checkbox.Checkbox'], status=reg.STYLED)
        found = gap.problems(self.rows, list(reg.ELEMENTS) + [dup])
        self.assertTrue(any('claimed by' in line for line in found), found)

    def test_every_state_loading_the_registry_claims_is_a_real_api(self):
        # `loading: yes` on the buttons is `set_loading`; the other elements do not claim it
        from whisperwriter.ui.widgets.buttons import Button
        self.assertTrue(callable(Button.set_loading))
        claimed = [e.name for e in reg.ELEMENTS if e.states.get('loading') == reg.Y]
        self.assertEqual(claimed, ['Button (grey, primary, basic, red)'])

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


def fake_row(module, cls, props=None):
    """A walked widget as `describe()` records it, without building the widget (a fomantic_qt
    widget freezes the process-wide fomantic-qt configuration, which a shared test process must
    not do; what the registry sees is only the class's module and name)."""
    row = gap.Row()
    row.scene, row.cls, row.module, row.props = 'a scene', cls, module, props or {}
    row.path, row.states, row.sub_states = 'a window', set(), set()
    return row


class FomanticClaims(unittest.TestCase):
    """#16 (Task A3): `harness` means the widget IS a fomantic_qt class."""

    def harness_entry(self, keys, row='button'):
        return reg.element('A harness element', keys, status=reg.HARNESS, harness=row)

    def test_a_fomantic_widget_is_reported_with_its_own_class(self):
        row = fake_row('fomantic_qt.button', 'Button')
        self.assertEqual(row.key(), 'fomantic_qt.button.Button')
        # control: the same class name from the old package keeps its old key
        self.assertEqual(fake_row('whisperwriter.ui.widgets.buttons', 'Buttons').key(), 'widgets.Buttons')

    def test_an_adapter_over_a_fomantic_class_is_reported_as_that_class(self):
        # #198: `Toggle(Checkbox)` lives in the app's ui/widgets but IS a fomantic_qt Checkbox
        row = fake_row('whisperwriter.ui.widgets.toggle', 'Toggle')
        row.fomantic = 'fomantic_qt.checkbox.Checkbox'
        self.assertEqual(row.key(), 'fomantic_qt.checkbox.Checkbox')
        entry = self.harness_entry(['fomantic_qt.checkbox.Checkbox'], row='checkbox')
        self.assertEqual(gap.problems([row], [entry]), [])
        # control: the same row without the fomantic base class keeps the app's key
        plain = fake_row('whisperwriter.ui.widgets.toggle', 'Toggle')
        self.assertEqual(plain.key(), 'widgets.Toggle')

    def test_the_live_walk_finds_the_fomantic_class_of_an_adapter(self):
        # describe() reads it off the widget's MRO. The classes are stand-ins with the modules
        # of the real ones: a real fomantic_qt widget would freeze the process-wide fomantic-qt
        # configuration (see fake_row).
        from PySide6.QtWidgets import QApplication, QLabel, QWidget
        QApplication.instance() or QApplication([])
        base = type('Checkbox', (QWidget,), {'__module__': 'fomantic_qt.checkbox'})
        adapter = type('Toggle', (base,), {'__module__': 'whisperwriter.ui.widgets.toggle'})
        widgets = [adapter(), QLabel('y')]
        for widget in widgets:
            self.addCleanup(widget.deleteLater)
        self.assertEqual(gap.describe(widgets[0], 's', [], 'p').key(), 'fomantic_qt.checkbox.Checkbox')
        self.assertEqual(gap.describe(widgets[1], 's', [], 'p').key(), 'QLabel')    # control

    def test_a_fomantic_widget_is_claimed(self):
        row = fake_row('fomantic_qt.button', 'Button')
        entry = self.harness_entry(['fomantic_qt.button.Button'])
        self.assertEqual(gap.problems([row], [entry]), [])
        # control: without an entry naming it the same walk reports it as unclaimed
        found = gap.problems([row], [])
        self.assertTrue(any('fomantic_qt.button.Button' in line and 'no element' in line
                            for line in found), found)

    def test_a_harness_row_must_be_a_fomantic_widget(self):
        for module, cls, key in (('whisperwriter.ui.widgets.buttons', 'Buttons', 'widgets.Buttons'),
                                 ('PySide6.QtWidgets', 'QLineEdit', 'QLineEdit')):
            found = gap.problems([fake_row(module, cls)], [self.harness_entry([key])])
            self.assertTrue(any(key in line and 'fomantic_qt' in line for line in found), (key, found))

    def test_a_harness_row_that_names_no_fomantic_class_is_reported(self):
        found = gap.problems([], [self.harness_entry([])])
        self.assertTrue(any('A harness element' in line and 'fomantic_qt' in line for line in found), found)

    def test_a_harness_row_mixing_both_libraries_is_reported(self):
        rows = [fake_row('fomantic_qt.button', 'Button'),
                fake_row('whisperwriter.ui.widgets.buttons', 'Buttons')]
        entry = self.harness_entry(['fomantic_qt.button.Button', 'widgets.Buttons'])
        found = gap.problems(rows, [entry])
        self.assertTrue(any('widgets.Buttons' in line for line in found), found)

    def test_a_fomantic_constructor_is_not_a_raw_qt_widget(self):
        import tempfile
        source = ('from fomantic_qt.label import Label as QLabel\n'
                  'import fomantic_qt.button as fb\n'
                  'from PySide6.QtWidgets import QPushButton\n'
                  'def build():\n'
                  '    QLabel("x")\n'              # a fomantic class that shares a Qt name
                  '    fb.QPushButton("y")\n'      # through a fomantic module alias
                  '    return QPushButton("z")\n')   # the raw one: the only hit
        with tempfile.TemporaryDirectory() as package:
            with open(os.path.join(package, 'planted.py'), 'w', encoding='utf-8') as f:
                f.write(source)
            found = gap.raw_widgets_in_source(package)
        self.assertEqual([(path, cls) for path, _line, cls in found], [('planted.py', 'QPushButton')])

    def test_the_source_scan_still_counts_the_real_tree(self):
        # control for the test above: the default package is scanned and has raw widgets
        self.assertTrue(gap.raw_widgets_in_source())


if __name__ == '__main__':
    unittest.main()
