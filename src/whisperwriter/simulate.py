# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Dev-only switch that makes the next failure of one kind happen on purpose (0.3.0 #69), so every
path of the error handling can be shown and tested without touching the real GPU, the network or
the clipboard.

    WhisperNib --simulate-error cuda-oom|cuda-device|model-load|paste|network|dead-mic|target-gone|font|export|skill|skill-remove|screen-locked|own-window
    WHISPERNIB_SIMULATE_ERROR=paste,network        (the environment form; comma-separated)

An armed kind fires ONCE, at the one place of the program that kind belongs to (the sites call
`fire()`):

- `cuda-oom`, `cuda-device`: a take of the local engine (transcription.transcribe_local), with the
  words of a CUDA runtime, so that the way a graphics card's failure is told can be seen;
- `model-load`: the next build of the local engine (transcription._start_whispercpp_server);
- `paste`: the next typing / pasting of a non-empty text (input_simulation);
- `network`: the next take, where the engine is chosen (transcription.transcribe), in either mode:
  a local engine has no connection to lose, but the path can then be shown without a server;
- `dead-mic` (#76): the next recording opens a stream that never calls back (`DeadInputStream`)
  instead of the real one, like a device that opens and delivers nothing. It raises nothing
  here: the recorders' no-audio watchdog (result_thread.py) is what then reports the error.
  The sites call `take()`, not `fire()`.
- `target-gone` (#75): the next paste of a continuous session finds its start window closed
  (`InputSimulator.paste_into`): the text goes to the clipboard, the correction window opens and
  the failure is reported, without closing a real window. Also a `take()` site.
- `font`: the next start-up (ui/theme.latin_family) cannot load the bundled Latin font
  and falls back to the platform font. A `take()` site, but the font is loaded once per run, so
  from the 診斷 menu it only takes effect at the next start of the program.
- `export` (#67): the next write of a file the user asked to save (the server setup skill's zip,
  skill_export.write_zip, through ui/setting_actions.py) fails as a full disk does.
- `skill` (#126): the next read of the server setup skill's files (skill_export.skill_contents,
  shared by the zip and 「安裝到 Claude Code」) fails as a SKILL.md without its front matter does,
  which is not a disk problem and is told differently.
- `skill-remove` (#128): the next removal of the skill from Claude Code (skill_install.remove,
  from the trash button in Settings > API) fails as a folder that a program holds open does, and
  the folder stays as it was.
- `screen-locked` (#142), `own-window` (#141): the next typing or paste finds the screen locked, or
  a window of the program itself in front (`input_simulation.blocked_reason`): no key is sent, the
  text goes to the clipboard and the failure is reported. `take()` sites.
- `model-delete` (#232): the next deletion of a downloaded model (model_delete.delete) fails as a
  file another program holds open does on Windows, and nothing is removed.
- `clipboard-not-kept` (#257): the next paste through the clipboard says that the old content could not
  be kept. A `take()` site; the content does come back.
- `another-window`: Windows only, the next paste through the clipboard behaves as if it had waited for the
  clipboard and another window were in front since (`WindowsRoute._back_to_the_target`): no key is sent, the
  text stays on the clipboard and the failure is reported. A `take()` site; elsewhere nothing takes it.
- `transcript-delete` (#354): the next deletion of a transcript (TranscriptStore.delete) fails as a
  folder that a program holds open does, and the transcript stays as it was.
- `transcript-save` (#351): the next write of a transcript (TranscriptStore._write) fails as a full disk
  does. The user is told when the second write in a row fails, so this kind is spent twice: armed once, it
  fires at two writes.
- `record-delete` (#354): the same for a dictation (record_delete.delete_record).
- `copy-delete` (#369): the same for the kept copies of transcripts (TranscriptStore.delete_copies).
- `label-save` (#373): the next label of a dictation (correction_panel.write_labels) fails as a full disk
  does; its row in the list is marked, and the text stays there. Or the next mark of the right-click menu
  (write_mark); its row is as before.

What is raised carries the real messages of the incident of 2026-12-11 (`CUDA failed with error
out of memory`, `parallel_for failed: cudaErrorInvalidDevice: invalid device ordinal`) but its
class is called `SimulatedError` and has `simulated = True`, so a traceback in the log says what
it is. The classifier (error_log.classify) must not care: it reads the message like any other.

Giving the flag (or `--dev`, or WHISPERNIB_DEV=1) is "dev mode": the 診斷 page then shows the
menu that arms a kind from the window (`ui/recent_errors.py`). Without any of them nothing here
runs: `fire()` finds nothing armed and returns. No settings key, no window.

A second, unrelated preview switch lives here too (#82): `--simulate-date YYYY-MM-DD` (or
`WHISPERNIB_SIMULATE_DATE=YYYY-MM-DD`) makes `seasonal.today()` return that day, so the
maintainer can see the Dec 20-30 Christmas icons of the REC label without changing the system
date. It arms no error and does not turn on dev mode; without it nothing changes.

Nothing here imports Qt, so main.py may read the command line before the heavy imports.
"""
import datetime
import os
import sys
import threading

KINDS = ('cuda-oom', 'cuda-device', 'model-load', 'paste', 'network', 'dead-mic', 'target-gone',
         'font', 'export', 'skill', 'skill-remove', 'screen-locked', 'own-window', 'model-delete',
         'clipboard-not-kept', 'another-window', 'transcript-delete', 'record-delete',
         'transcript-save', 'copy-delete', 'label-save')
FLAG = '--simulate-error'
DEV_FLAG = '--dev'
ENV_VAR = 'WHISPERNIB_SIMULATE_ERROR'
DEV_ENV_VAR = 'WHISPERNIB_DEV'
DATE_FLAG = '--simulate-date'
DATE_ENV_VAR = 'WHISPERNIB_SIMULATE_DATE'

# kind -> (the base class the real failure has, the message the real failure has)
_SHAPES = {
    'cuda-oom': (RuntimeError, 'CUDA failed with error out of memory'),
    'cuda-device': (RuntimeError,
                    'parallel_for failed: cudaErrorInvalidDevice: invalid device ordinal'),
    'model-load': (RuntimeError, 'Unable to open file \'model.bin\' in model (simulated)'),
    'paste': (OSError, 'the paste target did not accept the text (simulated)'),
    'network': (ConnectionError, 'Connection error. (simulated)'),
    'font': (RuntimeError, 'Qt could not load font FQTLatin-Regular.ttf (simulated)'),
    'export': (OSError, 'No space left on device (simulated)'),
    'skill': (ValueError, 'SKILL.md has no front matter (simulated)'),
    'skill-remove': (PermissionError, 'Access is denied: the skill folder is in use (simulated)'),
    'model-delete': (PermissionError, 'Access is denied: the model file is in use (simulated)'),
    'transcript-delete': (PermissionError,
                          'Access is denied: the transcript folder is in use (simulated)'),
    'record-delete': (PermissionError, 'Access is denied: the recording is in use (simulated)'),
    'transcript-save': (OSError, 'No space left on device (simulated)'),
    'copy-delete': (PermissionError, 'Access is denied: the copy is in use (simulated)'),
    'label-save': (OSError, 'No space left on device (simulated)'),
}

_armed = []
_lock = threading.Lock()
_date = []      # [the simulated "today"], or empty


def _split(raw):
    return [part.strip() for part in (raw or '').split(',') if part.strip()]


def _check(kinds):
    for kind in kinds:
        if kind not in KINDS:
            raise ValueError(f'unknown error kind {kind!r}: use {"|".join(KINDS)}')
    return kinds


def parse(argv=None, environ=None):
    """The kinds the command line (`--simulate-error KIND` / `--simulate-error=KIND`, comma-
    separated) and the environment ask for, in that order; ValueError for an unknown one."""
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    kinds = []
    for index, item in enumerate(argv):
        if item == FLAG:
            kinds += _split(argv[index + 1] if index + 1 < len(argv) else '')
        elif item.startswith(FLAG + '='):
            kinds += _split(item[len(FLAG) + 1:])
    kinds += _split(environ.get(ENV_VAR))
    return _check(kinds)


def dev_mode(argv=None, environ=None):
    """Whether the dev-only parts show (the 診斷 page's menu): `--simulate-error`, `--dev`, or
    WHISPERNIB_DEV=1 / WHISPERNIB_SIMULATE_ERROR in the environment."""
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    if any(item in (FLAG, DEV_FLAG) or item.startswith(FLAG + '=') for item in argv):
        return True
    return environ.get(DEV_ENV_VAR) == '1' or bool(_split(environ.get(ENV_VAR)))


def install_from_command_line(argv=None, environ=None):
    """Arm what the command line / environment ask for; returns the kinds armed."""
    kinds = parse(argv, environ)
    install_date_from_command_line(argv, environ)
    for kind in kinds:
        arm(kind)
    return kinds


def parse_date(argv=None, environ=None):
    """The day `--simulate-date YYYY-MM-DD` / `--simulate-date=YYYY-MM-DD` (the command line
    first) or WHISPERNIB_SIMULATE_DATE asks for, a `datetime.date`; None when neither is given.
    ValueError for a missing or malformed date."""
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    raw = None
    for index, item in enumerate(argv):
        if item == DATE_FLAG:
            raw = argv[index + 1] if index + 1 < len(argv) else ''
        elif item.startswith(DATE_FLAG + '='):
            raw = item[len(DATE_FLAG) + 1:]
        if raw is not None:
            break
    if raw is None:
        raw = environ.get(DATE_ENV_VAR)
    if raw is None:
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except ValueError:
        raise ValueError(f'{DATE_FLAG} wants a date like 2026-12-24, not {raw!r}') from None


def install_date_from_command_line(argv=None, environ=None):
    """Make `simulated_date()` return what the command line / environment ask for (None: the
    real date again); returns it."""
    day = parse_date(argv, environ)
    with _lock:
        del _date[:]
        if day is not None:
            _date.append(day)
    return day


def simulated_date():
    """The day to pretend it is, or None, which is every run without the switch."""
    with _lock:
        return _date[0] if _date else None


def arm(kind):
    """Make the next `fire()` at `kind`'s site raise."""
    _check([kind])
    with _lock:
        _armed.append(kind)


def disarm():
    """Forget everything armed."""
    with _lock:
        del _armed[:]


def armed():
    """The kinds waiting to fire, in the order they were armed."""
    with _lock:
        return list(_armed)


def take(kind):
    """For a kind that changes what a site does instead of raising (`dead-mic`, `target-gone`): True, and the
    kind is spent, when it is armed; False otherwise, which is every run without the switch."""
    if not _armed:
        return False
    with _lock:
        if kind in _armed:
            _armed.remove(kind)
            return True
    return False


class DeadInputStream:
    """`sounddevice.InputStream` for the `dead-mic` kind: opens, and the callback is never
    called, as with a device that is present and silent (issue #76: a game controller's headset
    jack that became the default input). Takes the real stream's keyword arguments."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def exception_for(kind):
    """The exception `kind` stands for: the real message, the real base class, and a class name
    (`SimulatedError`) and a `simulated` attribute that say it is not real."""
    base, message = _SHAPES[_check([kind])[0]]
    error_class = type('SimulatedError', (base,), {'simulated': True})
    return error_class(message)


def fire(*kinds):
    """At a site: raise the first armed kind among `kinds` (and spend it); return when none of
    them is armed, which is every run without the switch."""
    if not _armed:
        return
    with _lock:
        for kind in kinds:
            if kind in _armed:
                _armed.remove(kind)
                break
        else:
            return
    raise exception_for(kind)
