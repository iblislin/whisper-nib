# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The top row of the 修正 page (#68, maintainer 2026-12-19): the 「浮動視窗」 button, then the
personal model training skill's buttons, the same button group as the server setup skill on
Settings > API (ui/setting_actions.py, ui/skill_buttons.py): 「下載訓練 skill」 (a zip, no network)
and 「安裝到 Claude Code」 with its red trash button. The correction page is where the labels are
made, so the skill that trains on them is offered there.

- The buttons sit in one `FlowLayout`: they wrap to a second line, left-aligned, when the page is
  narrower than the row (ui-design.md: a page is never wider than its viewport).
- `set_hint` / `add_line` are a settings Field's, so setting_actions' download and install
  functions run here unchanged (`kit=setting_actions.TRAINING_KIT`): the confirmation of a written
  zip, the 「開啟資料夾」 line and a failure's reason show under the row.
- The install group reads the installed skill on a worker thread when the page is shown and after
  each write (ui/skill_buttons.py), never at start-up.

Built once; nothing is created when the page is shown again.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from whisperwriter.ui import setting_actions
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.tokens import ACTION_GAP_EM, px
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.flow_layout import FlowLayout

DOWNLOAD_BUTTON = 'download_training_skill_button'


class TrainingSkillRow(QWidget):
    """`leading` (the 「浮動視窗」 button) first, then the training skill's download button and
    install group, wrapping; under them the hint line a download or a failure writes."""

    def __init__(self, leading, parent=None):
        super().__init__(parent)
        self.kit = setting_actions.TRAINING_KIT
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        self.row = QWidget()
        self.row.setAttribute(Qt.WA_TranslucentBackground, True)
        self.row.setObjectName('correction_actions_line')
        flow = FlowLayout(self.row, spacing=px(ACTION_GAP_EM, base))
        flow.addWidget(leading)
        self.download_button = Button(self.kit.tr(setting_actions.TRAINING_DOWNLOAD_TEXT),
                                     icon='download-simple')
        self.download_button.setObjectName(DOWNLOAD_BUTTON)
        self.download_button.setToolTip(self.kit.tr(setting_actions.TRAINING_DOWNLOAD_TIP))
        self.download_button.setAutoDefault(False)
        self.download_button.clicked.connect(
            lambda _checked=False: setting_actions.run_download_server_skill(self, self.kit))
        flow.addWidget(self.download_button)
        self.group = setting_actions.build_skill_group(self, self.kit)    # also self.skill_buttons
        flow.addWidget(self.group)
        layout.addWidget(self.row)
        self.hint_label = QLabel()
        self.hint_label.setProperty(ROLE, 'field-hint')
        self.hint_label.setWordWrap(True)
        self.hint_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.hint_label)
        self.hint_label.hide()

    # what setting_actions expects of a settings Field -----------------------------------------
    def set_hint(self, text):
        self.hint_label.setText(text or '')
        self.hint_label.setVisible(bool(text))

    def hint(self):
        return self.hint_label.text()

    def add_line(self, widget):
        """A line of its own under the hint (the 「開啟資料夾」 button after a download)."""
        self.layout().addWidget(widget)
        return widget
