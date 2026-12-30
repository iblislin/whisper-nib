# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A text stream that appends to a log file and keeps it small (#310).

The installed program has no terminal: `whispernib.log` is its sys.stdout and sys.stderr
(app_paths.prepare_frozen_environment). `RotatingTextLog` is that stream, and the stall log of
debug_trace. The file in use stays within `max_bytes`, beside `backups` old ones (`.1` is the
newest). Rules it keeps:

- It rotates when it is opened and while it is written, only between lines. A line longer than
  the limit goes into a new file whole.
- A file that is already over the limit when it is opened (an older version's) keeps only its
  last `max_bytes`, from a line start, as `.1`. It is copied in pieces, after it was moved aside,
  so a crash in the middle loses no new line: what is left aside is taken in at the next chance.
- A line is written when it is complete (or at flush()). Each thread's unfinished line is held
  apart, so lines from several threads stay whole.
- fileno() is ONE number for the life of the stream. faulthandler and the like keep the number,
  so it must never come to mean another file: while the file is renamed, the number points at the
  null device (Windows cannot rename an open file).
- A rename that fails (another process holds the file) changes nothing: the stream goes on in the
  same file, raises nothing and tries again after `retry_s`.
- It never prints and never logs: it IS standard output.

- It never holds up the end of the program. The interpreter stops daemon threads where they are,
  one of them may hold the lock then, and the interpreter's own flush of sys.stdout would wait for
  it for ever (a hung program blocks an update on Windows). Once the interpreter is ending, the
  lock is waited for only `END_WAIT_S`, and what cannot be written is given up.

It is made for ONE writing process. On Windows, where appending is not atomic, lines of two
processes that write one file can overwrite each other, as they do with a plain open(path, 'a').

A log that had another name (`former`, #540: whisperwriter.log until 0.5.0). When the log is opened,
the files of the old name become the older files of the new one, as if they had been rotated:

- The file of the new name, if there is one, becomes `.1`. Then the old files follow, the OLDEST first:
  `.2`, `.1`, and the one without a number last. Each becomes `.1`, and the files that are there move up
  into the first free number. So after every single rename the row is in the right order of age, and a
  start that is broken off anywhere is finished by the next one. There is no note of how far it got.
- A move never writes over a file (`_move`). So nothing is lost when two programs start at once.
- The row may be longer than `backups` afterwards, so that nothing is dropped at the start. The next
  rotation removes every number above `backups`.
- What the old name's own rotation left behind is taken in first, and a file over the limit is cut, both
  as below its own name before.
- A move that is refused (an older program still runs, another process holds the file, the folder is
  read-only) ends the attempt at once, without waiting. This run then writes to the OLD name, which is
  still the newest file, and the next start tries again. Only when the old file cannot be opened either,
  the new name is used; and the old one when the new one cannot be (no folder can be made for it).
- Who goes back to an older version gets a new file of the old name. It is newer than all files of the
  new name, so the same steps are right for it.
- The two names may lie in different folders of one disk. A rename to another disk is refused, and the
  log stays at its old name.
- Two programs that write at the same time (a `--selftest` or `--replay` beside the program) write the
  same file, except when files of the old name are there again and the other one holds the new file:
  then the second one writes the old name. The next start that is alone makes one row of both, without
  losing a line. The order is that of the files: lines of the same minutes stay in two files.

Only the standard library, and nothing that start-up does not already import.
"""
import io
import os
import re
import sys
import threading
import time

MAX_BYTES = 2 * 1024 * 1024
BACKUPS = 2
RETRY_S = 60.0
END_WAIT_S = 0.5
# an unfinished line this long is written anyway, so that memory does not grow with it
PARTIAL_LIMIT = 64 * 1024

_PIECE = 64 * 1024
_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0)
_AFTER_LINE_END = re.compile(rb'(?<=\n)|(?<=\r)(?!\n)')


def _move(source, target):
    """Rename, but never over a file: Windows' rename refuses that itself, others are asked first."""
    if os.path.lexists(target):
        raise FileExistsError(target)
    os.rename(source, target)


class RotatingTextLog(io.TextIOBase):
    encoding = 'utf-8'
    errors = 'backslashreplace'
    line_buffering = True
    mode = 'a'

    def __init__(self, path, max_bytes=MAX_BYTES, backups=BACKUPS, retry_s=RETRY_S,
                 clock=time.monotonic, former=None):
        self._done = True                 # for close() by the finaliser if open() fails
        self.name = path
        self.max_bytes = max_bytes
        self.backups = max(1, backups)
        self.retry_s = retry_s
        self._clock = clock
        self._lock = threading.RLock()    # reentrant: a signal handler may print
        self._pending = {}                # thread ident -> its unfinished line
        self._given_up = False            # the lock stayed taken while the interpreter ended
        self._between_lines = True
        self._retry_at = None
        self._lost = False                # the number does not mean the file at the moment
        self._trim = False                # the file was too large already when it was opened
        other = former
        try:
            os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        except OSError:
            pass                          # os.open says it, or the other name is used
        if former and not self._take_over(former):
            self.name, other = former, path      # for this run; see the module's docstring
        try:
            self._fd = os.open(self.name, _FLAGS, 0o666)
        except OSError:
            if not other:
                raise
            self.name = other
            self._fd = os.open(other, _FLAGS, 0o666)
        self._done = False
        self._take_in_leftovers()
        if os.fstat(self._fd).st_size > max_bytes:
            self._trim = True             # left over from a version without a limit
            self._rotate()

    # -- what users of sys.stdout / sys.stderr call ------------------------------------------

    @property
    def closed(self):
        return self._done

    def writable(self):
        return True

    def isatty(self):
        return False

    def fileno(self):
        if self._done:
            raise ValueError('I/O operation on closed file')
        return self._fd

    def write(self, text):
        if not isinstance(text, str):
            raise TypeError(f'write() argument must be str, not {type(text).__name__}')
        if not self._acquire():
            return len(text)
        try:
            if self._done:
                if sys.is_finalizing():
                    return len(text)
                raise ValueError('I/O operation on closed file')
            ident = threading.get_ident()
            data = self._pending.pop(ident, '') + text
            end = max(data.rfind('\n'), data.rfind('\r')) + 1
            if len(data) >= PARTIAL_LIMIT:
                end = len(data)
            if end:
                self._emit(data[:end])
            if data[end:]:
                self._pending[ident] = data[end:]
        finally:
            self._lock.release()
        return len(text)

    def flush(self):
        """Write the calling thread's unfinished line. The others' stay: flushing them would cut
        them."""
        if not self._acquire():
            return
        try:
            data = self._pending.pop(threading.get_ident(), '')
            if data and not self._done:
                self._emit(data)
        finally:
            self._lock.release()

    def close(self):
        if not self._acquire():
            return                        # the process is ending and closes the file itself
        try:
            if self._done:
                return
            for data in self._pending.values():
                self._emit(data)
            self._pending.clear()
            self._done = True
            os.close(self._fd)
        finally:
            self._lock.release()

    def _acquire(self):
        """Take the lock; False when it will never be free again (see the module's docstring)."""
        if not sys.is_finalizing():
            return self._lock.acquire()
        if self._lock.acquire(timeout=0 if self._given_up else END_WAIT_S):
            return True
        self._given_up = True
        return False

    # -- the file ------------------------------------------------------------------------------

    def _emit(self, text):
        if os.linesep != '\n':
            text = text.replace('\n', os.linesep)
        for line in _AFTER_LINE_END.split(text.encode(self.encoding, self.errors)):
            if line:
                self._put(line)

    def _put(self, line):
        """Append one line (or the unfinished end of one). A disk that refuses is not a reason to
        stop the program that prints."""
        try:
            if self._lost:
                self._reopen()
            size = os.fstat(self._fd).st_size      # another process may append too
            if size and size + len(line) > self.max_bytes and self._between_lines \
                    and (self._retry_at is None or self._clock() >= self._retry_at):
                self._rotate()
            view = memoryview(line)
            while view:
                view = view[os.write(self._fd, view):]
            self._between_lines = line.endswith((b'\n', b'\r'))
        except OSError:
            pass

    def _rotate(self):
        try:
            # the number stays taken, the file is let go
            null = os.open(os.devnull, os.O_WRONLY)
            try:
                # from here on the number must be given back, whatever goes wrong
                self._lost = True
                os.dup2(null, self._fd, inheritable=False)
            finally:
                os.close(null)
            self._shift()
            self._retry_at = None
            self._trim = False
        except OSError:
            self._retry_at = self._clock() + self.retry_s
        try:
            self._reopen()
        except OSError:
            pass                           # tried again at the next line

    def _reopen(self):
        fd = os.open(self.name, _FLAGS, 0o666)
        try:
            os.dup2(fd, self._fd, inheritable=False)
        finally:
            os.close(fd)
        self._lost = False

    def _shift(self):
        """name -> name.1 -> name.2 ... The file in use is moved first: if that is refused,
        no old file has been touched."""
        aside = self.name + '.rotating'
        if os.path.exists(aside):         # not to be written over: it may hold the only copy
            self._retire(aside, trim=True)
        os.replace(self.name, aside)
        try:
            self._retire(aside, trim=self._trim)
        except OSError:
            os.replace(aside, self.name)
            raise

    def _retire(self, source, trim):
        """`source` becomes name.1, the older files move up. With `trim`, only its last
        `max_bytes` do."""
        tail = None
        try:
            if trim and os.path.getsize(source) > self.max_bytes:
                tail = self.name + '.tail'
                if self._copy_tail(source, tail):
                    # before the others move: at any time there is one copy, so a crash neither
                    # doubles it nor lets the double push an older file out (#540)
                    os.replace(tail, source)
                else:
                    os.remove(tail)       # one line longer than the limit: it stays whole
                tail = None
            for number in range(self.backups - 1, 0, -1):
                try:
                    os.replace(f'{self.name}.{number}', f'{self.name}.{number + 1}')
                except FileNotFoundError:
                    pass
            os.replace(source, f'{self.name}.1')
        except OSError:
            if tail:
                try:
                    os.remove(tail)
                except OSError:
                    pass
            raise
        self._drop_above_the_limit()

    def _drop_above_the_limit(self):
        """Remove the numbers above `backups`, which only _take_over makes."""
        folder, name = os.path.split(self.name)
        numbered = re.compile(re.escape(name) + r'\.([1-9]\d{0,2})')
        try:
            others = os.listdir(folder or '.')
        except OSError:
            return
        for other in others:
            found = numbered.fullmatch(other)
            if found and int(found[1]) > self.backups:
                try:
                    os.remove(os.path.join(folder, other))
                except OSError:
                    pass                  # tried again at the next rotation

    def _copy_tail(self, source, target):
        """Write to `target` the lines of `source` that start within its last `max_bytes`; True
        when there are any. Read in pieces: the file may be far too large for memory."""
        copied = 0
        with open(source, 'rb') as old, open(target, 'wb') as new:
            # one byte earlier: a line that starts exactly at the limit is kept
            old.seek(max(0, os.fstat(old.fileno()).st_size - self.max_bytes - 1))
            looking = True
            while piece := old.read(_PIECE):
                if looking:
                    end = piece.find(b'\n')
                    if end < 0:
                        continue
                    piece, looking = piece[end + 1:], False
                copied += new.write(piece)
        return copied > 0

    def _take_over(self, former):
        """The files of the name `former` become older files of this log (see the module's docstring).
        False when something of them is left."""
        def there():
            numbered = [f'{former}.{number}' for number in range(self.backups, 0, -1)]
            return [name for name in (*numbered, former) if os.path.lexists(name)]
        if not there() and not any(os.path.lexists(former + end) for end in ('.rotating', '.tail')):
            return True
        path = self.name
        try:
            self._take_in_leftovers()
            self.name = former
            self._take_in_leftovers()
            if os.path.exists(former) and os.path.getsize(former) > self.max_bytes:
                _move(former, former + '.rotating')
                self._take_in_leftovers()             # cuts it
            if os.path.lexists(former + '.rotating') or os.path.lexists(path + '.rotating'):
                return False
            for source in ([path] if os.path.lexists(path) else []) + there():
                self._put_first(source, path)
            return True
        except OSError:
            return False
        finally:
            self.name = path

    @staticmethod
    def _put_first(source, path):
        """`source` becomes path.1. The files before the first free number move up."""
        free = 1
        while os.path.lexists(f'{path}.{free}'):
            free += 1
        for number in range(free, 1, -1):
            _move(f'{path}.{number - 1}', f'{path}.{number}')
        _move(source, f'{path}.1')

    def _take_in_leftovers(self):
        """What a crash in the middle of a rotation left behind."""
        try:
            os.remove(self.name + '.tail')       # only ever a copy of part of .rotating
        except OSError:
            pass
        aside = self.name + '.rotating'
        try:
            if os.path.exists(aside):
                self._retire(aside, trim=True)
        except OSError:
            pass                                 # tried again at the next rotation
