# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The export toolbox of the 「逐字稿」 page (#103; it replaced the pop-up `ExportDialog` of #14,
spec 5.4): a `ui segment` between the file list and the sentences of the transcript shown.

Row one picks the format (SRT, WebVTT, ASS, TXT) and the range (all cues, or the rows selected in
the list), and has 「匯出…」. Row two is the subtitle style: text colour, background colour,
background opacity and font size, remembered in ui-state.json like the other choices of the
windows (not in config.yaml: it is not a setting). Under them a preview draws one line of
subtitle in the style the chosen format will carry. What a format cannot express is greyed with
the reason (`subtitles.support`): ASS and WebVTT take all four, SRT the text colour only, TXT
none. 「匯出…」 asks the platform's save dialog for the name, writes the file and never opens it
(#102: one log line per outcome, the main window raised first and the dialog's parent).

The cues keep the absolute times of the source file, so a subtitle file lines up with the
original video; a range export is named `<stem>_HHMMSS-HHMMSS.<ext>` after its first and last cue
(`subtitles.default_export_name`).

The toolbox is built once with the page and fed by `set_source()`: it asks its two providers for
the cues when it needs them, so a transcript still being made exports what is there now.
"""
import json
import os

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from whisperwriter import app_paths
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import ButtonGroup, LabeledSlider, Modal
from whisperwriter.transcripts import subtitles
from whisperwriter.transcripts.subtitles import Style
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import PRIMARY_VARIANT, ROLE, VARIANT
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.colour_swatches import ColourSwatches
from whisperwriter.ui.widgets.flow_layout import FlowLayout

CONTEXT = 'transcripts'

# format key -> the short label on its button: names, the same in every language
FORMAT_LABELS = (('srt', 'SRT'), ('vtt', 'WebVTT'), ('ass', 'ASS'), ('txt', 'TXT'))
ALL = 'all'
SELECTION = 'selection'

# The palettes: the user's data (the colours of a picture), not theme tokens. Yellow on black is
# the classic caption, black on white the print one; the names are the tooltips of the swatches.
TEXT_COLOURS = (
    ('#FFFFFF', QT_TRANSLATE_NOOP('transcripts', 'White')),
    ('#FFFF00', QT_TRANSLATE_NOOP('transcripts', 'Yellow')),
    ('#00FFFF', QT_TRANSLATE_NOOP('transcripts', 'Cyan')),
    ('#00FF00', QT_TRANSLATE_NOOP('transcripts', 'Green')),
    ('#000000', QT_TRANSLATE_NOOP('transcripts', 'Black')),
)
BACKGROUND_COLOURS = (
    ('#000000', QT_TRANSLATE_NOOP('transcripts', 'Black')),
    ('#404040', QT_TRANSLATE_NOOP('transcripts', 'Dark grey')),
    ('#FFFFFF', QT_TRANSLATE_NOOP('transcripts', 'White')),
    ('#000080', QT_TRANSLATE_NOOP('transcripts', 'Navy')),
)
SIZE_LABELS = (
    ('small', QT_TRANSLATE_NOOP('transcripts', 'Small')),
    ('medium', QT_TRANSLATE_NOOP('transcripts', 'Medium')),
    ('large', QT_TRANSLATE_NOOP('transcripts', 'Large')),
)
OPACITY_STEP = 5

FORMAT_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Format')
FORMAT_HINT = QT_TRANSLATE_NOOP('transcripts',
                                'The times are those of the source file; TXT has no times.')
RANGE_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Range')
ALL_TEXT = QT_TRANSLATE_NOOP('transcripts', 'All')
SELECTION_TEXT = QT_TRANSLATE_NOOP('transcripts', 'Selected ({count})')
NO_SELECTION = QT_TRANSLATE_NOOP('transcripts', 'Select rows in the list first')
EXPORT_ACTION = QT_TRANSLATE_NOOP('transcripts', 'Export…')
SAVE_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Save as')
WRITE_FAILED_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Could not save the file')
SAVE_FILTERS = {
    'srt': QT_TRANSLATE_NOOP('transcripts', 'SRT subtitles (*.srt)'),
    'vtt': QT_TRANSLATE_NOOP('transcripts', 'WebVTT subtitles (*.vtt)'),
    'ass': QT_TRANSLATE_NOOP('transcripts', 'ASS subtitles (*.ass)'),
    'txt': QT_TRANSLATE_NOOP('transcripts', 'Text (*.txt)'),
}

TEXT_COLOUR_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Text colour')
BACKGROUND_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Background colour')
OPACITY_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Background opacity')
SIZE_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Font size')
TEXT_COLOUR_TIP = QT_TRANSLATE_NOOP('transcripts', 'The colour of the subtitle text.')
BACKGROUND_TIP = QT_TRANSLATE_NOOP('transcripts', 'The colour of the box behind the text.')
OPACITY_TIP = QT_TRANSLATE_NOOP(
    'transcripts', 'How solid the box behind the text is. 0% draws no box.')
SIZE_TIP = QT_TRANSLATE_NOOP('transcripts', 'How large the subtitle text is.')

# why a control is greyed, and what each format does with the style
NO_STYLE_TXT = QT_TRANSLATE_NOOP(
    'transcripts', 'A TXT file is plain text: it has no colours and no font size.')
NO_BACKGROUND_SRT = QT_TRANSLATE_NOOP(
    'transcripts', 'SRT cannot carry a background; the player decides it.')
NO_SIZE_SRT = QT_TRANSLATE_NOOP(
    'transcripts', 'SRT cannot carry a font size; the player decides it.')
STYLE_HINTS = {
    'srt': QT_TRANSLATE_NOOP(
        'transcripts', 'SRT keeps only the text colour, as a font tag; some players ignore it.'),
    'vtt': QT_TRANSLATE_NOOP(
        'transcripts', 'WebVTT keeps the style in the file; browsers show it, some desktop '
                       'players ignore it.'),
    'ass': QT_TRANSLATE_NOOP(
        'transcripts', 'ASS keeps the style in the file; players that draw ASS follow it.'),
    'txt': QT_TRANSLATE_NOOP('transcripts', 'Plain text has no style.'),
}
PREVIEW_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Preview')
PREVIEW_TEXT = QT_TRANSLATE_NOOP('transcripts', 'This is how a subtitle looks')

STATE_KEY = 'export_style'          # a key in ui-state.json, like the heatmap's metric
SAVE_DELAY_MS = 300                 # a slider moves in many steps: one write after it rests


def tr(text):
    return translate(CONTEXT, text)


# -- the remembered style -----------------------------------------------------------------------

def load_style():
    """The remembered style; the default when there is none (no file, unreadable, not a JSON
    object, no such key). Each field that is not valid, or a colour the palettes do not offer,
    is the default's alone."""
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            style = Style.from_mapping(json.load(f)[STATE_KEY])
    except (OSError, ValueError, KeyError, TypeError):
        return subtitles.DEFAULT_STYLE
    if style.text_colour not in dict(TEXT_COLOURS):
        style = style._replace(text_colour=subtitles.DEFAULT_STYLE.text_colour)
    if style.background_colour not in dict(BACKGROUND_COLOURS):
        style = style._replace(background_colour=subtitles.DEFAULT_STYLE.background_colour)
    return style


def save_style(style):
    """Remember `style`, keeping the other keys of the file. Best effort: failing to write must
    never break the page."""
    try:
        path = app_paths.ui_state_path()
        try:
            with open(path, encoding='utf-8') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state[STATE_KEY] = style.to_mapping()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
    except (OSError, ValueError) as e:
        print(f'transcripts: export: could not remember the style: {e}')


# -- the preview ----------------------------------------------------------------------------------

class StylePreview(QWidget):
    """One line of subtitle drawn over a grey picture, in the style the chosen format carries:
    the text colour, a box of the background colour at its opacity (none at 0, where the text
    gets an outline, as ASS draws it) and the three font sizes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._style = subtitles.DEFAULT_STYLE
        self._text = tr(PREVIEW_TEXT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def style(self):
        return self._style

    def set_style(self, style):
        if style != self._style:
            self._style = style
            self.update()

    def sizeHint(self):
        base = max(1, self.fontInfo().pixelSize())
        return QSize(tokens.px(20, base), tokens.px(tokens.PREVIEW_HEIGHT_EM, base))

    def minimumSizeHint(self):
        return QSize(0, self.sizeHint().height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor(tokens.PREVIEW_FRAME))
        painter.drawRoundedRect(self.rect(), tokens.RADIUS_PX, tokens.RADIUS_PX)
        style = self._style
        base = max(1, self.fontInfo().pixelSize())
        font = QFont(self.font())
        factor = subtitles.VTT_FONT_PERCENT[style.size] / 100
        font.setPixelSize(max(1, round(base * tokens.PREVIEW_TEXT_EM * factor)))
        painter.setFont(font)
        metrics = QFontMetrics(font)
        pad = metrics.height() * 0.3
        room = max(1, self.width() - 4 * pad)
        text = metrics.elidedText(self._text, Qt.ElideRight, int(room))
        width, height = metrics.horizontalAdvance(text), metrics.height()
        left = (self.width() - width) / 2
        top = self.height() - height - pad * 2
        if style.opacity > 0:
            red, green, blue = (int(style.background_colour[i:i + 2], 16) for i in (1, 3, 5))
            painter.setBrush(QColor(red, green, blue, round(style.opacity / 100 * 255)))
            painter.drawRect(QRectF(left - pad, top - pad / 2, width + 2 * pad, height + pad))
        path = QPainterPath()
        path.addText(left, top + metrics.ascent(), font, text)
        if style.opacity == 0:
            text_colour = QColor(style.text_colour)
            outline = QColor('#000000') if text_colour.lightness() > 127 else QColor('#FFFFFF')
            painter.setPen(QPen(outline, max(1.0, base * 0.12), Qt.SolidLine, Qt.RoundCap,
                                Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(style.text_colour))
        painter.drawPath(path)


# -- the toolbox ----------------------------------------------------------------------------------

class _Cell(QWidget):
    """A form field: a bold label above its control (the stacked `ui form`), as wide as the
    control or `preferred_em`."""

    def __init__(self, title, control, tip='', preferred_em=0, parent=None):
        super().__init__(parent)
        self.preferred_em = preferred_em
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.FIELD_MARGIN_EM * 0.4,
                                    max(1, self.fontInfo().pixelSize())))
        self.label = QLabel(title)
        self.label.setProperty(ROLE, 'field-label')
        if tip:
            self.label.setToolTip(tip)
        layout.addWidget(self.label)
        layout.addWidget(control, 0, Qt.AlignLeft)
        self.control = control

    def set_tip(self, tip):
        self.label.setToolTip(tip)

    def sizeHint(self):
        hint = super().sizeHint()
        wanted = tokens.px(self.preferred_em, max(1, self.fontInfo().pixelSize()))
        return QSize(max(hint.width(), wanted), hint.height())


class ExportToolbox(QFrame):
    """See the module docstring. `set_source(name, cues, selected, start_dir)`: `cues()` and
    `selected()` return the `subtitles.Cue`s of the transcript and of the rows picked in its list;
    `refresh()` after either changed. `exportRequested` is the button; `export()` does it."""

    exportRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('transcripts_export_toolbox')
        base = max(1, self.fontInfo().pixelSize())
        self.setStyleSheet(
            f'QFrame#transcripts_export_toolbox {{ background: {tokens.PAGE_BACKGROUND};'
            f' border: 1px solid {tokens.BORDER_SEGMENT}; border-radius: {tokens.RADIUS_PX}px; }}')
        self._source_name = ''
        self._start_dir = ''
        self._cues = lambda: []
        self._selected = lambda: []
        self._kind = None               # whether a Shift range (2 rows or more) was selected
        self._loading = True
        self._dirty = False
        self._style = load_style()
        self.saved_path = None
        self.saved_bytes = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SAVE_DELAY_MS)
        self._timer.timeout.connect(self.flush)

        pad = tokens.px(tokens.SEGMENT_PADDING_EM, base)
        gap = tokens.px(tokens.FIELD_MARGIN_EM, base)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(pad, pad, pad, pad)
        layout.setSpacing(gap)

        # row one: what to export ----------------------------------------------------------------
        self.format_group = ButtonGroup(list(FORMAT_LABELS), 'srt')
        self.format_group.setToolTip(tr(FORMAT_HINT))
        self.range_group = ButtonGroup([(ALL, tr(ALL_TEXT)),
                                        (SELECTION, tr(SELECTION_TEXT).format(count=0))], ALL)
        self.export_button = QPushButton(tr(EXPORT_ACTION))
        self.export_button.setObjectName('transcripts_export_button')
        self.export_button.setProperty(VARIANT, PRIMARY_VARIANT)
        self.export_button.clicked.connect(lambda _=False: self.exportRequested.emit())
        # the format, the range and the button flow like words: in a column of the narrowest width
        # (COLUMN_EM) they wrap, so the toolbox never makes its column wider than the page's rule.
        # The button's cell has an empty label so that it sits level with the controls beside it.
        first = FlowLayout(spacing=gap, line_spacing=gap)
        self.format_cell = _Cell(tr(FORMAT_TITLE), self.format_group, tr(FORMAT_HINT))
        self.range_cell = _Cell(tr(RANGE_TITLE), self.range_group)
        self.export_cell = _Cell(' ', self.export_button)
        for cell in (self.format_cell, self.range_cell, self.export_cell):
            first.addWidget(cell)
        layout.addLayout(first)

        # row two: how it looks -------------------------------------------------------------------
        self.text_swatches = ColourSwatches([(c, tr(n)) for c, n in TEXT_COLOURS],
                                            self._style.text_colour)
        self.background_swatches = ColourSwatches([(c, tr(n)) for c, n in BACKGROUND_COLOURS],
                                                  self._style.background_colour)
        self.opacity = LabeledSlider(0, 100, OPACITY_STEP, self._style.opacity, '%')
        self.size_group = ButtonGroup([(key, tr(label)) for key, label in SIZE_LABELS],
                                      self._style.size)
        second = FlowLayout(spacing=gap, line_spacing=gap)
        self.cells = {
            'colour': _Cell(tr(TEXT_COLOUR_TITLE), self.text_swatches, tr(TEXT_COLOUR_TIP)),
            'background': _Cell(tr(BACKGROUND_TITLE), self.background_swatches,
                                tr(BACKGROUND_TIP)),
            'opacity': _Cell(tr(OPACITY_TITLE), self.opacity, tr(OPACITY_TIP), preferred_em=11),
            'size': _Cell(tr(SIZE_TITLE), self.size_group, tr(SIZE_TIP)),
        }
        for cell in self.cells.values():
            second.addWidget(cell)
        layout.addLayout(second)

        self.style_hint = QLabel()
        self.style_hint.setProperty(ROLE, 'field-hint')
        self.style_hint.setWordWrap(True)
        layout.addWidget(self.style_hint)

        # the preview -----------------------------------------------------------------------------
        preview_title = QLabel(tr(PREVIEW_TITLE))
        preview_title.setProperty(ROLE, 'field-label')
        self.preview = StylePreview()
        layout.addWidget(preview_title)
        layout.addWidget(self.preview)

        self.format_group.valueChanged.connect(lambda _v: self._format_changed())
        self.text_swatches.valueChanged.connect(self._style_changed)
        self.background_swatches.valueChanged.connect(self._style_changed)
        self.opacity.valueChanged.connect(self._style_changed)
        self.size_group.valueChanged.connect(self._style_changed)
        self._loading = False
        self._format_changed()
        self.refresh()

    # -- what is exported ------------------------------------------------------------------------

    def set_source(self, source_name, cues, selected, start_dir=''):
        """Export `cues()` (or `selected()`) of the transcript `source_name`; the save dialog
        opens in `start_dir`. The range follows its default again."""
        self._source_name = source_name
        self._start_dir = start_dir
        self._cues = cues
        self._selected = selected
        self._kind = None
        self.refresh()

    def clear_source(self):
        self.set_source('', lambda: [], lambda: [])

    def refresh(self):
        """Re-ask the providers: the number of selected rows, and whether there is anything to
        write. A Shift range (two rows or more) switches the range to the selection once; no
        selection at all switches it back to All; a choice made in between is left alone."""
        count = len(self._selected())
        index = self.range_group.options().index(SELECTION)
        self.range_group.buttons[index].setText(tr(SELECTION_TEXT).format(count=count))
        self.range_group.set_option_enabled(
            SELECTION, count > 0, '' if count else tr(NO_SELECTION))
        kind = count >= 2
        if kind != self._kind:
            self._kind = kind
            self.range_group.set_value(SELECTION if kind else ALL)
        if count == 0 and self.range_group.value() == SELECTION:
            self.range_group.set_value(ALL)
        self.export_button.setEnabled(bool(self._cues()))

    def format(self):
        return self.format_group.value()

    def set_format(self, fmt):
        self.format_group.set_value(fmt)

    def whole(self):
        return self.range_group.value() != SELECTION

    def set_whole(self, whole):
        self.range_group.set_value(ALL if whole else SELECTION)

    def chosen_cues(self):
        return self._cues() if self.whole() else self._selected()

    def suggested_name(self):
        return subtitles.default_export_name(self._source_name, self.format(), self.chosen_cues(),
                                             self.whole())

    def encoded(self):
        """The bytes the file will hold."""
        return subtitles.encode(self.format(), self.chosen_cues(), self._style)

    # -- the style --------------------------------------------------------------------------------

    def style(self):
        return self._style

    def set_style(self, style):
        """Show `style` in the controls (and remember it). A colour the palettes lack is written
        as it is, with no swatch selected."""
        self._loading = True
        try:
            self.text_swatches.set_value(style.text_colour)
            self.background_swatches.set_value(style.background_colour)
            self.opacity.setValue(style.opacity)
            self.size_group.set_value(style.size)
        finally:
            self._loading = False
        self._style = style
        self._style_changed_tail()

    def _style_changed(self, _value=None):
        if self._loading:
            return
        self._style = Style(self.text_swatches.value() or self._style.text_colour,
                            self.background_swatches.value() or self._style.background_colour,
                            self.opacity.value(), self.size_group.value())
        self._style_changed_tail()

    def _style_changed_tail(self):
        self.preview.set_style(subtitles.effective(self.format(), self._style))
        self._dirty = True
        self._timer.start()

    def _format_changed(self):
        """Grey what the format cannot carry, with the reason; the style itself is kept."""
        fmt = self.format()
        can = subtitles.support(fmt)
        txt = tr(NO_STYLE_TXT)
        self._availability('colour', can.colour, txt)
        self._availability('background', can.background,
                           txt if fmt == 'txt' else tr(NO_BACKGROUND_SRT))
        self._availability('opacity', can.background,
                           txt if fmt == 'txt' else tr(NO_BACKGROUND_SRT))
        self._availability('size', can.size, txt if fmt == 'txt' else tr(NO_SIZE_SRT))
        self.style_hint.setText(tr(STYLE_HINTS[fmt]))
        self.preview.set_style(subtitles.effective(fmt, self._style))

    def _availability(self, name, available, reason):
        """The control `name`, and the cell of its label: greyed with `reason` as the tooltip of
        all of them, or back to their own help."""
        cell = self.cells[name]
        control = cell.control
        tips = {'colour': TEXT_COLOUR_TIP, 'background': BACKGROUND_TIP, 'opacity': OPACITY_TIP,
                'size': SIZE_TIP}
        own = tr(tips[name])
        cell.set_tip(own if available else reason)
        if isinstance(control, ColourSwatches):
            control.set_available(available, reason)
            if available:
                control.setToolTip(own)
            return
        control.setEnabled(available)
        control.setToolTip('' if available else reason)
        if isinstance(control, ButtonGroup):
            for button in control.buttons:
                button.setToolTip('' if available else reason)
        else:                                       # the slider and its read-out
            control.slider.setToolTip('' if available else reason)
            control.readout.setToolTip('' if available else reason)

    # -- remembering ------------------------------------------------------------------------------

    def flush(self):
        """Write the style down now, when it changed since it was last written."""
        self._timer.stop()
        if self._dirty:
            self._dirty = False
            save_style(self._style)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.flush()

    # -- writing ----------------------------------------------------------------------------------

    def write(self, path):
        """Write the chosen cues to `path`; raises OSError when the file cannot be written."""
        data = self.encoded()
        with open(path, 'wb') as f:
            f.write(data)
        self.saved_path = path
        self.saved_bytes = len(data)
        return path

    def ask_path(self):
        """The platform save dialog, named after the choices; None when it was cancelled. The
        main window is raised first and is its parent, so the dialog opens in front of it."""
        host = self.window()
        if host is not None and hasattr(host, 'bring_to_front'):
            host.bring_to_front()
        start = os.path.join(self._start_dir, self.suggested_name()) if self._start_dir \
            else self.suggested_name()
        path, _selected_filter = QFileDialog.getSaveFileName(
            host, tr(SAVE_CAPTION), start, tr(SAVE_FILTERS[self.format()]))
        return path or None

    def export(self):
        """Ask for the file name and write it. Returns the path written, None when cancelled or
        when the file could not be written (the user is told). Every outcome is logged as one
        line on stdout, never with the transcript's text."""
        path = self.ask_path()
        if path is None:
            print(f'transcripts: export: save cancelled ({self.format()})')
            return None
        try:
            written = self.write(path)
        except OSError as e:
            print(f'transcripts: export: {self.format()} to {path} failed: {e}')
            Modal.message(self.window(), tr(WRITE_FAILED_TITLE), str(e))
            return None
        print(f'transcripts: export: wrote {self.format()} to {written}, {self.saved_bytes} bytes')
        return written
