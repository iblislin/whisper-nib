# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A path that the user selects in a message and copies is the path, character by character (#510): no
zero-width space behind a backslash. The places that name one, by Ctrl+C and by the menu's Copy, and a
scan of the sources.

The clipboard is the offscreen platform's own, not the user's.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_copy_paths -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import pathlib
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import i18n_support  # noqa: E402
i18n_support.zh_tw_module(globals())

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QPalette, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QTextEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_transcripts_view as tv  # noqa: E402
import test_winq_settings as winq  # noqa: E402
from whispernib.ui import capture_block, settings_widgets  # noqa: E402
from whispernib.ui.widgets.message import Message  # noqa: E402
from whispernib.ui.widgets.modal import Modal  # noqa: E402


def dispose(widget):
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

SRC = pathlib.Path(__file__).resolve().parent.parent / 'src' / 'whispernib'
# one "word" far wider than any message: it has to be broken to be seen whole
PATH = 'C:\\Users\\someone\\AppData\\Local\\WhisperNib\\transcripts\\' + 'a-very-long-folder-name\\' * 4 + 't.json'
REGISTRY = r'HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced'


def text_widget(box):
    """The widget inside `box` that draws its text."""
    found = [w for kind in (QTextEdit, QLabel) for w in box.findChildren(kind)
             if not w.isHidden() and (w.toPlainText() if isinstance(w, QTextEdit) else w.text())]
    assert len(found) == 1, found
    return found[0]


def by_ctrl_c(widget):
    QApplication.clipboard().setText('nothing was copied')
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    return QApplication.clipboard().text()


def by_menu(widget):
    QApplication.clipboard().setText('nothing was copied')
    target = widget.viewport() if isinstance(widget, QTextEdit) else widget
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    at = QPoint(5, 5)
    QApplication.sendEvent(target, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, target.mapToGlobal(at)))
    menu = QApplication.activePopupWidget()
    assert menu is not None, 'no menu opened'
    try:
        next(a for a in menu.actions() if a.objectName() == 'edit-copy').trigger()
    finally:
        menu.close()
    return QApplication.clipboard().text()


class Copying:
    def assert_copies_exactly(self, box, wanted):
        widget = text_widget(box)
        for how in (by_ctrl_c, by_menu):
            with self.subTest(how.__name__):
                self.assertEqual(how(widget), wanted)

    def assert_copies(self, box, wanted):
        """Every line of `wanted` is in what is copied, and nothing invisible."""
        widget = text_widget(box)
        for how in (by_ctrl_c, by_menu):
            with self.subTest(how.__name__):
                copied = how(widget)
                self.assertNotIn('\u200b', copied)
                self.assertIn(wanted, copied)


class Transcripts(Copying, tv.Case):
    def test_the_file_that_cannot_be_read(self):
        window = self.window(None)
        window._unreadable = 'x'
        with mock.patch.object(window, '_unreadable_path', return_value=PATH):
            window._refresh_review()
        tv.APP.processEvents()
        self.assert_copies(window.unreadable_message, PATH)
        widget = text_widget(window.unreadable_message)
        self.assertLessEqual(widget.width(), window.unreadable_message.width())

    def test_the_folders_that_stay(self):
        made = self.transcript(name='theirs.mp4')
        # a folder whose name holds backslashes: what a Windows path looks like, on any system
        folder = os.path.join(self.store.root, PATH[:120].rstrip('\\'))
        os.makedirs(folder, exist_ok=True)
        window = self.window(None)
        window.set_checked(made.id)
        seen = []

        def look(modal):
            modal.show_modal()
            tv.APP.processEvents()
            seen.append(True)
            self.assert_copies(modal, folder)
            return Modal.Accepted

        with mock.patch.object(tv.tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(Modal, 'exec', look), \
                mock.patch.object(self.store, 'folder', return_value=folder), \
                mock.patch.object(self.store, 'delete', return_value=[]):
            window.delete_selected()
        self.assertEqual(seen, [True])


class RegistryPath(Copying, unittest.TestCase):
    def panel(self):
        c, *_ = winq.controller()
        w = winq.settings(self, winq.WIN, c)
        w.show()
        APP.processEvents()
        return w.win_hotkey_panel

    def test_the_message_of_the_settings(self):
        panel = self.panel()
        self.assert_copies(panel.message, REGISTRY)

    def test_the_question_before_the_registry_is_changed(self):
        panel = self.panel()
        seen = []

        def look(modal):
            modal.show_modal()
            APP.processEvents()
            seen.append(True)
            self.assert_copies(modal, REGISTRY)
            return Modal.Rejected

        with mock.patch.object(Modal, 'exec', look):
            panel.free_button.click()
        self.assertEqual(seen, [True])


# what HTML would change: spaces in a row and at the ends of a line, and what it reads as markup
AWKWARD = 'C:\\two  spaces\\a&b<c>d\\e%20f\\&amp;\n  indented line  \nlast'


class EveryCharacter(Copying, unittest.TestCase):
    def test_in_a_message(self):
        message = Message('Header', AWKWARD, anywhere=True)
        message.resize(300, 400)
        message.show()
        self.addCleanup(dispose, message)
        APP.processEvents()
        self.assert_copies_exactly(message, AWKWARD)

    def test_in_a_modal(self):
        window = QWidget()
        window.resize(600, 500)
        window.show()
        self.addCleanup(dispose, window)
        modal = Modal('Title', AWKWARD, window, anywhere=True)
        self.addCleanup(modal.dispose)
        modal.show_modal()
        APP.processEvents()
        self.assert_copies_exactly(modal, AWKWARD)

    def test_a_non_breaking_space_is_copied_as_a_space_as_by_any_text_of_qt(self):
        # Qt writes U+00A0 as a space in every copy, a label's too; only an override that Qt calls during
        # the copy could keep it, and that holds the interpreter lock (pyside-pitfalls.md, rule 11)
        for make in (lambda: Message(None, 'a\u00a0b', anywhere=True), lambda: Message(None, 'a\u00a0b')):
            message = make()
            message.show()
            self.addCleanup(dispose, message)
            APP.processEvents()
            self.assertEqual(by_ctrl_c(text_widget(message)), 'a b')

    def test_the_rich_form_of_the_copy_has_no_colour_of_ours(self):
        message = Message('Header', 'a path', variant='warning', anywhere=True)
        message.show()
        self.addCleanup(dispose, message)
        APP.processEvents()
        by_ctrl_c(text_widget(message))
        rich = QApplication.clipboard().mimeData().html()
        body = rich[rich.index('<body'):]
        self.assertIn('a path', body)
        self.assertNotRegex(body, r'(?<!-)color\s*:')


class LikeTheLabel(unittest.TestCase):
    """What the text control must do as the label did."""

    def shown(self, width, **options):
        host = QScrollArea()
        host.setWidgetResizable(True)
        page = QWidget()
        column = QVBoxLayout(page)
        message = Message('Header', 'Saved in ' + PATH, **options)
        column.addWidget(message)
        column.addSpacing(900)          # something to scroll
        host.setWidget(page)
        host.resize(width, 300)
        host.show()
        self.addCleanup(dispose, host)
        for _ in range(3):
            APP.processEvents()
        return host, message

    def test_the_whole_text_is_in_view_at_any_width(self):
        for width in (260, 500, 1200):
            with self.subTest(width):
                host, message = self.shown(width, anywhere=True)
                text = text_widget(message)
                self.assertLessEqual(message.width(), host.viewport().width())
                self.assertGreaterEqual(text.viewport().height(), text.document().size().height())
                self.assertEqual(text.verticalScrollBar().maximum(), 0)
                self.assertLessEqual(text.document().idealWidth(), text.viewport().width())
                self.assertEqual(message.height(), message.heightForWidth(message.width()))

    def test_the_wheel_over_the_text_is_left_to_the_page(self):
        def taken(text):
            viewport = text.viewport()
            at = QPointF(5, 5)
            wheel = QWheelEvent(at, viewport.mapToGlobal(at), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(viewport, wheel)
            return wheel.isAccepted()

        _host, message = self.shown(500, anywhere=True)
        self.assertFalse(taken(text_widget(message)))
        plain = QTextEdit()                             # the control: one that can scroll takes it
        plain.setPlainText('line\n' * 200)
        self.addCleanup(dispose, plain)
        plain.show()
        self.assertTrue(taken(plain))

    def test_tab_does_not_stop_at_the_text(self):
        _host, message = self.shown(500, anywhere=True)
        self.assertEqual(text_widget(message).focusPolicy(), Qt.FocusPolicy.ClickFocus)

    def test_the_accessible_name_is_the_one_of_a_message_without_it(self):
        _host, plain = self.shown(500)
        _host, breaking = self.shown(500, anywhere=True)
        self.assertEqual(breaking.accessibleName(), plain.accessibleName())
        self.assertEqual(breaking.text(), plain.text())
        for message in (plain, breaking):
            message.set_header('Other')
        self.assertEqual(breaking.accessibleName(), plain.accessibleName())

    def test_the_colour_follows_the_variant(self):
        _host, message = self.shown(500, anywhere=True)
        text = text_widget(message)
        label = message.findChild(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)
        for variant in ('warning', 'info', None):
            with self.subTest(variant):
                message.set_variant(variant)
                text.ensurePolished()
                self.assertEqual(text.palette().color(QPalette.ColorRole.Text).name(),
                                 label.palette().color(QPalette.ColorRole.WindowText).name())


# The files that may write a zero-width space, and why the user cannot copy it from there.
NOT_SELECTABLE = {
    'ui/error_list.py': 'painted by a delegate; copying a row takes the log entry, not the painted text',
    'ui/capture_block.py': "a program's name in a label without text interaction (tested below)",
}
SPELLINGS = ('\u200b', '\\u200b', '\\u{200b}', '\\N{zero width space}', 'chr(0x200b)', 'chr(8203)', '&#8203;',
             '&#x200b;', '&zerowidthspace;')


def writers(sources):
    """{name: text} -> the names whose text writes a zero-width space, in any spelling."""
    return sorted(name for name, text in sources.items() if any(s.lower() in text.lower() for s in SPELLINGS))


class NoSelectableTextHoldsOne(unittest.TestCase):
    def test_only_the_listed_files_write_one(self):
        sources = {p.relative_to(SRC).as_posix(): p.read_text(encoding='utf-8')
                   for p in SRC.rglob('*') if p.suffix in ('.py', '.yaml')}
        sources.update({p.name: p.read_text(encoding='utf-8')
                        for p in (SRC.parent.parent / 'translations').glob('*.ts')})
        self.assertGreater(len(sources), 100)
        self.assertEqual(writers(sources), sorted(NOT_SELECTABLE))

    def test_control_the_scan_sees_every_spelling(self):
        for spelling in SPELLINGS:
            with self.subTest(ascii(spelling)):
                self.assertEqual(writers({'planted': f'x = "a{spelling}b"'}), ['planted'])

    def test_the_registry_path_is_the_path(self):
        self.assertEqual(settings_widgets._REG_PATH, REGISTRY)

    def test_the_program_name_that_is_broken_cannot_be_selected(self):
        block = capture_block.CaptureBlock()
        self.addCleanup(block.deleteLater)
        self.assertFalse(block.name_label.textInteractionFlags()
                         & (Qt.TextInteractionFlag.TextSelectableByMouse
                            | Qt.TextInteractionFlag.TextSelectableByKeyboard))


if __name__ == '__main__':
    unittest.main()
