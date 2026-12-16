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
from PySide6.QtWidgets import QApplication


def find(app):
    """The names, in the order they are shown; `app` is main.WhisperWriterApp. Parts of it that do
    not exist (yet) block nothing."""
    window = getattr(app, 'settings_window', None)
    popup = getattr(app, 'correction_popup', None)
    queue = getattr(app, 'transcripts_queue', None)
    view = getattr(app, 'transcripts_view', None)
    recorder = getattr(app, 'result_thread', None)
    typist = getattr(app, 'typist', None)
    panels = [owner.panel for owner in (getattr(window, 'correction_page', None), popup)
              if owner is not None]
    downloads = [getattr(app, name, None) for name in ('model_controller', 'ct2_model_controller')]
    blockers = {
        # recording or recognising, or what was recognised is still being typed or pasted
        'dictation': (recorder is not None and recorder.isRunning())
        or (typist is not None and not typist.drain(0)),
        'settings': window is not None and window.has_unsaved_changes(),
        'correction': any(panel.has_draft_in_view() for panel in panels),
        'dialog': QApplication.activeModalWidget() is not None,
        'transcripts': queue is not None and queue.active(),
        'export': view is not None and view.audio_exporting(),
        'model': any(c is not None and c.downloading for c in downloads),
        # also the rebuild that applying the settings has just started
        'engine': any(getattr(app, flag, False) for flag in (
            '_engine_loading', '_backend_reloading', '_backend_reload_pending')),
    }
    return [name for name, blocks in blockers.items() if blocks]
