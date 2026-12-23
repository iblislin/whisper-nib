# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What a user does with WhisperNib, one thing at a time, for tools/soak (#268).

Each function below prepares a scene and returns `once(i)`, one repeat of the action. Everything is
invented: the pages are filled by tools/tab_switch_probe.py (at the cap of each list), the engine,
the microphone, the keys and the paste are stand-ins, the home directory is a temporary one.
"""
import contextlib
import io
import os
import sys
import time
import types
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ACTIONS = {}


def action(name, repeats=25):
    def register(make):
        ACTIONS[name] = (make, repeats)
        return make
    return register


class Program:
    """The application and its windows, with the stand-ins; the parts are built when first used."""

    def __init__(self, app, root):
        import measure
        import semantic_gap
        import tab_switch_probe
        self.loop = measure.Loop()
        self.app, self.root, self.probe = app, root, tab_switch_probe
        self.scenes = semantic_gap.Scenes()
        for patch in self.scenes.patches():
            patch.start()
        from whisperwriter import sound_devices     # (theirs is a Mock, which keeps every call)
        mock.patch.object(sound_devices, 'list_input_devices',
                          lambda *_a, **_k: (['Built-in Mic', 'USB Mic'], 'Built-in Mic')).start()
        self.scenes.recordings()
        self._window = self._host = None

    # -- the event loop ---------------------------------------------------------------------
    def until(self, condition, what, timeout_s=30):
        end = time.monotonic() + timeout_s
        while not condition():
            if time.monotonic() > end:
                raise RuntimeError(f'waited {timeout_s} s for {what}')
            self.loop(2)

    def settle(self):
        """Fades, tooltips and toasts are over, the workers are idle, the deleted is gone."""
        self.loop(700)

    # -- the parts --------------------------------------------------------------------------
    @property
    def window(self):
        """The main window, every page full."""
        if self._window is None:
            from whisperwriter import app_paths
            self.probe.place_errors('synthetic', app_paths.error_log_path())
            self._window = self.probe.build_window(self.app, self.scenes)
            folder = os.path.join(self.root, 'full')
            os.makedirs(folder, exist_ok=True)
            self._full = self.probe.apply_full_data(self.app, self._window, self.scenes, folder)
            for index in range(self._window.tabs.count()):
                self._window.tabs.setCurrentIndex(index)
                self.loop(30)
            self._window.tabs.setCurrentIndex(0)
            self.loop(300)
        return self._window

    @property
    def transcripts_view(self):
        self.window     # noqa: B018 - builds it
        return self._full[2]

    @property
    def host(self):
        """WhisperWriterApp after its start, with the real label, window and correction popup and a
        stand-in for what types, listens to the keys, plays, and shows the tray icon."""
        if self._host is None:
            from PySide6.QtCore import QObject
            from whisperwriter import app_paths, audio_stats, main
            app_paths.configure(recordings_dir=os.path.join(self.scenes.tmp.name, 'rec'),
                                log_dir=os.path.join(self.root, 'logs'))
            config = main.ConfigManager._instance.config
            config['misc'].update(print_to_terminal=False, save_recordings=20,
                                  noise_on_completion=False, whisper_stream_preview=False,
                                  recordings_dir=os.path.join(self.scenes.tmp.name, 'rec'))
            audio_stats.reset()
            for name in ('InputSimulator', 'KeyListener'):
                mock.patch.object(main, name, Quiet).start()
            mock.patch.object(main, 'create_local_model', FakeEngine).start()
            for name in ('start_ipc_server', 'create_tray_icon', 'exit_app', 'notify'):
                mock.patch.object(main.WhisperWriterApp, name, nothing).start()
            host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
            QObject.__init__(host)
            host.app = self.app
            host.settings_window = self.window
            host.correction_popup = None
            host.tray = Quiet()
            host.chime = Quiet()
            host.initialize_components()
            self.until(lambda: not host._engine_loading, 'the stand-in engine')
            self.until(lambda: getattr(host, 'correction_popup', None) is not None, 'the popup')
            self._host = host
        return self._host


def nothing(*_args, **_kwargs):
    return None


class Silent:
    """Takes every call and keeps nothing (a Mock would keep each call: a leak of its own)."""

    def __init__(self, *_args, **_kwargs):
        pass

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return nothing


class Quiet(Silent):
    """The stand-in for InputSimulator, KeyListener, the tray icon and the sound."""

    target_window_id = '0xSOAK'

    def __init__(self, *_args, **_kwargs):
        self.last_paste = Silent()

    def typewrite(self, _text, *_args, **_kwargs):
        return types.SimpleNamespace(pasted=False, replaced=0, note=None)


class FakeEngine:
    """Hears the same sentence in every recording."""

    def transcribe(self, **_kwargs):
        return [types.SimpleNamespace(text=' 我们用软件通过网络发送这个文件 ')], None


# -- nothing at all: what the program does by itself -------------------------------------------------

@action('idle')
def idle(program):
    program.host    # noqa: B018 - builds it
    return lambda _i: program.loop(20)


# -- the main window --------------------------------------------------------------------------------

@action('window: open and close')
def open_close(program):
    window = program.window

    def once(_i):
        window.close()
        program.loop(5)
        window.show()
        program.loop(20)
    return once


def page_action(index):
    def make(program):
        tabs = program.window.tabs
        if index >= tabs.count():
            return None

        def once(_i):
            tabs.setCurrentIndex(index)
            program.loop(15)
            tabs.setCurrentIndex(0 if index else 1)
            program.loop(5)
        return once
    return make


PAGES = 14
for _index in range(PAGES):
    ACTIONS[f'page {_index}: go there and back'] = (page_action(_index), 25)


@action('window: build and delete', repeats=2)
def build_window(program):
    program.window      # noqa: B018 - the first one is the program's

    def once(_i):
        from whisperwriter.ui.app_window import AppWindow
        window = AppWindow()
        window.show()
        program.loop(20)
        window.close()
        window.deleteLater()
        program.loop(5)
    return once


def scrolled(program, view):
    bar = view.verticalScrollBar()

    def once(i):
        for part in (0.25, 0.5, 0.75, 1.0, 0.0):
            bar.setValue(round(bar.maximum() * part))
            program.loop(2)
    if bar.maximum() <= 0:
        raise RuntimeError('this list does not scroll')
    return once


@action('correction page: scroll the list')
def scroll_corrections(program):
    from whisperwriter.ui import app_window
    window = program.window
    window.tabs.setCurrentIndex(tab_named(window, app_window.CORRECTION_TAB))
    program.loop(200)
    return scrolled(program, window.correction_page.panel.list)


@action('correction page: select rows')
def select_corrections(program):
    from whisperwriter.ui import app_window
    window = program.window
    window.tabs.setCurrentIndex(tab_named(window, app_window.CORRECTION_TAB))
    program.loop(200)
    rows = window.correction_page.panel.list

    def once(i):
        rows.setCurrentRow(1 + i % 40)
        program.loop(10)
    return once


@action('transcripts page: open a transcript', repeats=10)
def open_transcript(program):
    from whisperwriter.ui import app_window
    window, view = program.window, program.transcripts_view
    window.tabs.setCurrentIndex(tab_named(window, app_window.TRANSCRIPTS_TAB))
    program.loop(200)
    from whisperwriter.transcripts import store as tstore
    done = [t.id for t in program._full[0].list() if t.status == tstore.DONE]

    def once(i):
        if not view.open_transcript(done[i % 5]):
            raise RuntimeError('the transcript did not open')
        program.loop(30)
    return once


@action('transcripts page: progress of the running file')
def transcript_progress(program):
    from whisperwriter.ui import app_window
    window = program.window
    window.tabs.setCurrentIndex(tab_named(window, app_window.TRANSCRIPTS_TAB))
    program.loop(200)
    queue = program._full[1]

    def once(i):
        queue.jobProgress.emit(queue.current, float(i % 60), 60.0)
        program.loop(5)
    return once


@action('transcripts page: the lists are read again', repeats=5)
def transcript_lists(program):
    from whisperwriter.ui import app_window
    window, view = program.window, program.transcripts_view
    window.tabs.setCurrentIndex(tab_named(window, app_window.TRANSCRIPTS_TAB))
    program.loop(200)

    def once(_i):
        view.refresh_lists()
        program.loop(10)
    return once


def tab_named(window, title):
    from whisperwriter.ui import app_window
    names = [window.tabs.tabText(i) for i in range(window.tabs.count())]
    return names.index(app_window.tr(title))


@action('diagnostics page: refresh', repeats=5)
def diagnostics(program):
    window = program.window
    window.tabs.setCurrentIndex(window.diagnostics_index)
    program.loop(100)

    def once(_i):
        window.diagnostics_page.refresh()
        program.loop(10)
    return once


@action('engine reload: the overlay')
def reload_overlay(program):
    window = program.window

    def once(_i):
        window.set_reloading(True, 3.0)
        program.loop(20)
        window.set_reloading(False)
        program.loop(5)
    return once


@action('engine: build another one')
def rebuild_engine(program):
    host = program.host

    def once(_i):
        host.rebuild_backend()
        program.until(lambda: host.local_model is not None, 'the engine')
    return once


# -- the small windows ------------------------------------------------------------------------------

@action('tooltip: show and hide')
def tooltip(program):
    from whisperwriter.ui.widgets import tooltip_popup
    window = program.window

    def once(i):
        tooltip_popup.show_tip(window.tabs, f'tip {i % 7}\n\n• one\n• two')
        program.loop(15)
        tooltip_popup.hide_tip()
        program.loop(5)
    return once


@action('dropdown: open and close')
def dropdown(program):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from whisperwriter.ui.widgets.inputs import Dropdown
    page = QWidget()
    program.page = page
    page.resize(500, 500)
    box = Dropdown([(str(n), f'choice {n}') for n in range(12)], '3')
    QVBoxLayout(page).addWidget(box)
    page.show()
    program.loop(100)

    def once(_i):
        box.open()
        program.loop(10)
        box.box.close_menu()
        program.loop(5)
    return once


def modal_action(on_window):
    def make(program):
        from whisperwriter.ui.widgets.modal import Modal
        parent = program.window if on_window else None

        def once(_i):
            modal = Modal('a title', 'some text', parent)
            modal.add_action('no', 'reject')
            modal.add_action('yes', 'accept', primary=True)
            modal.show_modal()
            program.loop(15)
            modal.finish_with('accept')
            modal.dispose()
            program.until(lambda: modal.phase() == 'hidden', 'the modal to go')
        return once
    return make


ACTIONS['modal: in a window of its own'] = (modal_action(False), 5)
ACTIONS['modal: over the main window'] = (modal_action(True), 5)


@action('toast: a failure is shown', repeats=10)
def toast(program):
    from whisperwriter import error_log
    host = program.host

    def once(i):
        # another category each time, so that it is a new toast and not one counted up
        entry = dict(program.probe.synthetic_entries()[(i % 4) * 14], count=1)
        host.show_error(entry)
        program.loop(20)
    assert error_log is not None
    return once


@action('label: change its style and its place')
def label_style(program):
    from whisperwriter.ui import label_style as styles
    from whisperwriter.ui.setting_actions import StatusPreview
    preview = StatusPreview(duration_ms=60_000)
    program.preview = preview
    kinds = [styles.BAR] + [s for s in vars(styles).values()
                            if isinstance(s, styles.LabelStyle) and s is not styles.BAR]

    def once(i):
        preview.show(('top', 'bottom', 'left', 'right')[i % 4], 80, kinds[i % len(kinds)])
        program.loop(15)
        preview.hide()
        program.loop(2)
    return once


@action('label: live preview text')
def label_preview(program):
    host = program.host
    label = host.rec_indicator

    def once(i):
        label.updateStatus('recording')
        for part in range(4):
            label.push_level(part / 4)
            label.set_preview(i, '已經確定的字' * part, '還會改的字')
            program.loop(4)
        label.updateStatus('transcribing')
        label.take_result('已經確定的字' * 3)
        program.loop(10)
        label.updateStatus('idle')
        program.loop(2)
    return once


# -- the correction popup ----------------------------------------------------------------------------

@action('correction popup: open and close', repeats=10)
def correction_popup(program):
    popup = program.host.correction_popup

    def once(_i):
        popup.open_popup('0xSOAK')
        program.loop(30)
        popup.close()
        program.loop(10)
    return once


@action('correction popup: candidate list')
def candidates(program):
    popup = program.host.correction_popup
    popup.open_popup('0xSOAK')
    program.loop(100)
    panel = popup.panel
    panel.edit.setPlainText('這是一句有錯字的句子')

    def once(i):
        panel._select(2, 4)
        panel._open_candidates([(f'候選{n}', 'same sound') for n in range(1 + i % 9)])
        program.loop(10)
        panel._close_candidates()
        program.loop(5)
    return once


# -- a dictation ------------------------------------------------------------------------------------

def dictation_action(mode):
    def make(program):
        import numpy as np
        from whisperwriter import main, replay_input, result_thread
        host = program.host
        main.ConfigManager._instance.config['recording_options'].update(
            recording_mode=mode, silence_duration=200, min_duration=60, max_duration=0)
        blocks = 24
        t = np.arange(blocks * replay_input.BLOCK) / 16000
        voice = (np.sin(2 * np.pi * 180 * t) * np.sin(2 * np.pi * 3 * t) * 9000).astype(np.int16)
        silence = np.zeros(20 * replay_input.BLOCK, np.int16)
        signal = np.concatenate([voice, silence])
        replay_input.PERIOD_S = 0.003           # ten times as fast as a microphone
        for name, value in (('capture_rate', lambda _d: 16000), ('resolve_input_device', nothing)):
            mock.patch.object(result_thread, name, value).start()
        done = [0]
        original = host.on_transcription_complete

        def complete(result):
            done[0] += 1
            return original(result)
        host.on_transcription_complete = complete

        def once(i):
            feed = replay_input.Feed(signal, ring_s=5)
            result_thread.sd = types.SimpleNamespace(InputStream=replay_input.make_input_stream(feed))
            before = done[0]
            with contextlib.redirect_stdout(io.StringIO()):
                host.start_result_thread()
                thread = host.result_thread
                program.until(lambda: feed.finished.is_set() or done[0] > before, 'the recording')
                if mode != 'voice_activity_detection':
                    thread.stop_recording()
                program.until(lambda: done[0] > before, 'the text')
                program.until(lambda: not thread.isRunning(), 'the recorder to end')
                program.loop(5)
        return once
    return make


ACTIONS['dictation: one take'] = (dictation_action('press_to_toggle'), 10)
ACTIONS['dictation: continuous'] = (dictation_action('continuous'), 10)


# -- downloads and updates --------------------------------------------------------------------------

@action('model list: a download with progress', repeats=10)
def download(program):
    sys.path.insert(0, os.path.join(REPO, 'tests'))
    import test_model_list as fakes
    from whisperwriter import models, update_ui, updater
    folder = os.path.join(program.root, 'models')
    mock.patch.object(models, 'model_dirs', lambda environ=None: [folder]).start()
    release = fakes.FakeModelsRelease()
    client = updater.Updater(fakes.SENTINEL, '0.2.0', 'app', log=nothing, api_base=release.base)
    installed = []
    controller = update_ui.ModelController(
        lambda: (client, 'enabled'), nothing, installed.append, models_dir=lambda: folder,
        digests=models.DigestCache(), release_cache=models.ResponseCache())
    window = program.window
    window.set_model_controller(controller)
    window.show_model_settings()
    controller.ensure_listing()
    program.until(lambda: controller.listing is not None, 'the listing')

    def once(_i):
        installed.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            if not controller.download('q8_0'):
                raise RuntimeError('the download did not start')
            program.until(lambda: installed, 'the download')
            program.until(lambda: controller.download_key is None, 'the end of the download')
        os.remove(installed[0])
        controller.ensure_listing()
        program.loop(5)
    return once


@action('update: check and progress')
def update_check(program):
    from whisperwriter import update_ui, updater
    update = updater.Update('9.9.9', 'v9.9.9', 'https://example.invalid/v9', {'size': 100}, {})
    client = types.SimpleNamespace(installed='0.3.3', check=lambda: (update, None))
    controller = update_ui.UpdateController(nothing, lambda: None, upd=client,
                                            updates_dir=program.root)
    window = program.window
    window.set_update_controller(controller, '')
    window.show_updates()
    program.loop(100)

    def once(i):
        controller.check(manual=False)
        program.until(lambda: not controller.checking, 'the check')
        controller._enter(update_ui.DOWNLOADING)
        for part in (10, 50, 90):
            controller.on_download_progress(part, 100)
            program.loop(3)
        controller._phase = None
        controller.stateChanged.emit()
    return once


# -- the language -----------------------------------------------------------------------------------

@action('language: install the other one', repeats=10)
def language(program):
    from whisperwriter import i18n
    program.app.setProperty('soak', True)

    def once(i):
        i18n.install(('zh_TW', 'en')[i % 2], program.app, [os.path.join(REPO, 'translations')])
        program.loop(2)
    return once
