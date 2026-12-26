#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of the messages beside the recording label (#434, `ui/message_label.py`), made with the real labels
and the real transcript box on an invented screen of 1920 x 1080. It records nothing.

    ~/venv/whisper-nib-314/bin/python tools/message_label_pictures.py --out build/message-pictures

writes ten sheets, bar and round: the look, each place, near an edge, with the small label of a window's
recording, a take that begins and ends during a message, the short sentence of a long message, and a failed
paste. It stops
when a message covers another label or leaves the screen.
"""
import argparse
import datetime
import os
import shutil
import sys
import tempfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import capture_label_sketches as cap  # noqa: E402
import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

W, H = cap.SCREEN
GROUND = '#C9D1DA'
SAID = '今天的會議改到下午三點。請大家先看過文件，再來討論下一季的安排。'
STYLES = (('bar', '長條'), ('ring', '圓形'))


def messages():
    """name: (text, colour, icon), the texts as the program says them."""
    from whisperwriter import correction_paste as paste
    from whisperwriter import error_log
    from whisperwriter.ui import tokens
    return {'green': (paste.notice(paste.REPLACED, count=5), tokens.GREEN, 'arrows-clockwise'),
            'orange': (paste.notice(paste.UNSUPPORTED), tokens.ORANGE, 'copy'),
            'long': (paste.notice(paste.OVERTAKEN, count=12), tokens.ORANGE, 'copy'),
            'red': (error_log.category_label('paste'), tokens.RED, 'warning-circle')}


class Scene:
    def __init__(self, position='top', style='bar', small=False, box=True, place=None, dictate=True,
                 name=cap.NAME):
        self.stage = stage = cap.Stage(position, style, name=name)
        self.status = stage.status
        if place:
            for label in (stage.status, stage.label):
                label._position_source = lambda: 'custom'
                label._place_source = lambda: dict(zip('xy', place))
        if small:
            stage.record()
        if dictate:
            self.dictate(box)

    def dictate(self, box=False):
        with mock.patch.object(cap, 'SAID', SAID if box else ''):
            self.stage.dictate()
        return self

    def say(self, which='green'):
        self.status.show_notice(*messages()[which][:2], 60000, messages()[which][2])
        return self

    def windows(self):
        message = self.status.message_label()
        return self.stage.windows() + ([message] if message is not None and message.isVisible() else [])

    def check(self):
        from PySide6.QtCore import QRect
        message = self.status.message_label()
        if message is None or not message.isVisible():
            return
        for window in self.stage.windows():
            if message.geometry().intersects(window.geometry()) and message.glide.state().value == 0:
                raise RuntimeError(f'the message covers {type(window).__name__}: {message.geometry()}')
        if not QRect(0, 0, W, H).contains(message.geometry()):
            raise RuntimeError(f'outside the screen: {message.geometry()}')

    def paint(self, painter):
        self.check()
        for window in self.windows():
            painter.drawPixmap(window.pos(), window.grab())

    def close(self):
        message = self.status.message_label()
        if message is not None:
            message.hide()
        self.stage.close()


class Look:
    """The three colours on a light and a dark ground."""

    def __init__(self, style):
        self.scene = Scene(style=style, box=False)

    def paint(self, painter):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor
        painter.fillRect(QRect(460, 0, 460, 200), QColor(cap.GROUNDS[1]))
        for row, which in enumerate(('green', 'orange', 'red')):
            label = self.scene.say(which).status.message_label()
            for x in (16, 476):
                painter.drawPixmap(x, 14 + row * (label.height() + 12), label.grab())

    def close(self):
        self.scene.close()


def sheet(path, columns, size, shown, cells):
    """`cells`: (title, a Scene or a Look, the corner of the screen that is shown) row by row."""
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QColor, QFont, QPainter
    head, gap = 24, 14
    width, height = size[0] * shown, size[1] * shown
    rows = -(-len(cells) // columns)
    image = cap.picture(columns * (width + gap) + gap, rows * (height + head + gap) + gap, '#FFFFFF')
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    font = QFont('Noto Sans CJK TC')
    font.setPixelSize(15)
    for i, (title, scene, corner) in enumerate(cells):
        x, y = gap + i % columns * (width + gap), gap + i // columns * (height + head + gap)
        painter.setFont(font)
        painter.setPen(QColor('#222222'))
        painter.drawText(QPointF(x, y + 16), title)
        painter.save()
        painter.translate(x, y + head)
        painter.setClipRect(QRectF(0, 0, width, height))
        painter.fillRect(QRectF(0, 0, width, height), QColor(GROUND))
        painter.scale(shown, shown)
        painter.translate(-corner[0], -corner[1])
        scene.paint(painter)
        painter.restore()
        scene.close()
    painter.end()
    cap.save(image, path)


def on_its_way(style):
    """A take begins while a message shows: three quarters of the way."""
    from whisperwriter.ui import motion
    with mock.patch.object(motion, 'motion_reduced', return_value=False):
        scene = Scene(style=style, dictate=False).say().dictate()
    glide = scene.status.message_label().glide
    glide.pause()
    glide.setCurrentTime(round(glide.duration() * .65))
    return scene


def ended(style):
    scene = Scene(style=style, box=False).say()
    scene.status.updateStatus('idle')
    scene.status.hide()
    return scene


def draw(out):
    def path(name):
        return os.path.join(out, name + '.png')

    sheet(path('1-look'), 1, (920, 200), 1, [
        ('長條標籤旁的訊息', Look('bar'), (0, 0)), ('圓形標籤旁的訊息', Look('ring'), (0, 0))])
    sheet(path('2-top-bottom'), 2, (1200, 230), .72, [
        (f'{called}，{where}' + ('，有即時文字' if box else ''), Scene(position, style, box=box).say(),
         (360, 0 if position == 'top' else H - 230))
        for position, where in (('top', '上方'), ('bottom', '下方')) for box in (True, False)
        for style, called in STYLES])
    sheet(path('3-left-right'), 2, (900, 280), .9, [
        (f'{called}，{where}，有即時文字', Scene(position, style).say(), (0 if position == 'left' else W - 900, 400))
        for position, where in (('left', '左邊'), ('right', '右邊')) for style, called in STYLES])
    cells = []
    for place, where in (((.97, .0), '右上角附近'), ((.03, 1.), '左下角附近'), ((.75, .3), '自訂的位置')):
        for style, called in STYLES:
            scene = Scene(style=style, place=place).say('orange')
            top = min(max(scene.status.middle().y() - 110, 0), H - 230)
            cells.append((f'{called}，{where}', scene, (0 if place[0] < .5 else W - 1200, top)))
    sheet(path('4-near-an-edge'), 2, (1200, 230), .72, cells)
    sheet(path('5-with-window-recording'), 2, (1200, 230), .72, [
        (f'{called}，{where}，同時錄製視窗的聲音', Scene(position, style, small=True).say(),
         (480, 0 if position == 'top' else H - 230))
        for position, where in (('top', '上方'), ('bottom', '下方')) for style, called in STYLES] + [
        (f'{called}，右側放不下：訊息到左側',
         Scene(style=style, small=True, name=cap.LONG_NAME, place=(.62, 0)).say('orange'), (W - 1420, 0))
        for style, called in STYLES])
    sheet(path('6-with-window-recording-left-right'), 2, (900, 380), .9, [
        (f'{called}，{where}，同時錄製視窗的聲音', Scene(position, style, small=True).say(),
         (0 if position == 'left' else W - 900, 400))
        for position, where in (('left', '左邊'), ('right', '右邊')) for style, called in STYLES])
    steps = (('1：沒有人說話', lambda style: Scene(style=style, dictate=False).say()),
             ('2：開始說話，訊息滑到旁邊', on_its_way),
             ('3：停在旁邊', lambda style: Scene(style=style, box=False).say()),
             ('4：說完了，訊息還在原地', ended))
    sheet(path('7-begin-and-end'), 2, (800, 160), 1, [
        (f'{called} {title}', make(style), (640, 0)) for title, make in steps for style, called in STYLES])
    sheet(path('8-long-message'), 1, (W, 150), .62, [
        (f'{called}，說話時用短句' + ('，同時錄製視窗的聲音' if small else ''),
         Scene(style=style, small=small).say('long'), (0, 0))
        for style, called in STYLES for small in (False, True)])


def failed_paste(out, app):
    """A failed paste, of a dictation and of a correction, in both languages: it says what to do."""
    from whisperwriter import correction_paste as paste
    from whisperwriter import error_log, i18n
    from whisperwriter.ui import tokens

    def of(code):
        return lambda: error_log.entry_label({'category': error_log.PASTE, 'code': code})
    for name, texts in (
            ('9-failed-paste', (('口述', of(error_log.OWN_WINDOW)),
                                ('修正', lambda: paste.notice(paste.DELETED, count=12)))),
            ('10-failed-paste-other-places', (('文字不在剪貼簿', of(error_log.PASTE_OVERTAKEN)),
                                              ('只打了一部分', of(error_log.TYPING_STOPPED))))):
        cells = []
        for language, spoken in (('zh_TW', '中文'), ('en', 'English')):
            i18n.install(language, app, [os.path.join(REPO, 'translations')])
            for what, text in texts:
                for take in (True, False):
                    for style, called in STYLES:
                        scene = Scene(style=style, box=False, dictate=take)
                        scene.status.show_notice(text(), tokens.RED, 60000, 'warning-circle')
                        cells.append((f'{spoken}，{what}，{called}，' + ('錄音時' if take else '沒有人說話'), scene,
                                      (320, 0)))
        sheet(os.path.join(out, name + '.png'), 2, (W - 320, 160), .6, cells)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    out = os.path.abspath(parser.parse_args(argv).out)
    os.makedirs(out, exist_ok=True)
    root = tempfile.mkdtemp(prefix='message-pictures-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(cap.SCALE, root)
        os.environ['QT_SCALE_FACTOR'] = str(cap.SCALE)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from PySide6.QtWidgets import QApplication

        from whisperwriter import i18n, seasonal
        from whisperwriter.ui import motion, theme
        app = QApplication.instance() or QApplication(sys.argv)
        i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
        theme.apply_theme(app)
        with mock.patch.object(motion, 'motion_reduced', return_value=True), \
                mock.patch.object(seasonal, 'today', lambda: datetime.date(2026, 6, 15)):
            draw(out)
            failed_paste(out, app)
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
