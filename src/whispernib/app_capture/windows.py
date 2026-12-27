# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sound of one program on Windows (#376): `WindowsCapture` is the `transcripts.live_session.Capture` that
starts app-audio-helper.exe (tools/app-audio; its README.md is the interface) and listens to it.

One process for each recording, and one for the list of programs while somebody looks at it. Their stdin stays
open: closing it is how they are told to stop. They are in the program's job object (win_job), so none is left
when the program dies. A recording has three threads; none of them holds a QObject:

    words   stderr, one JSON object a line. It hands on `started`, and keeps the last error for the end.
    sound   stdout, in blocks of BLOCK_S. The two pipes have no common order, so it waits for `started`
            before it hands on the first block, and tells the end only when the last byte has been handed over.
    watch   the helper always sends, silence too. When nothing comes for QUIET_S it hangs, and is ended.

What a program plays is recorded, or nothing is: there is no way from here to a microphone. Names of programs
and the helper's `message` (words of Windows, in its language) go into no log and no exception.
"""
import json
import os
import subprocess
import threading
import time

from whispernib import pdeathsig, win_job
from whispernib.app_capture import helper_path
from whispernib.transcripts.live_session import (
    ASKED_TO_END, STOP_BLOCKED, STOP_CAPTURE, STOP_SERVICE, STOP_UNSUPPORTED, AudioFormat, AudioSource,
    CaptureEvents, CaptureUnavailable)

BLOCK_S = 0.1
BYTES_PER_S = 48000 * 2 * 2     # what the helper gives; `started` says it, and the session checks it
QUIET_S = 5.0                   # so long without sound or silence: the helper hangs
LOOK_S = 1.0                    # how often the watch looks
STOP_S = 0.5                    # stdin is closed; the helper looks every 0.1 s
PROBE_S = 20.0                  # its own limit for an answer of Windows is 8 s; the start may take a while
LIST_S = 3.0                    # a line comes every second; without one for so long the list is not known
AGAIN_S = 10.0                  # after a failure the list is asked for again, for example after the service came

# Exit codes and codes of errors (tools/app-audio/README.md)
TARGET_EXITED = 10
GONE = frozenset({'no_such_process', 'another_process'})    # the program ended between the list and the start
SERVICE_NOT_RUNNING = 0x88890010                            # AUDCLNT_E_SERVICE_NOT_RUNNING

# All windows and tabs of these are one program. Names of files, in lower case.
BROWSERS = frozenset({
    'chrome.exe', 'msedge.exe', 'firefox.exe', 'brave.exe', 'opera.exe', 'vivaldi.exe', 'chromium.exe', 'arc.exe',
    'librewolf.exe', 'waterfox.exe', 'zen.exe', 'floorp.exe', 'duckduckgo.exe'})


def _start(command, **pipes):
    """The process, and whether it is in the job object. CaptureUnavailable when Windows does not start it:
    the file is gone, or a virus scanner or a policy says no."""
    try:
        process = pdeathsig.spawn(subprocess.Popen, command, stdin=subprocess.PIPE,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **pipes)
    except OSError as e:
        print(f'recording: the helper does not start: {type(e).__name__} {getattr(e, "winerror", None) or e.errno}')
        raise CaptureUnavailable(STOP_BLOCKED) from None
    try:
        return process, bool(win_job.bind_to_app(process))
    except OSError as e:
        print(f'recording: the helper is not tied to the program: {type(e).__name__}')   # only a crash matters
        return process, False


def _close_stdin(process):
    try:
        process.stdin.close()
    except OSError:                     # it has ended already
        pass


def _end(process):
    """Ask the process to stop, and end it when it does not."""
    _close_stdin(process)
    try:
        process.wait(STOP_S)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(STOP_S)
        except subprocess.TimeoutExpired:       # inside a call of a driver; it goes when that returns
            print('recording: the helper could not be ended')


def ask(option, command=None):
    """What the helper prints for --version or --probe. CaptureUnavailable when it cannot be asked."""
    process, _in_job = _start([*(command or [helper_path()]), option],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _none = process.communicate(timeout=PROBE_S)
    except subprocess.TimeoutExpired:
        raise CaptureUnavailable(STOP_CAPTURE) from None
    finally:
        if process.poll() is None:
            process.kill()
            try:
                process.communicate(timeout=STOP_S)
            except subprocess.TimeoutExpired:       # not gone yet, or somebody else holds its pipe
                print('recording: the helper could not be ended')
    return out.decode('utf-8', 'replace').strip()


def probe(command=None):
    """The answer of --probe as a dict: `supported`, and `hint` when only the audio service is missing."""
    answer = _json(ask('--probe', command))
    if answer is None:
        raise CaptureUnavailable(STOP_CAPTURE)
    return answer


def _json(line):
    """The object of a line, None when it is not one."""
    try:
        found = json.loads(line)
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _source(program):
    return AudioSource((program['pid'], program.get('started')), program['name'], bool(program['active']),
                       str(program.get('exe', '')).lower() in BROWSERS)


class _Recording:
    """One helper that records, and its three threads."""

    def __init__(self, command, on_pcm, on_event):
        self._on_pcm, self._on_event = on_pcm, on_event
        self.process, self.in_job = _start(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._format = threading.Event()    # `started` was handed on, or will never come
        self._over = threading.Event()      # the sound has come to its end
        self._reading_since = None          # when the wait for the block under way began
        self._started_at = None             # until then the session's own limit counts, not QUIET_S
        self._stopping = self._stalled = self._exited = self._asked = False
        self._error = None                  # the last `error` line
        self._words = self._thread(self._read_words, 'program-sound-words')
        self._sound = self._thread(self._read_sound, 'program-sound')
        self._watch = self._thread(self._watch_it, 'program-sound-watch')

    @staticmethod
    def _thread(work, name):
        thread = threading.Thread(target=work, name=name, daemon=True)
        thread.start()
        return thread

    def stop(self):
        self._stopping = True               # from now on its end is nobody's news
        _end(self.process)
        for thread in (self._words, self._sound, self._watch):
            thread.join(STOP_S)

    def _read_words(self):
        with self.process.stderr as lines:
            for line in lines:
                said = _json(line.decode('utf-8', 'replace')) or {}
                event = said.get('event')
                if event == 'started' and not self._format.is_set():
                    self._started_at = time.monotonic()
                    self._on_event(CaptureEvents.STARTED, AudioFormat(said.get('rate'), said.get('channels')))
                    self._format.set()
                elif event == 'error':
                    self._error = said
                elif event == 'target_exited':
                    self._exited = True
                elif event == 'stopped':
                    self._asked = said.get('reason') == ASKED_TO_END    # by Windows: an installer, the session's end
        self._format.set()

    def _read_sound(self):
        size, early = round(BLOCK_S * BYTES_PER_S), []
        with self.process.stdout as sound:
            while True:
                self._reading_since = time.monotonic()
                block = sound.read(size)        # waits for a whole one, or the end
                self._reading_since = None      # (what the session does with it is not the helper's time)
                early.append(block)             # (read on: a full pipe would hold up the helper's words too)
                if self._format.is_set() or not block:
                    self._format.wait()
                    for one in filter(None, early):
                        self._on_pcm(one)
                    early.clear()
                if not block:
                    break
        self._over.set()
        code = self.process.wait()
        self._words.join()                      # its last words say why
        if not self._stopping:
            self._on_event(*self._why(code))

    def _why(self, code):
        error = self._error or {}
        if self._exited or code == TARGET_EXITED or error.get('code') in GONE:
            return CaptureEvents.TARGET_EXITED, None
        if self._asked:
            return CaptureEvents.ERROR, ASKED_TO_END
        if self._stalled:
            return CaptureEvents.ERROR, 'stalled'
        if _service_is_missing(error):
            return CaptureEvents.ERROR, STOP_SERVICE
        return CaptureEvents.ERROR, error.get('code') or 'helper_ended'

    def _watch_it(self):
        looked = time.monotonic()
        while not self._over.wait(LOOK_S):
            now = time.monotonic()
            held_up, looked = now - looked > LOOK_S + QUIET_S / 2, now
            since, started = self._reading_since, self._started_at
            if since is None or started is None:
                continue
            if held_up:                             # the computer slept, and the helper with it
                self._reading_since = now
            elif now - max(since, started) > QUIET_S:
                self._stalled = True
                self.process.kill()
                return


def _service_is_missing(error):
    try:
        return int(error.get('hresult') or '0', 16) == SERVICE_NOT_RUNNING
    except (TypeError, ValueError):
        return False


class _Listing:
    """The helper that lists the programs every second, and the thread that reads its lines."""

    def __init__(self, command):
        self.process, _in_job = _start([*command, '--list', '--watch', '--without', str(os.getpid())],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._news = threading.Condition()
        self._found, self._at, self._over = None, time.monotonic(), False
        self._thread = threading.Thread(target=self._read, name='program-list', daemon=True)
        self._thread.start()

    def _read(self):
        with self.process.stdout as lines:
            for line in lines:
                try:
                    found = [_source(program) for program in json.loads(line)['programs']]
                except (ValueError, KeyError, TypeError):
                    continue
                with self._news:
                    self._found, self._at = found, time.monotonic()
                    self._news.notify_all()
        with self._news:
            self._over = True
            self._news.notify_all()

    def programs(self):
        """The newest list, None when there is none that is younger than LIST_S. Waits for the first."""
        with self._news:
            self._news.wait_for(lambda: self._found is not None or self._over, LIST_S)
            fresh = time.monotonic() - self._at <= LIST_S
            return self._found if fresh else None

    def stop(self):
        _end(self.process)
        self._thread.join(STOP_S)


class WindowsCapture:
    """A live_session.Capture. `command`: the helper as a list, for the tests. The key of a source is
    (process id, start time or None).

    `list_sources` and `stop_listing` are called on one thread, that of program_recording; `start` and `stop` on
    the GUI thread."""

    def __init__(self, command=None):
        self._command = command or [helper_path()]
        self._recording = self._listing = None
        self._can = False           # --probe has said yes
        self._refusal = None        # (why there is no list, when that was found)

    # -- the recording -------------------------------------------------------------------------------

    def start(self, source, on_pcm, on_event):
        self.stop()
        pid, started = source
        command = [*self._command, '--pid', str(pid)] + (['--started', str(started)] if started else [])
        try:
            self._recording = _Recording(command, on_pcm, on_event)
        except CaptureUnavailable as e:
            on_event(CaptureEvents.ERROR, e.code)

    def stop(self):
        recording, self._recording = self._recording, None
        if recording is not None:
            recording.stop()

    @property
    def in_job(self):
        """Whether the helper that records ends with this program, whatever happens to it."""
        return self._recording is not None and self._recording.in_job

    def process(self):
        return self._recording.process if self._recording is not None else None

    # -- the programs --------------------------------------------------------------------------------

    def list_sources(self):
        """The programs; CaptureUnavailable with the reason when they cannot be known."""
        if self._refusal is not None:
            code, at = self._refusal
            if time.monotonic() - at < AGAIN_S:
                raise CaptureUnavailable(code)
        try:
            found = self._look()
        except CaptureUnavailable as e:
            self._refusal = e.code, time.monotonic()
            self.stop_listing()
            self._can = False               # the service may have stopped since: --probe says so
            raise
        self._refusal = None
        return found

    def _look(self):
        if not self._can:
            answer = probe(self._command)
            if not answer.get('supported'):
                raise CaptureUnavailable(
                    STOP_SERVICE if answer.get('hint') == 'audio_service_not_running' or _service_is_missing(answer)
                    else STOP_UNSUPPORTED)
            self._can = True
        if self._listing is None:
            self._listing = _Listing(self._command)
        found = self._listing.programs()
        if found is None:
            raise CaptureUnavailable(STOP_CAPTURE)
        return found

    def stop_listing(self):
        """Nobody looks at the list any more."""
        listing, self._listing = self._listing, None
        if listing is not None:
            listing.stop()

    def listing_process(self):
        return self._listing.process if self._listing is not None else None
