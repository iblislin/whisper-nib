# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The files behind 「修正」, read on from where they were read last (#516).

Each visit of the page, and each dictation while it was open, read the whole history and every label again: with
thousands of records the window waited for that, to show what it showed already. `HistoryFiles.read` looks at the
files first. Nothing changed: the same answer with the same `version`, and no file is opened. Lines were added:
only those are parsed. Anything else (a deletion, a file changed by hand, another folder or limit): all of it.

Whether the part that was read before is still the same is asked of its checksum, not of the file's date.
"""
import itertools
import os
import threading
import time
import zlib
from collections import namedtuple
from operator import itemgetter

# A file that was written less than this long ago can be written again without another date.
SETTLED_S = 2.0
# Two threads can ask at the same time (a deletion during a reading). The second waits this long for the first.
TURN_S = 0.5
# How many of the last lines are looked through for segments whose text is not written yet.
EARLY = 50

INDEX, SESSIONS, LABELS, WEAK, EXCLUSIONS = (
    'index.tsv', 'sessions.tsv', 'corrections.jsonl', 'corrections-weak.jsonl', 'training-exclusions.jsonl')

_versions = itertools.count(1)      # one row of numbers, whichever HistoryFiles gives them
History = namedtuple('History', 'entries excluded statuses committed sessions version')


def file_mark(path):
    """What tells this content of the file from the next one; None when nothing can tell yet."""
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return (path,)
    except OSError:
        return None
    if time.time() - stat.st_mtime < SETTLED_S:
        return None
    return path, stat.st_ino, stat.st_size, stat.st_mtime_ns


class ReadOn:
    """One file of lines, and how far it was read."""

    def __init__(self):
        self._mark = self._path = self._size = None
        self._crc = 0

    def news(self, path):
        """None: the file is as it was. Else (whether all of it is new, its new lines as bytes)."""
        mark = file_mark(path)
        if mark is not None and mark == self._mark:
            return None
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except FileNotFoundError:
            data = b''
        except OSError:                 # who reads it for its content says what is wrong
            self.__init__()
            return True, []
        known = (path == self._path and self._size is not None and len(data) >= self._size
                 and zlib.crc32(memoryview(data)[:self._size]) == self._crc)
        start = self._size if known else 0
        if data and not data.endswith(b'\n'):       # the last line may still grow: all of it again the next time
            self.__init__()
        else:
            self._mark, self._path, self._size, self._crc = mark, path, len(data), zlib.crc32(data)
        if known and start == len(data):
            return None
        return not known, data[start:].split(b'\n')


class HistoryFiles:
    """The recent dictations and their labels. `read_all(also)` reads them whole: (entries, the last label row of
    every record, the excluded records, the sessions of the entries). `entry_of`, `label_of` and `session_of`
    read one line each: None for a line that says nothing."""

    def __init__(self, read_all, entry_of, label_of, session_of):
        self._read_all = read_all
        self._entry_of, self._label_of, self._session_of = entry_of, label_of, session_of
        self._lock = threading.Lock()
        self._version = next(_versions)
        self._forget()

    def _forget(self):
        self._key = None
        self._entries, self._excluded = [], set()
        self._rows, self._sessions, self._statuses, self._committed = {}, {}, {}, {}
        self._files = {name: ReadOn() for name in (INDEX, SESSIONS, LABELS, WEAK, EXCLUSIONS)}

    def read(self, directory, limit, also, excluded_wavs):
        """`also`: names of recordings that are listed however old they are. `excluded_wavs()`: the records that
        are kept out of training, read now."""
        key = directory, limit, frozenset(also)
        if not self._lock.acquire(timeout=TURN_S):
            # another thread stands in a file that does not answer: whoever asks now does not stand with it
            return HistoryFiles(self._read_all, self._entry_of, self._label_of, self._session_of)._read(
                key, excluded_wavs)
        try:
            return self._read(key, excluded_wavs)
        except BaseException:
            self._forget()              # a part of the news may be lost
            raise
        finally:
            self._lock.release()

    def _read(self, key, excluded_wavs):
        if key != self._key:
            self._forget()
        directory, limit, also = key
        # looked at before anything else is read: what is added meanwhile is news the next time
        news = {name: file.news(os.path.join(directory, name)) for name, file in self._files.items()}
        if any(new is not None for new in news.values()):
            self._version = next(_versions)
            if any(new is not None and new[0] for new in news.values()) \
                    or not self._add(news, limit, also, excluded_wavs):
                self._start(news, also)
        self._key = key
        listed = self._excluded.intersection(map(itemgetter(0), self._entries)) if self._excluded else set()
        # copies: a label counts for the view before it is in the files
        return History(self._entries, listed, dict(self._statuses), dict(self._committed), dict(self._sessions),
                       self._version)

    def _start(self, news, also):
        early = [*self._sessions.items(), *self._lines(news[SESSIONS], self._session_of, EARLY)]
        self._entries, self._rows, self._excluded, self._sessions = self._read_all(also)
        # a segment's line is written before its text: one whose text is still to come is kept
        newest = self._entries[0][0] if self._entries else ''
        self._sessions.update((wav, info) for wav, info in early if wav > newest)
        self._statuses, self._committed = {}, {}
        self._label({wav for wav, _text in self._entries})

    def _add(self, news, limit, also, excluded_wavs):
        """Take the new lines in. False: they say more than can be added."""
        touched = set()
        for row in self._lines(news[WEAK], self._label_of):
            if self._rows.get(row['wav'], row)['action'] == 'weak':     # it does not stand in for a label
                self._rows[row['wav']] = row
                touched.add(row['wav'])
        for row in self._lines(news[LABELS], self._label_of):
            if row['action'] == 'clear':                # what was there before it counts again
                return False
            self._rows[row['wav']] = row
            touched.add(row['wav'])
        if news[EXCLUSIONS] is not None:
            excluded = excluded_wavs()
            touched |= excluded ^ self._excluded
            self._excluded = excluded
        self._sessions.update(self._lines(news[SESSIONS], self._session_of))
        added = self._lines(news[INDEX], self._entry_of)
        # `_read_all` may have read them already, when they came after the look at the files
        there = self._entries[:len(added) + EARLY]
        added = [entry for entry in added if entry not in there]
        gone = []
        if added:
            entries = added[::-1] + self._entries
            gone = [entry[0] for entry in entries[limit:] if entry[0] not in also]
            self._entries = entries[:limit] + [entry for entry in entries[limit:] if entry[0] in also]
        self._label(touched.union(wav for wav, _text in added))
        if gone:
            for wav in set(gone).difference(map(itemgetter(0), self._entries)):
                for known in (self._statuses, self._committed, self._sessions):
                    known.pop(wav, None)
        return True

    @staticmethod
    def _lines(new, read, last=0):
        """What `read` finds in the new lines (in the `last` of them)."""
        found = map(read, new[1][-last:] if new is not None else ())
        return [line for line in found if line is not None]

    def _label(self, wavs):
        """The status and the submitted text of these records, from their rows."""
        for wav in wavs:
            row = self._rows.get(wav, {})
            action = row.get('action')
            text = None if action == 'exclude' else row.get('corrected')
            for known, value in ((self._statuses, 'exclude' if wav in self._excluded else action),
                                 (self._committed, text)):
                if value:
                    known[wav] = value
                else:
                    known.pop(wav, None)
