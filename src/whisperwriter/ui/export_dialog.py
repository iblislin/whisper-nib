# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「匯出…」 dialog of the 「逐字稿」 page (#14, plan Task 10, spec 5.4): pick a format
(SRT, WebVTT, ASS, TXT) and a range (all cues, or the rows selected in the list), then name the
file in the platform's save dialog. The file is written only here, and never opened.

The cues keep the absolute times of the source file, so a subtitle file lines up with the
original video; a range export is named `<stem>_HHMMSS-HHMMSS.<ext>` after its first and last
cue (`subtitles.default_export_name`).
"""
import os

from PySide6.QtWidgets import QFileDialog

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import ChoiceModal, Modal
from whisperwriter.transcripts import subtitles

CONTEXT = 'transcripts'

# format key -> the short label on its button: names, the same in every language
FORMAT_LABELS = (('srt', 'SRT'), ('vtt', 'WebVTT'), ('ass', 'ASS'), ('txt', 'TXT'))
ALL = 'all'
SELECTION = 'selection'

TITLE = QT_TRANSLATE_NOOP('transcripts', 'Export')
FORMAT_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Format')
RANGE_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Range')
ALL_TEXT = QT_TRANSLATE_NOOP('transcripts', 'All')
SELECTION_TEXT = QT_TRANSLATE_NOOP('transcripts', 'Selected ({count})')
NO_SELECTION = QT_TRANSLATE_NOOP('transcripts', 'Select rows in the list first')
FORMAT_HINT = QT_TRANSLATE_NOOP('transcripts',
                                'The times are those of the source file; TXT has no times.')
CANCEL = QT_TRANSLATE_NOOP('transcripts', 'Cancel')
EXPORT_ACTION = QT_TRANSLATE_NOOP('transcripts', 'Export…')
SAVE_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Save as')
WRITE_FAILED_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Could not save the file')
SAVE_FILTERS = {
    'srt': QT_TRANSLATE_NOOP('transcripts', 'SRT subtitles (*.srt)'),
    'vtt': QT_TRANSLATE_NOOP('transcripts', 'WebVTT subtitles (*.vtt)'),
    'ass': QT_TRANSLATE_NOOP('transcripts', 'ASS subtitles (*.ass)'),
    'txt': QT_TRANSLATE_NOOP('transcripts', 'Text (*.txt)'),
}


class ExportDialog(ChoiceModal):
    """`cues`: every `subtitles.Cue` of the transcript; `selected`: those of the rows picked in
    the list (the range option is greyed without any). `start_dir` is where the save dialog opens."""

    def __init__(self, source_name, cues, selected=(), parent=None, start_dir=''):
        super().__init__(translate(CONTEXT, TITLE), '', parent)
        self.source_name = source_name
        self.start_dir = start_dir
        self.all_cues = list(cues)
        self.selected_cues = list(selected)
        self.saved_path = None
        self.saved_bytes = None
        self.add_choice('format', translate(CONTEXT, FORMAT_TITLE),
                        translate(CONTEXT, FORMAT_HINT), list(FORMAT_LABELS), value='srt')
        count = len(self.selected_cues)
        # a Shift range (two or more rows) is what the range option is for; one row is just the
        # row the list's cursor is on, so the whole transcript is the safer default
        self.add_choice('range', translate(CONTEXT, RANGE_TITLE), '',
                        [(ALL, translate(CONTEXT, ALL_TEXT)),
                         (SELECTION, translate(CONTEXT, SELECTION_TEXT).format(count=count))],
                        value=SELECTION if count >= 2 else ALL)
        self.group('range').set_option_enabled(
            SELECTION, count > 0, '' if count else translate(CONTEXT, NO_SELECTION))
        self.add_action(translate(CONTEXT, CANCEL), 'reject')
        self.export_button = self.add_action(translate(CONTEXT, EXPORT_ACTION), 'accept',
                                             primary=True)
        self.export_button.setEnabled(bool(self.all_cues))

    # -- the choices -------------------------------------------------------------------------

    def format(self):
        return self.group('format').value()

    def set_format(self, fmt):
        self.group('format').set_value(fmt)

    def whole(self):
        return self.group('range').value() != SELECTION

    def set_whole(self, whole):
        self.group('range').set_value(ALL if whole else SELECTION)

    def chosen_cues(self):
        return self.all_cues if self.whole() else self.selected_cues

    def suggested_name(self):
        return subtitles.default_export_name(self.source_name, self.format(), self.chosen_cues(),
                                             self.whole())

    def encoded(self):
        """The bytes the file will hold."""
        return subtitles.encode(self.format(), self.chosen_cues())

    # -- writing -----------------------------------------------------------------------------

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
        parent = self.parentWidget()
        host = parent.window() if parent is not None else None
        if host is not None and hasattr(host, 'bring_to_front'):
            host.bring_to_front()
        fmt = self.format()
        start = os.path.join(self.start_dir, self.suggested_name()) if self.start_dir \
            else self.suggested_name()
        path, _selected_filter = QFileDialog.getSaveFileName(
            host, translate(CONTEXT, SAVE_CAPTION), start,
            translate(CONTEXT, SAVE_FILTERS[fmt]))
        return path or None

    def run(self):
        """Show the dialog; on 「匯出…」 ask for the file name and write it. Returns the path
        written, None when cancelled or when the file could not be written (the user is told).
        Every outcome is logged as one line on stdout, never with the transcript's text."""
        if not self.exec():         # QDialog.Rejected is 0, Accepted 1
            print('transcripts: export: options cancelled')
            return None
        path = self.ask_path()
        if path is None:
            print(f'transcripts: export: save cancelled ({self.format()})')
            return None
        try:
            written = self.write(path)
        except OSError as e:
            print(f'transcripts: export: {self.format()} to {path} failed: {e}')
            Modal.message(self.parentWidget(), translate(CONTEXT, WRITE_FAILED_TITLE), str(e))
            return None
        print(f'transcripts: export: wrote {self.format()} to {written}, {self.saved_bytes} bytes')
        return written
