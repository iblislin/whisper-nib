#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of the small label that says that a window's sound is recorded (#376, `ui/capture_label.py`),
made with the real labels and the real transcript box on an invented screen. It records nothing.

    ~/venv/whisper-nib-314/bin/python tools/capture_label_sketches.py --out build/label-sketches

writes

- `label-look.png`: the label alone, without sound, with a long name and in the plain font, on a light and
  a dark ground;
- `label-places.png`: a screen of 1920 x 1080 for each place of the status label (down) and each of its
  styles (across), while somebody dictates, with the box of the text so far.

(The first version of this file drew the two forms the maintainer chose between.)
"""
import argparse
import os
import shutil
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

NAME, LONG_NAME = '小島會議', '山雀瀏覽器（所有分頁，還有一個很長的名字）'
SAID = '即時預覽：這裡會先顯示目前聽到的內容，放開按鍵後才貼上完整的文字。'
GROUNDS = ('#F3F3F3', '#1C1C1C')        # approximate desktops, as in tray_icon_sketches.py
SCREEN = (1920, 1080)
SCALE = 1.5             # device pixels for a pixel, as on a screen at 150 %
SHOWN = 0.4             # of its size a screen is in the picture of the places
ELAPSED_S = 751.0


class Stage:
    """The two labels on one invented screen."""

    def __init__(self, position='top', style='bar', playful=True, name=NAME):
        import tab_switch_probe as probe
        from PySide6.QtCore import QPoint, QRect

        from whisperwriter.ui.capture_label import CaptureLabel
        from whisperwriter.ui.label_style import STYLES
        from whisperwriter.ui.rec_indicator import RecIndicator

        class Screen:
            def geometry(self):
                return QRect(0, 0, *SCREEN)
            availableGeometry = geometry

            def refreshRate(self):  # noqa: N802
                return 60.0
        screen, options = Screen(), dict(position_source=lambda: position, playful_source=lambda: playful,
                                         opacity_source=lambda: 80)
        self.status = RecIndicator(style_source=lambda: STYLES[style], cursor_source=lambda: QPoint(3, 3),
                                   transcript_typing_source=lambda: 0, **options)

        def choose():
            self.status._screen = screen
            return screen
        self.recording = probe.still_recording((name,), elapsed_s=ELAPSED_S)
        self.label = CaptureLabel(self.recording, self.status, **options)
        self.patches = [mock.patch.object(self.status, '_screen_for_label', choose),
                        mock.patch.object(self.label, '_its_screen', lambda: screen)]
        for patch in self.patches:
            patch.start()

    def record(self, silent_s=None):
        self.recording.live, self.recording.silent_s = True, silent_s
        self.recording.changed.emit()

    def dictate(self):
        from whisperwriter.ui.preview_wave import stressed_speech_stream
        from whisperwriter.ui.style_cards import SPEECH_SEED
        self.status.updateStatus('recording')
        for level, _ in zip(stressed_speech_stream(SPEECH_SEED), range(200)):
            self.status.push_level(level)
        self.status.set_session_text(SAID)

    def windows(self):
        return [w for w in (self.status.transcript_box(), self.status, self.label) if w.isVisible()]

    def close(self):
        for patch in self.patches:
            patch.stop()
        for window in (self.label, self.status):
            window.hide()
            window.deleteLater()


def picture(width, height, ground):
    from PySide6.QtGui import QColor, QImage
    image = QImage(round(width * SCALE), round(height * SCALE), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(SCALE)
    image.fill(QColor(ground))
    return image


def save(image, path):
    if not image.save(path, 'PNG'):
        raise RuntimeError(f'could not write {path}')
    print(path)


def draw_look(path):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QPainter
    cases = ((NAME, None, True), (NAME, 45.0, True), (LONG_NAME, None, True), (NAME, None, False))
    image = picture(420 * len(cases), 90 * len(GROUNDS), GROUNDS[0])
    painter = QPainter(image)
    for row, ground in enumerate(GROUNDS):
        painter.fillRect(QRect(0, 90 * row, 420 * len(cases), 90), QColor(ground))
        for column, (name, silent_s, playful) in enumerate(cases):
            stage = Stage(playful=playful, name=name)
            stage.record(silent_s)
            painter.drawPixmap(420 * column + 20, 90 * row + 20, stage.label.grab())
            print(f'{stage.label.text()!r}: {stage.label.width()} x {stage.label.height()}')
            stage.close()
    painter.end()
    save(image, path)


def draw_places(path):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter

    from whisperwriter.ui.label_style import STYLES
    from whisperwriter.ui.rec_indicator import POSITIONS
    wide, high, gap = SCREEN[0] * SHOWN, SCREEN[1] * SHOWN, 12
    image = picture((wide + gap) * len(STYLES), (high + gap) * len(POSITIONS), '#FFFFFF')
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for row, position in enumerate(POSITIONS):
        for column, style in enumerate(STYLES):
            stage = Stage(position, style)
            stage.record()
            stage.dictate()
            painter.save()
            painter.translate(column * (wide + gap), row * (high + gap))
            painter.scale(SHOWN, SHOWN)
            painter.fillRect(QRectF(0, 0, *SCREEN), QColor('#D9DDE2'))
            boxes = [w.geometry() for w in stage.windows()]
            if len(boxes) != 3 or any(stage.label.geometry().intersects(box) for box in boxes[:2]):
                raise RuntimeError(f'{position} {style}: something covers the small label: {boxes}')
            for window in stage.windows():
                painter.drawPixmap(window.pos(), window.grab())
            painter.restore()
            stage.close()
    painter.end()
    save(image, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    root = tempfile.mkdtemp(prefix='label-sketches-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(SCALE, root)
        os.environ['QT_SCALE_FACTOR'] = str(SCALE)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from PySide6.QtWidgets import QApplication

        from whisperwriter import i18n
        from whisperwriter.ui import motion, theme
        app = QApplication.instance() or QApplication(sys.argv)
        i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
        theme.apply_theme(app)
        with mock.patch.object(motion, 'motion_reduced', return_value=True):    # each where it ends up
            draw_look(os.path.join(out, 'label-look.png'))
            draw_places(os.path.join(out, 'label-places.png'))
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
