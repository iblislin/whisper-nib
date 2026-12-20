# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The export toolbox of the 「逐字稿」 page (#103; it replaced the pop-up `ExportDialog` of #14,
spec 5.4): a `ui segment` under the sentences of the transcript shown (#122: it is the LAST thing
of the detail, so a narrow page shows the sentences first).

Row one picks the format (SRT, WebVTT, ASS, TXT) and the range (all cues, or the rows selected in
the list), and has 「匯出字幕…」 and 「匯出音訊…」 (#123), level with the bottom of the two groups,
and the 「進階」 toggle after them. Once something was exported for the transcript shown, a
`folder-open` icon button is attached to them (one `ui buttons` group) and opens the folder; there
is no separate notice of the export. 「匯出音訊…」 writes the audio of each line as a file of its own
(`transcripts.audio_export`): the page runs it, this widget holds its choices (the audio format,
WAV or FLAC, remembered under `export_audio_format`), its dialogs and its progress row, which is
built once and only shown while the export runs. Behind 「進階」 (off by default, remembered in
ui-state.json under `export_advanced`; the widgets are hidden, never rebuilt, and an export uses
the saved style and audio format either way) is row two, the
subtitle style: text colour, background colour,
background opacity and font size, remembered in ui-state.json like the other choices of the
windows (not in config.yaml: it is not a setting). Under them a preview draws one line of
subtitle in the style the chosen format will carry. What a format cannot express is greyed with
the reason (`subtitles.support`): ASS and WebVTT take all four, SRT the text colour only, TXT
none. 「匯出字幕…」 asks the platform's save dialog for the name, writes the file and never opens it
(#102: one log line per outcome, the main window raised first and the dialog's parent).

The cues keep the absolute times of the source file, so a subtitle file lines up with the
original video; a range export is named `<stem>_HHMMSS-HHMMSS.<ext>` after its first and last cue
(`subtitles.default_export_name`).

The toolbox is built once with the page and fed by `set_source()`: it asks its two providers for
the cues when it needs them, so a transcript still being made exports what is there now.
"""
import json
import os
import sys

from PySide6.QtCore import QProcess, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPainterPath, QPen,
)
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from whisperwriter import app_paths, icons
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import ButtonGroup, Buttons
from whisperwriter.ui.widgets.labelled_progress import LabelledProgress
from whisperwriter.ui.widgets.modal import Modal
from whisperwriter.transcripts import audio_export, subtitles
from whisperwriter.transcripts.subtitles import Style
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ICON_ONLY, PRIMARY_VARIANT, ROLE, VARIANT
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.colour_swatches import ColourSwatches
from whisperwriter.ui.widgets.flow_layout import FlowLayout
from whisperwriter.ui.widgets.slider import LabeledSlider
from whisperwriter.ui.widgets.toggle import Toggle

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
EXPORT_ACTION = QT_TRANSLATE_NOOP('transcripts', 'Export subtitles…')
# #123: the audio of each segment as a file of its own
EXPORT_AUDIO_ACTION = QT_TRANSLATE_NOOP('transcripts', 'Export audio…')
EXPORT_AUDIO_TIP = QT_TRANSLATE_NOOP(
    'transcripts', 'Write the audio of each line as its own file, cut from the recording by '
                   'the times of the subtitles.')
AUDIO_CANCEL = QT_TRANSLATE_NOOP('transcripts', 'Cancel')
AUDIO_PROGRESS = QT_TRANSLATE_NOOP('transcripts', 'Exporting audio… {done} / {total}')
AUDIO_SAVE_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Save the audio as')
AUDIO_FOLDER_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Choose the folder for the audio files')
# the new folder an export of several lines makes inside the chosen one
AUDIO_FOLDER_NAME = QT_TRANSLATE_NOOP('transcripts', '{name} audio segments')
AUDIO_FILTERS = {
    'wav': QT_TRANSLATE_NOOP('transcripts', 'WAV audio (*.wav)'),
    'flac': QT_TRANSLATE_NOOP('transcripts', 'FLAC audio (*.flac)'),
}
AUDIO_FORMAT_LABELS = (('wav', 'WAV'), ('flac', 'FLAC'))     # names, the same in every language
AUDIO_FORMAT_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Audio format')
AUDIO_FORMAT_TIP = QT_TRANSLATE_NOOP(
    'transcripts', 'The format of the audio files. Both keep the sample rate and the channels '
                   'of the recording.')
AUDIO_FORMAT_HINTS = {
    'wav': QT_TRANSLATE_NOOP(
        'transcripts', 'WAV: 16-bit, not compressed; every player opens it, Windows Media Player '
                       'too.'),
    'flac': QT_TRANSLATE_NOOP(
        'transcripts', 'FLAC: 16-bit, lossless and about half the size of WAV; some older '
                       'players cannot open it.'),
}
MORE_FILES = QT_TRANSLATE_NOOP('transcripts', '…and {count} more')
TIP_FILES = 12              # the files the folder button's tooltip names; the rest is counted
# the icon-only button attached to the export buttons once something was exported (#122): its
# word is the accessible name, its tooltip the folder and the file names
OPEN_FOLDER = QT_TRANSLATE_NOOP('transcripts', 'Open the export folder')
OPEN_FOLDER_ICON = 'folder-open'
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
ADVANCED = QT_TRANSLATE_NOOP('transcripts', 'Advanced')
ADVANCED_TIP = QT_TRANSLATE_NOOP(
    'transcripts', 'Show the subtitle style and its preview. While they are hidden, an export '
                   'uses the style saved last.')
PREVIEW_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Preview')
PREVIEW_TEXT = QT_TRANSLATE_NOOP('transcripts', 'This is how a subtitle looks')

STATE_KEY = 'export_style'          # a key in ui-state.json, like the heatmap's metric
ADVANCED_KEY = 'export_advanced'    # and whether the style controls are shown (#122)
AUDIO_FORMAT_KEY = 'export_audio_format'    # 'wav' or 'flac' (#123)
SAVE_DELAY_MS = 300                 # a slider moves in many steps: one write after it rests


def tr(text):
    return translate(CONTEXT, text)


def reveal_command(path):
    """The Windows Explorer command that opens the folder of `path` with the file selected, as
    (program, arguments); None off Windows or when `path` is not a file that exists."""
    if sys.platform != 'win32' or not os.path.isfile(path):
        return None
    return 'explorer.exe', ['/select,', os.path.normpath(path)]


def open_in_file_manager(path):
    """Show the file `path` in the file manager: on Windows the folder with the file selected
    (when that works), anywhere else its folder. Returns whether something was opened."""
    command = reveal_command(path)
    if command is not None and QProcess.startDetached(command[0], command[1]):
        return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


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


def _remember(key, value, what):
    """Write `value` under `key` of ui-state.json, keeping the other keys. Best effort: failing
    to write must never break the page."""
    try:
        path = app_paths.ui_state_path()
        try:
            with open(path, encoding='utf-8') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state[key] = value
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
    except (OSError, ValueError) as e:
        print(f'transcripts: export: could not remember the {what}: {e}')


def save_style(style):
    """Remember `style`, keeping the other keys of the file."""
    _remember(STATE_KEY, style.to_mapping(), 'style')


def load_advanced():
    """Whether the style controls are shown; off when there is no file, it is unreadable or the
    value is not a boolean."""
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            value = json.load(f)[ADVANCED_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return value is True


def save_advanced(shown):
    """Remember whether the style controls are shown."""
    _remember(ADVANCED_KEY, bool(shown), 'choice to show the style')


def load_audio_format():
    """The remembered audio format; WAV when there is none (no file, unreadable, or a value that
    is not one of audio_export.FORMATS)."""
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            value = json.load(f)[AUDIO_FORMAT_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return audio_export.DEFAULT_FORMAT
    return value if value in audio_export.FORMATS else audio_export.DEFAULT_FORMAT


def save_audio_format(fmt):
    """Remember the audio format, keeping the other keys of the file."""
    _remember(AUDIO_FORMAT_KEY, fmt, 'audio format')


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

class _Level(QWidget):
    """A control that sits in a row of taller ones: as tall as `reference`'s size hint, the control
    centred in it, so the row's bottom line is the same and the control reads level with them."""

    def __init__(self, control, reference, parent=None):
        super().__init__(parent)
        self._reference = reference
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(control, 0, Qt.AlignVCenter)
        self.control = control

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), self._reference.sizeHint().height()))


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
    """See the module docstring. `set_source(name, cues, selected, start_dir, numbers=None)`:
    `cues()` and `selected()` return the `subtitles.Cue`s of the transcript and of the rows picked
    in its list, `numbers()` the 1-based place in the transcript of each selected row (the number
    in an audio file's name); `refresh()` after either changed. `exportRequested` is the button;
    `export()` does it. `exportAudioRequested` is 「匯出音訊…」: the page asks `audio_clips()` and
    `ask_audio_target()` and runs the export, showing it with `set_audio_busy()` and
    `set_audio_progress()`; `audioCancelRequested` is the cancel button of its progress row.

    `set_exported(paths)` says which files were written for the transcript shown: while there are
    some, an icon-only button (`open_folder_button`) is attached to the export buttons (one `ui
    buttons` group) and opens the folder of the last one through `opener(path)`; its tooltip lists
    the folder and the first `TIP_FILES` file names, then how many more. Without any it is hidden
    (#122)."""

    exportRequested = Signal()
    exportAudioRequested = Signal()
    audioCancelRequested = Signal()

    def __init__(self, parent=None, opener=None):
        super().__init__(parent)
        self._opener = opener if opener is not None else open_in_file_manager
        self._exported = []
        self.setObjectName('transcripts_export_toolbox')
        base = max(1, self.fontInfo().pixelSize())
        self.setStyleSheet(
            f'QFrame#transcripts_export_toolbox {{ background: {tokens.PAGE_BACKGROUND};'
            f' border: 1px solid {tokens.BORDER_SEGMENT}; border-radius: {tokens.RADIUS_PX}px; }}')
        self._source_name = ''
        self._start_dir = ''
        self._cues = lambda: []
        self._selected = lambda: []
        self._numbers = None
        self._audio_busy = False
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
        # 「匯出字幕…」, 「匯出音訊…」 (#123) and, once something was exported, the icon-only folder
        # button: one `ui buttons` group (#122). The icon button has no text; its word is the
        # accessible name. One group rather than a dropdown: both actions stay in view, the row
        # keeps one bottom line, and the folder button stays attached to what it opens.
        self.export_audio_button = QPushButton(tr(EXPORT_AUDIO_ACTION))
        self.export_audio_button.setObjectName('transcripts_export_audio_button')
        # the default grey: two primary buttons side by side read as one button; the
        # subtitles stay the page's main action (ui-design.md: one primary per dialog)
        self.export_audio_button.setToolTip(tr(EXPORT_AUDIO_TIP))
        self.export_audio_button.clicked.connect(lambda _=False: self.exportAudioRequested.emit())
        self.open_folder_button = QPushButton()
        self.open_folder_button.setObjectName('transcripts_open_export_folder_button')
        self.open_folder_button.setProperty(VARIANT, PRIMARY_VARIANT)
        self.open_folder_button.setProperty(ICON_ONLY, 'true')
        self.open_folder_button.setAccessibleName(tr(OPEN_FOLDER))
        self.open_folder_button.clicked.connect(lambda _=False: self.open_export_folder())
        # one box size in the group (ui-design.md): a Chinese label makes 「匯出字幕…」 taller than an
        # icon, so all take the group's height, which is the taller one
        for button in (self.export_button, self.export_audio_button, self.open_folder_button):
            button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.export_buttons = Buttons()
        self.export_buttons.add_button(self.export_button)
        self.export_buttons.add_button(self.export_audio_button)
        self.export_buttons.add_button(self.open_folder_button)
        self.export_buttons.set_visible(self.open_folder_button, False)
        # the format, the range and the button flow like words: in a column of the narrowest width
        # (COLUMN_EM) they wrap, so the toolbox never makes its column wider than the page's rule.
        # The button group's cell has an empty label, and the line is aligned at its BOTTOM (#122):
        # the cells differ in height (a Chinese label or button is taller than a Latin one), and
        # hung from the top the group sat a few pixels above the bottom of the others.
        first = FlowLayout(spacing=gap, line_spacing=gap, align_bottom=True)
        self.format_cell = _Cell(tr(FORMAT_TITLE), self.format_group, tr(FORMAT_HINT))
        self.range_cell = _Cell(tr(RANGE_TITLE), self.range_group)
        self.export_cell = _Cell(' ', self.export_buttons)
        # 「進階」: the style controls are set once and then left alone, so they hide behind a
        # toggle (off by default, remembered); the toggle follows the button group and wraps
        # with the others
        self.advanced_toggle = Toggle(tr(ADVANCED), load_advanced())
        self.advanced_toggle.setObjectName('transcripts_export_advanced')
        self.advanced_toggle.setToolTip(tr(ADVANCED_TIP))
        self.advanced_cell = _Level(self.advanced_toggle, self.export_buttons)
        for cell in (self.format_cell, self.range_cell, self.export_cell, self.advanced_cell):
            first.addWidget(cell)
        layout.addLayout(first)

        # the audio export's progress and cancel (#123): built here, shown while it runs. Export
        # is not a dialog, so there is no window for it.
        self.audio_progress_box = QWidget()
        progress_row = QHBoxLayout(self.audio_progress_box)
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(gap)
        self.audio_progress = LabelledProgress()
        self.audio_cancel_button = QPushButton(tr(AUDIO_CANCEL))
        self.audio_cancel_button.setObjectName('transcripts_export_audio_cancel')
        self.audio_cancel_button.clicked.connect(lambda _=False: self.audioCancelRequested.emit())
        progress_row.addWidget(self.audio_progress, 1)
        progress_row.addWidget(self.audio_cancel_button)
        layout.addWidget(self.audio_progress_box)
        self.audio_progress_box.hide()

        # row two and the preview: how it looks. One box that is shown or hidden, never rebuilt.
        self.advanced_box = QWidget()
        advanced = QVBoxLayout(self.advanced_box)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.setSpacing(gap)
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
        advanced.addLayout(second)

        self.style_hint = QLabel()
        self.style_hint.setProperty(ROLE, 'field-hint')
        self.style_hint.setWordWrap(True)
        advanced.addWidget(self.style_hint)

        # the preview -----------------------------------------------------------------------------
        preview_title = QLabel(tr(PREVIEW_TITLE))
        preview_title.setProperty(ROLE, 'field-label')
        self.preview = StylePreview()
        advanced.addWidget(preview_title)
        advanced.addWidget(self.preview)
        # the audio format (#123): WAV by default, FLAC when chosen; remembered like the style
        self.audio_group = ButtonGroup([(key, label) for key, label in AUDIO_FORMAT_LABELS],
                                       load_audio_format())
        self.audio_cell = _Cell(tr(AUDIO_FORMAT_TITLE), self.audio_group, tr(AUDIO_FORMAT_TIP))
        advanced.addWidget(self.audio_cell)
        self.audio_hint = QLabel()
        self.audio_hint.setProperty(ROLE, 'field-hint')
        self.audio_hint.setWordWrap(True)
        advanced.addWidget(self.audio_hint)
        layout.addWidget(self.advanced_box)
        self.advanced_box.setVisible(self.advanced_toggle.isChecked())
        self.advanced_toggle.toggled.connect(self.set_advanced)

        self.format_group.valueChanged.connect(lambda _v: self._format_changed())
        self.audio_group.valueChanged.connect(lambda _v: self._audio_format_changed())
        self._audio_format_changed()
        self.text_swatches.valueChanged.connect(self._style_changed)
        self.background_swatches.valueChanged.connect(self._style_changed)
        self.opacity.valueChanged.connect(self._style_changed)
        self.size_group.valueChanged.connect(self._style_changed)
        self._loading = False
        self._format_changed()
        self.refresh()

    # -- the style controls ------------------------------------------------------------------------

    def advanced(self):
        """Whether the style controls and the preview are shown."""
        return self.advanced_toggle.isChecked()

    def set_advanced(self, shown):
        """Show or hide the style controls and the preview, and remember it. An export uses the
        style either way."""
        shown = bool(shown)
        if self.advanced_toggle.isChecked() != shown:
            self.advanced_toggle.setChecked(shown)      # comes back here through toggled
            return
        self.advanced_box.setVisible(shown)
        save_advanced(shown)

    # -- what is exported ------------------------------------------------------------------------

    def set_source(self, source_name, cues, selected, start_dir='', numbers=None):
        """Export `cues()` (or `selected()`) of the transcript `source_name`; the save dialog
        opens in `start_dir`. `numbers()` (optional): the 1-based place in the whole transcript
        of each cue of `selected()`, the number an audio file carries; without it they count from
        1. The range follows its default again."""
        self._source_name = source_name
        self._start_dir = start_dir
        self._cues = cues
        self._selected = selected
        self._numbers = numbers
        self._kind = None
        self.refresh()

    def clear_source(self):
        self.set_source('', lambda: [], lambda: [])
        self.set_exported([])

    # -- what was exported ----------------------------------------------------------------------

    def exported(self):
        """The files written for the transcript shown, oldest first."""
        return list(self._exported)

    def set_exported(self, paths):
        """Show the folder button when `paths` is not empty, with a tooltip that lists the folder
        of the last file and the names of the files in it, one per line."""
        self._exported = list(paths)
        shown = bool(self._exported)
        self.export_buttons.set_visible(self.open_folder_button, shown)
        self.open_folder_button.setToolTip(self.folder_tip() if shown else '')

    def folder_tip(self):
        """Plain text for the popup: the word, the folder, then a bulleted file name each."""
        if not self._exported:
            return ''
        folder = os.path.dirname(self._exported[-1])
        names = {}                      # a name once, in the order written (a dict keeps it)
        for path in self._exported:
            if os.path.dirname(path) == folder:
                names.setdefault(os.path.basename(path))
        shown = list(names)[:TIP_FILES]
        lines = [tr(OPEN_FOLDER), folder] + [f'• {name}' for name in shown]
        if len(names) > len(shown):     # an export of a long transcript is hundreds of files
            lines.append(tr(MORE_FILES).format(count=len(names) - len(shown)))
        return '\n'.join(lines)

    def open_export_folder(self):
        """The folder of the last file exported, in the file manager (the file selected where
        the platform can). Does nothing without an export."""
        if self._exported:
            self._opener(self._exported[-1])

    def render_icons(self, dpr=None):
        """The folder icon at the pixel ratio of the screen (the weight follows the physical
        size), in the primary button's text colour."""
        side = max(1, self.fontInfo().pixelSize())
        ratio = self.devicePixelRatioF() if dpr is None else dpr
        self.open_folder_button.setIconSize(QSize(side, side))
        self.open_folder_button.setIcon(
            icons.icon(OPEN_FOLDER_ICON, side, qcolor(tokens.BUTTON_TEXT_INVERTED), ratio))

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
        have = bool(self._cues())
        self.export_button.setEnabled(have)
        self.export_audio_button.setEnabled(have and not self._audio_busy)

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

    # -- the audio of each line (#123) ----------------------------------------------------------

    def audio_format(self):
        return self.audio_group.value()

    def set_audio_format(self, fmt):
        self.audio_group.set_value(fmt)

    def _audio_format_changed(self):
        self.audio_hint.setText(tr(AUDIO_FORMAT_HINTS[self.audio_format()]))
        if not self._loading:
            save_audio_format(self.audio_format())

    def audio_clips(self):
        """The `audio_export.Clip`s of the range chosen: its cues with their place in the
        transcript (all of them: 1, 2, ...; a selection: the places of the selected rows)."""
        cues = self.chosen_cues()
        if self.whole() or self._numbers is None:
            numbers = range(1, len(cues) + 1)
        else:
            numbers = self._numbers()
        return [audio_export.Clip(number, cue.start, cue.end, cue.text)
                for number, cue in zip(numbers, cues)]

    def suggested_audio_name(self, clip):
        """`<media stem>_<NNNN>_<HH-MM-SS.mmm>.<ext>`, for a one-line export."""
        return audio_export.single_name(os.path.splitext(self._source_name)[0], clip,
                                        self.audio_format())

    def audio_folder_name(self):
        """The folder an export of several lines makes: `<media stem> 音訊片段`."""
        return tr(AUDIO_FOLDER_NAME).format(name=os.path.splitext(self._source_name)[0])

    def ask_audio_target(self, clips):
        """One line: the platform's save dialog, named after the line, and the file it names; more
        than one: the folder picker, and the folder chosen (the export makes a new one inside it).
        None when it was cancelled. The main window is raised first and is the dialog's parent."""
        host = self.window()
        if host is not None and hasattr(host, 'bring_to_front'):
            host.bring_to_front()
        fmt = self.audio_format()
        if len(clips) == 1:
            name = self.suggested_audio_name(clips[0])
            start = os.path.join(self._start_dir, name) if self._start_dir else name
            path, _selected_filter = QFileDialog.getSaveFileName(
                host, tr(AUDIO_SAVE_CAPTION), start, tr(AUDIO_FILTERS[fmt]))
            if path and not os.path.splitext(path)[1]:
                path += '.' + fmt           # the muxer is named by `-f`, but a file needs its type
            return path or None
        folder = QFileDialog.getExistingDirectory(host, tr(AUDIO_FOLDER_CAPTION), self._start_dir)
        return folder or None

    def audio_busy(self):
        return self._audio_busy

    def set_audio_busy(self, busy):
        """Show the progress row and the cancel button while an audio export runs, and keep a
        second one from starting; hidden again when it ends. Built once, only shown and hidden."""
        self._audio_busy = bool(busy)
        self.audio_progress_box.setVisible(self._audio_busy)
        if self._audio_busy:
            self.audio_progress.set_percent(0, tr(AUDIO_PROGRESS).format(done=0, total='…'))
        self.refresh()

    def set_audio_progress(self, done, total):
        percent = 100.0 * done / total if total else 0.0
        self.audio_progress.set_percent(percent, tr(AUDIO_PROGRESS).format(done=done, total=total))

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
