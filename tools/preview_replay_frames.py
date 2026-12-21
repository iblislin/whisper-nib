# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Save what the transcript box shows while a recorded preview timeline is replayed (#234): one PNG
every `--frame-ms` of the virtual clock between `--from` and `--to` seconds, plus `strip.png`, the
frames stacked top to bottom with their time. Offscreen only (a screen recording is not possible
there); the timeline is a tests/fixtures/preview_emits/*.json file.

    QT_QPA_PLATFORM=offscreen python tools/preview_replay_frames.py TIMELINE --out DIR --from 15.5 --to 18.5
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import preview_replay  # noqa: E402

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402


class Prototype:
    """The streaming prototype's way to draw the same stream: a QTextEdit given the whole text
    again as HTML on every update, the final text plain and the provisional text in #8a8a8a
    (live_try.py `draw`). It had no session; here the session text so far goes before the final
    text, as the app's box shows it. No typing, nothing held: what the events say now is shown."""

    GREY = '#8a8a8a'        # live_try.py's provisional colour

    def __init__(self):
        from PySide6.QtWidgets import QTextEdit
        self.edit = QTextEdit()
        self.edit.setFrameStyle(0)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit.resize(900, 60)

    def render(self, events, ms, font):
        from html import escape
        session, final, provisional = '', '', ''
        for event in events:
            if event['t'] * 1000 > ms:
                continue
            if event['kind'] == 'session':
                session = ' '.join(event['text'].split())
            elif event['kind'] == 'preview':
                final, provisional = event['final'], event['provisional']
        self.edit.setFont(font)
        self.edit.setHtml(f'<span>{escape(session + final)}</span>'
                          f'<span style="color:{self.GREY}">{escape(provisional)}</span>')
        height = int(self.edit.document().size().height()) + 4
        self.edit.resize(900, max(height, 20))
        return self.edit.grab().toImage()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('timeline')
    parser.add_argument('--out', required=True)
    parser.add_argument('--from', dest='start', type=float, default=0.0)
    parser.add_argument('--to', dest='stop', type=float, default=1e9)
    parser.add_argument('--frame-ms', type=int, default=50)
    parser.add_argument('--prototype', action='store_true',
                        help='above each frame, the same moment as the streaming prototype drew it '
                             '(tools/streaming-c/onnx/live_try.py: setHtml of final + grey '
                             'provisional on every update, no typing, no holding)')
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    shots = []
    view = None

    def on_frame(frame, replay):
        nonlocal view
        if args.prototype and view is None:
            view = Prototype()      # after the replay made the QApplication
        if not args.start * 1000 <= frame.ms <= args.stop * 1000:
            return
        image = replay.box.grab().toImage() if replay.box.isVisible() else QImage()
        path = os.path.join(args.out, f'frame-{frame.ms:06d}.png')
        if not image.isNull():
            image.save(path)
        reference = view.render(replay.timeline['events'], frame.ms, replay.box.font()) if view else None
        shots.append((frame.ms, image, reference))

    replay = preview_replay.Replay(preview_replay.load(args.timeline), frame_ms=args.frame_ms,
                                   on_frame=on_frame)
    replay.run()
    replay.close()
    images = [i for _, a, b in shots for i in (a, b) if i is not None and not i.isNull()]
    width = max([i.width() for i in images] + [200]) + 80
    rows = [sum(max(i.height(), 20) if i is not None and not i.isNull() else 20
                for i in (b, a) if i is not None) for _, a, b in shots]
    strip = QImage(width, sum(rows) + 1, QImage.Format_ARGB32)
    strip.fill(QColor('white'))
    painter = QPainter(strip)
    y = 0
    for (ms, image, reference), height in zip(shots, rows):
        painter.setPen(Qt.black)
        painter.drawText(4, y + 14, f'{ms / 1000:.2f}s')
        row = y
        for name, picture in (('prototype', reference), ('app', image)):
            if picture is None:
                continue
            if view is not None:
                painter.drawText(4, row + 28, name)
            if not picture.isNull():
                painter.drawImage(QPoint(76, row), picture)
                row += max(picture.height(), 20)
            else:
                painter.drawText(80, row + 14, '(closed)')
                row += 20
        y += height
    painter.end()
    strip.save(os.path.join(args.out, 'strip.png'))
    print(f'{len(shots)} frames, {args.out}/strip.png')


if __name__ == '__main__':
    main()
