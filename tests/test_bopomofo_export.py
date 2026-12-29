# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#439: the file that Microsoft Bopomofo's tool for user phrases exports, read for the list of candidates
(whispernib.bopomofo_export). Every word is made up; the form is that of an export of invented words, made with
the tool of Windows Server 2022.

#521: the same for the file that ASUS Smart Input (華碩智慧輸入法) exports from its page of own words, a JSON
document. Every word, number and address here is invented.

Run: python -m unittest tests.test_bopomofo_export
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import random
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_taught_row import SENTENCE, WRONG, Hates, Source, engine, lexicon, row_of  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import bopomofo_export as be  # noqa: E402
from whispernib import bopomofo_taught, config_models, lock_rests  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import input_method_words as imw  # noqa: E402
from whispernib.lexicon import split_syllable  # noqa: E402
from whispernib.own_terms import OwnTerms, typed_reading  # noqa: E402
from whispernib.terms import Term  # noqa: E402

W = '\u3000'                    # an empty slot
MARK = b'\xff\xfe'
ZHAN = f'雲杉筆  {W}ㄩㄣˊ ㄕ{W}ㄢˉ ㄅㄧ{W}ˇ   \r\n'
MULAN = f'沐嵐坊  ㄇㄨ{W}ˋ ㄌ{W}ㄢˊ ㄈ{W}ㄤˉ  \r\n'      # two spaces at the end: an imported word
HE = f'湛予禾  ㄓ{W}ㄢˋ {W}ㄩ{W}ˇ ㄏ{W}ㄜˊ   \r\n'
KEY = '沐嵐坊    (mlf)\r\n'      # a word with a shortcut key has no sound
ODD = '雲杉筆\tㄩㄣˊ\r\n'


def exported(*lines):
    return MARK + ''.join(lines).encode('utf-16-le')


# -- the form of ASUS Smart Input (#521): the sounds of a word are written together, each ends with its tone --
ASUS_HE = {'t': '湛予禾', 'b': 'ㄓㄢˋㄩˇㄏㄜˊ'}
ASUS_MULAN = {'t': '沐嵐坊', 'b': 'ㄇㄨˋㄌㄢˊㄈㄤˉ'}
ASUS_ZHAN = {'t': '雲杉筆', 'b': 'ㄩㄣˊㄕㄢˉㄅㄧˇ'}
ASUS_BA = {'t': '兮安吧', 'b': 'ㄒㄧˉㄢˉㄅㄚ˙'}
PRIVATE = ('0900-000-000', 'Z999999999', '虛構市假想路0號', 'qqsecretkey', 'zzsecretword')
SHORTCUT = [{'key': 'qqsecretkey', 'value': text} for text in PRIVATE[:3]]
ENGLISH = [{'t': 'zzsecretword'}]


def asus(*entries, **parts):
    """The file as the program writes it: no mark, no line end behind it."""
    document = {'schemaVersion': 1, 'personal-ch': list(entries or (ASUS_HE,)), 'personal-en': ENGLISH,
                'shortcut': SHORTCUT}
    document.update(parts)
    return json.dumps(document, ensure_ascii=False, indent=2).replace('\n', '\r\n').encode()


class Shape(unittest.TestCase):
    """The rows of the table that are about what stands in the file."""

    def read(self, *lines):
        return be.read_lines(''.join(lines))

    def test_words_with_their_sounds(self):
        self.assertEqual(self.read(ZHAN, MULAN, HE), ({
            '雲杉筆': ('yun2 shan1 bi3',), '沐嵐坊': ('mu4 lan2 fang1',), '湛予禾': ('zhan4 yu3 he2',)}, 3, 0))

    def test_a_word_with_two_sounds_keeps_both(self):
        words, _, _ = self.read(MULAN, MULAN, f'沐嵐坊  ㄇㄨ{W}ˋ ㄌ{W}ㄢˊ ㄈ{W}ㄤˊ   \r\n')
        self.assertEqual(words, {'沐嵐坊': ('mu4 lan2 fang1', 'mu4 lan2 fang2')})

    def test_what_the_row_cannot_offer_fits_and_is_passed_over(self):
        one = f'湛  ㄓ{W}ㄢˋ   \r\n'
        five = f'湛湛湛湛湛  {" ".join([f"ㄓ{W}ㄢˋ"] * 5)}   \r\n'
        latin = f'湛a  ㄓ{W}ㄢˋ ㄟ{W}{W}ˋ   \r\n'
        self.assertEqual(self.read(one, five, KEY), ({}, 3, 0))
        words, _, _ = self.read(latin)
        self.assertEqual(words, {})

    def test_lines_that_do_not_fit_are_counted_and_not_guessed_at(self):
        for line in (ODD, '雲杉筆\r\n', '雲杉筆  \r\n', '雲杉筆   \r\n', f'雲杉筆,ㄓ{W}ㄢˋ\r\n',
                     f'雲杉筆  ㄓ{W}ㄢˋ   \r\n',                               # one sound for three characters
                     f'湛予  ㄢㄓ{W}ˋ {W}ㄩ{W}ˇ   \r\n',                       # not in its slot
                     f'湛予  {W}{W}{W}ˋ {W}ㄩ{W}ˇ   \r\n',                     # no syllable
                     f'湛予  ㄅ{W}{W}ˋ {W}ㄩ{W}ˇ   \r\n',
                     f'湛予  ㄓ{W}ㄢ {W}ㄩ{W}   \r\n',                         # no tone
                     '湛' * 5000 + '\r\n'):
            with self.subTest(line=line[:20]):
                self.assertEqual(self.read(line, HE), ({'湛予禾': ('zhan4 yu3 he2',)}, 1, 1))

    def test_empty_lines_are_no_lines(self):
        self.assertEqual(self.read('\r\n', HE, '\r\n')[1:], (1, 0))


class Sounds(unittest.TestCase):
    def test_a_syllable_is_the_one_of_the_dictionary(self):
        for bopomofo, pinyin in (
                (f'ㄓ{W}{W}ˉ', 'zhi1'), (f'ㄙ{W}{W}ˇ', 'si3'), (f'ㄖ{W}{W}ˋ', 'ri4'), (f'{W}ㄧ{W}ˉ', 'yi1'),
                (f'{W}ㄨ{W}ˇ', 'wu3'), (f'{W}ㄩ{W}ˊ', 'yu2'), (f'{W}ㄧㄚˊ', 'ya2'), (f'{W}ㄧㄝˇ', 'ye3'),
                (f'{W}ㄧㄡˇ', 'you3'), (f'ㄌㄧㄡˊ', 'liu2'), (f'{W}ㄧㄣˉ', 'yin1'), (f'{W}ㄧㄥˉ', 'ying1'),
                (f'ㄒㄧㄥˊ', 'xing2'), (f'{W}ㄨㄟˋ', 'wei4'), (f'ㄉㄨㄟˋ', 'dui4'), (f'{W}ㄨㄣˊ', 'wen2'),
                (f'ㄌㄨㄣˊ', 'lun2'), (f'{W}ㄨㄥˉ', 'weng1'), (f'ㄉㄨㄥˉ', 'dong1'), (f'ㄌㄩ{W}ˇ', 'lv3'),
                (f'ㄐㄩ{W}ˊ', 'ju2'), (f'ㄒㄩㄝˊ', 'xue2'), (f'{W}ㄩㄝˋ', 'yue4'), (f'ㄑㄩㄢˊ', 'quan2'),
                (f'{W}ㄩㄢˊ', 'yuan2'), (f'ㄐㄩㄣˉ', 'jun1'), (f'{W}ㄩㄣˊ', 'yun2'), (f'ㄒㄩㄥˊ', 'xiong2'),
                (f'{W}ㄩㄥˇ', 'yong3'), (f'{W}{W}ㄦˋ', 'er4'), (f'{W}{W}ㄢˉ', 'an1'), (f'ㄅ{W}ㄛˉ', 'bo1'),
                (f'ㄍㄨㄛˊ', 'guo2'), (f'ㄉ{W}ㄜ˙', 'de5'), (f'ㄗ{W}ㄟˊ', 'zei2'), (f'ㄍㄨㄤˉ', 'guang1')):
            with self.subTest(pinyin):
                spelt = be.pinyin_of(bopomofo)
                self.assertEqual((split_syllable(spelt), spelt[-1]), (split_syllable(pinyin), pinyin[-1]))
                self.assertIsNotNone(typed_reading(spelt), 'and the index takes it')

    def test_what_is_no_syllable(self):
        for text in (f'{W}{W}{W}ˉ', f'ㄅ{W}{W}ˉ', f'ㄐ{W}{W}ˉ', f'{W}ㄧㄟˉ', f'{W}ㄩㄚˉ', f'ㄐ{W}ㄚˉ'):
            self.assertIsNone(be.pinyin_of(text), text)

    def test_every_syllable_that_is_taken_is_taken_by_the_index(self):
        initials, medials, finals = [W, *be.INITIALS], [W, *'ㄧㄨㄩ'], [W, *be.FINALS]
        spelt = [be.pinyin_of(a + b + c + 'ˉ') for a in initials for b in medials for c in finals]
        taken = [s for s in spelt if s is not None]
        self.assertGreater(len(taken), 400)
        self.assertEqual([s for s in taken if typed_reading(s) is None], [])


class Encoding(unittest.TestCase):
    def test_the_export_as_it_is_known(self):
        self.assertEqual(be.read_bytes(exported(HE)), ({'湛予禾': ('zhan4 yu3 he2',)}, 1, 0))
        self.assertEqual(be.read_bytes(exported(HE, ODD))[1:], (1, 1), 'the lines that fit')

    def test_utf_8_with_and_without_a_mark_when_every_line_fits(self):
        for mark in (b'', b'\xef\xbb\xbf'):
            with self.subTest(mark):
                self.assertEqual(be.read_bytes(mark + (HE + KEY).encode()), ({'湛予禾': ('zhan4 yu3 he2',)}, 2, 0))
                with self.assertRaises(imw.UnknownForm):
                    be.read_bytes(mark + (HE + ODD).encode())

    def test_another_form_is_refused_and_the_error_holds_nothing_of_it(self):
        for data in (exported(ODD), 'name,雲杉筆\r\n'.encode(), 'name,雲杉筆\r\n'.encode('cp950'),
                     b'\xfe\xff' + HE.encode('utf-16-be'), b'\x89PNG\r\n\x1a\n', random.Random(1).randbytes(5000)):
            with self.subTest(data[:4]), self.assertRaises(imw.UnknownForm) as caught:
                be.read_bytes(data)
            error = caught.exception
            self.assertIsNone(error.__cause__)
            self.assertTrue(error.__context__ is None or error.__suppress_context__)
            self.assertNotIn('杉', repr(error))

    def test_no_line_at_all_is_no_other_form(self):
        for data in (b'', MARK, b'\xef\xbb\xbf'):
            self.assertEqual(be.read_bytes(data), ({}, 0, 0))

    def test_any_bytes_give_words_or_a_form_that_is_not_known(self):
        rng, seen, good = random.Random(439), set(), exported(ZHAN, MULAN, HE, KEY)
        for _ in range(3000):
            some = bytearray(good[:rng.randrange(1, len(good) + 1)] if rng.random() < 0.3 else good)
            for _ in range(rng.randrange(1, 6)):
                some[rng.randrange(len(some))] = rng.randrange(256)
            try:
                be.read_bytes(bytes(some))
                seen.add('words')
            except imw.UnknownForm:
                seen.add('refused')
        self.assertEqual(seen, {'words', 'refused'}, 'control: both happen')

    def test_more_words_than_anybody_teaches(self):
        with mock.patch.object(be, 'MAX_WORDS', 2):
            self.assertEqual(be.read_bytes(exported(HE, MULAN))[1], 2, 'control')
            with self.assertRaises(imw.UnknownForm):
                be.read_bytes(exported(HE, MULAN, ZHAN))


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, 'words.txt')
        self.chosen = self.path
        self.now = 100.0
        self.source = be.BopomofoWords(lambda: self.chosen, clock=lambda: self.now)
        self.said = io.StringIO()
        self.addCleanup(self.join)

    def join(self):
        for thread in threading.enumerate():
            if thread.name == be.THREAD:
                thread.join(20)

    def write(self, *lines, data=None, path=None):
        """As the tool does it: into the same file."""
        with open(path or self.path, 'wb') as f:
            f.write(exported(*lines) if data is None else data)

    def state(self):
        """The state after a look that has ended."""
        with contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
            self.source.state()
            assert_within(self, lambda: not self.source.busy(), 'the end of the look', pump=sleep_pump)
            return self.source.held()

    def words(self):
        """The state and the words after a look; no other look follows it."""
        state = self.state()
        return state, [t.text for t in (self.source._file.held[0] if self.source._file else ())]


class TheSource(Files):
    """The rows of the table that are about the file on the disk."""

    def test_no_file_chosen_opens_and_asks_nothing(self):
        self.write(HE)
        for nothing in (None, ''):
            self.chosen = nothing
            with mock.patch.object(be, 'open_shared', side_effect=AssertionError('opened')), \
                    mock.patch.object(be.threading, 'Thread') as thread:
                self.assertEqual((self.source.terms(), self.source.state()), ((), be.State('none')))
            self.assertFalse(thread.called)

    def test_the_terms(self):
        self.write(HE, ODD)
        self.assertEqual(self.words(), (be.State('read', 1, 1), ['湛予禾']))
        self.assertEqual(self.source.terms(),
                         (Term('湛予禾', 0.0, ('zhan4 yu3 he2',), 'input method', None, True),))

    def test_the_same_object_until_a_new_export_into_the_same_file(self):
        self.write(HE)
        self.words()
        first = self.source.terms()
        with mock.patch.object(be, 'open_shared') as opened:
            self.assertEqual(self.state().kind, 'read')
        self.assertFalse(opened.called)
        self.assertIs(self.source.terms(), first)
        self.state()                # (the look of `terms` has ended before the file changes)
        self.write(HE, MULAN)
        self.assertEqual(self.words(), (be.State('read', 2), ['湛予禾', '沐嵐坊']))

    def test_half_a_file_keeps_the_words_of_before(self):
        whole = exported(HE, MULAN, ZHAN)
        for size in (0, 1, 2, 3, 10, len(whole) // 2, len(whole) - 1, len(whole) - 2):
            with self.subTest(size):
                self.write(HE)
                self.assertEqual(self.words(), (be.State('read', 1), ['湛予禾']))
                self.write(data=whole[:size])
                self.assertEqual(self.words(), (be.State('cut', 1), ['湛予禾']))
                self.write(data=whole)
                self.assertEqual(self.words()[0], be.State('read', 3))

    def test_half_a_file_that_ends_with_a_whole_line_is_read_again_when_it_is_finished(self):
        """#477: nothing shows that such a half is not all of it, so it is taken. The next look at the finished
        file reads it, without a wait, although the clock of the disk has not moved in between."""
        self.write(HE, MULAN, ZHAN)
        self.words()
        with open(self.path, 'wb') as f:
            f.write(exported(HE, MULAN))
            f.flush()
            half = os.stat(self.path)
            self.assertEqual(self.words(), (be.State('read', 2), ['湛予禾', '沐嵐坊']))
            f.write(exported(ZHAN)[len(MARK):])
        os.utime(self.path, ns=(half.st_atime_ns, half.st_mtime_ns))
        self.assertEqual(self.words(), (be.State('read', 3), ['湛予禾', '沐嵐坊', '雲杉筆']))

    def test_half_a_file_that_stays_so_is_taken_as_it_is(self):
        self.write(data=exported(HE, MULAN)[:-4])
        self.assertEqual(self.state(), be.State('cut'))
        self.now += be.SETTLED_S - 1
        self.assertEqual(self.state(), be.State('cut'))
        self.now += 1
        self.assertEqual(self.state(), be.State('read', 2), 'only the last line end is missing')

    def test_a_file_that_goes_on_growing_is_not_taken(self):
        whole = exported(*[HE] * 40)
        for size in range(101, 1100, 100):
            self.write(data=whole[:size])
            self.assertEqual(self.state().kind, 'cut')
            self.now += be.SETTLED_S - 1

    def test_no_words_left_is_believed_whichever_way_the_tool_writes_that(self):
        """Not known: 0 bytes, or the mark alone. Both can also be the begin of an export."""
        for nothing in (b'', MARK):
            with self.subTest(nothing):
                self.write(HE)
                self.words()
                self.write(data=nothing)
                self.assertEqual(self.words(), (be.State('cut', 1), ['湛予禾']))
                self.now += be.SETTLED_S
                self.assertEqual(self.words(), (be.State('read', 0), []))

    def test_written_while_it_is_read(self):
        self.write(HE)
        self.words()
        self.write(HE, HE)
        real = be.open_shared

        def slowly(path):
            f = real(path)
            self.write(HE, MULAN, ZHAN)
            return f
        with mock.patch.object(be, 'open_shared', slowly):
            self.assertEqual(self.words(), (be.State('cut', 1), ['湛予禾']))
        self.assertEqual(self.words()[0], be.State('read', 3))

    def test_written_while_it_is_read_with_the_same_size(self):
        self.write(HE)
        self.words()
        other = HE.replace('湛', '沐')
        self.write(HE, ODD)
        real = be.open_shared

        def slowly(path):
            f = io.BytesIO(real(path).read())       # the old bytes, and then the new file
            self.write(other, ODD)
            os.utime(path, ns=(1, 1))
            return f
        with mock.patch.object(be, 'open_shared', slowly):
            self.assertEqual(self.words(), (be.State('cut', 1), ['湛予禾']))
        self.assertEqual(self.words(), (be.State('read', 1, 1), ['沐予禾']))

    def test_a_size_that_the_system_shows_late(self):
        """Not known: whether Windows shows the size while the tool still writes. If not, the bytes are more
        than the size says, and the words are taken when it agrees or nothing moves any more."""
        self.write(HE)
        old = os.stat(self.path)
        self.write(HE, MULAN)
        real = os.stat
        with mock.patch.object(be.os, 'stat', lambda p, **k: old if p == self.path else real(p, **k)):
            self.assertEqual(self.state(), be.State('cut'))
            self.now += be.SETTLED_S
            self.assertEqual(self.state(), be.State('read', 2))
        self.assertEqual(self.state(), be.State('read', 2))

    def test_the_file_can_be_replaced_and_deleted_while_it_is_read(self):
        self.write(HE)
        with mock.patch.object(be, 'open_shared', wraps=imw.open_shared) as opened:
            self.state()
        opened.assert_called_once_with(self.path)       # its shares are pinned in test_input_method_words

    def test_a_file_that_is_gone_and_comes_back(self):
        self.write(HE)
        self.words()
        away = self.path + '.away'
        os.rename(self.path, away)
        self.assertEqual(self.words(), (be.State('gone', 1), ['湛予禾']))
        os.rename(away, self.path)
        self.assertEqual(self.words(), (be.State('read', 1), ['湛予禾']))
        self.assertEqual(self.said.getvalue(), '', 'no fault of ours')

    def test_a_drive_that_is_away_from_the_start(self):
        self.chosen = os.path.join(self.tmp, 'no', 'such', 'folder', 'words.txt')
        self.assertEqual(self.words(), (be.State('gone'), []))

    def test_a_file_that_cannot_be_opened(self):
        self.write(HE)
        self.words()
        self.write(HE, MULAN)
        with mock.patch.object(be, 'open_shared', side_effect=PermissionError(13, '湛予禾', self.path)):
            self.assertEqual(self.words(), (be.State('unreadable', 1), ['湛予禾']))
            self.state()
        self.assertEqual(self.said.getvalue().count('PermissionError'), 1, 'said once')
        self.assertEqual(self.words()[0], be.State('read', 2), 'and tried again')

    def test_another_form_takes_the_words_away(self):
        self.write(HE)
        self.words()
        self.write(ODD, ODD)
        self.assertEqual(self.words(), (be.State('unknown'), []))

    def test_a_very_large_file_is_not_opened(self):
        self.write()
        os.truncate(self.path, be.MAX_BYTES + 1)
        with mock.patch.object(be, 'open_shared', side_effect=AssertionError('opened')):
            self.assertEqual(self.state(), be.State('unknown'))
        self.assertEqual(self.said.getvalue(), '')

    def test_what_is_no_file(self):
        self.chosen = self.tmp
        self.assertEqual(self.state(), be.State('unknown'))
        if hasattr(os, 'mkfifo'):
            os.mkfifo(self.path)
            self.chosen = self.path
            self.assertEqual(self.state(), be.State('unknown'))

    def test_another_file_and_none_forget_the_words(self):
        self.write(HE)
        self.words()
        other = os.path.join(self.tmp, 'other.txt')
        self.write(MULAN, path=other)
        self.chosen = other
        self.assertEqual(self.words(), (be.State('read', 1), ['沐嵐坊']))
        self.chosen = os.path.join(self.tmp, 'none.txt')
        self.assertEqual(self.words(), (be.State('gone'), []))
        self.chosen = None
        self.assertEqual((self.source.terms(), self.source.state()), ((), be.State('none')))


class TheAsusForm(unittest.TestCase):
    def refused(self, data):
        with self.assertRaises(imw.UnknownForm) as caught:
            be.read_bytes(data)
        return caught.exception

    def test_the_words_with_their_sounds(self):
        data = asus(ASUS_HE, ASUS_MULAN, ASUS_ZHAN, ASUS_BA)
        self.assertEqual(be.read_bytes(data), ({
            '湛予禾': ('zhan4 yu3 he2',), '沐嵐坊': ('mu4 lan2 fang1',), '雲杉筆': ('yun2 shan1 bi3',),
            '兮安吧': ('xi1 an1 ba5',)}, 4, 0))
        self.assertFalse(be.looks_cut(data), 'there is no line end behind it')
        for around in (b' \r\n\t' + data, data + b'\r\n'):
            self.assertEqual(be.read_bytes(around), be.read_bytes(data))
            self.assertFalse(be.looks_cut(around))

    def test_the_parts_that_are_not_used_can_be_anything(self):
        twice = asus().replace(b'"shortcut": [', b'"shortcut": [{"a": 1, "a": 2}, ')
        self.assertIn(b'"a": 2', twice, 'control')
        for data in (twice, asus(shortcut=None), asus(shortcut='x', **{'personal-en': 7}),
                     json.dumps({'schemaVersion': 1, 'personal-ch': [ASUS_HE]}).encode()):
            self.assertEqual(be.read_bytes(data), ({'湛予禾': ('zhan4 yu3 he2',)}, 1, 0))

    def test_a_word_with_two_sounds_keeps_both(self):
        other = {'t': '沐嵐坊', 'b': 'ㄇㄨˋㄌㄢˊㄈㄤˊ'}
        self.assertEqual(be.read_bytes(asus(ASUS_MULAN, ASUS_MULAN, other)),
                         ({'沐嵐坊': ('mu4 lan2 fang1', 'mu4 lan2 fang2')}, 3, 0))

    def test_what_the_row_cannot_offer_fits_and_is_passed_over(self):
        five = {'t': '湛' * 5, 'b': 'ㄓㄢˋ' * 5}
        entries = ({'t': '湛', 'b': 'ㄓㄢˋ'}, five, {'t': '湛a', 'b': 'whatever'}, {'t': '', 'b': ''})
        self.assertEqual(be.read_bytes(asus(*entries)), ({}, 4, 0))

    def test_no_words_is_a_good_file(self):
        self.assertEqual(be.read_bytes(asus(**{'personal-ch': []})), ({}, 0, 0))

    def test_one_wrong_entry_refuses_the_whole_file(self):
        good = {'t': '湛予', 'b': 'ㄓㄢˋㄩˇ'}
        self.assertEqual(be.read_bytes(asus(ASUS_HE, good))[1], 2, 'control: the same file without the fault')
        for what, entry in (
                ('one sound for two characters', {'t': '湛予', 'b': 'ㄓㄢˋ'}),
                ('three sounds for two', {'t': '湛予', 'b': 'ㄓㄢˋㄩˇㄏㄜˊ'}),
                ('no sound', {'t': '湛予', 'b': ''}),
                ('no tone at the end', {'t': '湛予', 'b': 'ㄓㄢˋㄩ'}),
                ('a tone alone', {'t': '湛予', 'b': 'ˋㄩˇ'}),
                ('signs in another order', {'t': '湛予', 'b': 'ㄢㄓˋㄩˇ'}),
                ('a sign twice', {'t': '湛予', 'b': 'ㄓㄓㄢˋㄩˇ'}),
                ('a blank between', {'t': '湛予', 'b': 'ㄓㄢˋ ㄩˇ'}),
                ('the empty slot written', {'t': '湛予', 'b': f'ㄓ{W}ㄢˋㄩˇ'}),
                ('other letters', {'t': '湛予', 'b': 'zhan4yu3'}),
                ('very long', {'t': '湛予', 'b': 'ㄓㄢˋ' * 100_000}),
                ('a key too many', {'t': '湛予', 'b': 'ㄓㄢˋㄩˇ', 'x': 1}),
                ('a key missing', {'t': '湛予'}),
                ('other keys', {'t': '湛予', 'c': 'ㄓㄢˋㄩˇ'}),
                ('the word is no text', {'t': 5, 'b': 'ㄓㄢˋㄩˇ'}),
                ('the sound is no text', {'t': '湛予', 'b': None}),
                ('the sound is no text for a word left out', {'t': '湛', 'b': ['ㄓㄢˋ']}),
                ('no object', ['湛予', 'ㄓㄢˋㄩˇ']),
                ('a text', '湛予')):
            with self.subTest(what):
                self.refused(asus(ASUS_HE, entry))

    def test_a_few_words_with_a_sound_that_is_not_known_are_left_out_and_counted(self):
        odd = {'t': '湛予', 'b': 'ㄅˋㄩˇ'}
        for n in range(1, be.MOST_ODD + 1):
            self.assertEqual(be.read_bytes(asus(ASUS_HE, *[odd] * n)), ({'湛予禾': ('zhan4 yu3 he2',)}, 1, n))
        self.refused(asus(ASUS_HE, *[odd] * (be.MOST_ODD + 1)))

    def test_what_is_no_export_is_refused(self):
        self.assertEqual(be.read_bytes(asus())[1], 1, 'control')
        whole = asus().decode()
        for what, data in (
                ('no version', json.dumps({'personal-ch': [ASUS_HE]}).encode()),
                ('version 2', asus(schemaVersion=2)),
                ('version true', asus(schemaVersion=True)),
                ('version 1.0', asus(schemaVersion=1.0)),
                ('version "1"', asus(schemaVersion='1')),
                ('no personal-ch', json.dumps({'schemaVersion': 1, 'personal-en': []}).encode()),
                ('personal-ch is no list', asus(**{'personal-ch': {}})),
                ('personal-ch is null', asus(**{'personal-ch': None})),
                ('personal-ch twice', whole.replace('"personal-en"', '"personal-ch": [], "personal-en"').encode()),
                ('the version twice', whole.replace('"personal-en"', '"schemaVersion": 1, "personal-en"').encode()),
                ('a key twice in an entry', whole.replace('"t": "湛予禾"', '"t": "湛予禾", "t": "湛予禾"').encode()),
                ('an empty object', b'{}'),
                ('a mark before it', b'\xef\xbb\xbf' + asus()),
                ('not UTF-8', whole.encode('cp950')),
                ('something behind it', asus() + b'x'),
                ('two documents', asus() + asus()),
                ('nested deeply', b'{"a": ' + b'[' * 200_000 + b']' * 200_000 + b'}'),
                ('nested deeply and cut', b'{"a": ' + b'[' * 200_000),
                ('a number too long', b'{"a": ' + b'9' * 10_000 + b'}')):
            with self.subTest(what):
                self.refused(data)
                be.looks_cut(data)          # does not raise

    def test_a_file_cut_at_any_byte_looks_cut_and_is_no_shorter_good_one(self):
        data = asus(ASUS_HE, ASUS_MULAN, ASUS_BA)
        for size in range(1, len(data)):
            self.assertTrue(be.looks_cut(data[:size]), size)
            try:
                words, fit, _odd = be.read_bytes(data[:size])
            except imw.UnknownForm:
                continue
            self.fail(f'read at {size}: {len(words)} words, {fit} entries')

    def test_more_words_than_anybody_teaches(self):
        with mock.patch.object(be, 'MAX_WORDS', 2):
            self.assertEqual(be.read_bytes(asus(ASUS_HE, ASUS_MULAN, ASUS_HE))[1], 3, 'control')
            self.refused(asus(ASUS_HE, ASUS_MULAN, ASUS_ZHAN))


class TheAsusFile(Files):
    """#521: the file on the disk, and what must never be seen of it."""

    PIECES = (*PRIVATE, '湛', '沐', 'ㄓ', 'ㄇ', 'zhan4', 'mu4')

    def check(self, texts, what):
        for text in texts:
            for piece in self.PIECES:
                self.assertNotIn(piece, text, what)

    def of_the_error(self, data):
        """Every text of the error that `read_bytes` raises; () when it raises none."""
        try:
            be.read_bytes(data)
        except Exception as error:      # any: a fault that nobody thought of must hold nothing either
            return (str(error), repr(error), repr(error.args), repr(error.__context__), repr(error.__cause__),
                    repr(getattr(error, '__notes__', None)))
        return ()

    def test_the_words_and_nothing_of_the_other_parts(self):
        self.write(data=asus(ASUS_HE, ASUS_MULAN))
        self.assertEqual(self.words(), (be.State('read', 2), ['湛予禾', '沐嵐坊']))
        for piece in PRIVATE:
            self.assertIn(piece.encode(), asus(), 'control: they are in the file')
            self.assertNotIn(piece, repr((self.source._file.held, self.said.getvalue())))

    def test_nothing_gets_out_of_a_file_that_is_cut_or_broken(self):
        whole = asus(ASUS_HE, ASUS_MULAN)
        broken = asus(ASUS_HE, {'t': '沐嵐坊', 'b': 'ㄇㄨˋ'})
        other = asus(ASUS_HE, {'t': '沐嵐坊', 'b': 'ㄇㄨˋ', 'x': '0900-000-000'})
        for name, data in (('whole', whole), ('broken', broken), ('other', other)):
            for size in range(len(data) + 1):
                some = data[:size]
                self.check(self.of_the_error(some), f'{name} at {size}')
                self.write(data=some)
                self.source = be.BopomofoWords(lambda: self.chosen, clock=lambda: self.now)
                for _ in range(2):      # the second look: after it has stood still long enough
                    with contextlib.redirect_stdout(self.said), contextlib.redirect_stderr(self.said):
                        self.source._current().look(30)
                    state, terms = self.source.held(), self.source._file.held[0]
                    if state.kind == 'read' and size:
                        self.assertEqual((name, size), ('whole', len(whole)))
                        self.assertEqual([t.text for t in terms], ['湛予禾', '沐嵐坊'])
                    else:
                        self.assertEqual(terms, (), f'{name} at {size}')
                    self.check((repr(state),), name)
                    self.now += be.SETTLED_S
        self.check((self.said.getvalue(),), 'printed')
        self.assertNotIn(self.tmp, self.said.getvalue())
        self.assertTrue(self.of_the_error(broken), 'control: there is an error to look at')

    def test_a_cut_file_waits_and_is_then_of_another_form(self):
        self.write(data=asus(ASUS_HE))
        self.assertEqual(self.words(), (be.State('read', 1), ['湛予禾']))
        self.write(data=asus(ASUS_HE, ASUS_MULAN)[:-1])
        self.assertEqual(self.words(), (be.State('cut', 1), ['湛予禾']))
        self.now += be.SETTLED_S
        self.assertEqual(self.words(), (be.State('unknown'), []))
        self.write(data=asus(ASUS_HE, ASUS_MULAN))
        self.assertEqual(self.words(), (be.State('read', 2), ['湛予禾', '沐嵐坊']))


class NothingGetsOut(Files):
    """No word, sound, line or path in the log or in an error, and no fault gets out (#439)."""

    PIECES = '湛', '杉', '沐', 'ㄓ', 'ㄩ', 'zhan', 'mu4', 'mlf'

    def check_said(self):
        for piece in (*self.PIECES, self.tmp, os.path.basename(self.path)):
            self.assertNotIn(piece, self.said.getvalue())

    def test_every_kind_of_file(self):
        whole = exported(HE, MULAN, KEY, ODD)
        for data in (whole, whole[:-3], exported(ODD), HE.encode(), (HE + ODD).encode(), HE.encode('cp950', 'replace'),
                     MARK + b'\x00\xd8' * 9 + HE.encode('utf-16-le')):
            self.write(data=data)
            self.state()
            self.now += be.SETTLED_S
            self.state()
        self.check_said()

    def test_an_error_that_nobody_thought_of(self):
        self.write(HE)
        for error in (IndexError('湛予禾'), MemoryError(), RecursionError('湛予禾'),
                      UnicodeDecodeError('utf-8', '湛予禾'.encode(), 0, 1, '湛予禾')):
            self.source = be.BopomofoWords(lambda: self.chosen, clock=lambda: self.now)
            with self.subTest(type(error).__name__), mock.patch.object(be, 'read_bytes', side_effect=error):
                self.assertEqual(self.state(), be.State('unreadable'))
                self.assertIn(type(error).__name__, self.said.getvalue())
            self.assertEqual(self.state(), be.State('read', 1), 'and it is tried again')
        self.check_said()

    def test_a_setting_that_cannot_be_asked_and_a_thread_that_does_not_start(self):
        self.source = be.BopomofoWords(mock.Mock(side_effect=RuntimeError('湛予禾')))
        self.assertEqual((self.source.terms(), self.source.state()), ((), be.State('none')))
        self.write(HE)
        self.source = be.BopomofoWords(lambda: self.chosen)
        with mock.patch.object(be.threading, 'Thread', side_effect=RuntimeError('湛予禾')), \
                contextlib.redirect_stdout(self.said):
            self.assertEqual((self.source.terms(), self.source.state().count), ((), 0))
        self.assertEqual(self.state(), be.State('read', 1))
        self.check_said()


class APathThatHangs(Files):
    """A network drive that does not answer: the reader never returns."""

    def setUp(self):
        super().setUp()
        self.release, self.inside = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)       # before `join`
        real = be.open_shared

        def hangs(path):
            if path == self.path:
                self.inside.set()
                self.release.wait(120)
            return real(path)
        patch = mock.patch.object(be, 'open_shared', hangs)
        patch.start()
        self.addCleanup(patch.stop)
        self.write(HE)

    def test_who_asks_is_let_go_and_one_look_is_enough(self):
        waits = []
        real = threading.Event.wait

        def wait(event, timeout=None):
            if event is not self.release:
                waits.append(timeout)
            return real(event, timeout)
        self.assertEqual(self.source.state(wait=0), be.State('reading'))
        self.assertTrue(self.inside.wait(20))
        with mock.patch.object(threading.Event, 'wait', wait), \
                mock.patch.object(be.threading, 'Thread') as second:
            for _ in range(5):
                self.assertEqual((self.source.terms(), self.source.state()), ((), be.State('reading')))
        self.assertFalse(second.called)
        self.assertEqual(waits, [be.WAIT_S], 'only the first one waits, and not longer')
        self.assertLessEqual(be.WAIT_S, 0.1)

    def test_another_file_is_read_meanwhile_and_the_late_words_go_nowhere(self):
        self.source.state(wait=0)
        self.assertTrue(self.inside.wait(20))
        self.chosen = os.path.join(self.tmp, 'other.txt')
        self.write(MULAN, path=self.chosen)
        self.assertEqual(self.words(), (be.State('read', 1), ['沐嵐坊']))
        self.release.set()
        self.join()
        self.assertEqual(self.words(), (be.State('read', 1), ['沐嵐坊']))

    def test_the_program_ends_meanwhile(self):
        code = ('import sys, threading\n'
                f'sys.path.insert(0, {os.path.join(REPO, "src")!r})\n'
                'from whispernib import bopomofo_export as be\n'
                'inside = threading.Event()\n'
                'def hangs(path):\n'
                '    inside.set()\n'
                '    threading.Event().wait()\n'
                'be.open_shared = hangs\n'
                f'source = be.BopomofoWords(lambda: {self.path!r})\n'
                'print(source.state().kind, inside.wait(20), source.busy())\n')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.split(), done.stderr), (0, ['reading', 'True', 'True'], ''))


class TheSound(unittest.TestCase):
    """The sound of the file stands alone; Chewing's words and the person's own ones keep today's rows."""

    def test_a_term_that_sounds_only_as_it_says(self):
        said = ('mu4 lan2 fang2',)      # 沐坊坊 taught as 木藍房
        for only, others in ((False, True), (True, False)):
            term = Term('沐坊坊', 0.0, said, 'input method', None, only)
            with self.subTest(only=only):
                self.assertEqual(row_of(engine(term).suggest(SENTENCE, *WRONG)).text, '沐坊坊')
                terms = OwnTerms(lexicon(), (term,))
                self.assertEqual(bool(terms.sounding_like(lexicon(), '沐房房')), others)

    def test_without_a_reading_it_still_sounds_like_its_characters(self):
        term = Term('沐嵐坊', 0.0, (), 'input method', None, True)
        self.assertEqual(row_of(engine(term).suggest(SENTENCE, *WRONG)).text, '沐嵐坊')

    def test_the_rows_of_the_others_are_those_of_before(self):
        self.assertIs(Term('沐嵐坊', 0.0, (), 'user').sounds_only_so, False)
        places = [(a, b) for a in range(6) for b in range(a, 7)]
        plain = ('沐嵐坊', '沐嵐', Term('沐坊坊', 0.0, ('mu4 lan2 fang2',), 'user'))
        alone, beside = imw.TaughtWords(Source(*plain)), imw.TaughtWords(Source(*plain), Source())
        for a, b in places:
            before = engine(*plain).suggest(SENTENCE, a, b)
            for source in (alone, beside):
                made = hc.CandidateEngine(lexicon, lambda: Hates(), taught=source)
                self.assertEqual(made.suggest(SENTENCE, a, b), before)


class BothSources(unittest.TestCase):
    def test_the_words_of_both_and_the_same_object_until_one_changes(self):
        first, second = Source('沐嵐坊'), Source()
        both = imw.TaughtWords(first, second)
        self.assertIs(both.terms(), first.now)
        second.now = (Term('湛予禾', 0.0, (), 'input method'),)
        joined = both.terms()
        self.assertEqual([t.text for t in joined], ['沐嵐坊', '湛予禾'])
        self.assertIs(both.terms(), joined)
        first.now = ()
        self.assertIs(both.terms(), second.now)

    def test_the_engine_asks_all_of_them_for_the_row(self):
        made = hc.default_engine()
        self.assertEqual(made._federation.sources[2].source.sources,
                         (imw.default_words(), bopomofo_taught.default_words(), be.default_words()))


class TheSetting(unittest.TestCase):
    def test_it_is_a_place_on_this_computer_and_empty_at_first(self):
        self.assertIsNone(config_models.Misc().bopomofo_export)
        for setting in (be.SETTING, be.SWITCH):
            meta = config_models.field_meta(setting)
            self.assertEqual((meta['apply'], meta['portability'], meta['hidden'], meta['platforms']),
                             ('live', config_models.MACHINE, True, ['win32']))

    def test_it_counts_on_windows_only(self):
        path = 'C:\\words.txt'
        for platform, on, chosen, used in (('win32', True, path, path), ('win32', False, path, None),
                                           ('linux', True, None, None)):
            values = {be.SETTING: path, be.SWITCH: on}
            with mock.patch('whispernib.utils.ConfigManager.get_config_value', side_effect=lambda *k: values[k]), \
                    mock.patch.object(config_models, 'current_environment',
                                      return_value=config_models.Environment(platform)):
                self.assertEqual((be.offered_here(), be.chosen_file(), be.file_in_use()),
                                 (platform == 'win32', chosen, used))

    def test_a_file_that_was_chosen_before_there_was_a_switch_is_used(self):
        self.assertIs(config_models.Misc.model_validate({'bopomofo_export': 'C:\\words.txt'}).bopomofo_words, True)


class ALargeFile(Files):
    """5,000 words, read on a thread of its own that rests, so that the window goes on (#373)."""

    def test_five_thousand_words(self):
        letters = [chr(0x4e00 + n) for n in range(5000)]
        lines = [f'湛{c}  ㄓ{W}ㄢˋ {W}ㄩ{W}ˇ   \r\n' for c in letters]
        self.write(*lines)
        rests, at_once, threads = [], [], set()
        real = lock_rests._resting

        def resting(items, *args):
            threads.add(threading.current_thread().name)

            def counted():
                for item in items:
                    at_once.append(1)
                    yield item
            return real(counted(), *args)
        with mock.patch.object(lock_rests, '_resting', resting), \
                mock.patch.object(lock_rests._Rests, 'look', lambda _self: rests.append(len(at_once))):
            self.assertEqual(self.state(), be.State('read', 5000))
        self.assertEqual(threads, {be.THREAD}, 'nothing of it on the thread that asks')
        self.assertGreaterEqual(len(at_once), 5000, 'control: the lines went through it')
        self.assertLessEqual(max(b - a for a, b in zip(rests, rests[1:])), 16, 'never far from a rest')


if __name__ == '__main__':
    unittest.main()
