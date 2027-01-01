# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sound file of a recording that is still running (#216, docs/superpowers/specs/
2026-12-22-app-audio-design.md section 7).

    SessionWriter   appends PCM blocks to audio.wav as they arrive
    GrowingReader   follows that file and gives it as 16 kHz mono, for the engine
    RecordingSound  the same of a closed file, like an array that is read and not held
    repair          the header of a file whose writer was killed
    to_flac         audio.wav -> audio.flac when the recording is over, checked sample for sample

The file is a plain WAV, 16 bit, at the source's rate and channels. While it is written, its header
says the largest length a WAV can have: audio_clip and FFmpeg then read up to the end of the file,
so it can be played, cut and transcribed at any moment. With 0 or an earlier length they do not
(measured), so the header is written at the start and by `close()`, and once in between:

A WAV says its length in 32 bits, about 6.2 h of 48 kHz stereo. A recording that may become longer
(no time limit, or a long one at a high rate) keeps 36 bytes free in its header, as a chunk that every
reader skips. When the sound passes 4 GB, that chunk becomes the 64 bit length of an RF64 file, in one
write of 80 bytes at the start of the file, before the sound that is too much. Below 4 GB it stays a
plain WAV. A recording that cannot get there has the usual header of 44 bytes.

Every whole frame is given to the operating system before `append` returns, so a crash of the
program loses none, and a power cut about SYNC_EVERY_S seconds, and the time that a sync takes: it has
a thread of its own, so that neither the capture nor the window waits for a slow disk.

No Qt, no log, no configuration. The text of an error carries no path.
"""
import errno
import math
import os
import shutil
import struct
import threading
import time
from typing import NamedTuple

import numpy as np
import soundfile as sf

from whispernib import audio_clip

SYNC_EVERY_S = 5.0
MIN_FREE_BYTES = 500_000_000            # less than this free on the disk ends a recording
STOP_LIMIT, STOP_DISK, STOP_FILE_FULL = 'limit', 'disk_full', 'file_full'

_RIFF = struct.Struct('<4sI4s')
_LENGTHS = struct.Struct('<4sIQQQI')    # 'ds64' (or 'JUNK', all zeros): RIFF length, bytes, frames, 0
_FORMAT = struct.Struct('<4sIHHIIHH4sI')
_PLAIN = _RIFF.size + _FORMAT.size                      # 44: a header without the free chunk
_RESERVED = _PLAIN + _LENGTHS.size                      # 80: with it
_MAX_32 = 0xFFFFFFFF
_MAX_RIFF = _MAX_32                     # the longest plain WAV, as its RIFF length says it
_ENDLESS = 1 << 62                      # the length of an RF64 file that still grows
_SAMPLE_BYTES = 2
_SILENCE_BYTES = 1 << 20                # silence is written in pieces of this size
_READ_FRAMES = 1 << 16                  # frames read at a time
_PART = '.part'                         # what is still being written, or was when the program died
_FLAC_SHARE = 0.48                      # of the WAV, measured on speech with room noise (#247)

_DISK_FULL = {errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)}
_NO_SYNC = {errno.EINVAL, errno.ENOSYS, getattr(errno, 'ENOTSUP', errno.EINVAL)}
_syncs = {}                             # {path: the thread that syncs that file now, or will}


class SessionAudioError(Exception):
    """`kind` is one of

        bad_file    not a WAV that SessionWriter made, or cut off inside its header
        io          the file system refused something
        disk_full   not enough room for the FLAC next to the WAV
        cancelled   the caller's `cancelled()` returned True
        flac        libsndfile did not write or read the FLAC (it takes no recording without a frame)
        differs     the FLAC does not give the samples of the WAV
    """

    def __init__(self, kind, detail=''):
        super().__init__(f'{kind}: {detail}' if detail else kind)
        self.kind = kind
        self.detail = detail


def _io_error(error):
    # str(OSError) would carry the path
    return SessionAudioError('io', error.strerror or type(error).__name__)


# -- the header ---------------------------------------------------------------------------------

class _Header(NamedTuple):
    size: int               # _PLAIN or _RESERVED: where the sound begins
    rate: int
    channels: int
    data_bytes: int         # the length it says


def _largest_data(frame_bytes, header_size=_PLAIN):
    """The most sound, in bytes and in whole frames, whose length a plain WAV can say. The RIFF
    length counts the header after its first 8 bytes."""
    return (_MAX_RIFF - (header_size - 8)) // frame_bytes * frame_bytes


def _endless(frame_bytes):
    return _ENDLESS // frame_bytes * frame_bytes


def _header(rate, channels, data_bytes, size=_PLAIN):
    """The header of `size` bytes in front of `data_bytes` of sound: a plain WAV, or RF64 when that
    cannot say the length. An endless one says 0 frames: FFmpeg then takes the length of the file."""
    frame = channels * _SAMPLE_BYTES
    riff_bytes, lengths = data_bytes + size - 8, b''
    long = size == _RESERVED and data_bytes > _largest_data(frame, size)
    if long:
        frames = 0 if data_bytes == _endless(frame) else data_bytes // frame
        lengths = _LENGTHS.pack(b'ds64', _LENGTHS.size - 8, riff_bytes, data_bytes, frames, 0)
        riff_bytes = data_bytes = _MAX_32
    elif size == _RESERVED:
        lengths = _LENGTHS.pack(b'JUNK', _LENGTHS.size - 8, 0, 0, 0, 0)
    return (_RIFF.pack(b'RF64' if long else b'RIFF', riff_bytes, b'WAVE') + lengths
            + _FORMAT.pack(b'fmt ', 16, 1, channels, rate, rate * frame, frame, 8 * _SAMPLE_BYTES,
                           b'data', data_bytes))


def _parse_header(raw):
    """The _Header at the start of `raw`, the first _RESERVED bytes of a file, made by `_header`."""
    size = _RESERVED if raw[_RIFF.size:_RIFF.size + 4] in (b'JUNK', b'ds64') else _PLAIN
    raw = raw[:size]
    if len(raw) == size:
        fields = _FORMAT.unpack_from(raw, size - _FORMAT.size)
        channels, rate, data_bytes = fields[3], fields[4], fields[9]
        if raw[:4] == b'RF64' and size == _RESERVED:
            data_bytes = _LENGTHS.unpack_from(raw, _RIFF.size)[3]
        try:
            if channels and rate and raw == _header(rate, channels, data_bytes, size):
                return _Header(size, rate, channels, data_bytes)
        except struct.error:                        # a number no header can hold: not one of ours
            pass
    raise SessionAudioError('bad_file', 'not the header of a recording')


def _put(file, data):
    """Write all of `data` to an unbuffered file, whose write() may take only a part."""
    data = memoryview(data)
    while len(data):
        count = file.write(data)
        if not count:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        data = data[count:]


def _close_quietly(file):
    try:
        file.close()
    except OSError:
        pass


# -- writing ------------------------------------------------------------------------------------

class SessionWriter:
    """Writes the sound of a running recording. `append` and `close` may come from different threads.

    `path` must not exist; its folder is made when it is missing (mode 0700 on POSIX). Raises
    SessionAudioError when the file cannot be made. `max_s` None: no time limit.
    """

    def __init__(self, path, rate, channels, *, max_s, sync_every_s=SYNC_EVERY_S,
                 min_free_bytes=MIN_FREE_BYTES, disk_usage=shutil.disk_usage,
                 fsync=os.fsync, monotonic=time.monotonic):
        if rate != int(rate) or rate <= 0 or channels != int(channels) or channels <= 0:
            raise ValueError(f'cannot write {channels} channel(s) at {rate} Hz')
        self.rate, self.channels = int(rate), int(channels)
        self._frame = self.channels * _SAMPLE_BYTES
        self._limit = None if max_s is None else max(0, int(max_s * self.rate)) * self._frame
        may_be_long = self._limit is None or self._limit > _largest_data(self._frame)
        self._start = _RESERVED if may_be_long else _PLAIN      # where the sound begins
        self._says = _largest_data(self._frame, self._start)    # the length in the header
        try:
            header = _header(self.rate, self.channels, self._says, self._start)
        except struct.error:
            raise ValueError(f'cannot write {channels} channel(s) at {rate} Hz') from None
        self.frames = 0                 # whole frames written
        self.stopped = None             # the STOP_* reason that append() returned
        self._sync_every_s, self._min_free = sync_every_s, min_free_bytes
        self._disk_usage, self._fsync, self._monotonic = disk_usage, fsync, monotonic
        self._pending = b''             # the start of a frame whose rest has not come yet
        self._lock = threading.Lock()
        self._syncing = None            # the thread of the last sync
        self._sync_error = None         # what it failed with
        self._path = os.path.abspath(path)
        self._folder = os.path.dirname(self._path)
        try:
            os.makedirs(self._folder, mode=0o700, exist_ok=True)
            self._file = open(path, 'xb', buffering=0)
        except OSError as error:
            raise _io_error(error) from error
        try:
            _put(self._file, header)
        except OSError as error:
            _close_quietly(self._file)
            try:
                os.remove(path)
            except OSError:
                pass
            raise _io_error(error) from error
        self._synced_at = monotonic()

    @property
    def seconds(self):
        return self.frames / self.rate

    def append(self, pcm):
        """Write a block of PCM; it may begin and end inside a frame.

        Returns None, or once the STOP_* reason why nothing more is written: what fitted is in the
        file, and every later block is ignored. Another failure of the file system raises
        SessionAudioError, also once."""
        with self._lock:
            if self._file is None or self.stopped:
                return None
            data = self._pending + pcm
            whole = len(data) // self._frame * self._frame
            self._pending = data[whole:]
            return self._write(memoryview(data)[:whole])

    def append_silence(self, frames):
        """Write `frames` frames of silence; returns what `append` does. The next block must begin
        with a whole frame: the piece of one left by a source that died is dropped."""
        with self._lock:
            self._pending = b''
            left = frames * self._frame
            piece = bytes(min(left, _SILENCE_BYTES // self._frame * self._frame))
            while left > 0 and self._file is not None and not self.stopped:
                reason = self._write(memoryview(piece)[:left])
                if reason:
                    return reason
                left -= len(piece)
            return None

    def close(self):
        """Write the true length and close the file. When the file system refuses that, the header
        stays as it was during the recording, which reads just as well.

        The file is complete for every reader then. The last sync still runs, and nobody waits for
        it, not even when the program exits: the operating system has the sound."""
        with self._lock:
            if self._file is None:
                return
            file = self._file
            try:
                self._keep_whole_frames()
                file.seek(0)
                _put(file, _header(self.rate, self.channels, self.frames * self._frame, self._start))
            except OSError:
                pass
            finally:
                self._file = None
                _close_quietly(file)
            if self.frames:                         # without sound the file is deleted next
                self._start_sync()

    def _write(self, data):
        reason = None
        written = self.frames * self._frame
        if self._limit is not None and written + len(data) >= self._limit:
            reason = STOP_LIMIT
            data = data[:self._limit - written]
        try:
            if written + len(data) > self._says:
                self._say_endless()
            _put(self._file, data)
            self.frames += len(data) // self._frame
            failed, self._sync_error = self._sync_error, None
            if failed is not None:
                raise failed
            if (self._monotonic() - self._synced_at >= self._sync_every_s
                    and not (self._syncing is not None and self._syncing.is_alive())):
                self._start_sync()
        except OSError as error:
            self._recover()
            if error.errno in _DISK_FULL:
                reason = STOP_DISK
            elif error.errno == errno.EFBIG:        # a file system with a smaller limit, as FAT32
                reason = STOP_FILE_FULL
            else:
                self.stopped = 'error'
                raise _io_error(error) from error
        if reason is None and self._disk_is_low():
            reason = STOP_DISK
        self.stopped = reason
        return reason

    def _say_endless(self):
        """The sound is about to pass what a plain WAV can say. A program that dies before or after
        this leaves a header that is right for the sound that is there. It is on the disk before the
        sound is: FFmpeg can hang on a plain WAV that is longer than it says."""
        self._file.seek(0)
        endless = _endless(self._frame)
        _put(self._file, _header(self.rate, self.channels, endless, self._start))
        self._file.seek(0, os.SEEK_END)
        self._says = endless
        self._synced_at = self._monotonic()
        self._sync(self._file.fileno())

    def _sync(self, descriptor):
        try:
            self._fsync(descriptor)
        except OSError as error:
            if error.errno not in _NO_SYNC:         # some network file systems have none
                raise

    def _start_sync(self):
        """Sync on a thread: it can take seconds, and append() and close() are waited for."""
        self._synced_at = self._monotonic()
        thread = threading.Thread(target=self._sync_file, args=(self._syncing,),
                                  name='recording-sync', daemon=True)
        _syncs[self._path] = thread
        try:
            thread.start()
        except RuntimeError:                        # the interpreter is exiting
            del _syncs[self._path]
            return
        self._syncing = thread

    def _sync_file(self, before):
        """The body of that thread. It opens the file itself: a copy of the writer's descriptor would
        be the same open file, on which Windows does one thing at a time, so a write would wait."""
        if before is not None:
            before.join()                           # that one may have begun before the last sound
        try:
            try:
                descriptor = os.open(self._path, os.O_RDWR | getattr(os, 'O_BINARY', 0))
            except OSError:
                return                              # deleted since, or too many open files: no sync now
            try:
                self._sync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as error:
            self._sync_error = error                # the next append() tells
        finally:
            if _syncs.get(self._path) is threading.current_thread():
                del _syncs[self._path]

    def _disk_is_low(self):
        try:
            return self._disk_usage(self._folder).free < self._min_free
        except OSError:
            return False                            # unknown: a full disk still fails the write

    def _recover(self):
        try:
            self._keep_whole_frames()
        except OSError:
            pass                                    # every reader ignores a piece of a frame

    def _keep_whole_frames(self):
        """After a write that failed in the middle: the file ends with its last whole frame."""
        size = self._file.seek(0, os.SEEK_END)
        self.frames = max(0, size - self._start) // self._frame
        end = self._start + self.frames * self._frame
        if size > end:
            self._file.truncate(end)
            self._file.seek(end)


def repair(path):
    """Make the header of a file whose writer was killed say its true length, and drop a piece of a
    frame at the end. Returns the number of whole frames. Nobody may be writing the file.

    A file that is in order is not written. Raises SessionAudioError, and leaves the file as it is,
    when it is cut off inside its header or is not such a file."""
    try:
        with open(path, 'r+b', buffering=0) as file:
            start, rate, channels, said = _parse_header(file.read(_RESERVED))
            frame = channels * _SAMPLE_BYTES
            size = file.seek(0, os.SEEK_END)
            data_bytes = (size - start) // frame * frame
            if start == _PLAIN:
                data_bytes = min(data_bytes, _largest_data(frame))
            if size != start + data_bytes or said != data_bytes:
                file.truncate(start + data_bytes)
                file.seek(0)
                _put(file, _header(rate, channels, data_bytes, start))
            return data_bytes // frame
    except OSError as error:
        raise _io_error(error) from error


# -- reading ------------------------------------------------------------------------------------

class _Frames:
    """The whole frames of a recording's WAV, also while it grows. Raises SessionAudioError."""

    def __init__(self, path):
        try:
            self._file = open(path, 'rb', buffering=0)
        except OSError as error:
            raise _io_error(error) from error
        try:
            self._start, self.rate, self.channels, self._says = self._read_header()
        except OSError as error:
            _close_quietly(self._file)
            raise _io_error(error) from error
        except BaseException:
            _close_quietly(self._file)
            raise
        self._frame = self.channels * _SAMPLE_BYTES

    def _read_header(self):
        self._file.seek(0)
        return _parse_header(self._file.read(_RESERVED))

    def count(self):
        """How many whole frames are in the file now."""
        try:
            data_bytes = max(0, os.fstat(self._file.fileno()).st_size - self._start)
            if data_bytes > self._says and self._start == _RESERVED:
                self._says = self._read_header().data_bytes     # it passed 4 GB since
        except OSError as error:
            raise _io_error(error) from error
        return min(data_bytes, self._says) // self._frame

    def read(self, first, count):
        """Up to `count` frames from `first`, int16 (frames, channels); empty at the end."""
        count = min(count, self.count() - first)
        if count <= 0:
            return np.zeros((0, self.channels), np.int16)
        try:
            self._file.seek(self._start + first * self._frame)
            raw = self._file.read(count * self._frame)
        except OSError as error:
            raise _io_error(error) from error
        whole = len(raw) // self._frame * self._frame
        return np.frombuffer(raw[:whole], '<i2').astype(np.int16).reshape(-1, self.channels)

    def close(self):
        _close_quietly(self._file)


class GrowingReader:
    """The sound of a recording as 16 kHz mono int16, while a SessionWriter appends to the file.

    What it returns, joined together, is `audio_clip.read_model(path)` from sample `start_at` on,
    whatever the sizes. For one thread. On Windows an open reader keeps the file from being renamed
    or removed, so close it before to_flac(). Raises SessionAudioError.
    """

    def __init__(self, path, *, start_at=0):
        if start_at < 0:
            raise ValueError('a start cannot be negative')
        self.position = start_at        # the next 16 kHz sample that read() returns
        self._frames = _Frames(path)
        try:
            self._resampler = audio_clip.Resampler(self._frames.rate, self._frames.channels,
                                                   first_output=start_at)
        except ValueError as error:
            self._frames.close()
            raise SessionAudioError('bad_file', str(error)) from error
        self._at = self._resampler.first_input
        self._ready = np.zeros(0, np.int16)
        self._finished = False

    def read(self, max_samples):
        """The next samples, at most `max_samples`. Empty: nothing new yet."""
        while len(self._ready) < max_samples and not self._finished:
            missing = max_samples - len(self._ready)
            wanted = missing * self._frames.rate // audio_clip.MODEL_RATE + 1
            samples = self._convert(min(_READ_FRAMES, wanted))
            if samples is None:
                break
            self._ready = np.concatenate((self._ready, samples))
        return self._take(max(0, max_samples))

    def finish(self):
        """After the writer closed: everything that read() has not returned, with the resampler's
        tail. Read until read() is empty first, or this is as long as what is left. Empty when
        called again."""
        if self._finished:
            return self._take(len(self._ready))
        pieces = [self._ready]
        while (samples := self._convert(_READ_FRAMES)) is not None:
            pieces.append(samples)
        self._finished = True
        pieces.append(self._resampler.finish())
        self._ready = np.concatenate(pieces)
        return self._take(len(self._ready))

    def close(self):
        self._frames.close()

    def _convert(self, count):
        """What the next `count` frames of the file complete, maybe nothing; None without a frame."""
        block = self._frames.read(self._at, count)
        if not len(block):
            return None
        self._at += len(block)
        return self._resampler.push(block)

    def _take(self, count):
        taken, self._ready = self._ready[:count], self._ready[count:]
        self.position += len(taken)
        return taken


class RecordingSound:
    """The sound of a closed recording as 16 kHz mono int16, for code that takes an array and only
    asks for its len() and for slices, as the segmenter: nothing is held, each slice is read from the
    file, which is open only meanwhile. `on_read(end)` hears of each one, before it is read, and may
    raise. Raises SessionAudioError."""

    def __init__(self, path, on_read=lambda _end: None):
        self._path, self._on_read = path, on_read
        frames = _Frames(path)
        try:
            self._length = audio_clip.output_length(frames.count(), frames.rate)
        finally:
            frames.close()

    def __len__(self):
        return self._length

    def __getitem__(self, part):
        start, end, _step = part.indices(self._length)
        self._on_read(end)
        reader = GrowingReader(self._path, start_at=start)
        try:
            sound = reader.read(end - start)
            if len(sound) < end - start:        # the last samples are the resampler's tail
                sound = np.concatenate((sound, reader.finish()))[:end - start]
            return sound
        finally:
            reader.close()


# -- keeping ------------------------------------------------------------------------------------

def to_flac(wav_path, *, cancelled=lambda: False):
    """Replace a closed recording by a FLAC next to it; returns the path of the FLAC.

    The WAV is removed last, after the FLAC was decoded and compared with it sample for sample and
    is on the disk. On any failure, or when `cancelled()` turns true, the WAV is the only one of the
    two that is left, and SessionAudioError is raised. When the program dies on the way, the WAV is
    whole or the FLAC is: do it again while there is a WAV. The kind `in_use` says that all went well
    but the WAV cannot be removed now: Windows removes no file that a reader has open (#574)."""
    flac_path = os.path.splitext(wav_path)[0] + '.flac'
    part = flac_path + _PART
    sound = _Frames(wav_path)
    try:
        _check_room(sound, os.path.dirname(os.path.abspath(wav_path)))
        _encode(sound, part, cancelled)
        _compare(sound, part, cancelled)
        with open(part, 'r+b') as file:
            os.fsync(file.fileno())
        sound.close()                       # Windows removes no open file
        os.replace(part, flac_path)
        _sync_folder(os.path.dirname(os.path.abspath(wav_path)))
        last_sync = _syncs.get(os.path.abspath(wav_path))
        if last_sync is not None:
            last_sync.join()                # it has the WAV open: Windows would not remove it
        try:
            os.remove(wav_path)
        except PermissionError as error:
            _remove(flac_path)
            raise SessionAudioError('in_use', error.strerror or type(error).__name__) from error
        except OSError:
            _remove(flac_path)
            raise
    except OSError as error:
        raise _io_error(error) from error
    finally:
        sound.close()
        _remove(part)
    return flac_path


def _check_room(sound, folder):
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return                              # unknown: a full disk still fails the write
    if free < _wav_bytes(sound.channels, sound.count()) * _FLAC_SHARE:
        raise SessionAudioError('disk_full')


def _blocks(sound, cancelled):
    """The whole recording, in pieces."""
    at, end = 0, sound.count()
    while at < end:
        if cancelled():
            raise SessionAudioError('cancelled')
        block = sound.read(at, min(_READ_FRAMES, end - at))
        if not len(block):
            raise SessionAudioError('io', 'the recording became shorter')
        yield block
        at += len(block)


def _encode(sound, part, cancelled):
    try:
        with sf.SoundFile(part, 'w', sound.rate, sound.channels, 'PCM_16', format='FLAC') as flac:
            for block in _blocks(sound, cancelled):
                flac.write(block)
    except (sf.LibsndfileError, AssertionError) as error:       # the latter: a write was cut short
        raise SessionAudioError('flac', 'cannot write it') from error


def _compare(sound, part, cancelled):
    try:
        with sf.SoundFile(part) as flac:
            if (flac.samplerate, flac.channels, flac.frames) != (
                    sound.rate, sound.channels, sound.count()):
                raise SessionAudioError('differs')
            for block in _blocks(sound, cancelled):
                if not np.array_equal(flac.read(len(block), dtype='int16', always_2d=True), block):
                    raise SessionAudioError('differs')
    except sf.LibsndfileError as error:
        raise SessionAudioError('flac', 'cannot read it back') from error


def _sync_folder(folder):
    """The new name is on the disk before the WAV goes. Windows cannot open a folder for this."""
    if os.name != 'posix':
        return
    try:
        handle = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        return False
    return True


def clean_parts(folder):
    """Remove what a crash left half written; returns the names that are gone. Not while a to_flac()
    works in this folder."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [name for name in sorted(names)
            if name.endswith(_PART) and _remove(os.path.join(folder, name))]


def _wav_bytes(channels, frames):
    return _RESERVED + frames * channels * _SAMPLE_BYTES


def bytes_needed(rate, channels, seconds):
    """The disk space that a recording of this length takes for a moment: the WAV, and the FLAC next
    to it. An estimate: music and games make a larger FLAC than speech. MIN_FREE_BYTES is not in it.
    A recording without a time limit has no such number."""
    return math.ceil(_wav_bytes(channels, math.ceil(rate * seconds)) * (1 + _FLAC_SHARE))
