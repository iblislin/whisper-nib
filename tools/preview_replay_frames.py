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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('timeline')
    parser.add_argument('--out', required=True)
    parser.add_argument('--from', dest='start', type=float, default=0.0)
    parser.add_argument('--to', dest='stop', type=float, default=1e9)
    parser.add_argument('--frame-ms', type=int, default=50)
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    shots = []

    def on_frame(frame, replay):
        if not args.start * 1000 <= frame.ms <= args.stop * 1000:
            return
        image = replay.box.grab().toImage() if replay.box.isVisible() else QImage()
        path = os.path.join(args.out, f'frame-{frame.ms:06d}.png')
        if not image.isNull():
            image.save(path)
        shots.append((frame.ms, image))

    replay = preview_replay.Replay(preview_replay.load(args.timeline), frame_ms=args.frame_ms,
                                   on_frame=on_frame)
    replay.run()
    replay.close()
    width = max([i.width() for _, i in shots if not i.isNull()] + [200]) + 80
    rows = [max(i.height(), 20) if not i.isNull() else 20 for _, i in shots]
    strip = QImage(width, sum(rows) + 1, QImage.Format_ARGB32)
    strip.fill(QColor('white'))
    painter = QPainter(strip)
    y = 0
    for (ms, image), height in zip(shots, rows):
        painter.setPen(Qt.black)
        painter.drawText(4, y + 14, f'{ms / 1000:.2f}s')
        if not image.isNull():
            painter.drawImage(QPoint(76, y), image)
        else:
            painter.drawText(80, y + 14, '(closed)')
        y += height
    painter.end()
    strip.save(os.path.join(args.out, 'strip.png'))
    print(f'{len(shots)} frames, {args.out}/strip.png')


if __name__ == '__main__':
    main()
