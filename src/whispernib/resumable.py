# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A model download that goes on where it stopped (#274, docs/models.md).

`Download` fetches one release asset for `updater.Updater.fetch_resumable`. Only the whisper.cpp
models and the preview files use it: the program's own update keeps
`fetch_verified`, which leaves no partial file after any failure.

Beside `<file>.part` stands `<file>.part.json`, the note: which asset the bytes are of (id, name,
size, the SHA-256 of SHA256SUMS.txt), the ETag they came with, and how many of them are surely on
the disk. The bytes are flushed to the disk BEFORE the note names them, and a part is cut back to
its note before it is used, so neither a killed process nor a power cut makes the program trust
bytes that are not there. The SHA-256 of the whole file decides in the end all the same.

A part is used only when every fact of the note equals what the release says now. The storage host
behind api.github.com ignores `If-Range` (a wrong ETag still gets a 206), so the ETag and the
Content-Range of the answer are compared here. What does not fit starts again from zero, once.

A connection that breaks is taken up again by itself (`keep_trying`). Every new try asks the API
again, because the signed URL of its redirect expires. The first request, for SHA256SUMS.txt, has
one try only: without a network the user hears it at once.

There are two ways to the same file: `_Plain` fetches the asset itself, `_Packed` its packed copy
(docs/packed-models.md), whose plain bytes go into the same part. A part is finished the way it was
begun, never the other. A fault of the packed file itself ends in the plain asset, from zero, once.
"""
import contextlib
import errno
import hashlib
import http.client
import json
import os
import re
import shutil
import threading
import time

from whispernib import packed_model
from whispernib import updater
from whispernib.i18n import translate

PART_SUFFIX = '.part'
NOTE_SUFFIX = PART_SUFFIX + '.json'
LOCK_SUFFIX = PART_SUFFIX + '.lock'
SUFFIXES = (NOTE_SUFFIX + '.tmp', NOTE_SUFFIX, LOCK_SUFFIX, PART_SUFFIX)
# A note of another version is not read, and its part is not used. The packed way has its own, so that
# a program that knows only the first never goes on with such a part.
NOTE_VERSION = 1
PACKED_NOTE_VERSION = 2

# Seconds before each new try; given up after this many tries without a new byte.
WAITS = (1, 2, 4, 8, 15)
# The note is renewed this often while bytes arrive, and at every orderly end. Each time costs one
# fsync, which for every 64 KB block would be slower than the line; what a killed process loses is
# at most the bytes of this many seconds, on a slow line as on a fast one.
SAVE_EVERY_S = 5
HASH_CHUNK = 1 << 20
CONTENT_RANGE = re.compile(r'^bytes (\d+)-(\d+)/(\d+)$')


class CancelEvent(threading.Event):
    """The `cancel` of a download. `set()` is the user's 「取消」: the part goes. `pause()` stops
    it as well, but the part stays (the program is quitting)."""
    keep_part = False

    def pause(self):
        self.keep_part = True
        self.set()


class Broken(Exception):
    """The connection broke, or the server asks for patience: worth another try. `error` is the
    UpdateError to show when no try is left."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


class _Useless(Exception):
    """The bytes in hand cannot become the file: their SHA-256 is wrong, there are too many, or the
    asset is gone. `error` is what to show when starting again is no answer."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


class _Misfit(_Useless):
    """The server's answer is not the rest of the file whose first bytes are in hand. That says
    nothing against the file."""


# --- trying again ---------------------------------------------------------------------------

@contextlib.contextmanager
def connection():
    """What goes wrong with the connection in this block is raised as Broken. Only network calls
    belong in it: an OSError of the disk is not a reason to try again."""
    try:
        yield
    except updater.HttpStatusError as e:
        if e.code == 429 or e.code >= 500:
            raise Broken(e) from None
        raise
    except updater.ConnectionFailed as e:
        raise Broken(e) from None
    except (OSError, http.client.HTTPException) as e:
        raise Broken(updater.ConnectionFailed(_failed_text(e))) from None


def keep_trying(attempt, received, pause):
    """`attempt()`, again after each Broken, until len(WAITS) tries in a row brought no new byte.
    `received()` counts the bytes that have come so far; `pause(seconds, error)` waits."""
    fruitless = 0
    while True:
        before = received()
        try:
            return attempt()
        except Broken as e:
            if received() > before:
                fruitless = 0
            if fruitless == len(WAITS):
                raise e.error from None
            pause(WAITS[fruitless], e.error)
            fruitless += 1


def _wait(seconds, cancel):
    """Wait, or until `cancel` is set. The tests replace it: none of them waits."""
    if cancel is None:
        time.sleep(seconds)
    else:
        cancel.wait(seconds)


def _failed_text(error):
    return translate('updater', 'Download failed ({reason})').format(reason=updater._safe_reason(error))


def _cancelled():
    return updater.Cancelled(translate('updater', 'Download cancelled'))


# --- the part file and its note -------------------------------------------------------------

def read_note(final):
    """The note of the part of `final`, or None: there is none, it is damaged or of another
    version, or the part is gone or shorter than it says."""
    try:
        with open(final + NOTE_SUFFIX, encoding='utf-8') as f:
            note = json.load(f)
        there = os.path.getsize(final + PART_SUFFIX)
    except (OSError, ValueError):
        return None
    if not isinstance(note, dict):
        return None
    packed, offset = note.get('packed'), note.get('offset')
    if packed is None:
        if note.get('version') != NOTE_VERSION:
            return None
    elif note.get('version') != PACKED_NOTE_VERSION or type(offset) is not int:
        return None
    asset, etag, written = note.get('asset'), note.get('etag'), note.get('written')
    if (not isinstance(asset, dict) or not isinstance(asset.get('size'), int)
            or not (etag is None or isinstance(etag, str))
            or type(written) is not int or not 0 < written <= there):
        return None
    return note


def _take_lock(final):
    """The lock of the part of `final`, or None while another download (of this process or of
    another) holds it. One that a crashed process left does not count. A folder in which no
    lock can be made answers like a free one: the download itself will say what is wrong."""
    from PySide6.QtCore import QLockFile
    lock = QLockFile(final + LOCK_SUFFIX)
    lock.setStaleLockTime(0)            # a download takes hours on a slow line: age says nothing
    if lock.tryLock(0) or lock.error() != QLockFile.LockError.LockFailedError:
        return lock
    return None


def _remove_files(final):
    """Remove the part of `final` and its note, the note first; the bytes freed."""
    freed = 0
    for suffix in (NOTE_SUFFIX + '.tmp', NOTE_SUFFIX, PART_SUFFIX):
        try:
            size = os.lstat(final + suffix).st_size
            os.remove(final + suffix)
        except OSError:
            continue
        freed += size
    return freed


def discard(final):
    """Remove what is kept of a download of `final`, unless it is running; the bytes freed."""
    if not any(os.path.lexists(final + suffix) for suffix in SUFFIXES):
        return 0
    lock = _take_lock(final)
    if lock is None:
        return 0
    try:
        return _remove_files(final)
    finally:
        lock.unlock()


class Part:
    """`<final>.part`, open for writing, its note, and the SHA-256 of what is in it: always bytes of
    the plain file, whichever way they came."""

    def __init__(self, final, clock=time.monotonic):
        self.final = final
        self.length = 0             # the bytes in it, all of them hashed
        self.hash = hashlib.sha256()
        self.asset = None
        self.packed = None          # the packed asset they were unpacked from, or None
        self.offset = 0             # how far into it: where the chunk ends that was written last
        self.etag = None            # of the asset that travels
        self._clock = clock
        self._file = self._lock = None
        self._saved = self._due = 0

    def hold(self):
        """Take the part for this download; False while another one has it."""
        self._lock = _take_lock(self.final)
        return self._lock is not None

    def take_up(self, asset, packed, check):
        """Go on with the part on the disk if its note is about `asset`; False when it is not, or
        when the part cannot be read. One that was unpacked must be from `packed`, the packed asset
        of today (None: there is none). It is read once, for the hash; `check()` is called between
        two blocks and may raise: the part is then as it was."""
        note = read_note(self.final)
        if note is None or note['asset'] != asset or note.get('packed') not in (None, packed):
            return False
        file, digest = None, hashlib.sha256()
        try:
            file = open(self.final + PART_SUFFIX, 'r+b')
            file.truncate(note['written'])
            while block := file.read(HASH_CHUNK):
                check()
                digest.update(block)
        except BaseException as e:
            if file is not None:
                file.close()
            if isinstance(e, OSError):
                return False
            raise
        self._file, self.hash, self.length = file, digest, note['written']
        self.asset, self.etag = asset, note['etag']
        self.packed, self.offset = note.get('packed'), note.get('offset', 0)
        self._note_saved()
        return True

    def begin(self, asset, packed=None):
        """An empty part for `asset`, in place of what there was. The note comes with the first
        bytes that are safe on the disk."""
        self._close_file()
        _remove_files(self.final)
        self._file = open(self.final + PART_SUFFIX, 'wb')
        self.length, self.hash = 0, hashlib.sha256()
        self.asset, self.etag = asset, None
        self.packed, self.offset = packed, 0
        self._note_saved()

    def write(self, block, offset=0):
        """Append `block`; `offset`: where the chunk it was unpacked from ends."""
        self._file.write(block)
        self.hash.update(block)
        self.length += len(block)
        self.offset = offset
        if self._clock() >= self._due:
            self.save()

    def save(self):
        """Flush the bytes to the disk, then note that they are there."""
        if self._file is None or self.length == self._saved:
            return
        self._file.flush()
        os.fsync(self._file.fileno())
        path = self.final + NOTE_SUFFIX
        note = {'version': NOTE_VERSION, 'asset': self.asset, 'etag': self.etag,
                'written': self.length}
        if self.packed is not None:
            note |= {'version': PACKED_NOTE_VERSION, 'packed': self.packed, 'offset': self.offset}
        try:
            with open(path + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(note, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(path + '.tmp', path)
        except OSError:
            # the old note stays, and is still true; on Windows another program that reads the
            # note for a moment is enough
            self._due = self._clock() + SAVE_EVERY_S
            return
        self._note_saved()

    def install(self):
        """The part becomes `final`. When it cannot (on Windows, `final` is in use), it stays,
        complete, and the next try only has to do this."""
        self.save()
        self._close_file()
        os.replace(self.final + PART_SUFFIX, self.final)
        _remove_files(self.final)

    def discard(self):
        self._close_file()
        _remove_files(self.final)

    def close(self):
        """The download ended, however it did: keep what came, let go of the files."""
        try:
            if self._file is not None:
                if self.length:
                    with contextlib.suppress(OSError):      # a full disk: the last note holds
                        self.save()
                    self._close_file()
                else:
                    self.discard()
        finally:
            if self._lock is not None:
                self._lock.unlock()
                self._lock = None

    def _note_saved(self):
        self._saved, self._due = self.length, self._clock() + SAVE_EVERY_S

    def _close_file(self):
        if self._file is not None:
            with contextlib.suppress(OSError):              # it flushes too
                self._file.close()
            self._file = None


# --- the two ways ---------------------------------------------------------------------------

class _Plain:
    """The asset itself: what travels is what is written."""

    def __init__(self, asset, part):
        self.asset, self._part = asset, part
        self.total = int(asset.get('size') or 0)        # bytes that travel; 0: not known

    @property
    def at(self):
        """How many of them are here."""
        return self._part.length

    def take(self, block):
        self._part.write(block)

    def end(self):
        """All of them are here."""


class _Packed:
    """The packed copy: its chunks are unpacked into the part as they come. A chunk that is not
    complete yet waits in the reader, so a connection that breaks loses nothing of it; on the disk
    the part ends where a chunk ends."""

    def __init__(self, asset, facts, part):
        self.asset, self._facts, self._part = asset, facts, part
        self.total, self.at = int(asset['size']), part.offset
        # the note need not hold the head: its three values are the release's, or it is refused
        head = packed_model.Head(facts['name'], facts['size'], facts['sha256'])
        self._reader = (packed_model.Reader(head.name, head.size, head, part.offset, part.length)
                        if part.offset else packed_model.Reader(head.name, head.size))

    def take(self, block):
        self.at += len(block)
        for plain in self._reader.feed(block):
            if self._reader.head.sha256 != self._facts['sha256']:
                raise packed_model.PackedError('the head names another SHA-256 than the release')
            self._part.write(plain, self._reader.packed_offset)

    def end(self):
        self._reader.finish()


# --- the download ---------------------------------------------------------------------------

class Download:
    """One run of the download of `asset` to `final`. `slack` is the free space to leave beyond
    the bytes that are still missing. `retrying()` is called when a wait for the next try begins;
    the next `progress(done, total)`, of the bytes that travel, says that they arrive again.
    `packed` is the asset of the packed copy, or None; `fell_back()` is called when that turns out
    to be useless and the plain asset is fetched instead, from zero."""

    def __init__(self, client, asset, sums_asset, final, slack, progress=None, cancel=None,
                 disk_usage=shutil.disk_usage, verified=None, retrying=None, packed=None,
                 fell_back=None):
        self.client, self.asset, self.sums_asset, self.final = client, asset, sums_asset, final
        self.name, self.size = asset['name'], int(asset.get('size') or 0)
        self.slack, self.disk_usage = slack, disk_usage
        self.cancel, self.verified, self.retrying = cancel, verified, retrying
        self.fell_back = fell_back
        self.packed = None
        if packed is not None and packed.get('size') and packed_model.available():
            self.packed = {'id': packed.get('id'), 'name': packed['name'],
                           'size': int(packed['size'])}
        self.report = updater.LimitedProgress(progress)
        self.part = Part(final)
        self.way = None             # _Plain or _Packed
        self.facts = None           # what the note says of the asset
        self.received = 0           # bytes that came in this run, those thrown away included
        self.resumed = False        # the part has bytes of more than one connection
        self.restarted = False      # it was begun again from zero already
        self.last_break = None      # the error of the last Broken

    def run(self):
        """`final`, once it is in place and verified. Raises Cancelled (the part is gone, unless
        CancelEvent.pause was the reason) or UpdateError (it is kept, if it can be used)."""
        if not self.part.hold():
            raise updater.UpdateError(translate(
                'resumable', '{name} is already being downloaded').format(name=self.name))
        try:
            note = read_note(self.final)
            self._check_space(note['written'] if note else 0)   # before anything is requested
            digest = self._fetch()
        except updater.Cancelled:
            kept = getattr(self.cancel, 'keep_part', False)
            if not kept:
                self.part.discard()
            self.client.log(f'updater: download cancelled after {self.part.length} bytes'
                            + (' (kept)' if kept else ''))
            raise
        except updater.UpdateError:
            raise
        except OSError as e:            # a full disk, a file in use, ... (the network's are Broken)
            raise updater.DiskError(_failed_text(e), full=e.errno in (errno.ENOSPC, errno.EDQUOT)) from None
        except Exception as e:
            raise updater.UpdateError(_failed_text(e)) from None
        finally:
            self.part.close()
        self.client.log(f'updater: {self.name} downloaded and verified against '
                        f'{self._sums_file()}')
        if self.verified is not None:
            self.verified(self.final, digest)
        return self.final

    def _sums_file(self):
        return self.sums_asset.get('name') or updater.SUMS_NAME

    def _check_space(self, there):
        updater.check_disk_space(os.path.dirname(self.final), self.size - there + self.slack,
                                 self.disk_usage)

    def _check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise _cancelled()

    def _pause(self, seconds, error):
        self.last_break = error
        self.part.save()                # the program may be ended during the wait
        self.client.log(f'updater: {self.name}: the connection broke after {self.part.length} '
                        f'bytes ({error}); trying again in {seconds} s')
        self._check_cancel()
        if self.retrying is not None:
            self.retrying()
        _wait(seconds, self.cancel)
        self._check_cancel()

    def _fetch(self):
        sums = updater.parse_sums(self._sums())
        if self.name not in sums:
            raise updater.UpdateError(updater._not_in_sums(self.name, self._sums_file()))
        self.facts = {'id': self.asset.get('id'), 'name': self.name, 'size': self.size,
                      'sha256': sums[self.name]}
        if self._take_up():
            self.resumed = True
        else:
            self._begin()
        self.client.log(f'updater: downloading {self.way.asset["name"]} ({self.way.total} bytes, '
                        f'{self.way.at} of them are here) to {os.path.dirname(self.final)}')
        if self.way.at:
            self.report(self.way.at, self.way.total)
        return keep_trying(self._attempt, lambda: self.received, self._pause)

    def _take_up(self):
        """Go on with the part on the disk, the way it was begun; False when it cannot be used."""
        if not self.part.take_up(self.facts, self.packed, self._check_cancel):
            return False
        try:
            self._set_way()
        except packed_model.PackedError:        # a note with impossible numbers
            return False
        return True

    def _begin(self):
        """From zero: the packed copy where there is one."""
        self.part.begin(self.facts, self.packed)
        self._set_way()
        self._check_space(0)

    def _set_way(self):
        self.way = (_Plain(self.asset, self.part) if self.part.packed is None
                    else _Packed(self.part.packed, self.facts, self.part))

    def _sums(self):
        """The text of SHA256SUMS.txt, the first request of a download. One try: a user without
        a network is told so at once."""
        self._check_cancel()
        try:
            with connection():
                return self.client._sums_text(self.sums_asset)
        except Broken as e:
            raise e.error from None

    def _attempt(self):
        """One connection, and the end of the download; a second one from zero when the bytes in
        hand turn out to be useless."""
        while True:
            try:
                self._transfer()
                return self._finish()
            except (_Useless, packed_model.PackedError) as e:
                if self.part.packed is not None and not isinstance(e, _Misfit):
                    self._fall_back(e)
                    continue
                if self.restarted or not self.resumed:
                    self.part.discard()
                    raise e.error from None
                self.client.log(f'updater: {self.name}: the bytes kept cannot be used '
                                f'({e.error}); starting again')
                self.restarted, self.resumed = True, False
                self._begin()
                self.report(0, self.way.total)

    def _fall_back(self, reason):
        """The packed copy is at fault: fetch the plain asset, as if there were no other."""
        self.client.log(f'updater: {self.part.packed["name"]} cannot be used ({reason}); '
                        f'downloading {self.name} instead')
        self.packed = None
        self.restarted = self.resumed = False
        self._begin()
        if self.fell_back is not None:
            self.fell_back()
        self.report(0, self.way.total)

    def _transfer(self):
        """Ask for the missing bytes and hand them to the way."""
        way, at = self.way, self.way.at
        self._check_cancel()
        if at and at == way.total:
            way.end()                   # it ended between the last byte and the rename
            return
        self.resumed = self.resumed or at > 0
        try:
            with connection():
                reply = (self.client.open_asset(way.asset, extra=self._range(at)) if at
                         else self.client.open_asset(way.asset))
        except updater.HttpStatusError as e:
            if at and e.code == 416:
                raise _Misfit(self.last_break or e) from None
            if e.code == 404 and self.part.packed is not None:
                raise _Useless(e) from None
            raise
        with reply:
            if at:
                self._check_continues(reply, at)
            else:
                self.part.etag = reply.headers.get('ETag')
            total = way.total or at + int(reply.headers.get('Content-Length') or 0)
            while True:
                self._check_cancel()
                with connection():
                    block = reply.read(updater.CHUNK)
                if not block:
                    break
                way.take(block)
                self.received += len(block)
                if total and way.at > total:
                    raise _Useless(self._mismatch())
                self.report(way.at, total)
        self.report.finish()
        if way.at < total:
            from fomantic_qt.contrib.download import format_progress    # as in fetch_verified
            raise Broken(updater.ConnectionFailed(translate(
                'updater', 'Incomplete download: {progress}').format(
                    progress=format_progress(way.at, total))))
        way.end()

    def _range(self, at):
        headers = {'Range': f'bytes={at}-'}
        etag = self.part.etag
        if etag and not etag.startswith('W/'):      # only a strong one may stand in If-Range
            headers['If-Range'] = etag
        return headers

    def _check_continues(self, reply, at):
        """Raise _Misfit unless `reply` is the rest of this very file from byte `at` on."""
        found = CONTENT_RANGE.match(reply.headers.get('Content-Range') or '')
        if (reply.status != 206 or found is None or int(found[1]) != at
                or (self.way.total and int(found[3]) != self.way.total)
                or reply.headers.get('ETag') != self.part.etag):
            raise _Misfit(self.last_break or self._mismatch())

    def _mismatch(self):
        return updater.WrongBytes(translate(
            'updater', 'The SHA-256 of {name} does not match (the download may be damaged)')
            .format(name=self.name))

    def _finish(self):
        digest = self.part.hash.hexdigest()
        if digest != self.facts['sha256']:
            raise _Useless(self._mismatch())
        self.part.install()
        return digest
