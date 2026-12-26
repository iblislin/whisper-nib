#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Draw the moving picture of the live preview that README.md and README.en.md show (#408): somebody
speaks, grey words appear beside the recording label and turn black, and the finished text stands in
the window below. Run it from the repository root and commit the four files that it writes:

    uv pip install --python ~/venv/whisper-nib-314/bin/python --target /tmp/pillow pillow
    PYTHONPATH=/tmp/pillow ~/venv/whisper-nib-314/bin/python tools/readme_demo.py --out docs/images

    docs/images/<lang>-preview-demo.webp    the moving picture, an animated WebP in an endless loop
    docs/images/<lang>-preview-still.webp   its first frame, for a reader who asked for less motion

They are stored in Git LFS (`.gitattributes`), as the other pictures are, and each version that is pushed
stays there: look at the files first, push once. Pillow writes the WebP. It is needed only here and is no dependency of the program, so it goes into a
folder of its own. `<lang>` is `zh-TW` or `en`; `--lang` draws one of them.

No screen is recorded. Every frame is drawn by the program's own label and transcript box from a clock
that this tool moves on by 1/60 s (tools/preview_replay.py), so none is late. The times in the file are
whole milliseconds, because WebP has no finer ones: 17, 16, 17 and again, which is 60 frames a second to
the last frame.

It plays SPEED times as fast as the real program. A sign in its corner says so, and a line under it in both
READMEs. The still picture has no sign.
Faster means that only every SPEEDth moment is drawn: a frame never stands shorter than 1/60 s, because
browsers slow such pictures down. The empty window before the take and the finished text after it keep their
own pace, so that the text can be read.

What is said, and when each word shows, is a recorded timeline of the real preview:
tests/fixtures/readme_demo.json. Beside the events it has `levels`, the loudness of the same
speech, LEVELS_PER_SECOND peaks a second, and `times`, how long the graphics card took. Its `source` says
how it was made. To show other words, record another timeline (tools/preview_emit_capture.py --server); the
texts in it are not changed by hand. Both languages show the same Chinese speech, because the model
writes Chinese; the interface and the window are in the language of the README.

The picture begins in the middle of the scene, at the first moment that has black and grey words: that
is what a reader sees where the picture does not move. It has nothing of the machine that it was drawn
on: readme_screenshot.py's `isolate_environment`, as in tools/readme_screenshots.py.
"""
import argparse
import collections
import io
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402

LANGUAGES = {'zh_TW': 'zh-TW', 'en': 'en'}      # UI language -> the name in the file names
TIMELINE = os.path.join(REPO, 'tests', 'fixtures', 'readme_demo.json')

FPS = 60
SPEED = 2                       # how many times faster than the real program; the READMEs say so
LEVELS_PER_SECOND = 30          # of the scene: one bar in 1/30 s, an even pace (the recorder's is 33.3)
SCALE = 2                       # device pixels for a logical one: sharp on a hi-dpi screen
SIZE = (800, 372)               # logical px; GitHub's column is about 830 wide
LABEL_SCALE = 0.62              # the label's size (#253): a line of the box holds a long sentence

LEAD_MS = 300                   # the empty window before the label comes
REST_MS = 1600                  # the finished text, after the box has closed
FADE_MS = 400                   # ... which then goes, so that the loop has no jump
CARET_MS = 530                  # half a blink of the caret

GROUND = '#1b1e24'
WINDOW = '#2a2e37'
WINDOW_BAR = '#343944'
WINDOW_DOT = '#565d6b'
WINDOW_TITLE = '#a4abb8'
WINDOW_TEXT = '#e9ebef'
CARET = '#6fb1f0'
WINDOW_RECT = (56, 160, 688, 184)       # x, y, width, height, logical px
WINDOW_BAR_PX = 32
WINDOW_TEXT_PX = 20
WINDOW_LINE_PX = 32
WINDOW_PAD_PX = 22

# What the window has before anybody speaks: a message that has only its first words.
TEXTS = {
    'zh_TW': {'title': '新訊息', 'greeting': '大家好：'},
    'en': {'title': 'New message', 'greeting': 'Hi everyone,'},
}


def file_names(language):
    tag = LANGUAGES[language]
    return f'{tag}-preview-demo.webp', f'{tag}-preview-still.webp'


def frame_ends(count):
    """When each of `count` frames ends, in whole ms: rounded from the exact time, so that the rounding
    never adds up."""
    return [round((i + 1) * 1000 / FPS) for i in range(count)]


def make_label(typing_ms, clock):
    """The bar label of the default settings, on a virtual screen as wide as the picture."""
    from PySide6.QtCore import QPoint, QRect
    from whisperwriter.ui.label_style import BAR
    from whisperwriter.ui.rec_indicator import RecIndicator
    import preview_replay
    import readme_screenshots
    badge = RecIndicator(platform_name='offscreen', compositor_probe=lambda: True,
                         position_source=lambda: 'top', playful_source=lambda: False,
                         transcript_font_source=lambda: 'label',
                         transcript_typing_source=lambda: typing_ms, opacity_source=lambda: 100,
                         cursor_source=lambda: QPoint(-10 ** 6, -10 ** 6), clock=clock.seconds,
                         today_source=lambda: readme_screenshots.DAY, style_source=lambda: BAR)
    badge._screen_for_label = lambda: preview_replay.FakeScreen(QRect(28, 8, SIZE[0] - 56, SIZE[1]))
    badge._size_on = lambda _screen: LABEL_SCALE
    return badge


class Scene:
    """One language's scene. `frames()` gives the QImages of the moving picture, 1/60 s each."""

    def __init__(self, language, timeline):
        import preview_replay
        self.words = TEXTS[language]
        self.timeline = timeline
        self.replay = preview_replay.Replay(timeline, make=make_label)
        self.replay.badge._level_timer.stop()
        self.said = next(e for e in reversed(timeline['events']) if e['kind'] == 'result')
        self.transcribing_ms = next(e['t'] * 1000 for e in timeline['events']
                                    if e['kind'] == 'status' and e['status'] == 'transcribing')
        self.first_picture = None       # the frame that shows black and grey words, all typed

    def frames(self):
        """Yield the frames in the order of the scene; `first_picture` is known afterwards. The scene goes
        on by 1/60 s whatever SPEED is, so that the same moments look the same."""
        replay, clock = self.replay, self.replay.clock
        index, begun, closed_ms, levels = 0, None, None, 0
        drawn, good = 0, False
        clock.ms = -LEAD_MS
        while True:
            now = index * 1000 / FPS - LEAD_MS
            while clock.ms < now:       # in small steps: a character typed late would type the next late
                clock.ms = min(now, clock.ms + 4)
                if begun is not None:
                    replay.catch_up()
            if begun is None and now >= 0:
                begun = index
                replay.start()
                replay.badge._level_timer.stop()
            if begun is not None:
                due = int(now * LEVELS_PER_SECOND / 1000 + 1e-6) + 1
                for level in self.timeline['levels'][levels:due]:
                    replay.badge.push_level(level)
                levels = max(levels, due)
                frame = replay.catch_up()
                good = bool(frame.text) and not replay.box.pending_steps() \
                    and any(frame.settled) and not all(frame.settled) and self.caret_on(now)
                if closed_ms is None and now >= self.said['t'] * 1000 and not frame.visible:
                    closed_ms = now
            if closed_ms is not None and now >= closed_ms + REST_MS + FADE_MS:
                break
            # every SPEEDth moment from the label's coming to the box's end; the empty window and the
            # finished text, which must be read, keep their own pace
            if begun is None or closed_ms is not None or (index - begun) % SPEED == 0:
                if self.first_picture is None and good:
                    self.first_picture = drawn
                yield self.draw(now, closed_ms)
                drawn += 1
            index += 1
        if self.first_picture is None:
            raise RuntimeError('no moment of the scene shows black and grey words')

    @staticmethod
    def caret_on(now):
        return (now + LEAD_MS) // CARET_MS % 2 == 0

    def draw(self, now, closed_ms):
        from PySide6.QtGui import QColor, QImage, QPainter
        badge = self.replay.badge
        image = QImage(SIZE[0] * SCALE, SIZE[1] * SCALE, QImage.Format_RGB888)
        image.setDevicePixelRatio(SCALE)
        image.fill(QColor(GROUND))
        painter = QPainter(image)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        strength = 0.0
        if now >= self.said['t'] * 1000:
            going = 0.0 if closed_ms is None else (now - closed_ms - REST_MS) / FADE_MS
            strength = 1.0 - min(1.0, max(0.0, going))
        self.draw_window(painter, now, strength)
        # Qt's own animations take their time from the wall clock when events run; none run here, and
        # they are put where this clock says
        if badge.isVisible():
            if badge.waveform_visible():
                badge.pulse.setCurrentTime(round(now) % badge.pulse.duration())
            elif now >= self.transcribing_ms:
                badge.morph.setCurrentTime(min(badge.morph.duration(), round(now - self.transcribing_ms)))
        for widget in (badge, self.replay.box):
            if widget.isVisible():
                painter.drawPixmap(widget.frameGeometry().topLeft(), widget.grab())
        painter.end()
        return image

    def draw_window(self, painter, now, strength):
        """The editor: its bar, the greeting and, at `strength` 0..1, what was said; then the caret."""
        from PySide6.QtCore import QPointF, QRectF, Qt
        from PySide6.QtGui import QColor, QFont, QFontMetricsF
        from PySide6.QtWidgets import QApplication
        from whisperwriter.ui.transcript_box import wrap_lines
        rect = QRectF(*WINDOW_RECT)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(WINDOW_BAR))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setBrush(QColor(WINDOW))
        body = rect.adjusted(0, WINDOW_BAR_PX, 0, 0)
        painter.drawRoundedRect(body, 8, 8)
        painter.drawRect(QRectF(body.left(), body.top(), body.width(), 10))
        painter.setBrush(QColor(WINDOW_DOT))
        for dot in range(3):
            painter.drawEllipse(QPointF(rect.left() + 20 + 18 * dot, rect.top() + WINDOW_BAR_PX / 2), 5, 5)
        font = QFont(QApplication.font())
        font.setPixelSize(14)
        painter.setFont(font)
        painter.setPen(QColor(WINDOW_TITLE))
        painter.drawText(QRectF(rect.left(), rect.top(), rect.width(), WINDOW_BAR_PX), Qt.AlignCenter,
                         self.words['title'])
        font.setPixelSize(WINDOW_TEXT_PX)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        left, top = body.left() + WINDOW_PAD_PX, body.top() + 14

        def line(number, text):
            base = top + number * WINDOW_LINE_PX + (WINDOW_LINE_PX + metrics.ascent() - metrics.descent()) / 2
            painter.drawText(QPointF(left, base), text)

        painter.setPen(QColor(WINDOW_TEXT))
        line(0, self.words['greeting'])
        said = wrap_lines(self.said['text'], font, int(body.width() - 2 * WINDOW_PAD_PX))
        if strength > 0:
            colour = QColor(WINDOW_TEXT)
            colour.setAlphaF(strength)
            painter.setPen(colour)
            for number, text in enumerate(said):
                line(1 + number, text)
        if self.caret_on(now) and strength in (0.0, 1.0):
            last = said[-1] if strength else ''
            x = left + metrics.horizontalAdvance(last) + 1
            y = top + (len(said) if strength else 1) * WINDOW_LINE_PX
            painter.fillRect(QRectF(x, y + 4, 2, WINDOW_LINE_PX - 8), QColor(CARET))

    def close(self):
        self.replay.close()


def paint_speed(image):
    """The sign of a fast-forward and SPEED in the upper right corner of a frame, in the quiet colour of
    the window's title."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QPainter, QPolygonF
    from PySide6.QtWidgets import QApplication
    painter = QPainter(image)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    right, middle, high = WINDOW_RECT[0] + WINDOW_RECT[2], 33, 12
    font = QFont(QApplication.font())
    font.setPixelSize(18)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(WINDOW_TITLE))
    painter.drawText(QRectF(right - 30, middle - 15, 30, 30), Qt.AlignRight | Qt.AlignVCenter, f'{SPEED}×')
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(WINDOW_TITLE))
    for left in (right - 50, right - 40):
        painter.drawPolygon(QPolygonF([QPointF(left, middle - high / 2), QPointF(left + 10, middle),
                                       QPointF(left, middle + high / 2)]))
    painter.end()


def picture_of(frame):
    from PIL import Image
    return Image.frombytes('RGB', (frame.width(), frame.height()), bytes(frame.constBits()), 'raw', 'RGB',
                           frame.bytesPerLine())


def encode(frames, path, quality):
    """Write the QImages `frames` as an endless animated WebP: each one as the part that changed."""
    pictures = [picture_of(frame) for frame in frames]
    ends = frame_ends(len(pictures))
    durations = [end - start for start, end in zip([0] + ends, ends)]
    out = io.BytesIO()
    pictures[0].save(out, 'WEBP', save_all=True, append_images=pictures[1:], duration=durations, loop=0,
                     **quality)
    with open(path, 'wb') as f:
        f.write(out.getvalue())


def read_webp(path):
    """What the WebP file at `path` says itself: {'size': (width, height), 'loop': count (0: endless),
    'durations': [ms of each frame]}; a still picture has no frame of its own and loop None."""
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        why = ''
        if data[:8] == b'version ':
            why = (' but a Git LFS pointer: run `git lfs pull` (docs/dev-setup.md). On GitHub only the job '
                   '`timing` of tests.yml has the pictures')
        raise ValueError(f'{path} is not a WebP file{why}')
    found = {'size': None, 'loop': None, 'durations': []}
    at = 12
    while at + 8 <= len(data):
        kind, length = data[at:at + 4], int.from_bytes(data[at + 4:at + 8], 'little')
        body = data[at + 8:at + 8 + min(length, 32)]
        if kind == b'VP8X':
            found['size'] = tuple(int.from_bytes(body[i:i + 3], 'little') + 1 for i in (4, 7))
        elif kind == b'VP8L' and found['size'] is None:
            bits = int.from_bytes(body[1:5], 'little')
            found['size'] = (bits & 0x3fff) + 1, (bits >> 14 & 0x3fff) + 1
        elif kind == b'ANIM':
            found['loop'] = int.from_bytes(body[4:6], 'little')
        elif kind == b'ANMF':
            found['durations'].append(int.from_bytes(body[12:15], 'little'))
        at += 8 + length + length % 2
    return found


def render(language, out, timeline=None):
    """Write both files of `language` into `out`. Must run in a process with no QApplication yet."""
    root = tempfile.mkdtemp(prefix='readme-demo-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(SCALE, root)
        os.environ['QT_SCALE_FACTOR'] = str(SCALE)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        import preview_replay
        import readme_screenshots
        shooter = readme_screenshots.Shooter(language, SCALE, root)
        shooter.start()
        with shooter.configured():
            scene = Scene(language, preview_replay.load(timeline or TIMELINE))
            frames = list(scene.frames())
            scene.close()
        frames = frames[scene.first_picture:] + frames[:scene.first_picture]
        os.makedirs(out, exist_ok=True)
        moving, still = (os.path.join(out, name) for name in file_names(language))
        picture_of(frames[0]).save(still, 'WEBP', lossless=True, quality=100, method=6)
        if SPEED != 1:
            for frame in frames:
                paint_speed(frame)
        encode(frames, moving, {'lossless': True, 'quality': 60, 'method': 4})
        return [moving, still]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the pictures go to')
    parser.add_argument('--lang', choices=sorted(LANGUAGES),
                        help='draw this language in this process (default: both, in children)')
    parser.add_argument('--timeline', help='another recorded timeline (with --lang)')
    args = parser.parse_args(argv)
    if args.lang is None:
        if args.timeline:
            parser.error('--timeline needs --lang')
        for language in sorted(LANGUAGES):
            subprocess.run([sys.executable, os.path.abspath(__file__), '--lang', language,
                            '--out', args.out], check=True)
        return 0
    for path in render(args.lang, args.out, args.timeline):
        found = read_webp(path)
        gaps = collections.Counter(found['durations'])
        print(f'{path}: {found["size"][0]} x {found["size"][1]} px, {os.path.getsize(path)} bytes, '
              f'{len(found["durations"])} frames in {sum(found["durations"])} ms, '
              f'gaps {dict(sorted(gaps.items()))}, loop {found["loop"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
