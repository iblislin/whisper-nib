# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_worker_relay.py (#117): build an object that reads on a worker
thread, let the worker start its read, and delete the object while the read is being delivered,
`iterations` times on one CPU. Prints `survived <iterations>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/worker_emit_probe.py <repo> <site> <iterations>

`site` is `label_stats` (ui/label_stats.py, LabelStats._work), `resource_sampler`
(ui/status_page.py, ResourceSampler._work), `skill_buttons` (ui/skill_buttons.py,
SkillButtons._work, #128) or one of #134's (see BUILD). It is the same race as #116 (heatmap_emit_probe.py,
core 2602666): the worker used to deliver its result with `self.<signal>.emit(...)`, a signal of
the object the GUI thread deletes. PySide checks the sender is alive, releases the GIL and calls
QMetaObject::metacall on it; a GUI thread deleting the object in that gap leaves the worker on
freed memory. The fix emits from a `WorkerRelay` the worker keeps alive.

One CPU, because the window is a preemption right after a GIL release, which a free CPU almost
never gives. The process pins itself to the first CPU it may use.
"""
import contextlib
import io
import os
import sys
import tempfile
import threading
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
site = sys.argv[2]
iterations = int(sys.argv[3])
sys.path.insert(0, os.path.join(repo, 'src'))
os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})   # threads started later inherit it

from PySide6.QtCore import QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
read = threading.Event()


def build_label_stats():
    from whisperwriter.ui import label_stats

    class State(QObject):
        labelChanged = Signal(str)
        historyChanged = Signal()

    def source():
        read.set()
        return {}       # an empty read is still delivered

    stats = label_stats.LabelStats(State(), read=source, debounce_ms=0)
    for _ in range(50):         # the debounce timer fires from the event loop
        app.processEvents()
        if read.wait(0.01):
            break
    return stats, stats._executor


def build_resource_sampler():
    from whisperwriter.ui import status_page

    class Meter:
        def sample(self):
            read.set()
            return 'a snapshot'

        def close(self):
            pass

    sampler = status_page.ResourceSampler(meter_factory=Meter)
    sampler.request()
    read.wait(5)
    return sampler, sampler._executor


def build_skill_buttons():
    """#128: the button group of 「安裝到 Claude Code」 reads the installed skill on a thread of its
    own (ui/skill_buttons.py, SkillButtons._work); its `refresh()` starts a plain thread, which the
    stand-in executor below joins."""
    from whisperwriter.ui import skill_buttons

    def reader():
        read.set()
        return None     # a read that found nothing is still delivered

    group = skill_buttons.SkillButtons(lambda: None, lambda: None, reader)
    group.refresh()
    read.wait(5)

    class Joiner:
        def shutdown(self, wait=True):
            for thread in threading.enumerate():
                if thread.name == 'skill-inspect':
                    thread.join(5)
    return group, Joiner()


class Threads:
    """Stands in for the executor of a site whose worker is a plain thread: waits for them all."""

    def shutdown(self, wait=True):
        for thread in threading.enumerate():
            if thread is not threading.main_thread():
                thread.join(5)


def nothing(*_args):
    pass


def build_token_budget():
    """#134: ui/token_budget.py, whose worker counts tokens. Its owner is the settings window, so
    the window is what is deleted here."""
    from PySide6.QtWidgets import QWidget
    from whisperwriter import prompt_budget
    from whisperwriter.ui import token_budget

    class Window(QWidget):
        settings = {}

        def shown_value(self, _path):
            return ''

    def tokenizer(*_args):
        read.set()
        raise prompt_budget.TokenizerUnavailable('none')    # still delivered, as a reason

    prompt_budget.tokenizer_for = tokenizer
    window = Window()
    token_budget.TokenBudget.snapshot = lambda self: {
        'texts': {}, 'unsent': set(), 'kept': {}, 'after': {}, 'model_dir': None, 'model_name': None}
    window.budget = token_budget.TokenBudget(window)
    window.budget.start_count()
    return window, Threads()


def build_api_account():
    """#134: ui/api_account.py, whose worker waits for the sign-in or signs out."""
    from whisperwriter import credentials
    from whisperwriter.ui import api_account
    credentials.peek = lambda _base_url: (None, None)       # no probe thread of its own
    panel = api_account.ApiAccountPanel()
    panel._start('sign_out', read.set)
    return panel, Threads()


def build_update_check():
    """#134: update_ui.UpdateController, whose worker asks GitHub for a newer version."""
    from whisperwriter import update_ui

    class Updater:
        installed = '0.0.1'

        def check(self):
            read.set()
            return (None,)

    controller = update_ui.UpdateController(nothing, nothing, upd=Updater(), updates_dir=state)
    controller.check(manual=False)
    return controller, Threads()


def build_update_download():
    """The same controller's download, which reports progress and then the end."""
    from whisperwriter import update_ui, updater
    from types import SimpleNamespace

    class Updater:
        installed = '0.0.1'

        def download(self, _update, _folder, progress, cancel):
            read.set()
            progress(1, 2)
            raise updater.UpdateError('the probe downloads nothing')

    controller = update_ui.UpdateController(nothing, nothing, upd=Updater(), updates_dir=state)
    controller.pending = SimpleNamespace(version='0.0.2', size=2, msi={'name': 'x.msi'})
    with contextlib.redirect_stdout(io.StringIO()):
        controller.start_update()
        controller.confirm()
    return controller, Threads()


def build_model_list():
    """#134: update_ui.ModelController, whose worker reads the models release."""
    from types import SimpleNamespace
    from whisperwriter import models, update_ui

    def listing(_client, _cache=None):
        read.set()
        return SimpleNamespace(models=[])

    models.fetch_listing = listing
    controller = update_ui.ModelController(lambda: (object(), ''), nothing, nothing)
    controller.ensure_listing()
    return controller, Threads()


def build_ct2_list():
    """#134: ct2_controller.Ct2ModelController, the same for the CT2 models."""
    from whisperwriter import ct2_controller

    class Client:
        def release_by_tag(self, _tag):
            read.set()
            return {}

    controller = ct2_controller.Ct2ModelController(lambda: (Client(), ''), nothing, nothing)
    controller.ensure_listing()
    return controller, Threads()


def build_audio_export():
    """#134: ui/audio_export_job.py, whose worker runs FFmpeg."""
    from whisperwriter.ui import audio_export_job

    def work(on_progress, _cancelled):
        read.set()
        on_progress(1, 1)
        return []

    return audio_export_job.AudioExportJob(work, low_priority=False).start(), Threads()


def build_evalset_listen():
    """#134: evalset/ui.py, whose worker reads the header of every recording."""
    from whisperwriter.evalset import store, ui

    def queue(_rec_dir):
        read.set()
        return []

    store.listen_queue = queue
    return ui.ListenWindow(state), Threads()


def build_transcript_queue():
    """#134: transcripts/queue.py, whose worker transcribes a file and reports on JobEvents."""
    from types import SimpleNamespace
    from whisperwriter.transcripts import queue

    class Store:
        listChanged = mock.Mock()           # nothing is deleted here

        def load(self, _tid):
            return SimpleNamespace(source_path='x', status='', duration_s=1.0)

        def set_status(self, *_args):
            pass

    def runner(_path, events, **_kwargs):
        read.set()
        events.finished.emit('done', None)

    owner = queue.TranscriptQueue(Store(), ffmpeg='', engine=nothing, unavailable=nothing,
                                  runner=runner, low_priority=lambda: False)
    owner._pending.append(queue._Entry('x'))
    owner._pump()
    return owner, Threads()


def build_recorder_timing():
    """#134: result_thread.ResultThread hands `timingSignal` to the worker that counts a take's
    tokens, which may still count when the app replaces the recorder for the next take."""
    from whisperwriter import result_thread, transcription_timing

    finished = threading.Event()

    def tokens(*_args):
        finished.wait(5)            # the take is over: only the count is still running
        read.set()
        return 1

    transcription_timing.output_tokens = tokens
    if not isinstance(result_thread.ConfigManager, mock.MagicMock):
        # once: building a MagicMock costs more than the race's whole window, and a GUI thread
        # that has just used its CPU share does not preempt the worker
        result_thread.ConfigManager = mock.MagicMock()
    result_thread.transcribe = lambda *_args: 'text'
    result_thread.ResultThread._record_take = lambda self: []

    class Counted:
        def shutdown(self, wait=True):
            transcription_timing.wait()

    counted = Counted()
    recorder = result_thread.ResultThread()
    recorder.start()
    recorder.wait()
    finished.set()
    return recorder, counted


BUILD = {'label_stats': build_label_stats, 'resource_sampler': build_resource_sampler,
         'skill_buttons': build_skill_buttons, 'recorder_timing': build_recorder_timing,
         'token_budget': build_token_budget,
         'api_account': build_api_account, 'update_check': build_update_check,
         'update_download': build_update_download, 'model_list': build_model_list,
         'ct2_list': build_ct2_list, 'audio_export': build_audio_export,
         'evalset_listen': build_evalset_listen,
         'transcript_queue': build_transcript_queue}[site]

state = tempfile.mkdtemp(prefix='wwemit-probe')
os.environ['APPDATA'] = state       # nothing the sites write may land in a real profile
for _ in range(iterations):
    read.clear()
    owner, executor = BUILD()
    read.wait(5)                    # the worker is now on its way to the delivery
    if site == 'recorder_timing':   # nobody deletes a recorder: the app drops it for the next one
        owner = None
    else:
        owner.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    executor.shutdown(wait=True)       # the worker is done before the next round
print(f'survived {iterations}', flush=True)
