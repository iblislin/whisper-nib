# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The words a person has taught Chewing (新酷音), for the list of candidates (#439). A `terms.TermSource`: the
engine offers them in the row of #440 and nowhere else.

**Only while the setting is on** (`misc.input_method_words`, off by default). Without it no file is opened; the
page asks only whether one is there (`found`).

**Nothing is written,** and no word goes into a log, an error text or a file of ours. Chewing's own library is not
used: opening a folder with it creates files there.

**Chewing must be able to save while we read.** It writes a new file and renames it over the old one. On Windows
that fails while somebody has the old one open without FILE_SHARE_DELETE, which is how Python's `open` does it:
the word that the person just taught was lost (measured on 2026-12-26 with 26.7.2.0 and 26.12.793). So
`open_shared` is the only way in here.

Two forms, both read from the source of libchewing (codeberg.org/chewing) and from files that it wrote:

- `v4/user_dict.csv`, version 0.14, Windows since 26.11.724. One word a line: word, bopomofo, a number from -100
  to 100. -100 is a word that the person has banned.
- `chewing.dat`, versions 0.8 to 0.13: DER, `src/dictionary/trie.asn1` there.

After the change to 0.14 the old file stays where it was and gets old, so the new form goes first.
"""
import os
import stat
import sys
import threading
from collections import namedtuple

from whispernib.lock_rests import with_rests
from whispernib.terms import Term, TermSource
from whispernib.word_cutting import is_han

LENGTHS = 2, 3, 4               # Han characters: what the row can offer (homophone_candidates.TAUGHT_LENGTHS)
MAX_BYTES = 20_000_000          # 5,000 words are 0.2 MB
MAX_WORDS = 100_000             # a file with more is no dictionary that somebody taught
BANNED = -100

CSV, DAT = os.path.join('v4', 'user_dict.csv'), 'chewing.dat'

State = namedtuple('State', 'kind count', defaults=(0,))
# kind: 'none' (no such file here), 'found' (there is one; not read, the setting is off), 'read' (`count` words can
# be offered), 'unknown' (a form that this version does not know) or 'unreadable'


class UnknownForm(ValueError):
    """The file is not in one of the forms known here. The text names no content."""


class ChangedMeanwhile(Exception):
    """The file was written or replaced while it was read."""


# -- where the file is ------------------------------------------------------------------------

def places(environ=None, platform=None):
    """Every path that can be the file, the one to take first first. As the library looks for it."""
    environ, platform = os.environ if environ is None else environ, platform or sys.platform
    own = environ.get('CHEWING_USER_PATH')
    if own:
        return [os.path.join(own, CSV), os.path.join(own, DAT)]
    if platform == 'win32':
        home, roaming = environ.get('USERPROFILE'), environ.get('APPDATA')
        new = [home and os.path.join(home, 'Chewing'), roaming and os.path.join(roaming, 'Chewing')]
        old = [home and os.path.join(home, 'ChewingTextService'), new[1],
               roaming and os.path.join(roaming, 'chewing', 'Chewing', 'data'), new[0]]
    else:
        home = environ.get('HOME')
        data = environ.get('XDG_DATA_HOME') or (home and os.path.join(home, '.local', 'share'))
        new = [data and os.path.join(data, 'chewing'), home and os.path.join(home, '.chewing')]
        old = new[::-1]             # up to 0.13 an existing ~/.chewing went first
    return [os.path.join(folder, CSV) for folder in new if folder] + \
           [os.path.join(folder, DAT) for folder in old if folder]


# -- reading ------------------------------------------------------------------------------------

GENERIC_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL = 0x80000000, 3, 0x80
SHARE_ALL = 0x1 | 0x2 | 0x4     # FILE_SHARE_READ, _WRITE and _DELETE


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    return k


def open_shared(path, platform=None, kernel32=None):
    """`path` opened to read, so that its owner can meanwhile write it, replace it and delete it."""
    if (platform or sys.platform) != 'win32':
        return open(path, 'rb')
    import ctypes
    import msvcrt
    handle = (kernel32 or _kernel32()).CreateFileW(path, GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING,
                                                   FILE_ATTRIBUTE_NORMAL, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb')


def _der(data, at):
    """(tag, value, the place behind it) of the DER element at `at`."""
    if at + 2 > len(data):
        raise UnknownForm('cut')
    tag, length, at = data[at], data[at + 1], at + 2
    if length & 0x80:
        size = length & 0x7f
        length, at = int.from_bytes(data[at:at + size], 'big'), at + size
    if at + length > len(data):
        raise UnknownForm('cut')
    return tag, data[at:at + length], at + length


def words_of_dat(data):
    """The words of a chewing.dat. Every one is in the last part, whatever its sound."""
    _, document, _ = _der(data, 0)
    parts, at = [], 0
    while at < len(document) and len(parts) < 5:
        tag, value, at = _der(document, at)
        parts.append((tag, value))
    if len(parts) < 5 or parts[0] != (0x0c, b'CHEW') or parts[1] != (0x02, b'\0'):
        raise UnknownForm('no head that is known')
    out, at, phrases = [], 0, parts[4][1]

    def places_of_phrases():
        nonlocal at
        while at < len(phrases):
            _, phrase, at = _der(phrases, at)
            yield phrase
    for phrase in with_rests(places_of_phrases()):
        tag, word, _ = _der(phrase, 0)
        if tag != 0x0c:
            raise UnknownForm('a word of another kind')
        if len(out) >= MAX_WORDS:
            raise UnknownForm('too many words')
        out.append(word.decode('utf-8'))
    return out


def words_of_csv(data):
    """The words of a user_dict.csv, without the banned ones."""
    out = []
    for line in with_rests(data.decode('utf-8-sig').splitlines()):
        if not line.strip():
            continue
        parts = line.split(',')
        if len(parts) < 2:
            raise UnknownForm('a line without a sound')
        try:
            number = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            number = 0          # as the library reads it
        if len(out) >= MAX_WORDS:
            raise UnknownForm('too many words')
        if number > BANNED:
            out.append(parts[0])
    return out


def usable(words):
    """The words that the row can offer, each once: LENGTHS Han characters."""
    return tuple(dict.fromkeys(w for w in with_rests(words) if len(w) in LENGTHS and all(map(is_han, w))))


def read_words(path):
    """The words of the file at `path`. Raises OSError or UnknownForm."""
    if os.stat(path).st_size > MAX_BYTES:
        raise UnknownForm('too long')
    with open_shared(path) as f:
        data = f.read(MAX_BYTES + 1)        # in one go: Chewing saves while the person types
    if len(data) > MAX_BYTES:
        raise UnknownForm('too long')
    try:
        return usable((words_of_csv if path.endswith('.csv') else words_of_dat)(data))
    except UnicodeDecodeError:
        raise UnknownForm('no UTF-8') from None     # that error's text would hold a part of the file


# -- the source ----------------------------------------------------------------------------------

class ChewingWords(TermSource):
    """`enabled()`: the setting, asked each time. `places()`: the paths to look at. For worker threads; a lock
    keeps two of them apart. Whoever asks gets the words as they are now; while the file is the same, that costs a
    look at its time and size.

    **`terms()` and `state()` never raise** (#439: no fault of an input method may stop a recording). Whatever is
    wrong with the file: no words, a `State` that says so, and one line in the log with the class of the error."""

    def __init__(self, enabled, places=places):
        self._enabled, self._places = enabled, places
        self._lock = threading.Lock()
        self._stamp, self._terms, self._state = None, (), State('none')
        self._said = None           # the fault that is in the log already

    def _find(self):
        """(the path, its stamp) of the file that is in use, or (None, None). Opens nothing."""
        for path in self._places():
            try:
                info = os.stat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):      # opening a pipe would wait for ever
                return path, (path, info.st_mtime_ns, info.st_size, info.st_ino)
        return None, None

    def _look(self):
        try:
            self._read()
        except Exception as error:      # any: a damaged file can lead anywhere
            fault = type(error).__name__        # never its text, which can hold a word or a path
            if fault != self._said:
                print(f"the input method's words were not read ({fault})")
            self._said = fault
            self._stamp, self._terms, self._state = None, (), State('unreadable')      # and tried again
        else:
            self._said = None

    def _read(self):
        if not self._enabled():
            self._stamp, self._terms = None, ()         # and what was read before is forgotten
            self._state = State('found' if self._find()[0] else 'none')
            return
        path, stamp = self._find()
        if path is None:
            self._stamp, self._terms, self._state = None, (), State('none')
        elif stamp != self._stamp:
            try:
                words = read_words(path)
                state = State('read', len(words))
            except UnknownForm:
                words, state = (), State('unknown')
            if self._find()[1] != stamp:
                raise ChangedMeanwhile          # half of the old and half of the new, perhaps
            self._stamp, self._state = stamp, state
            self._terms = tuple(Term(w, 0.0, (), 'input method') for w in words)

    def terms(self):
        with self._lock:
            self._look()
            return self._terms

    def state(self):
        """The `State`, for the page: what is here and how many words, never which."""
        with self._lock:
            self._look()
            return self._state


def _joined(parts):
    """The terms of all parts. A word that two of them have with sounds of its own (the file of Bopomofo and an
    export of it) is there once, with the sounds of both."""
    out, places = [], {}
    for term in with_rests([term for part in parts for term in part]):
        at = places.get(term.text) if term.sounds_only_so else None
        if at is not None:
            out[at] = out[at]._replace(readings=tuple(dict.fromkeys(out[at].readings + term.readings)))
            continue
        if term.sounds_only_so:
            places[term.text] = len(out)
        out.append(term)
    return tuple(out)


class TaughtWords(TermSource):
    """The words of several sources as one, for the engine: the same object until one of them gives another."""

    def __init__(self, *sources):
        self.sources = sources
        self._now = (), ()          # (what each gave, all of it together); replaced as a whole

    def terms(self):
        parts = tuple(source.terms() for source in self.sources)
        before, together = self._now
        if len(before) != len(parts) or any(a is not b for a, b in zip(before, parts)):
            filled = [part for part in parts if part]
            together = filled[0] if len(filled) == 1 else _joined(filled)
            self._now = parts, together
        return together


SETTING = ('misc', 'input_method_words')
_DEFAULT = []


def default_words():
    """The app's one source: the engine and the page share it."""
    if not _DEFAULT:
        from whispernib.utils import ConfigManager
        _DEFAULT.append(ChewingWords(lambda: bool(ConfigManager.get_config_value(*SETTING))))
    return _DEFAULT[0]
