# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the user is in the middle of when an update is ready to install (#144).

The installation ends the program, so until 0.3.3 it cut a recording off, dropped text that was
still to be typed, stopped a file's transcription and threw away settings that were changed but
not applied. Now update_ui.UpdateController asks `find` first and waits while it names anything;
the names are the keys of update_ui.BLOCKERS, whose texts the Updates page shows.

GUI thread. Cheap: it is asked twice a second while an update waits.
"""
import time

from PySide6.QtWidgets import QApplication

from whispernib import error_log
from whispernib import session_lock
from whispernib import transcription
from whispernib.ui.widgets.modal import Modal

# The failures that leave a text on the clipboard instead of pasting it (input_simulation.py).
LEFT_ON_THE_CLIPBOARD = (error_log.SCREEN_LOCKED, error_log.OWN_WINDOW, error_log.NO_PASTE_KEY,
                         error_log.PASTE_KEY_LATE, error_log.NOT_TYPED, error_log.PASTE_NOT_SET_UP, error_log.TARGET_GONE,
                         error_log.ANOTHER_WINDOW, error_log.TYPING_STOPPED, error_log.WINDOW_UNKNOWN, error_log.INTERRUPTED,
                         error_log.PROGRAM_BUSY)
TIME_TO_PASTE_S = 120


class UnpastedText:
    """
    A text that was refused (#141, #142) and waits on the clipboard for the user. On Linux a
    process serves the clipboard, in the AppImage one of its own files, so the end of the program
    can take the text away, and the notice with it. An update therefore waits until the screen
    is unlocked, and then TIME_TO_PASTE_S more: nobody can tell whether the text was pasted, so
    the time ends the wait, never an answer that may not come.
    """

    def __init__(self, entry, clock=time.monotonic):
        self._clock = clock
        # a locked screen: the time begins at the first look that finds it unlocked (the lock may also be
        # what stopped the typing half way, #448)
        self._until = None if entry.get('code') in (error_log.SCREEN_LOCKED, error_log.TYPING_STOPPED) \
            else clock() + TIME_TO_PASTE_S

    def waits(self):
        if self._until is None and not session_lock.is_locked():
            self._until = self._clock() + TIME_TO_PASTE_S
        return self._until is None or self._clock() < self._until


def note_failure(app, entry):
    """main.WhisperWriterApp.show_error: every logged failure (an error_log entry)."""
    if entry.get('code') in LEFT_ON_THE_CLIPBOARD:
        app.unpasted_text = UnpastedText(entry)


def find(app):
    """The names, in the order they are shown; `app` is main.WhisperWriterApp. Parts of it that do
    not exist (yet) block nothing."""
    window = getattr(app, 'settings_window', None)
    popup = getattr(app, 'correction_popup', None)
    queue = getattr(app, 'transcripts_queue', None)
    store = getattr(app, 'transcripts_store', None)
    view = getattr(app, 'transcripts_view', None)
    program = getattr(app, 'program_recording', None)
    recorder = getattr(app, 'result_thread', None)
    typist = getattr(app, 'typist', None)
    late = getattr(app, 'late_transcriber', None)
    panels = [owner.panel for owner in (getattr(window, 'correction_page', None), popup)
              if owner is not None]
    unpasted = getattr(app, 'unpasted_text', None)
    downloads = [getattr(app, 'model_controller', None)]
    blockers = {
        # recording or recognising, or what was recognised is still being typed or pasted
        'dictation': getattr(app, '_activating', False)     # the key is down, the recorder not yet there
        or (recorder is not None and recorder.isRunning())
        or (typist is not None and not typist.drain(0))
        or (popup is not None and popup.pastes_pending > 0)
        # an old recording that gets its text now (#296)
        or (late is not None and late.running())
        # the kept recording of it on the disk (#247): the end of an update joins no thread
        or transcription.writing_recordings(),
        'clipboard': unpasted is not None and unpasted.waits(),
        'settings': window is not None and window.has_unsaved_changes(),
        # typed and not submitted, or submitted and not on the disk yet (#373)
        'correction': any(panel.has_draft_in_view() or panel.state.saving() for panel in panels),
        # a question of ours that waits for its answer is no modal window of Qt (#375)
        'dialog': (Modal.running() or QApplication.activeModalWidget()) is not None,
        'recording': program is not None and program.recording(),       # of a window's sound (#376)
        'transcripts': (queue is not None and queue.holds_an_update())
        # or the text of a recording that has ended, which its own session makes (#218)
        or (program is not None and program.holds_an_update()),
        'unsaved': store is not None and bool(store.unsaved()),     # #351
        'export': view is not None and view.audio_exporting(),
        'model': any(c is not None and c.downloading for c in downloads),
        # also the rebuild that applying the settings has just started
        'engine': any(getattr(app, flag, False) for flag in (
            '_engine_loading', '_backend_reloading', '_backend_reload_pending')),
    }
    return [name for name, blocks in blockers.items() if blocks]
