#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Try the logo whose light stays in its place while the window moves (#273) without the app: one
small window with the status page's logo, lit by the lamp, beside today's.

The two logos are the program's own widget. The switch gives the first one today's light too, to
compare them in the same place; a click on a logo turns its nib. Nothing the installed app uses is
touched: no setting, file, hotkey or running copy.

    python tools/try_logo_light.py [--language zh_TW] [--check]

--check moves the window to the left, the middle and the right by itself, prints the angles and ends.
"""
import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

TEXTS = {
    'zh_TW': {
        'help': '把這個視窗拖到螢幕的左邊、中間、右邊：左邊的 logo 由螢幕正上方的燈照亮，'
                '陰影會跟著位置平順地轉過去；右邊是現在的樣子。按一下 logo，筆尖會轉一圈。',
        'lit': '燈固定在螢幕上方', 'today': '現在的樣子', 'switch': '左邊的 logo 用固定的燈',
        'still': '模擬系統設定「減少動態效果」', 'reduced': '減少動態效果：光一直從正上方來',
        'left': '光從左上方來，{} 度', 'right': '光從右上方來，{} 度', 'above': '光從正上方來',
        'wayland': '這個桌面（Wayland）不告訴程式視窗在哪裡，所以光一直從正上方來'},
    'en': {
        'help': 'Drag this window to the left, the middle and the right of the screen: a lamp over the '
                'middle of the screen lights the logo on the left, so its shadows turn smoothly; the one '
                'on the right is as it is today. A click on a logo turns its nib.',
        'lit': 'Lamp over the screen', 'today': 'As it is today', 'switch': 'Lamp for the logo on the left',
        'still': 'As if the system asked for reduced motion',
        'reduced': 'Reduced motion: light always from straight above',
        'left': 'Light from the upper left, {} degrees', 'right': 'Light from the upper right, {} degrees',
        'above': 'Light from straight above',
        'wayland': 'This desktop (Wayland) does not tell a program where its window is, so the light '
                   'always comes from straight above'},
}


def build(texts):
    """The window: `lit` and `today` are its two logos, `switch` the comparison, `still` the system's
    wish for reduced motion."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QGridLayout, QLabel, QLayout, QWidget
    from whisperwriter.ui import motion, theme
    from whisperwriter.ui.app_window import LogoBanner
    from whisperwriter.ui.widgets.toggle import Toggle

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle('WhisperNib #273')
            self.lit, self.today = LogoBanner(spin=True, light=True), LogoBanner(spin=True)
            self._lamp = self.lit.light
            self.switch = Toggle(texts['switch'], checked=True)
            self.switch.toggled.connect(self._switched)
            self.still = Toggle(texts['still'])
            self.still.toggled.connect(self._stilled)
            self._lamp.reduced_motion = lambda: self.still.isChecked() or motion.motion_reduced()
            self.where = QLabel()
            text = QLabel(texts['help'])
            text.setWordWrap(True)
            layout = QGridLayout(self)
            layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, max(1, self.fontInfo().pixelSize())))
            layout.addWidget(text, 0, 0, 1, 2)
            for column, (logo, name) in enumerate(((self.lit, 'lit'), (self.today, 'today'))):
                layout.addWidget(logo, 1, column, Qt.AlignHCenter)
                layout.addWidget(QLabel(texts[name]), 2, column, Qt.AlignHCenter)
            layout.addWidget(self.switch, 3, 0, 1, 2)
            layout.addWidget(self.still, 4, 0, 1, 2)
            layout.addWidget(self.where, 5, 0, 1, 2)
            layout.setSizeConstraint(QLayout.SetFixedSize)      # a tiling window manager lets it float
            self._say()

        def _switched(self, on):
            self.lit.light = self._lamp if on else None
            self.lit.update()

        def _stilled(self, _on):
            self._lamp.follow()
            self._say()

        def _say(self):
            angle = self._lamp.angle
            if QGuiApplication.platformName().startswith('wayland'):
                self.where.setText(texts['wayland'])
            elif self._lamp.reduced_motion():
                self.where.setText(texts['reduced'])
            else:
                name = 'left' if angle > 0 else 'right' if angle < 0 else 'above'
                self.where.setText(texts[name].format(abs(angle)))

        def moveEvent(self, event):     # noqa: N802
            super().moveEvent(event)
            self._say()         # the logo's light has seen the event before the window

        def showEvent(self, event):     # noqa: N802
            super().showEvent(event)
            self._say()

    return Window()


def check(window):
    """The angles with the window at the left, in the middle and at the right of its screen; raises
    RuntimeError when the light did not follow."""
    from PySide6.QtTest import QTest
    screen = window.screen().geometry()
    angles = []
    for x in (screen.left(), screen.center().x() - window.lit.geometry().center().x(),
              screen.right() - window.width()):
        window.move(x, screen.top() + screen.height() // 4)
        QTest.qWait(200)        # a window manager answers in its own time
        angles.append(window.lit.light.angle)
    if not angles[0] < angles[1] < angles[2]:
        raise RuntimeError(f'the light did not follow the window: {angles}')
    return angles


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--language', default='zh_TW', choices=sorted(TEXTS))
    parser.add_argument('--check', action='store_true', help='move the window by itself and end')
    a = parser.parse_args(argv)
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv[:1])
    from whisperwriter.ui.theme import apply_theme
    apply_theme(app)
    window = build(TEXTS[a.language])
    window.show()
    try:
        if a.check:
            print(json.dumps({'angles': check(window)}))
        else:
            app.exec()
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


if __name__ == '__main__':
    main()
