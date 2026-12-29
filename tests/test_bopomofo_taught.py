# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#439: the words out of the file in which Microsoft Bopomofo keeps them itself (whispernib.bopomofo_taught). Every word
is made up; the first bytes are those of a file that Microsoft's tool wrote on Windows 11 with two invented words.

The calls of Windows are a stand-in here. The real ones are tried in test_bopomofo_taught_windows.py, on Windows.

Run: python -m unittest tests.test_bopomofo_taught
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import random
import shutil
import struct
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import bopomofo_export as be  # noqa: E402
from whispernib import bopomofo_taught as bt  # noqa: E402
from whispernib import config_models, elevated_window, engine_gate  # noqa: E402
from whispernib import input_method_words as imw  # noqa: E402
from whispernib.terms import Term  # noqa: E402
import test_decode_log  # noqa: E402
from test_taught_row import Source  # noqa: E402

REST = 147_840                  # bytes behind the words in every file that was seen
WRITTEN_BY_WINDOWS = bytes.fromhex(
    '5553455244454650000000000d00000080000000b00000003042020002000000020000000000000009' '93326b'
    + '00' * 84 +
    '18002c300000645800000000000054589d5500000000000018000462000048810000000000008c80b08f000000000000') + bytes(REST)

ZHAN, YU, HE = 'ㄓ　ㄢˋ', '　ㄩ　ˇ', 'ㄏ　ㄜˊ'
NO_SYLLABLE = 'ㄅ　　ˋ'          # as the form has it, and no sound of the language
MU, LAN, FANG = 'ㄇㄨ　ˋ', 'ㄌ　ㄢˊ', 'ㄈ　ㄤˉ'
NAME, PLACE = ('湛予禾', (ZHAN, YU, HE)), ('沐嵐坊', (MU, LAN, FANG))
SOUND = 'zhan4 yu3 he2'


def number(syllable):
    initial, medial, final, tone = syllable
    return (bt.INITIALS.index(initial) << 11 | bt.MEDIALS.index(medial) << 9 | bt.FINALS.index(final) << 5
            | bt.TONES.index(tone) + 1 << 2)


def entry(word, sounds=(), key=''):
    units = [0]
    for sound in sounds:
        units += [sound if isinstance(sound, int) else number(sound), 0]
    units += [0, 0, *struct.unpack(f'<{len(word.encode("utf-16-le")) // 2}H', word.encode('utf-16-le')), 0]
    units += [*map(ord, key), 0]
    units += [0] * (len(units) % 2)
    units[0] = 2 * len(units)
    return struct.pack(f'<{len(units)}H', *units)


def taught(*entries, count=None, rest=REST):
    """A file as Microsoft Bopomofo writes it."""
    body = b''.join(e if isinstance(e, bytes) else entry(*e) for e in entries)
    end = bt.FIRST + len(body)
    count = len(entries) if count is None else count
    head = bt.HEAD.pack(bt.MAGIC, 0, bt.VERSION, bt.FIRST, end, end + rest, count, count, 0)
    return head.ljust(bt.FIRST, b'\0') + body + bytes(rest)


def words_in(data):
    """{word: its sounds}, of a file with no sound that is not known."""
    words, odd = bt.read_words(data)
    if odd:
        raise AssertionError(f'{odd} words were left out')
    return words


class Form(unittest.TestCase):
    def test_what_windows_wrote(self):
        words = words_in(WRITTEN_BY_WINDOWS)
        self.assertEqual([len(word) for word in words], [2, 2])
        self.assertEqual(list(words.values()), [('ta3 he1',), ('ji1 chen2',)])

    def test_the_writer_of_these_tests_writes_the_same(self):
        words = [(word, [struct.unpack('<H', WRITTEN_BY_WINDOWS[at:at + 2])[0] for at in places])
                 for word, places in zip(words_in(WRITTEN_BY_WINDOWS), ((130, 134), (154, 158)))]
        mine = taught(*words)
        self.assertEqual(mine[:40], WRITTEN_BY_WINDOWS[:40])
        self.assertEqual(mine[128:], WRITTEN_BY_WINDOWS[128:])

    def test_words_and_what_the_row_can_not_offer(self):
        longer = '湛湛湛湛湛', (ZHAN,) * 5
        self.assertEqual(words_in(taught(NAME, ('湛', (ZHAN,)), longer, ('沐嵐坊', (), 'mlf'), PLACE)),
                         {'湛予禾': (SOUND,), '沐嵐坊': ('mu4 lan2 fang1',)})

    def test_a_word_with_two_sounds_and_none_at_all(self):
        two = words_in(taught(NAME, NAME, ('湛予禾', (ZHAN, YU, 'ㄏ　ㄜˋ'))))
        self.assertEqual(two, {'湛予禾': (SOUND, 'zhan4 yu3 he4')})
        self.assertEqual(words_in(taught()), {})

    def test_a_character_of_two_units_is_one(self):
        """The row does not offer it, and the file is still one that is known."""
        self.assertEqual(words_in(taught(('𠀀予', (ZHAN, YU)), NAME)), {'湛予禾': (SOUND,)})

    def test_every_sound_is_the_one_of_the_export(self):
        taken = 0
        for n in range(1 << 16):
            try:
                pinyin = bt.sound_of(n)
            except imw.UnknownForm:
                continue
            if pinyin is None:
                continue
            taken += 1
            slots = bt.INITIALS[n >> 11] + bt.MEDIALS[n >> 9 & 3] + bt.FINALS[n >> 5 & 15] + bt.TONES[(n >> 2 & 7) - 1]
            self.assertEqual(pinyin, be.pinyin_of(slots))
        self.assertGreater(taken, 2000, 'control')

    def refused(self, data):
        with self.assertRaises(imw.UnknownForm) as caught:
            bt.read_words(data)
        error = caught.exception
        self.assertIsNone(error.__cause__)
        self.assertTrue(error.__context__ is None or error.__suppress_context__)
        self.assertNotRegex(repr(error), '[^\\x00-\\x7f]')

    def test_another_form_gives_no_word_at_all(self):
        good = taught(NAME, PLACE)
        self.assertEqual(len(words_in(good)), 2, 'control')

        def with_number(at, value):
            return good[:at] + struct.pack('<I', value) + good[at + 4:]
        for what, data in {
                'empty': b'', 'the magic': b'USERDEFX' + good[8:], 'the version': with_number(12, 14),
                'the first place': with_number(16, 132), 'the end': with_number(20, bt.FIRST + 28),
                'the end behind the file': with_number(20, len(good) + 4), 'the size': with_number(24, len(good) + 1),
                'longer': good + b'\0', 'one word more': with_number(28, 3), 'one word less': with_number(28, 1),
                'a sound': taught(NAME, ('沐嵐', (MU, 0xFFFC))), 'no sound for a character': taught(('沐嵐', (MU,))),
                'a key and sounds': taught(('沐嵐', (MU, LAN), 'k')), 'no key and no sounds': taught(('沐嵐', ())),
                'no word': taught(('', (), 'k')), 'half a character': taught(entry('沐嵐', (MU, LAN)).replace(
                    '沐'.encode('utf-16-le'), b'\x00\xd8')),
                'an entry of no length': taught(NAME, bytes(12)), 'an entry with more': taught(NAME, struct.pack(
                    '<H', 28) + entry('沐嵐', (MU, LAN))[2:] + bytes(4)),
                'another program': b'SQLite format 3\0' + good[16:], 'text': '湛予禾'.encode() * 100}.items():
            with self.subTest(what):
                self.refused(data)

    def test_a_few_words_with_a_sound_that_is_not_known_are_left_out_and_counted(self):
        """The rest of the file is as known: one new syllable may not take all words away."""
        odd = '沐嵐', (MU, NO_SYLLABLE)
        for n in range(1, bt.MOST_ODD + 1):
            self.assertEqual(bt.read_words(taught(NAME, *(odd,) * n, PLACE)),
                             ({'湛予禾': (SOUND,), '沐嵐坊': ('mu4 lan2 fang1',)}, n))
        self.refused(taught(NAME, *(odd,) * (bt.MOST_ODD + 1), PLACE))
        self.assertLessEqual(bt.MOST_ODD, 5, 'a few')

    def test_half_a_file_at_every_length(self):
        good = taught(NAME, PLACE, rest=40)
        for size in range(len(good)):
            self.refused(good[:size])
            self.refused(good[:size] + bytes(len(good) - size) if size < bt.FIRST + 50 else good[:size])

    def test_any_damage_gives_words_or_a_form_that_is_not_known(self):
        rng, seen, good = random.Random(439), set(), taught(NAME, PLACE, ('沐嵐坊', (), 'mlf'), rest=40)
        for _ in range(4000):
            some = bytearray(good)
            for _ in range(rng.randrange(1, 4)):
                some[rng.randrange(len(some))] = rng.randrange(256)
            try:
                bt.read_words(bytes(some))
                seen.add('words')
            except imw.UnknownForm:
                seen.add('refused')
        self.assertEqual(seen, {'words', 'refused'}, 'control: both happen')

    def test_more_words_than_anybody_teaches(self):
        with mock.patch.object(bt, 'MAX_WORDS', 1):
            self.refused(taught(NAME, PLACE))


class Calls:
    """A stand-in for bopomofo_taught.Windows over a real file. `wants`: before which step somebody else wants the
    file; the oplock is broken from then on, if it is there. `refuses`: {step: error}."""

    def __init__(self, wants=None, refuses=()):
        self.log, self.wants, self.refuses = [], wants, dict(refuses)
        self.is_broken, self.open, self.woken = False, [], threading.Event()
        self.hangs = None           # the step that comes back only when it is woken

    def step(self, name):
        if self.wants == name:
            self.is_broken = True
        self.log.append(name)
        if self.hangs == name:
            if not self.woken.wait(60):
                raise AssertionError('nobody ended it')
            raise bt.NotNow
        if name in self.refuses:
            raise self.refuses[name]

    def _handle(self, name):
        self.step(name)
        self.open.append(name)
        return name

    def prepare(self, size):
        self.log.append('prepare')
        self.size = size
        return 'kit'

    def open_attributes(self, path):
        self.path = path
        return self._handle('attributes')

    def lock(self, handle, kit):
        self.step('lock')

    def open_to_read(self, path):
        return self._handle('to read')

    def read(self, handle, kit, seconds):
        self.step('read')
        if self.is_broken:
            raise bt.NotNow
        with open(self.path, 'rb') as f:
            self.data = f.read(self.size)
        return len(self.data)

    def broken(self, kit):
        self.step('look')
        return self.is_broken

    def content(self, kit, size):
        self.log.append('content')
        return self.data[:size]

    def close(self, handle):
        self.log.append(f'close {handle}')
        if handle in self.open:
            self.open.remove(handle)

    def drop(self, kit, locked):
        self.log.append(f'drop {locked}')

    def this_thread(self):
        return 'thread'

    def wake(self, thread):
        self.log.append(f'wake {thread}')
        self.woken.set()


class Files(unittest.TestCase):
    """The source over a file, with the stand-in for Windows."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, 'TCEUDP.UPT')
        self.now, self.on, self.calls, self.tool, self.person = 100.0, True, Calls(), False, True
        self.real_of_the_person = bt.of_the_person
        self.source = bt.TaughtDirectly(lambda: self.path if self.on else None, clock=lambda: self.now)
        self.said = io.StringIO()
        for name, value in (('_windows', lambda: self.calls), ('tool_runs', lambda: self.tool),
                            ('of_the_person', lambda: self.person)):
            patch = mock.patch.object(bt, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.join)

    def join(self):
        for thread in threading.enumerate():
            if thread.name == bt._OwnFile.THREAD:
                thread.join(20)

    def write(self, data, age=bt.QUIET_S + 5):
        with open(self.path, 'wb') as f:
            f.write(data)
        then = bt.time.time() - age
        os.utime(self.path, (then, then))

    def state(self):
        with contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            self.source.state()
            assert_within(self, lambda: not self.source.busy(), 'the end of the look', pump=sleep_pump)
            return self.source.held()

    def words(self):
        state = self.state()
        return state, [t.text for t in (self.source._file.held[0] if self.source._file else ())]


ALL_OF_IT = ['prepare', 'attributes', 'lock', 'to read', 'look', 'read', 'look', 'close to read', 'close attributes',
             'close thread', 'content', 'drop True']


class TheWayIn(Files):
    """`read_guarded`: what the trial on Windows showed to lose no word."""

    def read(self, **how):
        self.write(b'12345')
        self.calls = Calls(**how)
        return bt.read_guarded(self.path, 5)

    def test_the_lock_is_there_before_the_file_is_opened_to_read(self):
        self.assertEqual(self.read(), b'12345')
        self.assertEqual(self.calls.log, ALL_OF_IT)
        self.assertEqual(self.calls.size, 6, 'one more shows a file that has grown')

    def test_a_refusal_at_any_step_reads_nothing_and_leaves_nothing_open(self):
        for step in ('attributes', 'lock', 'to read', 'read'):
            for error in (bt.NotNow(), PermissionError(13, 'no')):
                with self.subTest(step=step, error=type(error).__name__):
                    with self.assertRaises(type(error)):
                        self.read(refuses={step: error})
                    self.assertEqual((self.calls.open, self.calls.log[-1]),
                                     ([], f'drop {step in ("to read", "read")}'))
                    self.assertNotIn('content', self.calls.log)
                    if step in ('attributes', 'lock'):
                        self.assertNotIn('to read', self.calls.log, 'never without the lock')

    def test_who_wants_the_file_gets_it_and_we_get_nothing(self):
        for step in ('to read', 'look', 'read'):
            with self.subTest(step):
                with self.assertRaises(bt.NotNow):
                    self.read(wants=step)
                self.assertEqual(self.calls.open, [])
                self.assertNotIn('content', self.calls.log)
                self.assertEqual('read' in self.calls.log, step == 'read', 'no reading once it is broken')

    def test_somebody_who_comes_at_the_last_moment(self):
        """The bytes are there, and the lock is broken before we looked again: they do not count."""
        self.write(b'12345')
        calls, looks = Calls(), []
        real = calls.broken
        calls.broken = lambda kit: looks.append(1) or real(kit) or len(looks) == 2
        with self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, 5, calls)
        self.assertEqual((len(looks), calls.open), (2, []))

    def test_an_opening_that_hangs_is_ended(self):
        for step in ('attributes', 'to read'):
            self.write(b'12345')
            calls = Calls()
            calls.hangs = step
            with self.subTest(step), self.assertRaises(bt.NotNow):
                bt.read_guarded(self.path, 5, calls, seconds=0.02)
            self.assertIn('wake thread', calls.log)
            self.assertEqual(calls.open, [])
        self.assertLessEqual(bt.LIMIT_S, 1.0)

    def test_the_alarm_goes_on_until_the_opening_comes_back(self):
        """The first ring falls between two calls and ends nothing. Then the opening waits for somebody who waits
        for us: Bopomofo would stand still until we end."""
        self.write(b'12345')
        calls = Calls()

        def second_ring_only(_path):
            calls.log.append('to read')
            for ring in (1, 2):
                if not calls.woken.wait(10):
                    raise AssertionError(f'no ring {ring}')
                calls.woken.clear()
            raise bt.NotNow
        calls.open_to_read = second_ring_only
        with self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, 5, calls, seconds=0.2)
        self.assertEqual(calls.open, [])
        rings = calls.log.count('wake thread')
        self.assertGreaterEqual(rings, 2)
        assert_within(self, lambda: not any(t.name == bt.ALARM for t in threading.enumerate()),
                      'the end of the alarm', pump=sleep_pump)
        self.assertEqual(calls.log.count('wake thread'), rings, 'and never into a later call')

    def test_when_the_time_is_over_the_file_is_not_opened_to_read(self):
        self.write(b'12345')
        calls = Calls()
        real = calls.open_attributes

        def slow(path):
            if not calls.woken.wait(10):
                raise AssertionError('no ring')
            return real(path)
        calls.open_attributes = slow
        with self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, 5, calls, seconds=0.02)
        self.assertNotIn('to read', calls.log)
        self.assertEqual(calls.open, [])

    def test_nothing_is_opened_when_nobody_could_end_it(self):
        self.write(b'12345')
        calls = Calls()
        calls.this_thread = lambda: None
        with self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, 5, calls)
        self.assertEqual(calls.log, ['prepare', 'drop False'])
        calls = Calls()
        with mock.patch.object(threading.Thread, 'start', side_effect=RuntimeError("can't start new thread")), \
                self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, 5, calls)
        self.assertEqual(calls.log, ['prepare', 'close thread', 'drop False'])

    def test_the_alarm_never_rings_after_the_reading(self):
        calls = Calls()
        alarm = bt._Alarm(calls, 60)
        alarm.off()
        alarm._ring()               # as if the timer had just gone off
        self.assertEqual(calls.log, ['close thread'])


class TheCalls(unittest.TestCase):
    """What `Windows` does with the answers of Windows; the calls themselves are no real ones."""

    def windows(self, last_error=0, **kernel):
        windows = object.__new__(bt.Windows)
        windows._k = mock.Mock(**kernel)
        windows._c = mock.Mock(get_last_error=lambda: last_error, WinError=lambda error: OSError(error, 'refused'),
                               byref=lambda what: what, create_string_buffer=bytearray)
        windows._overlapped = mock.Mock
        return windows

    def test_an_event_that_can_not_be_made_leaves_no_other_one(self):
        windows = self.windows(8, **{'CreateEventW.side_effect': [71, None]})
        with self.assertRaises(OSError):
            windows.prepare(6)
        self.assertEqual(windows._k.CloseHandle.call_args_list, [mock.call(71)])

    def test_who_has_no_locks_is_an_error_and_who_is_in_use_is_not(self):
        kit = None, mock.Mock(), mock.Mock()
        self.windows(997, **{'DeviceIoControl.return_value': 0}).lock(1, kit)       # it is there
        for error in (300, 32, 995):
            with self.subTest(error), self.assertRaises(bt.NotNow):
                self.windows(error, **{'DeviceIoControl.return_value': 0}).lock(1, kit)
        with self.subTest('it is broken already'), self.assertRaises(bt.NotNow):
            self.windows(0, **{'DeviceIoControl.return_value': 1}).lock(1, kit)
        for error in (1, 50, 87):       # a folder on another computer, for example
            with self.subTest(error), self.assertRaises(OSError):
                self.windows(error, **{'DeviceIoControl.return_value': 0}).lock(1, kit)


class WhenItIsRead(Files):
    def test_the_terms(self):
        self.write(taught(NAME, PLACE))
        self.assertEqual(self.state(), be.State('read', 2))
        self.assertEqual(self.source.terms()[0], Term('湛予禾', 0.0, (SOUND,), 'input method', None, True))
        self.assertEqual(self.said.getvalue(), '')

    def test_once_until_the_file_is_another_one(self):
        self.write(taught(NAME))
        self.state()
        first = self.source.terms()
        self.calls = Calls()
        self.assertEqual(self.state(), be.State('read', 1))
        self.assertEqual((self.calls.log, self.source.terms() is first), ([], True))
        self.state()
        self.write(taught(NAME, PLACE), age=50)
        self.assertEqual(self.words(), (be.State('read', 2), ['湛予禾', '沐嵐坊']))

    def test_off_nothing_is_opened_and_nobody_looks(self):
        self.write(taught(NAME))
        self.state()
        self.on, self.calls = False, Calls()
        with mock.patch.object(bt.os, 'stat', side_effect=AssertionError('looked')):
            self.assertEqual((self.source.terms(), self.source.state()), ((), be.State('none')))
        self.assertEqual(self.calls.log, [])

    def waits(self, held=0):
        self.calls = Calls()
        self.assertEqual(self.state(), be.State('waiting', held))
        self.assertEqual(self.calls.log, [], 'it was not opened')

    def test_not_right_after_a_change(self):
        """Somebody who saved a word may save the next one. The trial waited 3 s."""
        self.assertGreaterEqual(bt.QUIET_S, 3)
        self.write(taught(NAME))
        self.state()
        self.write(taught(NAME, PLACE), age=0)
        self.waits(held=1)
        self.now += bt.QUIET_S - 1
        self.waits(held=1)
        self.now += 1
        self.assertEqual(self.state(), be.State('read', 2))

    def test_a_time_in_the_future_does_not_keep_it_away_for_ever(self):
        self.write(taught(NAME), age=-86400)
        self.waits()
        self.now += bt.QUIET_S
        self.assertEqual(self.state(), be.State('read', 1))

    def test_not_while_the_tool_runs(self):
        self.write(taught(NAME))
        self.tool = True
        self.waits()
        self.tool = False
        self.assertEqual(self.state(), be.State('read', 1))

    def test_not_while_something_is_recorded_or_recognised(self):
        self.write(taught(NAME))
        gate = engine_gate.GATE
        gate.set_paused('dictation', True)          # as main does from the first moment of a recording
        try:
            self.waits()
        finally:
            gate.set_paused('dictation', False)
        for work in (gate.dictation(), gate.transcript(lambda: False)):
            with work:
                self.waits()
        self.assertEqual(self.state(), be.State('read', 1))

    def test_not_under_another_account(self):
        self.write(taught(NAME))
        self.state()
        self.person, self.calls = False, Calls()
        with mock.patch.object(bt.os, 'stat', side_effect=AssertionError('looked')):
            for _ in range(3):
                self.assertEqual(self.words(), (be.State('other account'), []))
        self.assertEqual(self.calls.log, [])
        self.assertEqual(self.said.getvalue().count('\n'), 1, self.said.getvalue())
        self.assertIn('account', self.said.getvalue())

    def test_elevated_it_reads_as_ever(self):
        """With user account control off, every program of an administrator is elevated."""
        self.write(taught(NAME))
        system = mock.Mock(own_elevated=lambda: True)
        with mock.patch.object(elevated_window, 'default_system', return_value=system), \
                mock.patch.object(bt, 'of_the_person', self.real_of_the_person), \
                mock.patch.object(bt, 'accounts', return_value=(b'one', b'one')):
            self.assertEqual(self.words(), (be.State('read', 1), [NAME[0]]))

    def test_somebody_uses_it_then_later(self):
        self.write(taught(NAME))
        self.calls = Calls(refuses={'lock': bt.NotNow()})
        for _ in range(bt.FAULTS + 2):
            self.assertEqual(self.state(), be.State('waiting'))
        self.calls = Calls()
        self.assertEqual(self.state(), be.State('read', 1))
        self.assertEqual(self.said.getvalue(), '', 'that is no fault')

    def test_it_changes_while_it_is_read(self):
        self.write(taught(NAME))
        self.state()
        self.write(taught(PLACE), age=60)
        real = bt.read_guarded

        def slowly(path, size):
            data = real(path, size)
            self.write(taught(NAME, PLACE), age=40)
            return data
        with mock.patch.object(bt, 'read_guarded', slowly):
            self.assertEqual(self.words(), (be.State('waiting', 1), ['湛予禾']), 'the words of before')
        self.assertEqual(self.state(), be.State('read', 2))

    def test_the_tool_is_opened_while_it_is_read(self):
        self.write(taught(NAME))
        real = bt.read_guarded

        def slowly(path, size):
            self.tool = True
            return real(path, size)
        with mock.patch.object(bt, 'read_guarded', slowly):
            self.assertEqual(self.state(), be.State('waiting'))

    def test_it_grew_since_we_looked(self):
        self.write(taught(NAME))
        size = os.path.getsize(self.path)
        with mock.patch.object(bt, 'read_guarded', lambda path, _size: bytes(size + 1)):
            self.assertEqual(self.state(), be.State('waiting'))

    def test_nothing_was_ever_taught_and_everything_was_deleted(self):
        self.assertEqual(self.state(), be.State('none'))
        self.write(taught(NAME))
        self.state()
        os.remove(self.path)
        self.assertEqual(self.words(), (be.State('none'), []))

    def test_a_word_with_a_sound_that_is_not_known(self):
        self.write(taught(NAME, ('沐嵐', (MU, NO_SYLLABLE))))
        self.assertEqual(self.words(), (be.State('read', 1, 1), ['湛予禾']))

    def test_an_empty_file_is_a_form_that_is_not_known_and_no_fault(self):
        self.write(b'')
        for _ in range(bt.FAULTS + 1):
            self.assertEqual(self.state(), be.State('unknown'))
        self.assertEqual(self.calls.log, [], 'there is nothing to read')
        self.write(taught(NAME))
        self.assertEqual(self.state(), be.State('read', 1))

    def test_too_large_or_no_file(self):
        self.write(b'')
        os.truncate(self.path, bt.MAX_BYTES + 1)
        then = bt.time.time() - 60
        os.utime(self.path, (then, then))
        self.assertEqual((self.state(), self.calls.log), (be.State('unknown'), []))
        self.path = self.tmp
        self.assertEqual((self.state(), self.calls.log), (be.State('unknown'), []))


class NothingGetsOut(Files):
    """No word, sound or path in the log, and no fault gets out (#439)."""

    def check_said(self):
        self.assertNotRegex(self.said.getvalue(), '[^\\x00-\\x7f]')
        for piece in ('zhan', 'mu4', 'mlf', self.tmp, 'TCEUDP'):
            self.assertNotIn(piece, self.said.getvalue())

    def test_a_form_that_is_not_known_is_one_line(self):
        for n, data in enumerate((taught(NAME)[:-3], b'', '湛予禾'.encode('utf-16-le') * 50)):
            self.write(data, age=60 + n)
            self.assertEqual(self.words(), (be.State('unknown'), []))
        self.assertEqual(self.said.getvalue().count('\n'), 1)
        self.check_said()
        self.write(taught(NAME))
        self.assertEqual(self.state(), be.State('read', 1), 'and a good one is read again')

    def test_an_error_that_nobody_thought_of(self):
        self.write(taught(NAME))
        for error in (IndexError('湛予禾'), PermissionError(13, '湛予禾', self.path), MemoryError()):
            self.source = bt.TaughtDirectly(lambda: self.path)
            with mock.patch.object(bt, 'read_guarded', side_effect=error):
                self.assertEqual(self.state(), be.State('unreadable'))
            self.assertIn(type(error).__name__, self.said.getvalue())
            self.assertEqual(self.state(), be.State('read', 1), 'tried again')
        self.check_said()

    def test_after_repeated_faults_the_pauses_get_longer(self):
        self.write(taught(NAME))

        def looks(times=3):
            before = asked.call_count
            for _ in range(times):
                self.assertEqual(self.state(), be.State('unreadable'))
            return asked.call_count - before
        with mock.patch.object(bt, 'read_guarded', side_effect=OSError('湛予禾')) as asked:
            self.assertEqual(looks(bt.FAULTS + 3), bt.FAULTS)
            pause, pauses = bt.PAUSE_S, []
            for _ in range(12):
                self.now += pause - 1
                self.assertEqual(looks(), 0, pause)
                self.now += 1
                self.assertEqual(looks(), 1, pause)
                pauses.append(pause)
                pause = min(2 * pause, bt.LONGEST_S)
        self.assertEqual((pauses[1], pauses[-1]), (2 * bt.PAUSE_S, bt.LONGEST_S), 'control: they grew to the longest')
        self.assertEqual(self.said.getvalue().count('\n'), 2, 'and nothing more is said')
        self.check_said()
        self.now += bt.LONGEST_S
        self.assertEqual(self.state(), be.State('read', 1), 'never for good')
        self.write(taught(NAME, PLACE), age=50)
        with mock.patch.object(bt, 'read_guarded', side_effect=OSError()) as asked:
            self.state()
            self.state()
            self.assertEqual(asked.call_count, 2, 'one good reading, and it counts from the beginning')

    def test_a_list_of_processes_that_can_not_be_had_reads_nothing(self):
        self.write(taught(NAME))
        with mock.patch.object(bt, 'tool_runs', side_effect=OSError()):
            self.assertEqual(self.state(), be.State('unreadable'))
        self.assertEqual(self.calls.log, [])


class ADictationGoesOn(Files):
    """The reader never comes back; whoever dictates or corrects does not notice."""

    def setUp(self):
        super().setUp()
        self.release, self.inside = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)       # before `join`

        def hangs(_path, _size):
            self.inside.set()
            self.release.wait(120)
            raise bt.NotNow
        patch = mock.patch.object(bt, 'read_guarded', hangs)
        patch.start()
        self.addCleanup(patch.stop)
        self.write(taught(NAME))

    def test_the_text_of_a_recording_is_the_same(self):
        dictation = test_decode_log.Env()       # the real way from the sound to the text, with a model that is none
        dictation.setUp()
        self.addCleanup(dictation.doCleanups)
        before = dictation.dictate()
        self.assertTrue(before, 'control: there is a text')
        self.source.state(wait=0)
        self.assertTrue(self.inside.wait(20))
        self.assertEqual(dictation.dictate(), before)
        self.assertTrue(self.source.busy(), 'control: it hung all the time')

    def test_who_asks_for_words_is_let_go(self):
        waits, real = [], threading.Event.wait

        def wait(event, timeout=None):
            if event is not self.release:
                waits.append(timeout)
            return real(event, timeout)
        self.source.state(wait=0)
        self.assertTrue(self.inside.wait(20))
        with mock.patch.object(threading.Event, 'wait', wait), mock.patch.object(be.threading, 'Thread') as second:
            for _ in range(5):
                self.assertEqual((self.source.terms(), self.source.state().kind), ((), 'reading'))
        self.assertEqual((waits, second.called), ([be.WAIT_S], False))


class BothOfBopomofo(unittest.TestCase):
    def test_a_word_of_both_is_there_once_with_all_its_sounds(self):
        def term(word, *sounds):
            return Term(word, 0.0, sounds, 'input method', None, True)
        chewing = Term('湛予禾', 0.0, (), 'input method')
        both = imw.TaughtWords(Source(chewing), Source(term('湛予禾', 'a1'), term('沐嵐坊', 'c1')),
                               Source(term('湛予禾', 'a1', 'b1'), term('雲杉筆', 'd1')))
        self.assertEqual(both.terms(), (chewing, term('湛予禾', 'a1', 'b1'), term('沐嵐坊', 'c1'), term('雲杉筆', 'd1')))
        self.assertIs(both.terms(), both.terms())


class TheSetting(unittest.TestCase):
    def test_off_at_first_and_of_this_computer(self):
        self.assertIs(config_models.Misc().bopomofo_direct, False)
        meta = config_models.field_meta(bt.SETTING)
        self.assertEqual((meta['apply'], meta['portability'], meta['hidden'], meta['platforms']),
                         ('live', config_models.MACHINE, True, ['win32']))

    def test_on_windows_only_and_only_when_it_is_on(self):
        for platform, on, used in (('win32', True, True), ('win32', False, False), ('linux', True, False)):
            with mock.patch('whispernib.utils.ConfigManager.get_config_value', return_value=on), \
                    mock.patch.dict(os.environ, {'APPDATA': 'roaming'}), \
                    mock.patch.object(config_models, 'current_environment',
                                      return_value=config_models.Environment(platform)):
                self.assertEqual(bt.file_in_use(), os.path.join('roaming', *bt.PLACE) if used else None)
        self.assertIsNone(bt.place({}))

    def test_whose_file_it_is(self):
        for found, same in (((b'one', b'one'), True), ((b'one', b'two'), False), ((b'one', None), False),
                            (OSError(), False)):
            with self.subTest(found=found), mock.patch.object(bt, 'accounts', side_effect=[found]):
                self.assertIs(bt.of_the_person(), same)


if __name__ == '__main__':
    unittest.main()
