# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the 「更新」 page shows from the end of the download until the program ends (#250): a bar that
slides (nobody can say how long a step takes, so it shows no number; the animation is the
maintainer's choice), under it the step in words, and the list of the steps, each done, under way or
still to come. It is built once with the page; `set_step` changes words and marks and returns at
once for what is shown already.
"""
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from whisperwriter import icons
from whisperwriter import pace_watch
from whisperwriter import updater
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui import tokens
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.labelled_progress import LabelledProgress

ANIMATION = 'sliding'

DOWNLOAD, CHECK, RELEASE, START = range(4)
NAMES = (QT_TRANSLATE_NOOP('app_window', 'Download'),
         QT_TRANSLATE_NOOP('app_window', 'Check the file'),
         QT_TRANSLATE_NOOP('app_window', 'Close the speech engine'),
         QT_TRANSLATE_NOOP('app_window', 'Start the installer'))
SENTENCES = {
    CHECK: QT_TRANSLATE_NOOP('app_window', 'Checking the downloaded file…'),
    RELEASE: QT_TRANSLATE_NOOP('app_window', 'Closing the speech engine…'),
    START: QT_TRANSLATE_NOOP('app_window', 'Starting the installer; this window closes by itself…')}
WAITING_FOR = QT_TRANSLATE_NOOP(
    'app_window', 'Waiting until these programs let go of WhisperNib\'s files: {programs}')

DONE, NOW, LATER = 'done', 'now', 'later'
MARKS = {DONE: ('check-circle', tokens.GREEN), NOW: ('dots-three-circle', tokens.PRIMARY),
         LATER: ('clock', tokens.LIGHT_TEXT)}
ICON_EM = tokens.VTAB_ICON_EM
GAP_EM = 0.5


def step_of(controller_step, installing):
    """The row for an UpdateController's `step`. Another program's file is waited for in two of
    them: while the program still runs, and after the release."""
    if controller_step == updater.STEP_START:
        return START
    return RELEASE if installing else CHECK


def sentence(step, programs=()):
    if programs:
        return translate('app_window', WAITING_FOR).format(programs=', '.join(programs))
    return translate('app_window', SENTENCES[step])


class UpdateSteps(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._shown = None
        base = max(1, self.fontInfo().pixelSize())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.FIELD_MARGIN_EM, base))
        self.bar = LabelledProgress()
        self.bar.show_text = False
        self.bar.set_indeterminate(ANIMATION)
        pace_watch.follow('update bar', self.bar, self.bar.loop_animation())
        layout.addWidget(self.bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(tokens.px(GAP_EM, base))
        grid.setVerticalSpacing(tokens.px(GAP_EM, base))
        grid.setColumnStretch(1, 1)
        self._side = tokens.px(ICON_EM, base)
        self.marks, self.names = [], []
        for row, name in enumerate(NAMES):
            mark, label = QLabel(), QLabel(translate('app_window', name))
            mark.setFixedSize(QSize(self._side, self._side))
            grid.addWidget(mark, row, 0)
            grid.addWidget(label, row, 1)
            self.marks.append(mark)
            self.names.append(label)
        layout.addLayout(grid)

    def set_step(self, step, programs=()):
        """`step` is under way (CHECK, RELEASE, START), for `programs` when it waits for them.
        Returns the sentence shown."""
        text = sentence(step, programs)
        self.bar.set_line(text)
        shown = (step, self.devicePixelRatioF())
        if shown != self._shown:
            self._shown = shown
            for row, (mark, name) in enumerate(zip(self.marks, self.names)):
                state = DONE if row < step else NOW if row == step else LATER
                icon, colour = MARKS[state]
                mark.setPixmap(icons.pixmap(icon, self._side, qcolor(colour), shown[1]))
                # the weight as well: a font set before the first show is lost when the
                # application's stylesheet polishes the label
                name.setStyleSheet(
                    f'color: {tokens.LIGHT_TEXT if state == LATER else tokens.TEXT};'
                    f' font-weight: {"bold" if state == NOW else "normal"};')
        return text

    def states(self):
        """What the rows show, for the tests: DONE, NOW or LATER each."""
        step = self._shown[0]
        return [DONE if row < step else NOW if row == step else LATER for row in range(len(NAMES))]
