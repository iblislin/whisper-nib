# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#147: at rest the menu column looks exactly as before the highlight was a thing of its own, when
every item painted its own box. Run by tests/test_vertical_tabs.py, one process per scale
(QT_SCALE_FACTOR is read when the QApplication is created):

    QT_SCALE_FACTOR=1.25 python tests/fixtures/vtab_rest_probe.py

Grabs the column with `QPushButton`'s own painting (the old look, drawn by Qt) and with the
column's, for every item selected, with and without the keyboard focus, and prints one line:
`compared N pictures, M differ, K distinct`.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(REPO, 'tests'), os.path.join(REPO, 'src')]
import sandboxed  # noqa: E402,F401

from PySide6.QtGui import QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

app = QApplication(sys.argv)

from whisperwriter.semantic_qt import tokens  # noqa: E402
from whisperwriter.ui.widgets import vertical_tabs  # noqa: E402
from whisperwriter.ui.widgets.vertical_tabs import VerticalTabs  # noqa: E402
from whisperwriter.ui import motion, theme  # noqa: E402
from whisperwriter.ui.settings_window import tab_icon  # noqa: E402

motion.motion_reduced = lambda: True        # only the rest is looked at here
theme.apply_theme(app)


class OldButton(vertical_tabs._TabButton):
    def paintEvent(self, event):
        QPushButton.paintEvent(self, event)
        if self._mark is not None:
            painter = QPainter(self)
            self._draw_mark(painter, self._mark, 1.0)
            painter.end()


class NoHighlight(vertical_tabs._Highlight):
    def paintEvent(self, event):
        pass


def pictures(button, highlight):
    vertical_tabs._TabButton, vertical_tabs._Highlight = button, highlight
    host = QWidget()
    tabs = VerticalTabs(host)
    for name, icon in (('狀態', 'cpu'), ('逐字稿', 'subtitles'), ('About', 'info')):
        tabs.addTab(QLabel(name), name, tab_icon(icon, theme.px(1, 17)))
    tabs.add_header('設定')
    for name in ('模型', '更新'):
        tabs.addTab(QLabel(name), name, tab_icon('info', theme.px(1, 17)))
    tabs.set_tab_mark(3, tokens.ORANGE, 'x')
    host.resize(420, 330)
    tabs.setGeometry(11, 13, 400, 300)          # an odd place: half pixels at 1.25 and 1.5
    host.show()
    app.processEvents()
    result = []
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        for focused in (False, True):
            if focused:
                tabs.tab_button(index).setFocus()
            else:
                app.focusWidget() and app.focusWidget().clearFocus()
            app.processEvents()
            result.append(host.grab().toImage())
    host.hide()
    return host, result


new_button, new_highlight = vertical_tabs._TabButton, vertical_tabs._Highlight
keep_old, old = pictures(OldButton, NoHighlight)
keep_new, new = pictures(new_button, new_highlight)
assert old[0].devicePixelRatio() == float(os.environ['QT_SCALE_FACTOR'])
distinct = [a for i, a in enumerate(old) if all(a != b for b in old[:i])]
print(f'compared {len(old)} pictures, {sum(a != b for a, b in zip(old, new))} differ, '
      f'{len(distinct)} distinct')
for host in (keep_old, keep_new):
    host.deleteLater()
