#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of the small label that says that a window's sound is recorded (#376, #221), made with the
real status label (`ui/rec_indicator.py`). It changes nothing in the app.

    ~/venv/whisper-nib-314/bin/python tools/capture_label_sketches.py --out build/label-sketches

writes `<out>/label-<one|two>-<light|dark>.png`, a sheet each: the four styles of the status label
down, the cases across; and `<out>/label-screen-<bar|ring>.png`, a whole screen of 1920 x 1080 at half
its size. It prints how far the status label reaches, which decides where a second one can stand.

- one: ONE label for both. The dictation takes it over, with a mark that the recording goes on.
- two: a second, small label beside the status label. Neither changes for the other. It is a bar
  in every style: the logo in a disc is a microphone, which is the one thing that is not recorded.

Both are the label's own notice look (`show_notice`: a coloured bar, or a disc with a coloured ring and
its text beside it), at `SMALL` of the status label's size, in blue: red is the user's own voice.
"""
import argparse
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

ONE, TWO = 'one', 'two'
ALONE, DICTATING, TYPING, SILENT, OFF = CASES = ('alone', 'dictating', 'transcribing', 'silent', 'off')
TITLES = {ALONE: '只有錄製', DICTATING: '錄製，同時在口述', TYPING: '錄製，口述正在轉寫',
          SILENT: '一段時間沒有聲音', OFF: '狀態標籤關掉了，正在口述'}
STYLE_TITLES = {'bar': '長條', 'ring': '環狀頻譜', 'round': '圓形漣漪', 'wavy': '波浪漣漪'}
GROUNDS = {'light': '#F3F3F3', 'dark': '#1C1C1C'}      # approximate desktops, as in tray_icon_sketches.py
NAME, TIME, QUIET = '小島會議', '0:12:31', '沒有聲音'
SCREEN = (1920, 1080)
SCREEN_SCALE = SCREEN[1] / 1440     # what ui/label_scale.py gives such a screen
SMALL = 0.6
CELL = (640, 180)
MIDDLE, TOP = 200, 26              # where the status label's middle and upper edge are in a cell
HEAD, SIDE = 44, 120
RATIO = 1.25                        # device pixels for a pixel of the picture
LEVELS = 200                        # of invented speech at least before a picture, then on to a loud one
LOUD = 0.5


def make_label(style, scale, clock, playful=True):
    from whisperwriter.ui.label_style import STYLES
    from whisperwriter.ui.style_cards import PaintedLabel
    label = PaintedLabel(STYLES[style], clock, True)
    label._playful_source = lambda: playful     # True, the setting's default: the label's own font
    label.picture_scale = scale
    label._dpr = RATIO
    return label


class Labels:
    """The labels of one style, each drawn at a point of a picture."""

    def __init__(self, style, variant):
        self.now, self.style = 0.0, style
        self.big = make_label(style, SCREEN_SCALE, lambda: self.now)
        # (its thin strokes are too thin at the small size: the plain font)
        self.small = make_label('bar' if variant == TWO else style, SCREEN_SCALE * SMALL,
                                lambda: self.now, playful=False)
        self.big._phrase_chooser = lambda phrases: phrases[0]

    def close(self):
        for label in (self.big, self.small):
            label.deleteLater()

    def dictate(self, transcribing=False):
        from whisperwriter.ui.preview_wave import stressed_speech_stream
        from whisperwriter.ui.style_cards import SPEECH_SEED
        self.big.record()
        speech = stressed_speech_stream(SPEECH_SEED)
        for heard, level in enumerate(speech):
            self.now += 0.03
            self.big.hear(level)
            if heard > LEVELS and level > LOUD:
                break
        for level in (level, level):        # a ripple needs a moment to leave the disc
            self.now += 0.15
            self.big.hear(level)
        if transcribing:
            self.big.updateStatus('idle')
            self.big.updateStatus('transcribing')
            self.big.set_progress(0.0)
            self.big._progress = self.big._progress_shown = 0.4
        return self.big

    def capture(self, silent=False):
        from whisperwriter.ui import tokens
        text = f'{NAME}  {QUIET if silent else TIME}'
        self.small.show_notice(text, tokens.ORANGE if silent else tokens.BLUE,
                               icon='warning-circle' if silent else 'record')
        self.small._hide_timer.stop()
        return self.small

    def reach(self):
        """How far right of its middle the status label can come, in pixels: the recording, and for the
        bar every text of a transcription."""
        from PySide6.QtGui import QFontMetrics

        from whisperwriter.ui import status_phrases
        self.big.record()
        if self.big.style().round:
            return self.big.width() / 2
        widest = self.big.width()
        self.big.updateStatus('transcribing')
        metrics = QFontMetrics(self.big.font())
        around = self.big.width() - metrics.horizontalAdvance(self.big._text)
        phrases = [status_phrases.pick(chooser=lambda all_, i=i: all_[i % len(all_)]) for i in range(100)]
        return max([widest] + [around + metrics.horizontalAdvance(text) for text in phrases]) / 2


def draw(painter, label, middle, top):
    """`label` with its middle (a disc's own middle) at x = `middle` and its upper edge at `top`."""
    if label.style().round:
        centre, radius = label._disc_centre(), label._disc_radius()
        left, up = middle - centre.x(), top + radius - centre.y()
    else:
        left, up = middle - label.width() / 2, top
    painter.save()
    painter.translate(round(left * RATIO) / RATIO, round(up * RATIO) / RATIO)
    label._paint_label(painter)
    painter.restore()


def draw_mark(painter, label, middle, top):
    """The recording goes on: a small blue disc with the record sign at the label's upper right."""
    from PySide6.QtCore import QPointF, QRectF, Qt

    from whisperwriter import icons
    from whisperwriter.ui import tokens
    from whisperwriter.ui.widgets.colour import qcolor
    size = label._base_px() * 1.5
    if label.style().round:
        radius = label._disc_radius()
        at = QPointF(middle + 0.71 * radius, top + 0.29 * radius)
    else:
        at = QPointF(middle + label.width() / 2, top)
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(qcolor(tokens.BUTTON_TEXT_INVERTED))
    painter.drawEllipse(at, size / 2 + 2, size / 2 + 2)
    painter.setBrush(qcolor(tokens.BLUE))
    painter.drawEllipse(at, size / 2, size / 2)
    glyph = size * 0.7
    sign = icons.pixmap('record', round(glyph), qcolor(tokens.BUTTON_TEXT_INVERTED), RATIO)
    painter.drawPixmap(QRectF(at.x() - glyph / 2, at.y() - glyph / 2, glyph, glyph), sign,
                       QRectF(sign.rect()))
    painter.restore()


def draw_case(painter, labels, variant, case, middle, top, beside):
    """`beside`: how far from the status label's middle the second label begins."""
    dictating, transcribing = case in (DICTATING, OFF), case == TYPING
    small = labels.capture(silent=case == SILENT)
    if variant == TWO:
        if dictating and case != OFF or transcribing:
            draw(painter, labels.dictate(transcribing), middle, top)
        half = small._disc_radius() if small.style().round else small.width() / 2
        draw(painter, small, middle + beside + half, top)
    elif dictating and case != OFF or transcribing:
        big = labels.dictate(transcribing)
        draw(painter, big, middle, top)
        draw_mark(painter, big, middle, top)
    else:
        draw(painter, small, middle, top)


def sheet(variant, ground, path):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from whisperwriter.ui.label_style import STYLES
    from whisperwriter.ui.widgets.colour import qcolor
    dark = ground == 'dark'
    width, height = SIDE + CELL[0] * len(CASES), HEAD + CELL[1] * len(STYLES)
    image = QImage(round(width * RATIO), round(height * RATIO), QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(RATIO)
    image.fill(qcolor(GROUNDS[ground]))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    ink, line = QColor(255, 255, 255, 200) if dark else QColor(0, 0, 0, 200), QColor(128, 128, 128, 90)
    for column, case in enumerate(CASES):
        painter.setPen(ink)
        painter.drawText(QRectF(SIDE + column * CELL[0], 0, CELL[0], HEAD), Qt.AlignCenter, TITLES[case])
    for row, style in enumerate(STYLES):
        labels = Labels(style, variant)
        beside = labels.reach() + labels.big._edge_margin()
        y = HEAD + row * CELL[1]
        painter.setPen(line)
        painter.drawLine(0, y, width, y)
        painter.setPen(ink)
        painter.drawText(QRectF(0, y, SIDE, CELL[1]), Qt.AlignCenter, STYLE_TITLES[style])
        for column, case in enumerate(CASES):
            cell = QRectF(SIDE + column * CELL[0], y, CELL[0], CELL[1])
            painter.setPen(line)
            painter.drawLine(cell.topLeft(), cell.bottomLeft())
            painter.save()
            painter.setClipRect(cell)
            draw_case(painter, labels, variant, case, cell.left() + MIDDLE, cell.top() + TOP, beside)
            painter.restore()
        labels.close()
    painter.end()
    if not image.save(path, 'PNG'):
        raise RuntimeError(f'could not write {path}')


def whole_screen(style, path):
    """`two` while somebody dictates, over an invented window that fills the screen."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from whisperwriter.ui import tokens
    from whisperwriter.ui.widgets.colour import qcolor
    image = QImage(round(SCREEN[0] * RATIO), round(SCREEN[1] * RATIO), QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(RATIO)
    image.fill(qcolor(tokens.PAGE_BACKGROUND))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.fillRect(QRectF(0, 0, SCREEN[0], 40), qcolor(tokens.BUTTON_BACKGROUND))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(0, 0, 0, 28))
    for row in range(22):       # the lines of a text
        painter.drawRoundedRect(QRectF(360, 130 + row * 42, 1200 - 130 * (row * 7 % 5), 14), 7, 7)
    labels = Labels(style, TWO)
    top = labels.big._edge_margin()
    draw_case(painter, labels, TWO, DICTATING, SCREEN[0] / 2, top, labels.reach() + top)
    labels.close()
    painter.end()
    half = image.scaled(image.size() / 2, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    if not half.save(path, 'PNG'):
        raise RuntimeError(f'could not write {path}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    root = tempfile.mkdtemp(prefix='label-sketches-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(1.0, root)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from PySide6.QtWidgets import QApplication

        from whisperwriter import i18n
        from whisperwriter.ui import theme
        from whisperwriter.ui.label_style import STYLES
        app = QApplication.instance() or QApplication(sys.argv)
        i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
        theme.apply_theme(app)
        paths = []
        for variant in (ONE, TWO):
            for ground in GROUNDS:
                paths.append(os.path.join(out, f'label-{variant}-{ground}.png'))
                sheet(variant, ground, paths[-1])
        for style in ('bar', 'ring'):
            paths.append(os.path.join(out, f'label-screen-{style}.png'))
            whole_screen(style, paths[-1])
        print('\n'.join(paths))
        for style in STYLES:
            labels = Labels(style, TWO)
            print(f'{style}: the status label reaches {labels.reach():.0f} px from its middle on a screen of '
                  f'{SCREEN[0]} x {SCREEN[1]}; the small one is {labels.capture().width()} x {labels.small.height()} px')
            labels.close()
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
