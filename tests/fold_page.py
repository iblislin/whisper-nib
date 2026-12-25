# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A small page with a table whose last rows fold, for tests/test_fold_slide.py and its child process
(tests/fixtures/fold_slide_probe.py). Nothing of the program's settings is read.
"""
import math

import numpy
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from whisperwriter.ui.widgets.table import Table, group


class FoldPage:
    """`window` (two tabs), `area`, `table` with the title row `row`; `rows` rows are folded, `below`
    lines are under the table, each with a button that counts its clicks in `clicked`."""

    def __init__(self, rows=8, above=3, below=20, size=(500, 400), grow=True):
        self.window = QTabWidget()
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        column = QVBoxLayout(body)
        for n in range(above):
            column.addWidget(QLabel(f'Line {n} above the table'))
        self.table = Table(('Name', 'State'), collapsing=(0,))
        lines = [(f'newest {n}', 'ready') for n in range(2)]
        self.row = len(lines)
        lines += [group('Older', collapsible=True, summary='some of them')]
        lines += [(f'older {n}', QPushButton('Use') if n % 3 == 0 else f'text {n}') for n in range(rows)]
        self.table.set_rows(lines)
        if grow:
            self.table.grow_with_page()
        column.addWidget(self.table)
        self.edit = QLineEdit('a field')
        column.addWidget(self.edit)
        self.clicked = 0
        for n in range(below):
            button = QPushButton(f'Button {n} below the table')
            button.clicked.connect(self._click)
            column.addWidget(button)
        column.addStretch()
        self.area.setWidget(body)
        self.window.addTab(self.area, 'one')
        self.window.addTab(QLabel('another page'), 'two')
        self.window.resize(*size)
        self.window.show()
        self.bar = self.area.verticalScrollBar()

    def _click(self):
        self.clicked += 1

    @property
    def phase(self):
        return self.table.group_phase(self.row)

    def title(self):
        """The middle of the title row, in the table's coordinates."""
        return self.table.cell_rect(self.row, 0).center().toPoint()

    def toggle(self):
        self.table.toggle_group(self.row)

    def grab(self):
        """What the viewport shows, as an array of rows of pixels. A picture of the window, because with
        a scale of 125 % a picture of the viewport alone lies on another grid of pixels."""
        image = self.window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        data = numpy.frombuffer(image.constBits(), numpy.uint8)
        data = data.reshape(image.height(), image.width(), 4)[:, :, :3].astype(int)
        view, ratio = self.area.viewport(), image.devicePixelRatio()
        at = view.mapTo(self.window, QPoint(0, 0))
        left, top = math.ceil(at.x() * ratio), math.ceil(at.y() * ratio)
        return data[top:int((at.y() + view.height()) * ratio), left:int((at.x() + view.width()) * ratio)]


def difference(one, other, strong=48):
    """How many pixels differ by more than `strong`; -1 for pictures of two sizes."""
    if one.shape != other.shape:
        return -1
    return int((numpy.abs(one - other).max(axis=2) > strong).sum())
