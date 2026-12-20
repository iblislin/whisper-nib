# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The shared 「檢視變更」 dialog (0.2.1 #13 and #14; docs/model-settings-design.md section 7.5): one
component for a model's recommended settings and for an imported configuration.

It shows config_review rows the etcupdate way, not the mergemaster way: every row the user never
changed is folded into ONE pre-ticked summary line (「3 項你沒改過的設定會更新為建議值」), which
unfolds into one line per item 「標籤：目前 → 建議」 with its own tick; only a row the user changed
is laid out, with its default, current and proposed values (and the reason, for a
recommendation) in a `ui table`. Unticking the summary unticks every folded item.

The dialog only edits the rows' `checked`; applying them is the caller's
(config_review.apply_model_review / config_transfer.apply_import). 「稍後再說」 rejects.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from whisperwriter import config_models
from whisperwriter import config_review
from whisperwriter import model_recommendations
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Modal
from whisperwriter.ui.widgets.table import Table
from whisperwriter.ui.stylesheet import BASIC_VARIANT, ROLE, VARIANT
from whisperwriter.ui import theme

CONTEXT = 'review_dialog'
MODEL_TITLE = QT_TRANSLATE_NOOP('review_dialog', 'Review recommended settings: {model}')
IMPORT_TITLE = QT_TRANSLATE_NOOP('review_dialog', 'Review imported settings: {file}')
SHOW = QT_TRANSLATE_NOOP('review_dialog', 'Show')
HIDE = QT_TRANSLATE_NOOP('review_dialog', 'Hide')
YOU_CHANGED = QT_TRANSLATE_NOOP('review_dialog', 'You changed this one')
HEADER_WHAT = QT_TRANSLATE_NOOP('review_dialog', 'Item')
HEADER_VALUE = QT_TRANSLATE_NOOP('review_dialog', 'Value')
ROW_DEFAULT = QT_TRANSLATE_NOOP('review_dialog', 'Default')
ROW_CURRENT = QT_TRANSLATE_NOOP('review_dialog', 'Current')
ROW_RECOMMENDED = QT_TRANSLATE_NOOP('review_dialog', 'Recommended')
ROW_IMPORTED = QT_TRANSLATE_NOOP('review_dialog', 'Imported')
ROW_REASON = QT_TRANSLATE_NOOP('review_dialog', 'Reason')
FOR_MODEL = QT_TRANSLATE_NOOP('review_dialog', '{setting} (only for {model})')
LATER = QT_TRANSLATE_NOOP('review_dialog', 'Later')
APPLY = QT_TRANSLATE_NOOP('review_dialog', 'Apply the ticked settings')
NOT_SET = QT_TRANSLATE_NOOP('review_dialog', '(not set)')
NONE = QT_TRANSLATE_NOOP('review_dialog', '(none)')
NO_OVERRIDE = QT_TRANSLATE_NOOP('review_dialog', '(the value for all models)')
ON = QT_TRANSLATE_NOOP('review_dialog', 'On')
OFF = QT_TRANSLATE_NOOP('review_dialog', 'Off')
ITEM_LINE = QT_TRANSLATE_NOOP('review_dialog', '{setting}: {current} → {proposed}')

MODEL, IMPORT = 'model', 'import'
MAX_SCREEN_SHARE = 0.6     # of the screen's available height, for the rows


def tr(text, n=-1):
    return translate(CONTEXT, text, None, n)


def setting_title(keys):
    """A setting's title in the interface language (context `config:<path>`, as the settings
    window translates it)."""
    model, name = config_models.section_of(tuple(keys))
    title = model.model_fields[name].title if model is not None else None
    path = '.'.join(keys)
    return translate(f'config:{path}', title) if title else path


def row_label(row, kind=None):
    """The row's setting title; an import's per-model row names its model (a model review's
    rows are all the reviewed model's, which the title already names)."""
    title = setting_title(row.keys)
    if row.model and kind != 'model':
        return tr(FOR_MODEL).format(setting=title, model=row.model)
    return title


def value_text(keys, value):
    """A value as the review shows it."""
    if value is config_review.MISSING:
        return tr(NO_OVERRIDE)
    value = config_review.normalised(keys, value)
    if value is None:
        return tr(NOT_SET)
    if isinstance(value, bool):
        return tr(ON) if value else tr(OFF)
    if isinstance(value, list):
        return config_models.list_separator().join(value) if value else tr(NONE)
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


class _TextLabel(QLabel):
    """The word-wrapping text of a WrappedCheck: a click on it toggles the box."""

    def __init__(self, text, box):
        super().__init__(text)
        self._box = box
        # the text holds values from an imported file or a model's recommendations: never
        # rich text, or a value such as <a href=...> could dress up the consent dialog
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)

    def mousePressEvent(self, event):
        if self._box.isEnabled():
            self._box.toggle()
        super().mousePressEvent(event)


class WrappedCheck(QWidget):
    """A checkbox whose text wraps (a QCheckBox's own text never does, so a long value would
    push the dialog sideways). `box` is the QCheckBox; its accessible name is the text."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.box = QCheckBox()
        self.box.setAccessibleName(text)
        self.label = _TextLabel(text, self.box)
        layout.addWidget(self.box, 0, Qt.AlignTop)
        layout.addWidget(self.label, 1)

    def text(self):
        return self.label.text()


class ReviewDialog(Modal):
    """`rows`: config_review rows; `kind`: MODEL or IMPORT; `subject`: the model id or the file
    name the title names."""

    def __init__(self, rows, kind, subject, parent=None):
        title = tr(MODEL_TITLE if kind == MODEL else IMPORT_TITLE).format(
            model=subject, file=subject)
        super().__init__(title, '', parent)
        self.setObjectName('review_dialog')
        self.header.setTextFormat(Qt.PlainText)     # a file name or a model id
        self.kind = kind
        self.rows = list(rows)
        base = max(1, self.fontInfo().pixelSize())
        self.folded = [row for row in self.rows if not row.expanded]
        self.laid_out = [row for row in self.rows if row.expanded]
        self.item_boxes = {}        # id(row) -> its QCheckBox
        self.item_texts = {}        # id(row) -> the text beside it

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        if self.folded:
            layout.addWidget(self.build_summary(base))
        for row in self.laid_out:
            layout.addWidget(self.build_laid_out(row, base))
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName('review_scroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        # the page shows through: the rows sit on the modal's own content background
        scroll.viewport().setAutoFillBackground(False)
        body.setAutoFillBackground(False)
        self.body = body
        self.content_layout.addWidget(scroll)
        self.scroll = scroll
        self.fit_rows()

        self.later_button = self.add_action(tr(LATER), 'reject')
        self.later_button.setObjectName('review_later_button')
        self.apply_button = self.add_action(tr(APPLY), 'accept', primary=True)
        self.apply_button.setObjectName('review_apply_button')

    # the summary line -----------------------------------------------------------------------
    def build_summary(self, base):
        box = QWidget()
        box.setObjectName('review_summary')
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM * 0.5, base))
        header = QWidget()
        line = QHBoxLayout(header)
        line.setContentsMargins(0, 0, 0, 0)
        count = len(self.folded)
        # plural texts are literal translate() calls: that is what lupdate reads as numerus
        if self.kind == MODEL:
            text = translate(
                'review_dialog', '%n setting(s) you have not changed will take the recommended value',
                '', count)
        else:
            text = translate(
                'review_dialog', '%n setting(s) you have not changed will take the imported value',
                '', count)
        summary = WrappedCheck(text)
        self.summary_box = summary.box
        self.summary_text = summary.label
        self.summary_box.setObjectName('review_summary_checkbox')
        self.summary_box.setChecked(all(row.checked for row in self.folded))
        self.summary_box.toggled.connect(self.summary_toggled)
        line.addWidget(summary, 1, Qt.AlignVCenter)
        self.expand_button = QPushButton(tr(SHOW))
        self.expand_button.setObjectName('review_expand_button')
        self.expand_button.setProperty(VARIANT, BASIC_VARIANT)
        self.expand_button.setAutoDefault(False)
        self.expand_button.clicked.connect(self.toggle_items)
        line.addWidget(self.expand_button, 0, Qt.AlignVCenter)
        layout.addWidget(header)

        self.items = QWidget()
        self.items.setObjectName('review_items')
        items = QVBoxLayout(self.items)
        items.setContentsMargins(theme.px(theme.FIELD_MARGIN_EM * 1.5, base), 0, 0, 0)
        for row in self.folded:
            item = WrappedCheck(tr(ITEM_LINE).format(
                setting=row_label(row, self.kind), current=value_text(row.keys, row.current),
                proposed=value_text(row.keys, row.proposed)))
            item.box.setChecked(row.checked)
            item.box.toggled.connect(lambda on, r=row: self.item_toggled(r, on))
            items.addWidget(item)
            self.item_boxes[id(row)] = item.box
            self.item_texts[id(row)] = item.text()
        self.items.hide()
        layout.addWidget(self.items)
        return box

    def toggle_items(self):
        shown = not self.items.isVisibleTo(self)
        self.items.setVisible(shown)
        self.expand_button.setText(tr(HIDE if shown else SHOW))
        self.fit_rows()

    def fit_rows(self):
        """The rows' area as tall as the rows, up to most of the screen; beyond that they
        scroll and the actions stay visible (ui-design.md: size against availableGeometry)."""
        margins = self.content_layout.contentsMargins()
        width = self.width() - margins.left() - margins.right()
        if self.scroll.isVisible():
            width = self.scroll.viewport().width()
        layout = self.body.layout()
        wanted = (layout.heightForWidth(width) if layout.hasHeightForWidth()
                  else layout.sizeHint().height())
        screen = self.screen()
        cap = int(screen.availableGeometry().height() * MAX_SCREEN_SHARE) if screen else wanted
        # fixed: a QScrollArea's own size hint is its widget's unwrapped height
        self.scroll.setFixedHeight(min(wanted, cap))
        # the height for the dialog's fixed width (its size hint is for a narrower one, where
        # the title wraps)
        outer = self.layout()
        outer.activate()
        height = (outer.totalHeightForWidth(self.width()) if outer.hasHeightForWidth()
                  else self.sizeHint().height())
        self.resize(self.width(), max(height, self.minimumSizeHint().height()))

    def summary_toggled(self, on):
        for row in self.folded:
            row.checked = on
            box = self.item_boxes[id(row)]
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)

    def item_toggled(self, row, on):
        row.checked = on
        self.summary_box.blockSignals(True)
        self.summary_box.setChecked(any(r.checked for r in self.folded))
        self.summary_box.blockSignals(False)

    # a laid-out row -------------------------------------------------------------------------
    def build_laid_out(self, row, base):
        box = QWidget()
        box.setObjectName(f'review_row_{row.path.replace(".", "_")}')
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM * 0.4, base))
        check = WrappedCheck(row_label(row, self.kind))
        check.box.setChecked(row.checked)
        check.box.toggled.connect(lambda on, r=row: setattr(r, 'checked', on))
        layout.addWidget(check)
        self.item_boxes[id(row)] = check.box
        self.item_texts[id(row)] = check.text()
        hint = QLabel(tr(YOU_CHANGED))
        hint.setProperty(ROLE, 'field-hint')
        layout.addWidget(hint)
        # the label column as narrow as its text; a long value (a prompt, a path) breaks in its
        # cell
        table = Table([tr(HEADER_WHAT), tr(HEADER_VALUE)], collapsing=(0,),
                      overflow_wrap='anywhere')
        lines = []
        if row.base is not config_review.MISSING:
            lines.append((tr(ROW_DEFAULT), value_text(row.keys, row.base)))
        lines.append((tr(ROW_CURRENT), value_text(row.keys, row.current)))
        lines.append((tr(ROW_RECOMMENDED if self.kind == MODEL else ROW_IMPORTED),
                      value_text(row.keys, row.proposed)))
        if row.reason:
            lines.append((tr(ROW_REASON), model_recommendations.reason_text(
                model_recommendations.Recommendation(row.keys, row.proposed, row.reason, ''))))
        table.set_rows(lines)
        layout.addWidget(table)
        return box

    def showEvent(self, event):
        super().showEvent(event)
        self.fit_rows()     # again, with the stylesheet's fonts and paddings in place

    # results --------------------------------------------------------------------------------
    def checked_rows(self):
        return [row for row in self.rows if row.checked]
