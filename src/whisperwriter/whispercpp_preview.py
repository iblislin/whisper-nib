# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview on our whisper.cpp fork's server (#208): which files it needs, and why there is none.

The fork's whisper-server started with `--stream-adapter FILE` (packaging/whisper.cpp/README.md)
serves /stream/* beside /inference, from one loaded model. This module holds what the app has to know
for that and nothing that runs: whispercpp_backend starts the server, whisper_stream_wcpp feeds it.

- `plan()`: from the model in use to the files the server is started with. The adapter belongs to the
  model's round (models.ADAPTER_ASSETS), and with the preview on the precision is a setting of its own
  (model_options.whispercpp.stream_precision; the small file, q8_0 or q6_k, unless the user chose
  f16, `wanted_precision`).
- `StartupLog`: the `whispernib-stream:` lines of the server's start-up. They name the step a server
  that died was in, so that running out of GPU memory, which may crash it, has a reason.
- `State`: whether the preview is possible, with a reason code; `state()` answers for the whole
  configuration, `text()` puts it in words for the Status page.
- `need()`: the same for the settings window (#235), with the one click that would help;
  `need_text()` says it in plain words (ui/preview_needs.py shows both).

A missing preview is never an error: dictation goes on without it.
"""
import re
from collections.abc import Mapping
from typing import NamedTuple, Optional

from whisperwriter import models
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

DEFAULT_PRECISION = 'q8_0'      # of the setting model_options.whispercpp.stream_precision
SMALL = ('q8_0', 'q6_k')        # the files that value stands for, q8_0 first
LANGUAGE = 'zh'                 # what the adapters were trained on (zh-TW speech)
MIN_API = 3                     # WHISPER_STREAM_API_VERSION: adapters arrived with 3

# Why there is no preview. Of the configuration:
OFF = 'off'                                 # the setting is off
LABEL_OFF = 'label_off'                     # the status window, beside which it is drawn, is off
API_MODE = 'api_mode'                       # an API transcribes
OTHER_BACKEND = 'other_backend'             # the local engine is not whisper.cpp
OTHER_LANGUAGE = 'other_language'           # the dictation language is set to one that is not LANGUAGE
NO_MODEL = 'no_model'
NO_ADAPTER_FOR_MODEL = 'no_adapter_for_model'   # no adapter was made for this model
MODEL_FILE_MISSING = 'model_file_missing'   # the round's file in the chosen precision (State.file)
ADAPTER_MISSING = 'adapter_missing'         # the adapter's file (State.file)
ADAPTER_OLD = 'adapter_old'                 # only an adapter from before this precision (State.file)
NO_GPU = 'no_gpu'
NOT_LOADED = 'not_loaded'                   # every file is there; the engine was started without
# Of a server that was started with the adapter:
SERVER_UNSUPPORTED = 'server_unsupported'   # a stock or older whisper-server
ADAPTER_REFUSED = 'adapter_refused'
OUT_OF_MEMORY = 'out_of_memory'
CRASHED = 'crashed'                         # the process died in State.step
TIMED_OUT = 'timed_out'
FAILED = 'failed'
DIED_IN_USE = 'died_in_use'                 # it was ready, and the process died later
# Another model file may help against these, so f16 and q6_k are followed by q8_0.
MEMORY_REASONS = frozenset({OUT_OF_MEMORY, CRASHED, TIMED_OUT, FAILED})
# Everything was there and the server failed: an error, not something that is missing (#235).
TRIED_AND_FAILED = MEMORY_REASONS | {ADAPTER_REFUSED, DIED_IN_USE}
# No file can change these: the model the user selected is used, as without a preview.
NEVER_POSSIBLE = frozenset({NO_GPU, SERVER_UNSUPPORTED})
# No live Whisper preview at all, not the PyTorch one (whisper_stream.py) either: after a crash it
# would take GPU memory again.
NO_PREVIEW_AT_ALL = frozenset({OTHER_LANGUAGE, DIED_IN_USE})

ERR_MEMORY, ERR_ADAPTER = -4, -7            # enum whisper_stream_status
NO_ANSWER = 'no_answer'                     # 'status' of WhisperCppServer.stream_info: none in time


class State(NamedTuple):
    """Whether the preview is possible. `ready` with `earlier` set: it runs, but as q8_0, because
    what was asked for (`earlier.precision`) failed or lacks its file, for `earlier.reason`."""
    ready: bool
    reason: Optional[str] = None
    precision: Optional[str] = None     # of the model the stream runs on, or was tried with
    step: Optional[str] = None          # the server's start-up step that failed
    code: Optional[int] = None          # enum whisper_stream_status, when the server gave one
    file: Optional[str] = None          # the name of the file that is missing
    earlier: Optional[tuple] = None     # the State of the attempt before this one


def leaves_it_to_pytorch(state):
    """Whether the PyTorch preview (whisper_stream.py) may do the work, for a State of state()."""
    return not state.ready and state.reason not in NO_PREVIEW_AT_ALL


def fixed_language(language):
    """The dictation language when the user set one; None when it is detected per recording."""
    return None if language in (None, '', 'auto') else language


# -- the files -------------------------------------------------------------------------------------

class Plan(NamedTuple):
    model: str                          # the model file to start the server with
    adapter: Optional[str] = None       # None: no preview, for `reason`
    fallback: Optional[str] = None      # the small file to go on with when the stream fails
    reason: Optional[str] = None
    file: Optional[str] = None          # the name of the file that is missing
    earlier: Optional[tuple] = None     # the State of what was asked for, when q8_0 stands in


def wanted_precision(selected, setting=DEFAULT_PRECISION, environ=None):
    """The precision the preview runs in for the model file `selected` with the setting `setting`.
    'f16' is f16. 'q8_0' (the default) means "the small file" (#308): the selected one when it is
    q8_0 or q6_k; else q8_0, or q6_k when only that file of the round is on the disk."""
    if setting == 'f16':
        return 'f16'
    asset = models.asset_of(selected)
    if asset is None or asset.variant in SMALL:
        return asset.variant if asset is not None else 'q8_0'
    specs = {a.variant: a for a in models.assets_of(asset.round)}
    there = [v for v in SMALL
             if v in specs and models.find_model(specs[v], near=selected, environ=environ)]
    return there[0] if there else 'q8_0'


def plan(selected, precision=DEFAULT_PRECISION, use_gpu=True, environ=None, language=None):
    """The Plan for the model file `selected` (what models.resolve_model gave) with the preview on.
    Without a preview the plan is `selected` itself, untouched. `language` is the dictation
    language; with automatic detection the preview assumes LANGUAGE.

    With the setting at its default the small file runs: a selected q6_k as itself
    (`wanted_precision`). When only the preview file that predates q6_k is here, q8_0 stands in if
    its file is here too; else there is no preview, and the selected file runs."""
    if fixed_language(language) not in (None, LANGUAGE):
        return Plan(selected, reason=OTHER_LANGUAGE)
    if not use_gpu:
        return Plan(selected, reason=NO_GPU)
    asset = models.asset_of(selected)
    adapter = models.adapter_asset(asset.round) if asset is not None else None
    if adapter is None:
        return Plan(selected, reason=NO_ADAPTER_FOR_MODEL)
    specs = {a.variant: a for a in models.assets_of(asset.round)}

    def file_of(variant):
        if asset.variant == variant:
            return selected
        return models.find_model(specs[variant], near=selected, environ=environ)

    precision = wanted_precision(selected, precision, environ)
    model = file_of(precision)
    if model is None:
        return Plan(selected, reason=MODEL_FILE_MISSING, file=specs[precision].file)
    path = models.find_adapter(adapter, environ, variant=precision)
    if path is not None:
        fallback = file_of('q8_0') if precision != 'q8_0' else None
        # f16 is followed by q6_k where there is no q8_0 and this adapter lists q6_k
        if (fallback is None and precision == 'f16' and 'q6_k' in specs
                and path == models.find_adapter(adapter, environ, variant='q6_k')):
            fallback = file_of('q6_k')
        return Plan(model, path, fallback)
    reason = ADAPTER_OLD if models.find_adapter(adapter, environ) else ADAPTER_MISSING
    if precision == 'q6_k':
        q8, older = file_of('q8_0'), models.find_adapter(adapter, environ, variant='q8_0')
        if q8 is not None and older is not None:
            return Plan(q8, older, earlier=State(False, reason, precision, file=adapter.file))
    return Plan(selected, reason=reason, file=adapter.file)


def wants_newer_adapter(adapter, selected, setting, preview_on, environ=None):
    """Whether what the user runs needs the current file of `adapter` while only an older one is
    here (#308): the preview on and q6_k the file it would run in (`wanted_precision`). The model
    list then offers the download; for everybody else the older file is good."""
    asset = models.asset_of(selected) if preview_on else None
    if (asset is None or asset.round != adapter.round
            or wanted_precision(selected, setting, environ) != 'q6_k'):
        return False
    return (models.find_adapter(adapter, environ, variant='q6_k') is None
            and models.find_adapter(adapter, environ) is not None)


def precision_of(path):
    """'q8_0' / 'f16' / 'q6_k' of a catalogue model file, else None."""
    asset = models.asset_of(path)
    return asset.variant if asset is not None else None


# -- the server's start-up ---------------------------------------------------------------------------

_LINE = re.compile(r'^whispernib-stream: (?:(allocating|allocated) (\w+)|(ready)|failed (-?\d+) (\w+):)')
_UNKNOWN_FLAG = re.compile(r'unknown argument: --stream-adapter')


class StartupLog:
    """What a server started with --stream-adapter said about its stream; fed one line at a time.

    Attributes:
        step (str | None): the step being allocated; None before the first and between two.
        done (list[str]): the steps that were allocated.
        ready (bool): the server's last word was that the preview is ready.
        failed (tuple[int, str] | None): (code, step) of the server's own failure line.
        unsupported (bool): the server does not know the flag (it then exits, with status 0).
    """

    def __init__(self):
        self.step = None
        self.done = []
        self.ready = False
        self.failed = None
        self.unsupported = False

    def feed(self, line):
        if _UNKNOWN_FLAG.search(line):
            self.unsupported = True
            return
        m = _LINE.match(line)
        if m is None:
            return
        what, step, ready, code, failed_step = m.groups()
        if what == 'allocating':
            self.step = step
        elif what == 'allocated':
            self.step = None
            self.done.append(step)
        elif ready:
            self.step = None
            self.ready = True
        else:
            self.failed = (int(code), failed_step)


def _reported(code, step):
    reason = {ERR_ADAPTER: ADAPTER_REFUSED, ERR_MEMORY: OUT_OF_MEMORY}.get(code, FAILED)
    return State(False, reason, step=step, code=code)


def state_of_death(log, timed_out=False):
    """The State for a server that ended (or was stopped, `timed_out`) before it was ready."""
    if log.unsupported:
        return State(False, SERVER_UNSUPPORTED)
    if log.failed is not None:
        return _reported(*log.failed)
    return State(False, TIMED_OUT if timed_out else CRASHED, step=log.step)


def state_of_info(info, log=None):
    """The State for the answer of GET /stream/info (WhisperCppServer.stream_info).

    `log`: the StartupLog of a server that is running. It decides when no answer came in time, as on a
    slow computer: the server writes how its stream ended ("ready", or the failure) before it opens
    its port, so the word is there already and nobody has to wait or to ask again."""
    status, api = info.get('status'), info.get('api')
    if status == NO_ANSWER:
        if log is not None and log.failed is not None:
            return _reported(*log.failed)
        return State(True) if log is not None and log.ready else State(False, FAILED)
    if status == 'ready' and isinstance(api, int) and api >= MIN_API:
        return State(True)
    if status == 'failed':
        return _reported(info.get('code'), info.get('step'))
    return State(False, SERVER_UNSUPPORTED)


def serves_preview(info):
    """Whether a server started WITHOUT an adapter could make the preview with one, from the same
    answer: our fork says 'off' and its API version, a stock server has no such route. None when
    the server could not be asked."""
    status, api = info.get('status'), info.get('api')
    if status in (NO_ANSWER, 'failed'):
        return None
    return status == 'off' and isinstance(api, int) and api >= MIN_API


# -- for the interface -------------------------------------------------------------------------------

class EngineFacts(NamedTuple):
    """What state() and need() read of a WhisperCppBackend, so that a worker thread can be given
    them instead of the engine. The names are the engine's own."""
    opts: Mapping
    preview: Optional[State] = None
    vendor: Optional[str] = None
    serves_preview: Optional[bool] = None


def engine_facts(engine):
    """The EngineFacts of the running engine, or None when it is not whisper.cpp's (or none)."""
    opts = getattr(engine, 'opts', None)
    if not isinstance(opts, Mapping):
        return None
    return EngineFacts(dict(opts), getattr(engine, 'preview', None), getattr(engine, 'vendor', None),
                       getattr(engine, 'serves_preview', None))


def _choice(options, environ):
    """(selected model file or None, precision, whether on the GPU) of a model_options section."""
    section = options.get('whispercpp') or {}
    return (models.resolve_model(section.get('model_path'), environ).path,
            section.get('stream_precision') or DEFAULT_PRECISION, section.get('device') != 'cpu')


def _never_with(engine):
    """The State that no file can change, learnt from the running engine: it computes on the CPU
    although the GPU was asked for, or its server is no build of ours. Else None."""
    preview = engine.preview
    if preview is not None and preview.reason in NEVER_POSSIBLE:
        return State(False, preview.reason)
    if engine.vendor == 'cpu' and engine.opts.get('use_gpu'):
        return State(False, NO_GPU)
    if engine.serves_preview is False:
        return State(False, SERVER_UNSUPPORTED)
    return None


def state(model_options, preview_on, engine=None, environ=None, edited=False):
    """The State of the preview for a configuration (its model_options section) and the running
    engine. A few stat calls when the engine was not started for a preview.

    `edited`: the section is what the settings window shows, perhaps not applied yet, so the engine
    speaks only for the model, precision and device it was started with."""
    options = model_options or {}
    if not preview_on:
        return State(False, OFF)
    if options.get('use_api'):
        return State(False, API_MODE)
    if (options.get('local') or {}).get('backend') != 'whispercpp':
        return State(False, OTHER_BACKEND)
    language = (options.get('common') or {}).get('language')
    if fixed_language(language) not in (None, LANGUAGE):
        return State(False, OTHER_LANGUAGE)     # also while an engine with the adapter still runs
    facts = engine_facts(engine)
    asked = facts is not None and bool(facts.opts.get('stream_adapter'))
    if asked and not edited:
        return facts.preview or State(False, NOT_LOADED)
    selected, precision, use_gpu = _choice(options, environ)
    if asked and (selected, use_gpu) == (facts.opts.get('selected_model'),
                                         bool(facts.opts.get('use_gpu'))):
        runs = wanted_precision(selected, precision, environ)
        started = precision_of(facts.opts.get('model_path'))
        # q8_0 standing in for a q6_k that lacks its preview file is that engine's choice too
        if started == runs or (runs == 'q6_k' and started == 'q8_0'
                               and facts.opts.get('stream_earlier')):
            return facts.preview or State(False, NOT_LOADED)
    if facts is not None and use_gpu:
        never = _never_with(facts)
        if never is not None:
            return never
    if selected is None:
        return State(False, NO_MODEL)
    got = plan(selected, precision, use_gpu, environ)
    return State(False, got.reason or NOT_LOADED, file=got.file)


_NEEDS_FILE = (ADAPTER_MISSING, ADAPTER_OLD)    # reasons that downloading the adapter ends


# What the settings window offers to click (Fix.kind).
FIX_DOWNLOAD = 'download'           # the file of the catalogue with the key Fix.key
FIX_USE = 'use'                     # select the model Fix.key, which is on this computer at Fix.path
FIX_LABEL = 'label'                 # switch the status window on


class Fix(NamedTuple):
    kind: str
    key: Optional[str] = None       # a models.asset_by_key key
    path: Optional[str] = None


class Need(NamedTuple):
    """What the setting's message says (#235): the State, the one click that helps (None: only
    words can), and the round of the model in use, for the words."""
    state: State
    fix: Optional[Fix] = None
    round: Optional[str] = None


def need(model_options, preview_on, label_on=True, engine=None, environ=None):
    """THE answer to "the preview is on: can it run, why not, and what would help" for the settings
    window: the Need for the values the window shows. `label_on`: the status window, beside which
    the preview is drawn. Both previews count: where the PyTorch one (whisper_stream.py) does the
    work nothing is missing. Reads the disk: for a worker thread."""
    from whisperwriter import whisper_stream
    options = model_options or {}
    if not preview_on:
        return Need(State(False, OFF))
    if not label_on:
        return Need(State(False, LABEL_OFF), Fix(FIX_LABEL))
    got = state(options, True, engine, environ, edited=True)
    if leaves_it_to_pytorch(got) and whisper_stream.available(environ):
        return Need(State(True))
    selected, precision, _gpu = _choice(options, environ)
    asset = models.asset_of(selected)
    fix = None
    stood_in = got.ready and got.earlier is not None and got.earlier.reason in _NEEDS_FILE
    precision = wanted_precision(selected, precision, environ)
    if (got.reason in _NEEDS_FILE or got.reason == ADAPTER_REFUSED or stood_in) and asset is not None:
        fix = Fix(FIX_DOWNLOAD, models.adapter_asset(asset.round).key)
    elif got.reason == MODEL_FILE_MISSING:
        fix = Fix(FIX_DOWNLOAD, next(a.key for a in models.assets_of(asset.round)
                                     if a.variant == precision))
    elif got.reason in (NO_MODEL, NO_ADAPTER_FOR_MODEL):
        newest = models.ADAPTER_ASSETS[0].round
        wanted = next(a for a in models.assets_of(newest) if a.variant == precision)
        path = models.find_model(wanted, near=selected, environ=environ)
        fix = Fix(FIX_USE, wanted.key, path) if path else Fix(FIX_DOWNLOAD, wanted.key)
    return Need(got, fix, asset.round if asset is not None else None)


STEPS = {
    'model': QT_TRANSLATE_NOOP('whispercpp_preview', 'loading the model'),
    'inference': QT_TRANSLATE_NOOP('whispercpp_preview', 'reserving memory for transcription'),
    'adapter': QT_TRANSLATE_NOOP('whispercpp_preview', 'loading the preview file'),
    'stream': QT_TRANSLATE_NOOP('whispercpp_preview', 'reserving memory for the preview'),
    'buffers': QT_TRANSLATE_NOOP('whispercpp_preview', 'reserving memory for the preview'),
    'warmup': QT_TRANSLATE_NOOP('whispercpp_preview', 'testing the preview'),
}
UNKNOWN_STEP = QT_TRANSLATE_NOOP('whispercpp_preview', 'starting')

REASONS = {
    NO_ADAPTER_FOR_MODEL: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'the selected model has no preview file'),
    MODEL_FILE_MISSING: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'it needs the model file {file}, which is not on this computer'),
    ADAPTER_MISSING: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'it needs the preview file {file}, which is not on this computer'),
    ADAPTER_OLD: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'the preview file on this computer was made before the q6_k model; q6_k needs {file}'),
    OTHER_LANGUAGE: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'it only works for Chinese, and the language is set to another one'),
    NO_GPU: QT_TRANSLATE_NOOP('whispercpp_preview', 'whisper-server is not using a GPU'),
    SERVER_UNSUPPORTED: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'this whisper-server is a version without the preview'),
    ADAPTER_REFUSED: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'the preview file cannot be used with this model'),
    OUT_OF_MEMORY: QT_TRANSLATE_NOOP('whispercpp_preview', 'there was not enough GPU memory'),
    CRASHED: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'whisper-server stopped unexpectedly ({step}), probably for lack of GPU memory'),
    DIED_IN_USE: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'whisper-server stopped unexpectedly while the preview was loaded, so it was started again '
        'without it'),
    TIMED_OUT: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'whisper-server took too long to start ({step})'),
    FAILED: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'whisper-server reported an error ({step}, code {code})'),
}


def reason_text(state):
    """The reason of a State in the interface language; '' for one that is no problem of the
    preview (off, another engine, no model, not loaded yet)."""
    source = REASONS.get(state.reason)
    if source is None:
        return ''
    return translate('whispercpp_preview', source).format(
        file=state.file, code=state.code,
        step=translate('whispercpp_preview', STEPS.get(state.step, UNKNOWN_STEP)))


def text(state):
    """The sentence for the Status page, or '' when there is nothing to say."""
    if state.ready:
        if state.earlier is None:
            return ''
        return translate(
            'whispercpp_preview',
            'The live preview uses the {used} model instead of {precision}: {reason}.').format(
                used=state.precision, precision=state.earlier.precision,
                reason=reason_text(state.earlier))
    reason = reason_text(state)
    if not reason:
        return ''
    return translate(
        'whispercpp_preview',
        'No live preview: {reason}. Dictation works as usual.').format(reason=reason)


# The settings window's message: what is missing and what to do about it, for somebody who never
# asked for the preview (it is on by default). A reason that is not here is one of a server that
# tried, and reads as on the Status page.
NEEDS = {
    LABEL_OFF: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The text is shown beside the recording label, and "Show status window" is off.'),
    API_MODE: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'With an API there is no live preview: the server would have to send text back while you '
        'are still speaking, and the servers this program works with cannot do that yet. A local '
        'model can.'),
    OTHER_BACKEND: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The live preview needs the engine whispercpp: choose it on the Model page, under Backend.'),
    OTHER_LANGUAGE: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The live preview only works for Chinese, and Language on the Model page is set to '
        'another one.'),
    NO_MODEL: QT_TRANSLATE_NOOP(
        'whispercpp_preview', 'There is no speech model on this computer yet.'),
    NO_ADAPTER_FOR_MODEL: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The live preview was not made for the selected model. It works with {newest}.'),
    MODEL_FILE_MISSING: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'With the live preview, {round} runs in the precision {precision}, and that file is not on '
        'this computer.'),
    ADAPTER_MISSING: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The live preview needs one more file for the model {round}. It is not on this computer '
        'yet.'),
    ADAPTER_OLD: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The preview file on this computer was made before the q6_k model. For the live preview '
        'with q6_k, download the new one.'),
    NO_GPU: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'The live preview needs a graphics card. whisper-server is computing on the processor, '
        'which is too slow for it.'),
    SERVER_UNSUPPORTED: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'This whisper-server was built without the live preview. WhisperNib\'s own build has it: '
        'the Windows installer and the AppImage bring it along; when you run from source, build it '
        'with tools/build-whispercpp-fork.sh.'),
    ADAPTER_REFUSED: QT_TRANSLATE_NOOP(
        'whispercpp_preview',
        'whisper-server does not accept the preview file of {round}. It may be damaged: download '
        'it again.'),
}
WORKS_ANYWAY = QT_TRANSLATE_NOOP('whispercpp_preview', 'Dictation works as usual.')
# The preview runs, on q8_0 in place of a selected q6_k: the one case with a message while it runs.
ON_Q8 = QT_TRANSLATE_NOOP(
    'whispercpp_preview',
    'The live preview runs on the q8_0 model: the preview file on this computer was made before '
    'the q6_k model. To run q6_k, download the new one.')


def need_text(needed):
    """The text of the settings window's message for a Need; '' when it has nothing to say: the
    preview is off, it runs, or it will once the engine is loaded."""
    got = needed.state
    if got.ready and needed.fix is not None:
        return translate('whispercpp_preview', ON_Q8)
    source = NEEDS.get(got.reason) if not got.ready else None
    if source is None:
        return '' if got.ready else text(got)
    asset = models.asset_by_key(needed.fix.key) if needed.fix is not None else None
    said = translate('whispercpp_preview', source).format(
        round=needed.round, newest=models.ADAPTER_ASSETS[0].round,
        precision=asset.variant if asset is not None else '')
    if got.reason == NO_MODEL:          # then dictation does not work either
        return said
    return translate('whispercpp_preview', '{text} {more}').format(
        text=said, more=translate('whispercpp_preview', WORKS_ANYWAY))
