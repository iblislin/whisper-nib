# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#439: the words that a person has taught Chewing, read for the list of candidates
(whispernib.input_method_words). Every word is made up.

`chewing_dat` writes the form of libchewing's trie.asn1; `REAL` is a file that libchewing 0.13.1 wrote.

Run: python -m unittest tests.test_input_method_words
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import base64
import contextlib
import io
import ntpath
import random
import shutil
import struct
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import input_method_words as imw  # noqa: E402
from whispernib import shared_file  # noqa: E402

REAL = base64.b64decode(
    'MIIBZAwEQ0hFVwIBADA3DAzmiJHnmoToqZ7luqsMB1Vua25vd24MB1Vua25vd24MBTAuMC4wDA5jaGV3aW5nIDAuMTMuMQSBoAAA'
    'AAEABgAAAAAABwABAYMAAAAIAAEB0gAAAAkAAQyAAAAACgACDMgAAAAMAAEWGgAAAA0AAh5MAAAAAAAOAAAAAAAPAAEiSAAAAA4A'
    'DgAAAAAAHAAOAAAAAAAQAAEMgAAAACoADgAAAAAAOAAPAAAAAAARAAEBgwAAABIAAQKDAAAARwAQAAAAAAATAAEWGgAAAFcAEwAA'
    'AAAAagATAAAwfTAMDAPkuogCAlN0gAETMAwMA+i4ogICA8aAARswDAwD5aSpAgJ7CYABGzAMDAPnpr4CAicagAETMA0MA+a5mwID'
    'AKZZgAETMA4MBuWkqei4ogIBCoABADARDAnpm7LmnYnnrYYCAQqAAQAwEQwJ5rmb5LqI56a+AgEKgAEA')
REAL_WORDS = ('雲杉筆', '湛予禾')
CSV_LINES = '雲杉筆,ㄩㄣˊ ㄕㄢ ㄅㄧˇ,0\n湛予禾,ㄓㄢˋ ㄩˇ ㄏㄜˊ,10\n沐嵐坊,ㄇㄨˋ ㄌㄢˊ ㄈㄤ,-100\n'


def der(tag, value):
    size = len(value)
    if size < 128:
        return bytes((tag, size)) + value
    length = size.to_bytes((size.bit_length() + 7) // 8, 'big')
    return bytes((tag, 0x80 | len(length))) + length + value


def chewing_dat(*words, version=0, magic=b'CHEW', more=b''):
    phrases = b''.join(der(0x30, der(0x0c, w.encode()) + der(0x02, b'\x0a') + der(0x80, b'\0')) for w in words)
    info = der(0x30, b''.join(der(0x0c, b'x') for _ in range(5)))
    return der(0x30, der(0x0c, magic) + der(0x02, bytes([version])) + info + der(0x04, b'\0' * 8)
               + der(0x30, phrases) + more)


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        return path

    def source(self, on=True):
        self.on = on
        return imw.ChewingWords(lambda: self.on, lambda: imw.places({'CHEWING_USER_PATH': self.tmp}))


class Reading(Folder):
    def test_a_file_that_the_library_wrote(self):
        words = imw.words_of_dat(REAL)
        self.assertLessEqual(set(REAL_WORDS), set(words))
        self.assertIn('湛', words, 'single characters are in it too')
        self.assertEqual(set(imw.read_words(self.write('chewing.dat', REAL))) & set(REAL_WORDS), set(REAL_WORDS))

    def test_the_words_of_the_older_form(self):
        long = tuple(chr(0x4e00 + i) + '杉筆' for i in range(400))       # lengths of two and three bytes
        for words in ((), ('雲杉筆',), long):
            self.assertEqual(imw.words_of_dat(chewing_dat(*words)), list(words))
        self.assertEqual(imw.words_of_dat(chewing_dat('雲杉筆', more=der(0x04, b'new'))), ['雲杉筆'],
                         'what a later version adds at the end is passed over')

    def test_the_words_of_the_text_form_without_the_banned_ones(self):
        self.assertEqual(imw.words_of_csv(CSV_LINES.encode()), ['雲杉筆', '湛予禾'])
        self.assertEqual(imw.words_of_csv(CSV_LINES.replace('\n', '\r\n').encode('utf-8-sig')), ['雲杉筆', '湛予禾'])
        self.assertEqual(imw.words_of_csv('雲杉筆,ㄩㄣˊ ㄕㄢ ㄅㄧˇ\n\n湛予禾,ㄓㄢˋ,x\n'.encode()), ['雲杉筆', '湛予禾'])
        self.assertEqual(imw.words_of_csv(b''), [])

    def test_only_words_that_the_row_can_offer_each_once(self):
        self.assertEqual(imw.usable(['湛', '湛予', '湛予禾', '湛予禾雲', '湛予禾雲杉', 'nib', '湛予a', '湛予']),
                         ('湛予', '湛予禾', '湛予禾雲'))
        self.assertEqual(imw.LENGTHS, hc.TAUGHT_LENGTHS)

    def test_another_form_is_refused_without_a_word_in_the_text(self):
        good = chewing_dat('雲杉筆', '湛予禾')
        for name, data in (('cut', good[:-9]), ('version', chewing_dat('雲杉筆', version=1)),
                           ('magic', chewing_dat('雲杉筆', magic=b'NEWS')), ('text', b'hello, world'), ('empty', b''),
                           ('a list only', der(0x30, b''))):
            with self.subTest(name), self.assertRaises(imw.UnknownForm):
                imw.read_words(self.write('chewing.dat', data))
        for name, data in (('no sound', '雲杉筆\n'.encode()), ('another coding', '雲杉筆,x,0'.encode('big5'))):
            with self.subTest(name), self.assertRaises(imw.UnknownForm) as raised:
                imw.read_words(self.write('v4/user_dict.csv', data))
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(str(raised.exception).isascii())

    def test_a_file_too_long_to_be_one(self):
        with mock.patch.object(imw, 'MAX_BYTES', 10), self.assertRaises(imw.UnknownForm):
            imw.read_words(self.write('chewing.dat', chewing_dat('雲杉筆')))


class Places(unittest.TestCase):
    def on_windows(self, **environ):
        with mock.patch.object(imw.os, 'path', ntpath), mock.patch.object(imw, 'CSV', 'v4\\user_dict.csv'):
            return imw.places(environ, 'win32')

    def test_windows_the_new_form_first(self):
        found = self.on_windows(USERPROFILE='C:\\Users\\u', APPDATA='C:\\R')
        self.assertEqual(found, ['C:\\Users\\u\\Chewing\\v4\\user_dict.csv', 'C:\\R\\Chewing\\v4\\user_dict.csv',
                                 'C:\\Users\\u\\ChewingTextService\\chewing.dat', 'C:\\R\\Chewing\\chewing.dat',
                                 'C:\\R\\chewing\\Chewing\\data\\chewing.dat', 'C:\\Users\\u\\Chewing\\chewing.dat'])

    @unittest.skipIf(sys.platform == 'win32', 'the paths of Linux')
    def test_linux(self):
        self.assertEqual(imw.places({'HOME': '/h'}, 'linux'), [
            '/h/.local/share/chewing/v4/user_dict.csv', '/h/.chewing/v4/user_dict.csv',
            '/h/.chewing/chewing.dat', '/h/.local/share/chewing/chewing.dat'])
        self.assertIn('/x/chewing/chewing.dat', imw.places({'HOME': '/h', 'XDG_DATA_HOME': '/x'}, 'linux'))

    @unittest.skipIf(sys.platform == 'win32', 'the paths of Linux')
    def test_the_variable_of_the_library_goes_before_everything(self):
        self.assertEqual(imw.places({'HOME': '/h', 'CHEWING_USER_PATH': '/c'}, 'linux'),
                         ['/c/v4/user_dict.csv', '/c/chewing.dat'])

    def test_no_folder_known_no_place(self):
        self.assertEqual(imw.places({}, 'linux'), [])
        self.assertEqual(self.on_windows(), [])


class TheOwnerCanSaveMeanwhile(Folder):
    def test_windows_is_asked_to_share_everything(self):
        class Kernel:
            def CreateFileW(self, *args):       # noqa: N802
                self.args = args
                return 77
        kernel, msvcrt = Kernel(), types.SimpleNamespace(open_osfhandle=lambda handle, flags: (handle, flags))
        with mock.patch.dict(sys.modules, msvcrt=msvcrt), mock.patch.object(imw.os, 'O_BINARY', 0, create=True), \
                mock.patch.object(imw.os, 'fdopen', lambda fd, mode: (fd, mode)):
            self.assertEqual(imw.open_shared('p', 'win32', kernel), ((77, os.O_RDONLY), 'rb'))
        path, access, share, _security, how, _flags, _template = kernel.args
        self.assertEqual((path, access, how), ('p', 0x80000000, 3), 'to read, and only a file that is there')
        self.assertEqual(share, 0x7, 'FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE')

    def test_the_module_opens_a_file_in_no_other_way(self):
        def tree_of(module):
            with open(module.__file__, encoding='utf-8') as f:
                return ast.parse(f.read())

        def opens(node):
            return [n for n in ast.walk(node) if isinstance(n, ast.Call) and (
                isinstance(n.func, ast.Name) and n.func.id == 'open'
                or isinstance(n.func, ast.Attribute) and n.func.attr in ('open', 'read_bytes', 'read_text'))]
        self.assertIs(imw.open_shared, shared_file.open_shared)
        self.assertEqual(len(opens(tree_of(shared_file))), 1, 'the control: the search finds one there')
        self.assertEqual(opens(tree_of(imw)), [])

    def test_it_can_be_replaced_while_it_is_open(self):
        path, new = self.write('chewing.dat', b'old'), self.write('new', b'new')
        with imw.open_shared(path) as f:
            os.replace(new, path)
            self.assertEqual(f.read(), b'old')
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'new')

    @unittest.skipUnless(sys.platform == 'win32', 'the control: only Windows refuses')
    def test_the_control_with_pythons_own_open(self):
        path, new = self.write('chewing.dat', b'old'), self.write('new', b'new')
        with open(path, 'rb'), self.assertRaises(PermissionError):
            os.replace(new, path)


class Source(Folder):
    def words(self, source):
        return [t.text for t in source.terms()]

    def test_off_opens_nothing_not_even_to_count(self):
        self.write('chewing.dat', chewing_dat('雲杉筆'))
        source = self.source(on=False)
        with mock.patch.object(imw, 'open_shared', side_effect=AssertionError('opened')):
            self.assertEqual(source.terms(), ())
            self.assertEqual(source.state(), imw.State('found'))
        self.on = True
        self.assertEqual((self.words(source), source.state()), (['雲杉筆'], imw.State('read', 1)))
        self.on = False
        self.assertEqual((source.terms(), source.state()), ((), imw.State('found')))
        self.assertEqual(source._terms, (), 'what was read is not kept')

    def test_no_file(self):
        source = self.source()
        self.assertEqual((source.terms(), source.state()), ((), imw.State('none')))

    def test_the_new_form_goes_before_the_old_one(self):
        self.write('chewing.dat', chewing_dat('沐嵐坊'))
        self.write('v4/user_dict.csv', CSV_LINES)
        self.assertEqual(self.words(self.source()), ['雲杉筆', '湛予禾'])

    def test_the_same_object_until_the_file_changes(self):
        path = self.write('chewing.dat', chewing_dat('雲杉筆'))
        source = self.source()
        first = source.terms()
        self.assertIs(source.terms(), first)
        self.assertEqual([(t.weight, t.readings, t.used) for t in first], [(0.0, (), None)])
        os.replace(self.write('new', chewing_dat('雲杉筆', '湛予禾')), path)
        self.assertEqual(self.words(source), ['雲杉筆', '湛予禾'])

    def test_a_form_that_is_not_known(self):
        self.write('chewing.dat', chewing_dat('雲杉筆', version=9))
        source = self.source()
        self.assertEqual((source.terms(), source.state()), ((), imw.State('unknown')))

    def test_a_file_that_cannot_be_read_is_tried_again_and_the_log_names_no_path(self):
        self.write('chewing.dat', chewing_dat('雲杉筆'))
        source, said = self.source(), io.StringIO()
        with mock.patch.object(imw, 'open_shared', side_effect=PermissionError(13, 'no', self.tmp)), \
                contextlib.redirect_stdout(said):
            self.assertEqual((source.terms(), source.state()), ((), imw.State('unreadable')))
        self.assertIn('PermissionError', said.getvalue())
        self.assertNotIn(self.tmp, said.getvalue())
        self.assertEqual(self.words(source), ['雲杉筆'])

    def test_reading_changes_nothing_in_the_folder(self):
        self.write('chewing.dat', REAL)

        def seen():
            return {name: os.stat(os.path.join(self.tmp, name)).st_mtime_ns for name in os.listdir(self.tmp)}
        before, source = seen(), self.source()
        source.terms(), source.state()
        self.assertEqual(seen(), before)


class NoFaultGetsOut(Folder):
    """Whatever is wrong with the file: no words, no exception, and nothing of the file in the log (#439)."""

    def broken(self, source, kind):
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            self.assertEqual((source.terms(), source.state()), ((), imw.State(kind)))
        for text in ('杉', self.tmp):
            self.assertNotIn(text, said.getvalue())
        return said.getvalue()

    def test_any_bytes_give_words_or_a_form_that_is_not_known(self):
        rng, seen = random.Random(439), set()
        for data, read in ((REAL, imw.words_of_dat), (CSV_LINES.encode(), imw.words_of_csv)):
            for _ in range(3000):
                some = bytearray(data[:rng.randrange(1, len(data) + 1)] if rng.random() < 0.3 else data)
                for _ in range(rng.randrange(1, 6)):
                    some[rng.randrange(len(some))] = rng.randrange(256)
                try:
                    read(bytes(some))
                    seen.add('words')
                except (imw.UnknownForm, UnicodeDecodeError):
                    seen.add('refused')
        self.assertEqual(seen, {'words', 'refused'}, 'control: both happen')

    def test_an_error_that_nobody_thought_of(self):
        self.write('chewing.dat', chewing_dat('雲杉筆'))
        for error in (IndexError('雲杉筆'), struct.error('雲杉筆'), MemoryError(), RecursionError('雲杉筆')):
            source = self.source()
            with self.subTest(type(error).__name__), mock.patch.object(imw, 'words_of_dat', side_effect=error):
                self.assertIn(type(error).__name__, self.broken(source, 'unreadable'))
            self.assertEqual([t.text for t in source.terms()], ['雲杉筆'], 'and it is tried again')

    def test_a_fault_is_said_once_until_it_is_gone(self):
        self.write('chewing.dat', chewing_dat('雲杉筆'))
        source = self.source()
        with mock.patch.object(imw, 'open_shared', side_effect=PermissionError()):
            self.assertTrue(self.broken(source, 'unreadable'))
            self.assertEqual(self.broken(source, 'unreadable'), '')
        self.assertEqual(len(source.terms()), 1)
        with mock.patch.object(imw, 'open_shared', side_effect=PermissionError()):
            self.write('chewing.dat', chewing_dat('雲杉筆', '湛予禾'))
            self.assertTrue(self.broken(source, 'unreadable'))

    def test_a_setting_that_cannot_be_asked(self):
        source = imw.ChewingWords(mock.Mock(side_effect=RuntimeError('雲杉筆')), lambda: [])
        self.broken(source, 'unreadable')

    def test_half_written(self):
        good = chewing_dat('雲杉筆', '湛予禾')
        for size in (1, 10, len(good) // 2, len(good) - 1):
            self.write('chewing.dat', good[:size])
            with self.subTest(size):
                self.broken(self.source(), 'unknown')

    def test_a_file_that_changes_while_it_is_read_is_read_again_at_the_next_call(self):
        path = self.write('v4/user_dict.csv', '雲杉筆,x,0\n')
        source, real = self.source(), imw.open_shared

        def slowly(name):
            f = real(name)
            with open(path, 'ab') as more:
                more.write('湛予禾,x,0\n'.encode())
            return f
        with mock.patch.object(imw, 'open_shared', slowly):
            self.broken(source, 'unreadable')
        self.assertEqual([t.text for t in source.terms()][:2], ['雲杉筆', '湛予禾'])

    def test_more_words_than_anybody_teaches(self):
        self.write('chewing.dat', chewing_dat('雲杉筆', '湛予禾', '沐嵐坊'))
        with mock.patch.object(imw, 'MAX_WORDS', 2):
            self.broken(self.source(), 'unknown')
        self.write('v4/user_dict.csv', '雲杉筆,x,0\n' * 3)
        with mock.patch.object(imw, 'MAX_WORDS', 2):
            self.broken(self.source(), 'unknown')
        with mock.patch.object(imw, 'MAX_WORDS', 3):
            self.assertEqual(len(self.source().terms()), 1, 'control')

    def test_a_very_large_file_is_not_opened(self):
        path = self.write('chewing.dat', b'')
        os.truncate(path, imw.MAX_BYTES + 1)
        with mock.patch.object(imw, 'open_shared', side_effect=AssertionError('opened')):
            self.broken(self.source(), 'unknown')

    def test_what_is_no_file_is_passed_over(self):
        os.makedirs(os.path.join(self.tmp, 'v4', 'user_dict.csv'))
        if hasattr(os, 'mkfifo'):
            os.mkfifo(os.path.join(self.tmp, 'chewing.dat'))        # opening it would wait for ever
        self.broken(self.source(), 'none')


class InTheProgram(unittest.TestCase):
    def test_the_engine_has_it_among_the_words_taught_by_hand_and_nowhere_else(self):
        _corrections, dictionary, by_hand, by_itself = hc.default_engine()._federation.sources
        self.assertIn(imw.default_words(), by_hand.source.sources)
        self.assertIsNot(dictionary.source, imw.default_words())
        self.assertTrue(by_itself.idle, '#527: nothing gives it words yet')

    def test_the_setting(self):
        from whispernib import config_models
        self.assertIs(config_models.Misc().input_method_words, False)
        meta = config_models.field_meta(imw.SETTING)
        self.assertEqual((meta['apply'], meta['portability'], meta['hidden']),
                         ('live', config_models.MACHINE, True),
                         'it is on the page of the words, and an imported file does not switch it on')


if __name__ == '__main__':
    unittest.main()
