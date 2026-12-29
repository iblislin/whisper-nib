# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The words a person has taught Microsoft Bopomofo (微軟注音) or added to ASUS Smart Input (華碩智慧輸入法), from the
file that they exported there, for the list of candidates (#439, #521). A `terms.TermSource` beside
input_method_words.ChewingWords. The input method itself is never asked: that disturbed the person's own typing.

**Only a file that the person chose** (`misc.bopomofo_export`, none by default), while the switch
`misc.bopomofo_words` is on, on Windows. Nothing is written, and no word, sound, line or path goes into a log or an error text.

**Microsoft's form** is not documented by Microsoft. It was read from exports of invented words, made with the tool of
Windows Server 2022 (10.0.20348); one of Windows 11 26H2 (313 words) fits it too, Windows 10 was not tried. UTF-16 LE
with its mark, CRLF, and in a line the word, two spaces, the sound, two or three spaces, and a shortcut key in brackets, for which the
sound is empty. A syllable is three slots (initial, medial, final; an empty one is U+3000) and the tone, the first one
too. A line that does not fit is counted and never guessed at. UTF-8 is taken when every line fits. (Without an export
the same words are read from the file of Bopomofo itself: bopomofo_taught.py.)

**ASUS's form** (#521) was read from exports of invented words, made with version 1.1.13.0 on Windows 11: JSON in
UTF-8 without a mark and without a line end, `{"schemaVersion": 1, "personal-ch": [{"t": word, "b": sounds}],
"personal-en": [...], "shortcut": [...]}`. In `b` the syllables are written together, and each one ends with its
tone, the first one too. One entry of another form refuses the whole file. A word with a syllable that is not in our
table is left out and counted; more than MOST_ODD of them refuse the file too.
**Only `personal-ch` is used.** `shortcut` holds texts such as a telephone number or an address: it is not looked
at, and nothing of it is kept, counted or said.

**The tool writes into the old file**, so half a file can be met. One that looks cut, or that changed while it was
read, leaves the words as they were, until nothing has moved for SETTLED_S.

**The disk is touched by a thread of its own.** The person chooses the place, and a network drive can hang for ever.
Who asks waits WAIT_S at most and gets the words that are held. The thread is a daemon, so it does not hold up the
end of the program either.
"""
import json
import os
import re
import stat
import threading
import time
from collections import namedtuple

from whispernib.input_method_words import LENGTHS, MAX_BYTES, MAX_SOUNDS, MAX_WORDS, UnknownForm, open_shared
from whispernib.lock_rests import beside_a_window, with_rests
from whispernib.terms import Term, TermSource
from whispernib.word_cutting import is_han

SETTLED_S = 10.0        # a file that looks cut is taken as it is after this long without a change
WAIT_S = 0.1            # how long one who asks waits for a look at the file
THREAD = 'bopomofo-export'
MOST_ODD = 3            # words with a sound that is not known, in a form that has nothing odd otherwise
MAX_LINE = 500          # characters; a longer line is none of an export

State = namedtuple('State', 'kind count lines', defaults=(0, 0))
# kind: 'none' (no file chosen), 'reading' (the first look has not ended), 'read', 'cut' (not complete yet), 'gone',
# 'unreadable' or 'unknown' (another form). count: the words that can be offered now. lines: those that did not fit


# -- the sound ----------------------------------------------------------------------------------

INITIALS = dict(zip('ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙ',
                    'b p m f d t n l g k h j q x zh ch sh r z c s'.split()))
FINALS = dict(zip('ㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ', 'a o e eh ai ei ao ou an en ang eng er'.split()))
TONES = {'ˉ': '1', 'ˊ': '2', 'ˇ': '3', 'ˋ': '4', '˙': '5'}
EMPTY = '\u3000'
# medial -> final -> the pinyin final written in full, as lexicon.split_syllable has it
WITH_MEDIAL = {
    'ㄧ': dict(zip((EMPTY, *'ㄚㄛㄝㄞㄠㄡㄢㄣㄤㄥ'), 'i ia io ie iai iao iou ian in iang ing'.split())),
    'ㄨ': dict(zip((EMPTY, *'ㄚㄛㄞㄟㄢㄣㄤㄥ'), 'u ua uo uai uei uan uen uang ong'.split())),
    'ㄩ': dict(zip((EMPTY, *'ㄝㄢㄣㄥ'), 'v ve van vn iong'.split())),
}
ALONE = 'ㄓㄔㄕㄖㄗㄘㄙ'         # an initial that is a syllable without a final
PALATAL = 'ㄐㄑㄒ'              # one that needs ㄧ or ㄩ


def pinyin_of(syllable):
    """The numbered pinyin (as own_terms.typed_reading takes it) of three slots and a tone; None when that is no
    syllable."""
    initial, medial, final, tone = syllable
    if tone not in TONES or (initial != EMPTY and initial not in INITIALS):
        return None
    if initial in PALATAL and medial not in 'ㄧㄩ':
        return None
    if medial != EMPTY:
        full = WITH_MEDIAL.get(medial, {}).get(final)
    elif final != EMPTY:
        full = FINALS.get(final)
    else:
        full = 'i' if initial in ALONE else None
    if full is None:
        return None
    if initial != EMPTY:
        spelt = INITIALS[initial] + full
    elif medial == 'ㄨ':
        spelt = 'weng' if full == 'ong' else 'w' + (full[1:] or 'u')
    elif full.startswith('v'):
        spelt = 'yu' + full[1:]
    else:
        spelt = full if medial == EMPTY else 'y' + full
    return spelt + TONES[tone]


# -- reading ------------------------------------------------------------------------------------

_SYLLABLE = '[\u3105-\u3129\u3000]{3}[ˉˊˇˋ˙]'
_LINE = re.compile(rf'(?P<word>[^ ].*?)  (?P<sound>{_SYLLABLE}(?: {_SYLLABLE})*)? {{2,3}}(?P<key>\([^()]*\))?')


def _word_and_sound(line):
    """(word, numbered pinyin) of a line, () for one that fits and cannot be offered, None for one that does not
    fit."""
    m = _LINE.fullmatch(line) if len(line) <= MAX_LINE else None
    if m is None or not (m['sound'] or m['key']):
        return None
    word = m['word']
    if m['key'] or len(word) not in LENGTHS or not all(map(is_han, word)):
        return ()
    syllables = [pinyin_of(s) for s in m['sound'].split(' ')]
    if len(syllables) != len(word) or None in syllables:
        return None
    return word, ' '.join(syllables)


def read_lines(text):
    """({word: its sounds}, how many lines fit, how many do not)."""
    words, fit, odd = {}, 0, 0
    for line in with_rests(text.splitlines()):
        if not line:
            continue
        found = _word_and_sound(line)
        if found is None:
            odd += 1
            continue
        fit += 1
        if found:
            _offer(words, *found)
    return words, fit, odd


# -- the form of ASUS Smart Input ----------------------------------------------------------------

# initial, medial, final, tone: the three that can be left out, in their order
_SPOKEN = re.compile('([ㄅ-ㄙ])?([ㄧㄨㄩ])?([ㄚ-ㄦ])?([ˉˊˇˋ˙])')


class _Pairs(list):
    """The members of a JSON object as they stand, so that a key that comes twice is seen."""


def _document(data):
    """(whether `data` is JSON, its value). No error of the parser leaves here: it holds the file."""
    try:
        return True, json.loads(data.decode('utf-8'), object_pairs_hook=_Pairs)
    except (ValueError, RecursionError):
        return False, None


def _members(value):
    """The dict of an object; UnknownForm for another value and for a key that comes twice."""
    found = dict(value) if isinstance(value, _Pairs) else None
    if found is None or len(found) != len(value):
        raise UnknownForm('no object with each key once')
    return found


def _sounds_of(written, count):
    """The numbered pinyin of `count` syllables that are written together; None when one of them is not in our table.
    UnknownForm when `written` is not so many syllables."""
    sounds, at = [], 0
    while at < len(written) and len(sounds) <= count:
        m = _SPOKEN.match(written, at)
        if m is None or m.end() == at + 1:      # a tone alone
            raise UnknownForm('no syllable')
        sounds.append(pinyin_of(''.join(sign or EMPTY for sign in m.groups())))
        at = m.end()
    if len(sounds) != count:
        raise UnknownForm('another number of sounds')
    return None if None in sounds else ' '.join(sounds)


def _offer(words, word, sound):
    sounds = words.get(word, ())
    if sound not in sounds:
        if len(sounds) >= MAX_SOUNDS:
            raise UnknownForm('too many sounds')
        words[word] = (*sounds, sound)
    if len(words) > MAX_WORDS:
        raise UnknownForm('too many words')


def _read_asus(data):
    """What `read_lines` gives, for ASUS's form; odd are the words with a sound that is not known."""
    parsed, value = _document(data)
    if not parsed:
        raise UnknownForm('no JSON in UTF-8')
    document = _members(value)
    version, entries = document.get('schemaVersion'), document.get('personal-ch')
    if type(version) is not int or version != 1 or type(entries) is not list:
        raise UnknownForm('another version or other parts')
    words, odd = {}, 0
    for entry in with_rests(entries):
        entry = _members(entry)
        word, written = entry.get('t'), entry.get('b')
        if len(entry) != 2 or type(word) is not str or type(written) is not str:
            raise UnknownForm('an entry of another form')
        if len(word) in LENGTHS and all(map(is_han, word)):
            sound = _sounds_of(written, len(word))
            if sound is None:
                odd += 1
                if odd > MOST_ODD:
                    raise UnknownForm('the sounds')
            else:
                _offer(words, word, sound)
    return words, len(entries) - odd, odd


def _is_json(data):
    return data.lstrip()[:1] == b'{'


# -- either form -----------------------------------------------------------------------------------

UTF_16 = b'\xff\xfe'


def read_bytes(data):
    """What `read_lines` gives, for a file of either form. Raises UnknownForm."""
    if _is_json(data):
        return _read_asus(data)
    if data.startswith(UTF_16):
        found = read_lines(data[2:].decode('utf-16-le', 'replace'))
    else:
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = None             # raised below and not here: that error holds the file
        if text is None:
            raise UnknownForm('neither UTF-16 nor UTF-8')
        found = read_lines(text)
        if found[2]:
            raise UnknownForm('UTF-8 with a line that does not fit')
    if found[2] and not found[1]:
        raise UnknownForm('no line fits')
    return found


def looks_cut(data):
    """Whether `data` can be half a file. JSON that cannot be parsed; else a last line without an end, and a file
    without any line."""
    if _is_json(data):
        return not _document(data)[0]
    if data.startswith(UTF_16):
        return len(data) % 2 != 0 or not data.endswith(b'\n\0')
    return not data.endswith(b'\n')


# -- one file -------------------------------------------------------------------------------------

def _stamp(info):
    return info.st_mtime_ns, info.st_size, info.st_ino


class _File:
    """The file at one path, and what was read of it. A look runs on a thread of its own, one at a time; `held` is
    replaced as a whole, so it is read without a lock. bopomofo_taught.py has a second kind of file."""
    SAID = 'the exported words of Bopomofo were not read'
    THREAD = THREAD

    def __init__(self, path, clock):
        self.path, self._clock = path, clock
        self.held = (), State('reading')    # (the terms, the State)
        self._good = None           # the State of the reading that the terms are from
        self._read = None           # the stamp of the file that was read last
        self._cut = None            # (the stamp of one that looks cut, since when)
        self._said = None           # the fault that is in the log already
        self._lock = threading.Lock()
        self._ended = None          # the Event of the look that runs, or None
        self._late = False          # somebody has waited for it in vain

    def busy(self):
        return self._ended is not None

    def look(self, wait):
        with self._lock:
            ended = self._ended
            if ended is None:
                ended = self._ended = threading.Event()
                self._late = False
                try:
                    threading.Thread(target=self._work, args=(ended,), name=self.THREAD, daemon=True).start()
                except RuntimeError as error:       # no more threads, or the program ends
                    self._ended = None
                    self._fault(error)
                    return
            if self._late or not wait:
                return
        if not ended.wait(wait):
            self._late = True

    def _work(self, ended):
        try:
            with beside_a_window():
                self._look()
        except Exception as error:      # any: no fault of a file may get out (#439)
            self._fault(error)
        else:
            self._said = None
        finally:
            self._ended = None
            ended.set()

    def _fault(self, error):
        fault = type(error).__name__        # never its text, which can hold a word or the path
        if fault != self._said:
            print(f'{self.SAID} ({fault})')
        self._said = fault
        self._keep('unreadable')

    def _keep(self, kind):
        """The words stay; `kind` says why no others came."""
        terms = self.held[0]
        self.held = terms, State(kind, len(terms))

    def _take(self, stamp, terms, state):
        self._read, self._good, self._cut = stamp, state, None
        self.held = terms, state

    def _settled(self):
        return self._clock() - self._cut[1] >= SETTLED_S

    def _look(self):
        try:
            info = os.stat(self.path)
        except PermissionError:
            raise
        except OSError:                 # no file, no folder, no drive
            self._keep('gone')
            return
        stamp = _stamp(info)
        if stamp == self._read:
            self.held = self.held[0], self._good
        elif self._cut is not None and self._cut[0] == stamp and not self._settled():
            self._keep('cut')
        elif not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:    # opening a pipe would wait for ever
            self._take(stamp, (), State('unknown'))
        else:
            self._read_it(stamp, info.st_size)

    def _read_it(self, stamp, size):
        with open_shared(self.path) as f:
            data = f.read(MAX_BYTES + 1)        # in one go, and closed at once: the person may export now
        if _stamp(os.stat(self.path)) != stamp:
            self._keep('cut')           # half of the old and half of the new, perhaps; the next look reads it
            return
        if len(data) != size or looks_cut(data):
            if self._cut is None or self._cut[0] != stamp:
                self._cut = stamp, self._clock()
            if not self._settled():
                self._keep('cut')
                return
        try:
            if len(data) > MAX_BYTES:
                raise UnknownForm('too long')
            words, _fit, odd = read_bytes(data)
        except UnknownForm:
            self._take(stamp, (), State('unknown'))
            return
        terms = tuple(Term(w, 0.0, sounds, 'input method', None, True) for w, sounds in with_rests(words.items()))
        self._take(stamp, terms, State('read', len(terms), odd))


# -- the source -----------------------------------------------------------------------------------

class BopomofoWords(TermSource):
    """`chosen()`: the path of the file or None, asked each time. `terms()` and `state()` cause a look at the file,
    wait for it WAIT_S at most, and never raise. While the file is the same, a look reads its time and size only.
    Another path is another `_File`: what a look at the old one still finds goes nowhere."""
    FILE = _File

    def __init__(self, chosen, clock=time.monotonic):
        self._chosen, self._clock = chosen, clock
        self._lock = threading.Lock()
        self._file = None

    def _current(self):
        try:
            path = self._chosen()
        except Exception:           # a configuration that cannot be asked: as if none was chosen
            path = None
        with self._lock:
            if not path:
                self._file = None
            elif self._file is None or self._file.path != path:
                self._file = self.FILE(path, self._clock)
            return self._file

    def _held(self, wait):
        file = self._current()
        if file is None:
            return (), State('none')
        if wait is not None:
            file.look(wait)
        return file.held

    def terms(self):
        return self._held(WAIT_S)[0]

    def state(self, wait=WAIT_S):
        """The `State` after a look; `wait` 0 is for the GUI thread."""
        return self._held(wait)[1]

    def held(self):
        """The `State` as it is known, without a look: no file is touched."""
        return self._held(None)[1]

    def busy(self):
        """Whether a look at the file still runs."""
        file = self._file
        return file is not None and file.busy()


SETTING = ('misc', 'bopomofo_export')       # the path
SWITCH = ('misc', 'bopomofo_words')         # whether it is used; on by itself, so a chosen file is on
_DEFAULT = []


def offered_here():
    """Whether this system has the setting (Windows)."""
    from whispernib import config_models
    return config_models.applicability(SETTING, {}).applies


def chosen_file():
    """The path in the configuration; None where the setting does not count."""
    from whispernib.utils import ConfigManager
    return (ConfigManager.get_config_value(*SETTING) or None) if offered_here() else None


def file_in_use():
    """The chosen file while the switch is on, or None: then no file is opened."""
    from whispernib.utils import ConfigManager
    path = chosen_file()
    return path if path and ConfigManager.get_config_value(*SWITCH) else None


def default_words():
    """The app's one source: the engine and the page share it."""
    if not _DEFAULT:
        _DEFAULT.append(BopomofoWords(file_in_use))
    return _DEFAULT[0]
