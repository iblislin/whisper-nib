# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The path field (acceptance criterion, user 2026-12-05): NO typed paths. A read-only display
of the chosen path (or 「預設（目前：…）」 when null), 「瀏覽」 opens the NATIVE picker,
「預設」 goes back to the default -- Fomantic's `ui action file input`.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_path_field
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QAbstractAnimation, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.form_state import has_error_state, set_error_state  # noqa: E402
from whispernib.ui.widgets.path_field import PathField  # noqa: E402
from whispernib.ui.widgets import path_field as pf  # noqa: E402
from whispernib.ui import tokens  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from wait_support import wait_for  # noqa: E402


class Base(unittest.TestCase):
    def field(self, **kw):
        f = PathField(**kw)
        self.addCleanup(f.deleteLater)
        return f


class NotEditable(Base):
    def test_the_display_cannot_be_typed_into(self):
        f = self.field(default_text=lambda: '/home/u/recordings')
        f.show()
        APP.processEvents()
        before = f.display.text()
        self.assertTrue(f.display.isReadOnly())
        f.display.field.setFocus()
        QTest.keyClicks(f.display.field, '/tmp/typed')
        QTest.keyClick(f.display.field, Qt.Key_Backspace)
        self.assertEqual(f.display.text(), before)
        self.assertIsNone(f.value())
        self.assertFalse(f.display.field.acceptDrops())

    def test_no_editable_line_edit_anywhere_in_it(self):
        f = self.field()
        edits = f.findChildren(QLineEdit)
        self.assertEqual(edits, [f.display.field], 'control: the display is found')
        self.assertTrue(all(e.isReadOnly() for e in edits))


class Display(Base):
    def test_null_shows_what_the_default_resolves_to(self):
        f = self.field(default_text=lambda: '/home/u/recordings')
        self.assertIsNone(f.value())
        self.assertEqual(f.display.text(), '預設（目前：/home/u/recordings）')
        self.assertFalse(f.clear_button.isEnabled())

    def test_null_without_a_resolver(self):
        f = self.field()
        self.assertEqual(f.display.text(), '預設')

    def test_a_chosen_path_is_shown(self):
        f = self.field()
        f.set_value('/data/rec')
        self.assertEqual(f.value(), '/data/rec')
        self.assertEqual(f.display.text(), '/data/rec')
        self.assertTrue(f.clear_button.isEnabled())
        f.set_value('')
        self.assertIsNone(f.value())

    def test_the_button_back_to_the_default_folder_deletes_nothing(self):
        with tempfile.TemporaryDirectory() as chosen:
            kept = os.path.join(chosen, 'a.wav')
            with open(kept, 'wb') as file:
                file.write(b'sound')
            f, seen = self.field(default_text=lambda: '/home/u/recordings'), []
            f.set_value(chosen)
            f.changed.connect(lambda: seen.append(f.value()))
            self.assertEqual(f.clear_button.text(), '預設')
            f.clear_button.click()
            self.assertEqual(seen, [None])
            self.assertEqual(f.display.text(), '預設（目前：/home/u/recordings）')
            self.assertFalse(f.clear_button.isEnabled())
            self.assertTrue(os.path.exists(kept))

    def test_action_input_look(self):
        f = self.field()
        f.resize(500, f.sizeHint().height())
        f.show()
        APP.processEvents()
        self.assertEqual(f.browse_button.text(), '瀏覽')
        self.assertEqual(f.clear_button.text(), '預設')
        self.assertEqual(f.display.actions(), (f.browse_button, f.clear_button))
        self.assertEqual(f.display.action_side(), 'right')
        self.assertEqual(f.browse_button.corners, (False, False, False, False))
        self.assertEqual(f.clear_button.corners, (False, True, True, False))
        box = f.display.field_rect()
        # attached: no gap between the input and the buttons, all one height
        self.assertEqual(f.browse_button.x(), round(box.right()))
        self.assertEqual(f.clear_button.x(), f.browse_button.geometry().right() + 1)
        self.assertEqual(f.clear_button.geometry().right() + 1, f.display.width())
        for button in (f.browse_button, f.clear_button):
            self.assertEqual((button.y(), button.height()), (0, f.display.height()))

    def test_tab_goes_through_the_parts_from_the_left(self):
        f = self.field()
        f.set_value('/x')           # 「預設」 is enabled
        f.show()
        f.activateWindow()
        APP.processEvents()         # an earlier test's window may still be the active one
        f.display.field.setFocus()
        self.assertIs(APP.focusWidget(), f.display.field)
        for widget in (f.browse_button, f.clear_button):
            QTest.keyClick(APP.focusWidget(), Qt.Key_Tab)
            self.assertIs(APP.focusWidget(), widget)

    def test_the_tooltip_is_the_displays_not_the_buttons(self):
        f = self.field()
        f.set_value('/data/rec')
        self.assertEqual(f.display.field.toolTip(), '/data/rec')
        self.assertEqual((f.display.toolTip(), f.browse_button.toolTip(),
                          f.clear_button.toolTip()), ('', '', ''))


class Browse(Base):
    def test_browse_sets_the_value(self):
        calls = []

        def picker(parent, mode, caption, start, file_filter):
            calls.append((mode, start))
            return '/picked/dir'
        f = self.field(mode='directory', picker=picker)
        seen = []
        f.changed.connect(lambda: seen.append(f.value()))
        f.set_value('/old')
        f.browse_button.click()
        self.assertEqual(f.value(), '/picked/dir')
        # #63: '/old' does not exist, so the picker starts in its existing parent folder
        self.assertEqual(calls, [('directory', os.path.abspath(os.sep))])
        self.assertEqual(seen[-1], '/picked/dir')

    def test_cancelled_picker_keeps_the_value(self):
        f = self.field(picker=lambda *a: '')
        f.set_value('/keep')
        f.browse_button.click()
        self.assertEqual(f.value(), '/keep')

    def test_clear_goes_back_to_the_default(self):
        f = self.field(default_text=lambda: 'D')
        f.set_value('/x')
        seen = []
        f.changed.connect(lambda: seen.append(f.value()))
        f.clear_button.click()
        self.assertIsNone(f.value())
        self.assertEqual(f.display.text(), '預設（目前：D）')
        self.assertEqual(seen, [None])

    def test_default_picker_is_the_native_dialog(self):
        f = self.field(mode='directory')
        with mock.patch.object(pf.QFileDialog, 'getExistingDirectory', return_value='/n') as get:
            f.browse_button.click()
        self.assertEqual(f.value(), '/n')
        options = get.call_args.kwargs.get('options', get.call_args.args[3] if len(get.call_args.args) > 3 else None)
        if options is not None:
            self.assertFalse(options & pf.QFileDialog.DontUseNativeDialog)
        g = self.field(mode='file', file_filter='Models (*.bin)')
        with mock.patch.object(pf.QFileDialog, 'getOpenFileName', return_value=('/m.bin', '')) as get:
            g.browse_button.click()
        self.assertEqual(g.value(), '/m.bin')
        self.assertIn('Models (*.bin)', get.call_args.args + tuple(get.call_args.kwargs.values()))


class StartFolder(Base):
    """0.2.1 #63: where 「瀏覽」 opens. Never the working directory (a frozen build's is
    `_internal`), always an absolute path:
    1. the value is an existing file -> its folder;
    2. the value's folder exists but the file does not -> that folder;
    3. anything else (cleared, unset, missing folder, relative path) -> the field's declared
       start folder."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.tmp)
        self.declared = os.path.join(self.tmp, 'models')
        os.makedirs(self.declared)
        self.other = os.path.join(self.tmp, 'elsewhere')
        os.makedirs(self.other)
        self.calls = []

    def picker(self, parent, mode, caption, start, file_filter):
        self.calls.append(start)
        return ''

    def start_for(self, value, mode='file', start_folder='declared'):
        if start_folder == 'declared':
            start_folder = lambda: self.declared  # noqa: E731
        f = self.field(mode=mode, picker=self.picker, start_folder=start_folder)
        f.set_value(value)
        f.browse_button.click()
        start = self.calls[-1]
        self.assertTrue(os.path.isabs(start), start)
        self.assertNotEqual(os.path.normcase(start), os.path.normcase(os.getcwd()))
        return start

    def test_an_existing_file_starts_in_its_folder(self):
        path = os.path.join(self.other, 'ggml.bin')
        open(path, 'wb').close()
        self.assertEqual(self.start_for(path), self.other)

    def test_a_missing_file_in_an_existing_folder_starts_in_that_folder(self):
        self.assertEqual(self.start_for(os.path.join(self.other, 'gone.bin')), self.other)

    def test_a_cleared_value_starts_in_the_declared_folder(self):
        self.assertEqual(self.start_for(None), self.declared)

    def test_a_missing_folder_starts_in_the_declared_folder(self):
        missing = os.path.join(self.tmp, 'no', 'such', 'model.bin')
        self.assertEqual(self.start_for(missing), self.declared)

    def test_a_relative_path_starts_in_the_declared_folder(self):
        self.assertEqual(self.start_for(os.path.join('models', 'x.bin')), self.declared)

    def test_never_the_working_directory_even_when_the_relative_path_exists_there(self):
        cwd = os.getcwd()
        os.chdir(self.other)
        self.addCleanup(os.chdir, cwd)
        open(os.path.join(self.other, 'here.bin'), 'wb').close()
        self.assertEqual(self.start_for('here.bin'), self.declared)

    def test_a_directory_field_starts_in_the_folder_itself(self):
        self.assertEqual(self.start_for(self.other, mode='directory'), self.other)

    def test_a_declared_folder_that_does_not_exist_falls_back_to_its_nearest_parent(self):
        deep = os.path.join(self.tmp, 'a', 'b')
        self.assertEqual(self.start_for(None, start_folder=lambda: deep), self.tmp)

    def test_without_a_declared_folder_the_resolved_default_is_used(self):
        f = self.field(mode='directory', picker=self.picker, default_text=lambda: self.other)
        f.browse_button.click()
        self.assertEqual(self.calls[-1], self.other)

    def test_without_anything_declared_the_home_folder_not_the_working_directory(self):
        f = self.field(mode='file', picker=self.picker, default_text=lambda: 'Not set')
        f.browse_button.click()
        self.assertEqual(self.calls[-1], os.path.expanduser('~'))

    def test_the_declared_folder_is_asked_at_every_browse(self):
        asked = []
        self.start_for(None, start_folder=lambda: asked.append(1) or self.declared)
        self.assertEqual(asked, [1])


class Problem(Base):
    def test_validate_shows_the_problem_and_keeps_the_value(self):
        f = self.field(validate=lambda p: '資料夾不存在' if p == '/missing' else None)
        f.set_value('/missing')
        self.assertEqual(f.value(), '/missing')
        self.assertEqual(f.problem(), '資料夾不存在')
        self.assertTrue(has_error_state(f.display))
        self.assertFalse(f.prompt.isHidden())
        self.assertEqual(f.prompt.text(), '資料夾不存在')
        f.set_value(None)
        self.assertEqual(f.problem(), '')
        self.assertFalse(has_error_state(f.display))

    def test_the_problem_and_the_forms_error_are_two_reasons_for_one_outline(self):
        f = self.field(validate=lambda p: 'bad' if p == '/missing' else None)
        f.set_value('/missing')
        set_error_state(f, True)
        set_error_state(f, False)           # the form's message is gone, the path is still wrong
        self.assertTrue(f.display.error)
        set_error_state(f, True)
        f.set_value('/good')                # and the other way round
        self.assertTrue(f.display.error)
        set_error_state(f, False)
        self.assertFalse(f.display.error)

    def outline(self, f):
        """The colours in the middle of the bar's edges: over the path (top, left, bottom), over each
        button (top, bottom), and at the right end."""
        wait_for(lambda: not [a for a in APP.findChildren(QAbstractAnimation)
                              if a.state() == a.State.Running])     # the border fades
        APP.processEvents()
        picture = f.display.grab().toImage()
        width, height = picture.width(), picture.height()
        spots = {'left': (0, height // 2), 'right': (width - 1, height // 2)}
        path = round(f.display.field_rect().center().x())
        for name, x in (('path', path), ('browse', f.browse_button.geometry().center().x()),
                        ('clear', f.clear_button.geometry().center().x())):
            spots[f'{name} top'], spots[f'{name} bottom'] = (x, 0), (x, height - 1)
        return {name: picture.pixelColor(*at).name() for name, at in spots.items()}

    def test_the_outline_goes_round_the_whole_bar_and_away_again(self):
        f = self.field(validate=lambda p: 'bad' if p == '/missing' else None)
        f.resize(500, 200)
        f.show()
        f.set_value('/good')
        before = self.outline(f)
        self.assertNotIn(tokens.ERROR_BORDER.lower(), before.values())
        f.set_value('/missing')
        self.assertEqual(set(self.outline(f).values()), {tokens.ERROR_BORDER.lower()}, self.outline(f))
        for button in (f.browse_button, f.clear_button):
            button.setEnabled(False)
        faded = self.outline(f)
        for name in ('left', 'path top', 'path bottom'):
            self.assertEqual(faded[name], tokens.ERROR_BORDER.lower(), name)
        for name in ('right', 'browse top', 'browse bottom', 'clear top', 'clear bottom'):
            colour = QColor(faded[name])        # a disabled button fades as a whole, still reddish
            self.assertGreater(colour.red(), colour.green() + 5, (name, faded[name]))
        for button in (f.browse_button, f.clear_button):
            button.setEnabled(True)
        f.set_value('/good')
        self.assertEqual(self.outline(f), before)


if __name__ == '__main__':
    unittest.main()
