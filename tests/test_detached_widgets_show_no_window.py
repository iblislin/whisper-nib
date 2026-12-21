# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A widget that is removed while it is still shown is not shown as a window (#114, after #14).

`setParent(None)` on a shown widget makes it a top-level widget; on Windows it is then shown for
a frame as a window with a native title bar. #14 fixed that in `Table.set_rows`; this module
drives every other place that removes a widget (a status page that refreshes with new keys and
new memory rows, a diagnostics page whose sections change, a field that loses its badge, a button
that stops loading, a chip that is deleted, the correction popup's keys that are refilled, a
dimmer that is removed) inside a shown window, with the `ShownWindows` recorder installed, and
requires that no top-level widget is shown.

The last test is a scan: `src/` has no bare `setParent(None)`; it goes through
`whisperwriter.ui.widgets.detach.detach`, which hides first.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_detached_widgets_show_no_window.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from shown_windows_support import ShownWindows  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from test_status_page import FACTS  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter import resources  # noqa: E402
from whisperwriter.ui.widgets.chip_editor import ChipEditor  # noqa: E402
from whisperwriter.ui.widgets.form import Field  # noqa: E402
from whisperwriter.ui import app_window, correction_panel  # noqa: E402
from whisperwriter.ui import status_page as sp  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button, is_loading, set_loading  # noqa: E402
from whisperwriter.ui.widgets.dimmer import Dimmer  # noqa: E402

SRC = os.path.join(REPO, 'src', 'whisperwriter')
MB = 2 ** 20


def settle(rounds=3):
    for _ in range(rounds):
        APP.processEvents()


def flush():
    """What deleteLater() waits for: an event loop the unit tests do not run."""
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def ram(*names):
    processes = tuple(resources.ProcessMemory(i + 1, name, 100 * MB) for i, name in enumerate(names))
    return resources.RamUsage(100 * MB * len(names), processes, app_pid=1)


def snapshot(ram_usage):
    return resources.Snapshot(ram_usage, '', resources.GpuUsage(resources.GPU_UNUSED, 0, 0))


class DetachedWidgetsShowNoWindow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.addCleanup = cls.addClassCleanup
        themed(cls)

    def host(self, widget, width=600, height=400):
        """Show `widget` (the window of the test) and let it settle before the recorder starts."""
        widget.resize(width, height)
        widget.show()
        settle()
        self.addCleanup(self.dispose, widget)
        return widget

    @staticmethod
    def dispose(widget):
        widget.hide()
        widget.deleteLater()
        flush()

    def recorded(self, window, action):
        """What `action()` showed as a top-level widget, other than `window` itself."""
        with ShownWindows(allowed=[window]) as shown:
            action()
            settle()
            flush()
            settle()
        return shown

    def assertNoWindow(self, window, action):
        shown = self.recorded(window, action)
        self.assertFalse(shown.seen, 'top-level windows were shown: ' + shown.report())

    # The control: the recorder must see the flash this module is about, or it proves nothing.
    def test_the_recorder_sees_a_shown_widget_that_is_detached(self):
        window = self.host(QWidget())
        QVBoxLayout(window)
        label = QLabel('x', window)
        window.layout().addWidget(label)
        settle()
        shown = self.recorded(window, lambda: (window.layout().removeWidget(label),
                                               label.setParent(None), label.show()))
        self.assertEqual(len(shown.seen), 1, shown.seen)
        label.deleteLater()

    # status_page.py: KeyCaps.set_chords ------------------------------------------------------
    def test_keycaps_that_change_show_no_window(self):
        patched_config(self)
        caps = self.host(sp.KeyCaps())
        caps.set_chords('ctrl+shift+space')
        settle()

        def change():
            caps.set_chords('f13, ctrl+alt+z')
            caps.set_chords('ctrl_right')

        self.assertNoWindow(caps, change)

    # status_page.py: StatusPage._rebuild keeps the listening cell across a rebuild ---------------
    def test_a_status_page_whose_rows_change_shows_no_window(self):
        patched_config(self)
        facts = dict(FACTS)
        page = sp.StatusPage()
        page.set_facts_provider(lambda: facts)
        self.host(page, height=700)
        page.refresh_facts()
        page.show_snapshot(snapshot(ram('a.exe', 'b.exe')))
        settle()

        def refresh():
            # the general table (which holds the listening keys) is rebuilt when the model row
            # gains or loses its read bar; the memory table when its rows change; two rebuilds
            # in one turn of the event loop, the way a refresh of live data lands
            for stage, percent in (('Reading', 10), (None, None), ('Reading', 40)):
                facts.update(load_stage_text=stage, load_percent=percent)
                page.refresh_facts()
            page.show_snapshot(snapshot(ram('a.exe', 'b.exe', 'c.exe')))      # a row more
            page.show_snapshot(snapshot(None))                                # the memory is gone
            page.show_snapshot(snapshot(ram('a.exe')))
            page.set_listening_keys('f13, ctrl+shift+space')

        self.assertNoWindow(page, refresh)
        settle()
        self.assertTrue(page.listening.isVisibleTo(page), 'the listening keys must stay shown')
        self.assertIs(page.table.cell_widget(0, 1), page.listening)

    # app_window.py: DiagnosticsPage._rebuild -------------------------------------------------
    def test_a_diagnostics_page_whose_sections_change_shows_no_window(self):
        sections = [[('Runtime', [('a', '1'), ('b', '2')]), ('Config', [('c', '3', 'file')])]]
        patched_config(self)
        with mock.patch.object(app_window.diagnostics, 'collect_current',
                               side_effect=lambda *a, **k: sections[0]):
            page = app_window.DiagnosticsPage(error_log_source=None, dev_mode=False)
            self.host(page, height=700)
            page.refresh()
            settle()

            def change():
                sections[0] = [('Runtime', [('a', '1')]), ('Other', [('z', '9'), ('y', '8')])]
                page.refresh()
                sections[0] = [('Runtime', [('a', '1')])]
                page.refresh()

            self.assertNoWindow(page, change)
        self.assertEqual(len(page._tables), 1)

    # ui/widgets/form.py: Field.set_badge ----------------------------------------------------
    def test_a_field_that_loses_its_badge_shows_no_window(self):
        for title in ('Input method', None):
            with self.subTest(title=title):
                field = self.host(Field(title, QLabel('control')), height=200)
                field.set_badge('Restart required')
                settle()

                def change():
                    field.set_badge('')
                    field.set_badge('Again')            # added and removed in one turn
                    field.set_badge('')

                self.assertNoWindow(field, change)
                self.assertIsNone(field.badge_text())

    # ui/widgets/buttons.py: set_loading ------------------------------------------------------
    def test_a_button_that_stops_loading_shows_no_window(self):
        host = self.host(QWidget(), height=200)
        QVBoxLayout(host)
        button = Button('Go')
        host.layout().addWidget(button)
        settle()
        set_loading(button, True)
        settle()

        def toggle():
            set_loading(button, False)
            set_loading(button, True)                # on and off again in one turn
            set_loading(button, False)

        self.assertNoWindow(host, toggle)
        self.assertFalse(is_loading(button))

    # ui/widgets/chip_editor.py ---------------------------------------------------------------
    def test_a_chip_editor_that_loses_chips_shows_no_window(self):
        editor = self.host(ChipEditor(), height=300)
        editor.set_rows([('a',), ('b',), ('c',), ('d',)])
        settle()

        def change():
            editor.remove_row(1)
            editor.set_rows([('x',), ('y',)])
            editor.set_rows([])

        self.assertNoWindow(editor, change)

    # ui/correction_panel.py: _ShortcutTable._fill_keys ---------------------------------------
    def test_the_correction_keys_that_are_refilled_show_no_window(self):
        table = self.host(correction_panel._ShortcutTable(APP.font()), height=400)

        def refill():
            table.set_hotkey(['Ctrl', 'Alt', 'Z'])
            table.set_hotkey(['Win', 'Shift', 'Q'])     # refilled twice in one turn

        self.assertNoWindow(table, refill)

    # ui/widgets/dimmer.py -------------------------------------------------------------------
    def test_a_dimmer_that_is_removed_shows_no_window(self):
        window = self.host(QWidget(), height=200)
        dimmer = Dimmer(window)
        dimmer.fade_in()
        settle()
        self.assertNoWindow(window, dimmer.remove)

    # The scan --------------------------------------------------------------------------------
    def test_no_source_file_detaches_a_widget_with_a_bare_set_parent_none(self):
        """Every removal goes through `detach` (which hides first); the one file allowed to call
        `setParent(None)` is the helper itself."""
        allowed = {os.path.join('ui', 'widgets', 'detach.py')}
        pattern = re.compile(r'\bsetParent\(\s*None\s*\)')
        found, scanned = [], 0
        for folder, _dirs, files in os.walk(SRC):
            for name in files:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(folder, name)
                relative = os.path.relpath(path, SRC)
                scanned += 1
                if relative in allowed:
                    continue
                with open(path, encoding='utf-8') as f:
                    for n, line in enumerate(f, 1):
                        if pattern.search(line.split('#', 1)[0]):
                            found.append(f'{relative}:{n}')
        self.assertGreater(scanned, 50, 'the scan read almost nothing')
        self.assertEqual(found, [], 'use whisperwriter.ui.widgets.detach.detach(widget): ' + ', '.join(found))

    def test_the_scan_finds_a_bare_call_when_there_is_one(self):
        """The control of the scan: the helper itself holds the call, so a scan that did not
        look at it would be the one that found nothing."""
        with open(os.path.join(SRC, 'ui', 'widgets', 'detach.py'), encoding='utf-8') as f:
            self.assertRegex(f.read(), r'setParent\(\s*None\s*\)')


if __name__ == '__main__':
    unittest.main()
