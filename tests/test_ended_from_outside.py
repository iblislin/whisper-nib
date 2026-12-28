# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What is on the disk after something else ended the program (#281): an installer that closes it, or the
end of the Windows session. Neither goes through 「結束」 (exit_app) and its cleanup().

Qt's Windows plugin (6.12.1) has two ways, both made here as it makes them, in a real event loop of the
real program object, in a process of its own; the engine, the hotkeys and the desktop are stand-ins:

    tray       WM_CLOSE to the tray's window, what an installer's Restart Manager ends us with: a Quit
               event, which closes the windows and then ends the loop
    installer  WM_ENDSESSION to a window of Qt's own (qwindowscontext.cpp, EndSessionApplicationEvent):
               aboutToQuit through the meta object, then quit()
    session    the same, and the process is stopped as soon as the message is answered, which Windows
               may do at the end of a session: the worst case

    early      as `installer`, before the event loop runs (#248)

And on Linux (#282): term, SIGTERM, what a restart of the service sends; term-evdev, the same with the
evdev backend's own handler in front of ours. The rest about SIGTERM is in tests/test_sigterm.py.

The windows that Qt makes for itself, the tray's too, ignore WM_ENDSESSION; the program's own window
that is never shown hears it (main._window_that_hears_the_end). That Windows sends it there is measured
in CI (packaging/windows/ci.py close-while-starting), not here.

Held back at that moment: a sentence of a file that is being transcribed, one of a recording that runs,
a draft that the store holds back, a draft that the page has not given to the store yet, and the sound
of a dictation, whose writing takes a moment.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ended_from_outside
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import signal
import subprocess
import tempfile
import textwrap
import unittest

import whole_lines  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = textwrap.dedent('''
    import os, signal, sys, threading, time
    from unittest import mock
    from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, Qt, QTimer
    from whispernib import key_listener, main, sigterm, transcription
    from whispernib.transcripts import store as transcript_store
    from whispernib.ui import transcript_source
    way, root = sys.argv[1:]
    said = lambda *words: print(*words, flush=True)
    said('process', os.getpid())
    Cue = transcript_store.TranscriptCue
    # both far beyond the end of this process: what is written, was written because of the end
    transcript_store.SAVE_INTERVAL_S = transcript_store.RECORDING_SAVE_INTERVAL_S = 600
    transcript_source.DRAFT_DEBOUNCE_MS = 600000

    class Recording(main.ResultThread):         # a dictation, without a microphone
        def _record_take(self):
            while self.is_running:
                time.sleep(0.02)

    class App(main.WhisperWriterApp):
        def initialize_components(self):
            self.input_simulator, self.local_model = None, mock.Mock(close=lambda: said('engine closed'))
            self.key_listener = mock.Mock(stop=lambda: said('hotkeys stopped'))
            if way == 'early':
                from_outside()
            if way == 'term-evdev':
                self.backend = key_listener.EvdevBackend()
                self.backend.start()
            if way == 'term-recording':
                self.result_thread = Recording()
                self.result_thread.start()
            said('goes on starting')
        def notify(self, *_args, **_kwargs): pass
        def show_window(self): pass

    def from_outside():
        qt = QCoreApplication.instance()
        assert QMetaObject.invokeMethod(qt, 'aboutToQuit', Qt.DirectConnection)
        # the plugin marks it as emitted, so that quit(), which also closes the windows, does not
        # emit it again
        qt.blockSignals(True)
        qt.quit()
        qt.blockSignals(False)

    main.single_instance.release = lambda: said('lock released')
    # as on Windows: with the window that hears the end (#248)
    hidden = main._window_that_hears_the_end
    main._window_that_hears_the_end = lambda: hidden('win32')
    sigterm.install()           # as main.py's entry does, before the key listener
    app = App()
    assert app._end_window is not None and not app._end_window.isVisible()
    if way == 'early':
        QTimer.singleShot(5000, lambda: os._exit(9))
        app.run()
    media = os.path.join(root, 'talk.wav')
    open(media, 'wb').close()

    def write_sound():
        time.sleep(1)
        with open(os.path.join(root, 'sound'), 'wb') as f:
            f.write(b'whole')

    def end():
        store = transcript_store.TranscriptStore(root=os.path.join(root, 'transcripts'))
        with mock.patch.object(transcript_store, 'TranscriptStore', lambda parent: store):
            view = app._ensure_transcripts_view()
        running, recording = store.create(media, 60.0, 'm', 'b'), store.create_recording('r', 'm', 'b')
        for transcript, status in ((running, transcript_store.RUNNING),
                                   (recording, transcript_store.RECORDING)):
            store.append_cues(transcript.id, [Cue(0.0, 1.0, 'written')], 1.0)
            store.set_status(transcript.id, status)
            store.append_cues(transcript.id, [Cue(1.0, 2.0, 'held back')], 2.0)
            store.set_draft(transcript.id, 0, 'draft')
        view.show()
        view.open_transcript(running.id)
        view.source.drafts['1'] = 'typed'
        view.source.draftTyped.emit('1', 'typed', None)
        said('the page holds', sorted(view.source._pending_drafts), store.load(running.id).drafts)
        transcription._writer.submit(write_sound)
        if way in ('term-unsaved', 'term-asked'):
            os.chmod(store.folder(running.id), 0o500)
        said('ends by', way)
        if way == 'exit':
            app.exit_app()
            return
        if way == 'tray':
            QCoreApplication.sendEvent(app.app, QEvent(QEvent.Type.Quit))
            return
        if way == 'term-asked':
            def asked():
                if main.Modal.running() is None:
                    QTimer.singleShot(20, asked)
                    return
                said('the question is open')
                os.kill(os.getpid(), signal.SIGTERM)
            QTimer.singleShot(20, asked)
            app.exit_app()
            said('the question is answered')
            return
        if way.startswith('term'):      # while the loop waits, with no Python to run
            threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()
            return
        from_outside()
        if way == 'session':
            os.kill(os.getpid(), signal.SIGKILL)

    QTimer.singleShot(0, end)
    app.run()
''')
CLEANED = ['hotkeys stopped', 'engine closed', 'lock released']


@unittest.skipIf(sys.platform == 'win32', 'os.kill with SIGKILL; the store and run() are the same there')
class EndedFromOutside(unittest.TestCase):
    def run_program(self, way):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # unbuffered: the program's log file is written line by line, a pipe is not
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=os.path.join(REPO, 'src'),
                   PYTHONUNBUFFERED='1')
        done = subprocess.run([sys.executable, '-c', whole_lines.SOURCE + PROGRAM, way, folder.name],
                              capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(sum(line.startswith('Ended from outside') for line in done.stdout.splitlines()),
                         {'exit': 0, 'early': 2}.get(way, 1), done.stdout + done.stderr)
        return done, folder

    def test_asked_before_the_event_loop_it_ends_at_the_first_turn(self):
        # quit() does nothing there, and the start is not stopped in the middle
        done, _folder = self.run_program('early')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('goes on starting', done.stdout.splitlines())

    def end(self, way):
        """(exit status, what the parts of the clean-up said, {kind or status: transcript}, the sound)."""
        done, folder = self.run_program(way)
        lines = done.stdout.splitlines()
        self.assertIn("the page holds ['1'] {0: 'draft'}", lines, done.stdout + done.stderr)
        self.assertIn(f'ends by {way}', lines, done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        found = {}
        for where, _dirs, names in os.walk(os.path.join(folder.name, 'transcripts')):
            for name in names:
                with open(os.path.join(where, name), encoding='utf-8') as f:
                    transcript = json.load(f)
                found[transcript['status']] = transcript
        self.assertEqual(sorted(found), ['recording', 'running'])
        sound = os.path.join(folder.name, 'sound')
        return (done.returncode, [line for line in lines if line in CLEANED], found,
                os.path.getsize(sound) if os.path.exists(sound) else None)

    def check_text(self, found):
        for status in ('running', 'recording'):
            with self.subTest(status):
                self.assertEqual([cue['recognized'] for cue in found[status]['cues']],
                                 ['written', 'held back'])
                self.assertEqual(found[status]['drafts'].get('0'), 'draft')
        with self.subTest('typed a moment ago'):
            self.assertEqual(found['running'].get('drafts', {}).get('1'), 'typed')

    def test_an_installer_closes_it(self):
        for way in ('tray', 'installer'):
            with self.subTest(way):
                status, cleaned, found, sound = self.end(way)
                self.check_text(found)
                # nobody calls cleanup() here, and the sound is whole all the same
                self.assertEqual((status, cleaned, sound), (0, [], 5))

    def test_sigterm(self):
        # term-recording: Qt would abort the process (-6) with the thread of a dictation still running
        for way in ('term', 'term-evdev', 'term-recording'):
            with self.subTest(way):
                status, cleaned, found, sound = self.end(way)
                self.check_text(found)
                # as at Exit (#318)
                self.assertEqual((status, cleaned, sound), (0, CLEANED, 5))

    def test_what_cannot_be_saved_in_its_place_is_saved_in_another(self):       # #351
        self.saved_in_another('term-unsaved')

    def test_sigterm_while_exit_asks_about_what_cannot_be_saved(self):      # #318, #351, #362
        lines = self.saved_in_another('term-asked')
        self.assertLess(lines.index('the question is open'), lines.index('the question is answered'))
        # nobody has said yes to Exit: it is SIGTERM that ended the program
        self.assertEqual([line for line in lines if line.startswith('Ending at')], [])
        self.assertIn('SIGTERM: ending', lines)

    def saved_in_another(self, way):
        """What the program said, after the checks that hold for both ways."""
        done, folder = self.run_program(way)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        copies = os.path.join(folder.name, 'transcripts-unsaved')
        name, = os.listdir(copies)
        self.assertIn(os.path.join(copies, name), done.stdout, 'the log says where')
        with open(os.path.join(copies, name), encoding='utf-8') as f:
            copy = json.load(f)
        self.assertEqual([cue['recognized'] for cue in copy['cues']], ['written', 'held back'])
        self.assertEqual(copy['drafts'], {'0': 'draft', '1': 'typed'})
        # and the end is that of #318: the whole clean-up, which saves the open text once more
        self.assertEqual([line for line in done.stdout.splitlines() if line in CLEANED], CLEANED)
        self.assertNotIn('the last changes are lost', done.stdout)
        with open(os.path.join(folder.name, 'sound'), 'rb') as f:
            self.assertEqual(f.read(), b'whole')
        return done.stdout.splitlines()

    def test_the_session_ends_and_windows_stops_it_at_once(self):
        status, cleaned, found, sound = self.end('session')
        self.check_text(found)
        # nothing slow is done before the message is answered
        self.assertEqual((status, cleaned, sound), (-signal.SIGKILL, [], None))

    def test_exit_cleans_up_once(self):
        # without the question of exit_app(), which stops the queue first: no job runs here
        status, cleaned, found, sound = self.end('exit')
        self.check_text(found)
        self.assertEqual((status, cleaned, sound), (0, CLEANED, 5))


class TheWindowThatHearsTheEnd(unittest.TestCase):
    """It must not be noticed by anybody: what can be seen of that without Windows."""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from whispernib import main
        self.app, self.main = QApplication.instance() or QApplication(sys.argv), main

    def make(self):
        window = self.main._window_that_hears_the_end('win32')
        self.addCleanup(window.destroy)
        return window

    def test_only_on_windows(self):
        self.assertIsNone(self.main._window_that_hears_the_end('linux'))

    def test_the_system_gets_a_window(self):
        # without create() there is none, and nobody would hear anything
        from unittest import mock
        with mock.patch.object(self.main, 'QWindow') as made:
            self.assertIs(self.main._window_that_hears_the_end('win32'), made.return_value)
        made.return_value.create.assert_called_once_with()
        made.return_value.show.assert_not_called()

    def test_it_is_neither_shown_nor_focused_nor_a_widget(self):
        from PySide6.QtCore import Qt
        from whispernib.ui.widgets.widget_lists import top_level_widgets
        widgets = len(top_level_widgets(self.app))
        window = self.make()
        self.assertFalse(window.isVisible())
        self.assertIsNot(self.app.focusWindow(), window)
        self.assertEqual(len(top_level_widgets(self.app)), widgets)
        for flag in (Qt.WindowType.Tool, Qt.WindowType.WindowDoesNotAcceptFocus):
            self.assertEqual(window.flags() & flag, flag)

    def test_a_close_sent_to_it_does_not_end_the_program(self):
        ended = []
        self.app.aboutToQuit.connect(lambda: ended.append(1))
        policy = self.app.quitOnLastWindowClosed()
        self.addCleanup(self.app.setQuitOnLastWindowClosed, policy)
        self.main.keep_running_without_windows(self.app)
        self.assertTrue(self.make().close())
        self.app.processEvents()
        self.assertEqual(ended, [])


if __name__ == '__main__':
    unittest.main()
