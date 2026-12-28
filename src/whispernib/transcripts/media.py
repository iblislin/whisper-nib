# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
FFmpeg as the offline transcriber's decoder (#14).

A media file (MP4, MKV, M4A, ...) goes in, 16 kHz mono signed 16-bit little-endian PCM comes
out: into a temp file for the whole recording (decode_to_pcm, with progress and cancel), or into
memory for a short clip (decode_clip, what the correction panel plays), or cut into a WAV or FLAC
file of its own at the source's sample rate and channels (cut_clip, #123: the audio of each
transcript segment). FFmpeg runs as a child process, never linked in: the Windows build ships an
LGPL FFmpeg next to the app (`<install dir>/ffmpeg/ffmpeg.exe`; it decodes, and writes only these
formats), and so does the AppImage (`ffmpeg/ffmpeg`); a source install uses the `ffmpeg` on PATH.

Everything that goes wrong is a MediaError whose `kind` the window turns into a sentence:

    no_ffmpeg       no usable FFmpeg (not found, or it would not start)
    no_audio        the file has no audio stream
    decode_failed   FFmpeg refused the file; `detail` is its last stderr line
    cancelled       the caller's `cancelled()` returned True

The decoder is the first audio stream (`-map 0:a:0`); a recording with several audio tracks
is transcribed from track 0.
"""
import collections
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid

import numpy as np

from whispernib import app_paths
from whispernib import pdeathsig
from whispernib import win_job
from whispernib.transcripts import priority
FFMPEG_ENV = 'WHISPERNIB_FFMPEG'
# relative to the install dir, frozen build only; the name on Windows and that in the AppImage (#509)
BUNDLED_FFMPEG = {'win32': ('ffmpeg', 'ffmpeg.exe'), 'linux': ('ffmpeg', 'ffmpeg')}

SAMPLE_RATE = 16000
POLL_S = 0.1                # how often decode_to_pcm looks at `cancelled()`
KILL_AFTER_S = 2.0          # SIGTERM / TerminateProcess first, a kill after this long
PROBE_TIMEOUT_S = 60.0
CLIP_TIMEOUT_S = 120.0
STDERR_LINES = 200          # kept of FFmpeg's stderr, for the error message

TEMP_PREFIX = 'whispernib-transcript-'
_TEMP_NAME = re.compile(r'^' + re.escape(TEMP_PREFIX) + r'(\d+)-[0-9a-f]+\.pcm$')

_DURATION = re.compile(r'^\s*Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)', re.MULTILINE)
_AUDIO_STREAM = re.compile(r'^\s*Stream #\d+:\d+.*?: Audio:', re.MULTILINE)
_NO_STREAM = re.compile(r"^.*Stream map '[^']*' matches no streams.*$", re.MULTILINE)
_OUT_TIME_US = re.compile(r'^out_time_us=(\d+)$')


class MediaError(Exception):
    """`kind` is one of 'no_ffmpeg', 'no_audio', 'decode_failed', 'cancelled'."""

    def __init__(self, kind, detail=''):
        super().__init__(f'{kind}: {detail}' if detail else kind)
        self.kind = kind
        self.detail = detail


def ffmpeg_path(frozen=None, executable=None, environ=None):
    """
    The FFmpeg to use, or None.

    The bundled one (frozen build, when the file is there), then the file `$WHISPERNIB_FFMPEG`
    names, then `ffmpeg` on PATH.
    """
    environ = os.environ if environ is None else environ
    bundled = _bundled_ffmpeg(frozen, executable)
    if bundled is not None:
        return bundled
    override = environ.get(FFMPEG_ENV)
    if override and os.path.isfile(override):
        return override
    return shutil.which('ffmpeg', path=environ.get('PATH', ''))


def _bundled_ffmpeg(frozen=None, executable=None):
    """The file of a frozen build, None without one."""
    name = BUNDLED_FFMPEG.get(sys.platform)
    if name is None or not app_paths.is_frozen(frozen):
        return None
    path = os.path.join(app_paths.install_dir(frozen, executable), *name)
    return path if os.path.isfile(path) else None


def ffmpeg_environment(ffmpeg):
    """The environment to start `ffmpeg` with, None: the program's own. The one of the AppImage finds its
    libraries beside itself, but a folder in the user's LD_LIBRARY_PATH would go first: it is left out (#509)."""
    if not sys.platform.startswith('linux') or 'LD_LIBRARY_PATH' not in os.environ or ffmpeg != _bundled_ffmpeg():
        return None
    return {name: value for name, value in os.environ.items() if name != 'LD_LIBRARY_PATH'}


def _last_line(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ''


def _failure(stderr_text):
    """The MediaError for an FFmpeg run that exited non-zero with `stderr_text`."""
    m = _NO_STREAM.search(stderr_text)
    if m:
        return MediaError('no_audio', m.group(0).strip())
    return MediaError('decode_failed', _last_line(stderr_text) or 'ffmpeg failed')


def _spawn(cmd, low_priority=False, **kwargs):
    """
    Start FFmpeg the way whisper-server is started: no console window on Windows, and gone
    with the app on Linux (pdeathsig) and on Windows (the app's kill-on-close job).

    `low_priority` (#79, the batch transcriber): nice 10 on Linux, BELOW_NORMAL_PRIORITY_CLASS
    on Windows (transcripts.priority).
    """
    if not cmd[0]:
        raise MediaError('no_ffmpeg', 'ffmpeg was not found')
    kwargs.setdefault('stdin', subprocess.DEVNULL)
    kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    environ = ffmpeg_environment(cmd[0])
    if environ is not None:
        kwargs['env'] = environ
    if low_priority:
        kwargs['creationflags'] |= priority.child_creationflags()
        nice = priority.child_nice()
        if nice is not None:
            kwargs['child_nice'] = nice
    try:
        proc = pdeathsig.spawn(subprocess.Popen, cmd, **kwargs)
    except OSError as e:
        raise MediaError('no_ffmpeg', f'cannot start ffmpeg: {e}') from e
    try:
        win_job.bind_to_app(proc)
    except OSError:
        pass        # only the "app crashed" case stays uncovered; the decode itself is fine
    return proc


def _stop(proc):
    """Ask FFmpeg to stop, and kill it when it has not after KILL_AFTER_S."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(KILL_AFTER_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _make_private(path):
    """An empty file at `path` that only its owner can read, from the moment it exists."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            if os.name == 'posix':
                os.fchmod(fd, 0o600)        # one that was there keeps its mode otherwise
        finally:
            os.close(fd)
    except OSError as e:
        raise MediaError('decode_failed', f'no output was written: {e}') from e


def probe_duration(path, ffmpeg, low_priority=False):
    """
    Length of the recording in seconds, or None when FFmpeg does not know (`Duration: N/A`).

    Raises MediaError('no_audio') when the file has no audio stream, ('decode_failed') when
    it cannot be read at all.
    """
    proc = _spawn([ffmpeg, '-nostdin', '-hide_banner', '-i', path], low_priority=low_priority,
                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        _, err = proc.communicate(timeout=PROBE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise MediaError('decode_failed', 'ffmpeg did not answer') from None
    text = err.decode('utf-8', errors='replace')
    if not _AUDIO_STREAM.search(text):
        if 'Input #' in text:           # it read the container and found no audio in it
            raise MediaError('no_audio', 'the file has no audio stream')
        raise MediaError('decode_failed', _last_line(text) or 'ffmpeg could not read the file')
    m = _DURATION.search(text)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def decode_to_pcm(path, ffmpeg, out_path, on_progress, cancelled, low_priority=False):
    """
    Decode the first audio stream of `path` to raw 16 kHz mono s16le in `out_path`.

    `on_progress(seconds)` gets the decoded position as FFmpeg reports it; `cancelled()` is
    polled every POLL_S, also while FFmpeg is silent, and a True stops FFmpeg (killed after
    KILL_AFTER_S) and raises MediaError('cancelled'). Returns the number of samples written.
    On any failure the partial `out_path` is removed. `low_priority`: see `_spawn`.

    `-y`: without it FFmpeg refuses to touch a file that already exists at `out_path` ("already
    exists. Exiting."; with `-nostdin` it cannot ask). 9.0 then exited 0 and left the old bytes,
    which would read as a successful decode; 9.1 exits 239 ("Error opening output files: File
    exists"). The app passes a fresh temp name, but the contract here is "the file holds this
    decode", on every FFmpeg version.

    `out_path` is made here and not by FFmpeg (#354): it is somebody's speech in a folder that all
    users of the computer share, and FFmpeg would make it with the umask, readable for everybody.
    """
    cmd = [ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y', '-i', path, '-map', '0:a:0',
           '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), '-f', 's16le', '-progress', 'pipe:1',
           '-nostats', out_path]
    _make_private(out_path)
    try:
        proc = _spawn(cmd, low_priority=low_priority, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except BaseException:
        _remove(out_path)
        raise
    progress = queue.Queue()
    stderr_lines = collections.deque(maxlen=STDERR_LINES)

    def read_progress():
        for line in proc.stdout:
            progress.put(line.decode('utf-8', errors='replace').strip())
        progress.put(None)

    def read_stderr():
        for line in proc.stderr:
            stderr_lines.append(line.decode('utf-8', errors='replace'))

    readers = [threading.Thread(target=read_progress, daemon=True),
               threading.Thread(target=read_stderr, daemon=True)]
    for reader in readers:
        reader.start()
    done = False
    try:
        eof = False
        while not eof:
            if cancelled():
                _stop(proc)
                raise MediaError('cancelled')
            try:
                line = progress.get(timeout=POLL_S)
            except queue.Empty:
                continue
            if line is None:
                eof = True
                continue
            m = _OUT_TIME_US.match(line)
            if m:       # "N/A" (or a negative stand-in) is not a position
                on_progress(int(m.group(1)) / 1e6)
        while proc.poll() is None:      # stdout is closed: FFmpeg is about to exit
            if cancelled():
                _stop(proc)
                raise MediaError('cancelled')
            try:
                proc.wait(POLL_S)
            except subprocess.TimeoutExpired:
                pass
        for reader in readers:
            reader.join(KILL_AFTER_S)
        if proc.returncode != 0:
            raise _failure(''.join(stderr_lines))
        try:
            samples = os.path.getsize(out_path) // 2
        except OSError as e:
            raise MediaError('decode_failed', f'no output was written: {e}') from e
        done = True
        return samples
    finally:
        _stop(proc)
        for reader in readers:
            reader.join(KILL_AFTER_S)
        proc.stdout.close()
        proc.stderr.close()
        if not done:
            _remove(out_path)


class PcmStream:
    """The first audio stream of `path` as 16 kHz mono int16, straight from FFmpeg's output: for code
    that takes an array but reads it once, in slices from the start to the end (the segmenter). There
    is no temp file and only the slice is in memory.

    `length` is the number of samples; `on_read(end)` hears of each slice before it is read. MediaError
    when FFmpeg cannot start or ends too early, or `cancelled()` turned true. Close it, or use `with`.
    """

    def __init__(self, path, ffmpeg, length, cancelled, on_read=lambda _end: None, low_priority=False):
        self._length, self._cancelled, self._on_read = length, cancelled, on_read
        self._at = 0
        self._proc = _spawn([ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-i', path, '-map',
                             '0:a:0', '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), '-f', 's16le', 'pipe:1'],
                            low_priority=low_priority, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
        # A read cannot be given up: when FFmpeg hangs, only its end ends the read.
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def _watch(self):
        while self._proc.poll() is None:
            if self._cancelled():
                _stop(self._proc)
                return
            try:
                self._proc.wait(POLL_S)
            except subprocess.TimeoutExpired:
                pass

    def __len__(self):
        return self._length

    def __getitem__(self, part):
        start, end, _step = part.indices(self._length)
        if start != self._at:
            raise ValueError('a stream is read from its start to its end')
        self._on_read(end)
        data = self._proc.stdout.read((end - start) * 2)
        samples = np.frombuffer(data[:len(data) // 2 * 2], '<i2')
        self._at = end
        missing = end - start - len(samples)
        if missing and self._cancelled():
            raise MediaError('cancelled')
        if missing > SAMPLE_RATE // 100:        # less: FFmpeg rounds the length in its own way
            raise MediaError('decode_failed', 'the sound ended too early')
        return np.concatenate((samples, np.zeros(missing, '<i2')))

    def close(self):
        _stop(self._proc)
        self._watcher.join()
        self._proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.close()


def decode_clip(path, ffmpeg, start_s, duration_s):
    """
    `duration_s` seconds of the first audio stream from `start_s`, as 16 kHz mono s16le bytes.

    `-ss` goes before `-i`, so FFmpeg seeks instead of decoding up to the start. Milliseconds, as in
    `clip_command`: `:g` keeps six digits only, which is 0.1 s from 10,000 s on.
    """
    cmd = [ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-ss', f'{start_s:.3f}', '-i', path,
           '-t', f'{duration_s:.3f}', '-map', '0:a:0', '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE),
           '-f', 's16le', 'pipe:1']
    proc = _spawn(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        data, err = proc.communicate(timeout=CLIP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise MediaError('decode_failed', 'ffmpeg did not answer') from None
    if proc.returncode != 0:
        raise _failure(err.decode('utf-8', errors='replace'))
    return data


# The audio formats a clip is written in (#123): the FFmpeg encoder and the muxer of each. Both
# keep the source's sample rate and channel count (no `-ar`, no `-ac`) and are 16-bit, so the
# bundled decode-only build needs only the `wav` and `flac` muxers and the `pcm_s16le` and `flac`
# encoders (packaging/windows/build-ffmpeg.sh).
CLIP_FORMATS = {'wav': ('pcm_s16le', 'wav'), 'flac': ('flac', 'flac')}


def clip_command(ffmpeg, path, start_s, duration_s, out_path, fmt):
    """
    The FFmpeg command line that cuts `duration_s` seconds of the first audio stream of `path`
    from `start_s` into `out_path` as `fmt` ('wav' or 'flac'), 16-bit, with the SOURCE's sample
    rate and channel count.

    `-ss` goes before `-i` (a seek), and the clip is decoded and re-encoded, so it starts on the
    exact sample, whatever the container: a stream copy of a compressed source would start on
    the previous frame or keyframe. `-f` names the muxer, so `out_path` may carry any name (the
    exporter writes `<name>.part` first). `-y` because the caller owns the name.
    """
    encoder, muxer = CLIP_FORMATS[fmt]
    return [ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y', '-ss', f'{start_s:.3f}',
            '-i', path, '-t', f'{duration_s:.3f}', '-map', '0:a:0', '-vn', '-c:a', encoder,
            '-sample_fmt', 's16', '-f', muxer, out_path]


def cut_clip(path, ffmpeg, start_s, duration_s, out_path, fmt, cancelled=lambda: False,
             low_priority=False):
    """
    Write one clip of `path` to `out_path` (see `clip_command`); returns the size in bytes.

    `cancelled()` is polled every POLL_S: a True stops FFmpeg (killed after KILL_AFTER_S) and
    raises MediaError('cancelled'). On any failure the partial `out_path` is removed.
    `low_priority`: see `_spawn`.
    """
    cmd = clip_command(ffmpeg, path, start_s, duration_s, out_path, fmt)
    proc = _spawn(cmd, low_priority=low_priority, stdout=subprocess.DEVNULL,
                  stderr=subprocess.PIPE)
    stderr_lines = collections.deque(maxlen=STDERR_LINES)

    def read_stderr():
        for line in proc.stderr:
            stderr_lines.append(line.decode('utf-8', errors='replace'))

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    done = False
    try:
        while proc.poll() is None:
            if cancelled():
                _stop(proc)
                raise MediaError('cancelled')
            try:
                proc.wait(POLL_S)
            except subprocess.TimeoutExpired:
                pass
        reader.join(KILL_AFTER_S)
        if proc.returncode != 0:
            raise _failure(''.join(stderr_lines))
        try:
            size = os.path.getsize(out_path)
        except OSError as e:
            raise MediaError('decode_failed', f'no output was written: {e}') from e
        done = True
        return size
    finally:
        _stop(proc)
        reader.join(KILL_AFTER_S)
        proc.stderr.close()
        if not done:
            _remove(out_path)


def temp_pcm_path():
    """A new temp file name for decode_to_pcm; the pid in it lets sweep_stale_temp find leftovers."""
    return os.path.join(tempfile.gettempdir(), f'{TEMP_PREFIX}{os.getpid()}-{uuid.uuid4().hex}.pcm')


def pid_alive(pid):
    """Whether a process with this id exists."""
    if pid <= 0:
        return False
    if sys.platform == 'win32':
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True             # it exists, it is somebody else's
    except (OverflowError, ValueError, OSError):
        return False
    return True


def _pid_alive_windows(pid):
    import ctypes
    from ctypes import wintypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    STILL_ACTIVE = 259
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except (OverflowError, ctypes.ArgumentError):
        return False
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        return bool(k.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(handle)


def sweep_stale_temp(alive=pid_alive, directory=None):
    """
    Delete the temp PCM files an earlier run left behind (it crashed or was killed mid-job).

    Only `whispernib-transcript-<pid>-<hex>.pcm` in the temp folder, only a file of this user
    (#354), and only when that pid is not alive. Returns how many files were removed.
    """
    folder = directory or tempfile.gettempdir()
    removed = 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    for name in names:
        m = _TEMP_NAME.match(name)
        if not m or alive(int(m.group(1))):
            continue
        path = os.path.join(folder, name)
        try:
            if os.name == 'posix' and os.lstat(path).st_uid != os.getuid():
                continue
            os.remove(path)
        except OSError:
            continue
        removed += 1
    return removed
