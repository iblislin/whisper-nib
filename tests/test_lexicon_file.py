# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#373: the pronunciation dictionary that comes with the program, src/whispernib/lexicon-1.bin: it is the file
that lexicon.SHIPPED names, made from the CC-CEDICT named there, the program uses it without making or
downloading anything, and every package carries it with its licence.

That each of its answers is CC-CEDICT's own cannot be asked here, because CC-CEDICT is not in the repository:
`tools/build_lexicon.py check` does it, and whoever changes the file runs it.

Run: python -m unittest tests.test_lexicon_file
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402
import notices  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import lexicon as lx  # noqa: E402
from whispernib.word_frequency import FrequencyRanker  # noqa: E402

FILE = os.path.join(REPO, 'src', 'whispernib', 'lexicon-1.bin')


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class BelongsToItsDictionary(unittest.TestCase):
    def setUp(self):
        self.lexicon = lx.CompactLexicon(FILE)
        self.addCleanup(self.lexicon.close)

    def test_it_is_the_file_and_the_dictionary_that_the_program_names(self):
        with open(FILE, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), lx.SHIPPED['sha256'])
        source = self.lexicon.head['source']
        self.assertEqual((source['name'], source['sha256'], source['date'][:10]),
                         ('CC-CEDICT', lx.SHIPPED['cedict'], lx.SHIPPED['date']))
        self.lexicon.verify()

    def test_this_program_would_write_the_same_notice(self):
        # a changed NOTICE or a changed cut of the words needs a new file
        self.assertEqual(self.lexicon.head['notice'], lx.NOTICE)

    def test_it_has_words_sounds_and_frequencies(self):
        self.assertGreater(len(self.lexicon), 100_000)
        self.assertIn('卡住', self.lexicon)
        self.assertNotIn('卡出', self.lexicon)
        self.assertIn('問題', self.lexicon.words_of(hc.word_key(('wen', 'ti'))))
        self.assertGreater(self.lexicon.frequency('我們'), self.lexicon.frequency('卡住'))

    def test_it_has_the_readings_of_taiwan_beside_the_others(self):    # #480
        for word, *sounds in (('垃圾', 'la ji', 'le se'), ('刊載', 'kan zai'), ('口吃', 'kou chi', 'kou ji')):
            for sound in sounds:
                with self.subTest(word, sound=sound):
                    self.assertIn(word, self.lexicon.words_of(hc.word_key(sound.split())))
        self.assertEqual([r.tones for r in self.lexicon.readings_of('刊載')], [(1, 3), (1, 4)])


class TheProgramUsesIt(unittest.TestCase):
    def load(self, shipped=FILE):
        """load_lexicon() where a download is an error; (the lexicon, what was said)."""
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()) as said, \
                mock.patch.object(hc, 'shipped_lexicon_path', lambda: shipped), \
                mock.patch.object(hc, 'dictionary_dir', lambda: folder):
            lexicon = hc.load_lexicon(cedict=mock.Mock(side_effect=OSError('a download')))
            self.assertEqual(os.listdir(folder), [], 'nothing is made')
        self.addCleanup(lexicon.close)
        return lexicon, said.getvalue()

    def test_nothing_is_made_or_downloaded(self):
        self.assertEqual(hc.shipped_lexicon_path(), FILE)
        self.assertEqual(hc.lexicon_path(), FILE)
        lexicon, said = self.load()
        self.assertEqual((said, lexicon.head['source']['sha256']), ('', lx.SHIPPED['cedict']))

    def test_one_that_is_missing_or_damaged_is_made_on_the_computer_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            cut, none = os.path.join(folder, 'cut.bin'), os.path.join(folder, 'none.bin')
            with open(FILE, 'rb') as f:
                data = f.read()
            with open(cut, 'wb') as out:
                out.write(data[:1_000_000])
            # its head is right: only a look at every byte finds this one
            changed = os.path.join(folder, 'changed.bin')
            with open(changed, 'wb') as out:
                out.write(data[:1_000_000] + bytes([data[1_000_000] ^ 1]) + data[1_000_001:])
            with mock.patch.object(lx.CompactLexicon, 'verify'):
                self.load(changed)      # control
            with redirect_stdout(io.StringIO()) as said:
                self.assertIsNone(hc.InstalledLexicon(lambda: changed).get(), 'nor for the personal dictionary')
            self.assertIn('not used', said.getvalue())
            for shipped in (cut, none, changed):
                with self.subTest(shipped), self.assertRaisesRegex(OSError, 'a download'):
                    self.load(shipped)
            own = os.path.join(folder, 'dictionaries')
            with mock.patch.object(hc, 'shipped_lexicon_path', lambda: none), \
                    mock.patch.object(hc, 'dictionary_dir', lambda: own):
                self.assertEqual(hc.lexicon_path(), os.path.join(own, hc.LEXICON_FILE))

    def test_without_a_model_the_list_is_ordered_by_how_common_the_words_are(self):
        lexicon, _ = self.load()
        self.assertIsInstance(hc.without_model(lexicon), FrequencyRanker)

    def test_the_personal_dictionary_gets_the_same_file(self):
        installed = hc.InstalledLexicon()
        lexicon = installed.get()
        self.addCleanup(lexicon.close)
        self.assertEqual(lexicon.head['source']['sha256'], lx.SHIPPED['cedict'])
        self.assertIs(installed.get(), lexicon)


class EveryPackageHasIt(unittest.TestCase):
    def test_the_specs_and_the_checks_of_both_packages(self):
        # the Linux spec takes the list of the Windows one
        self.assertIn("(os.path.join(SRC, 'whispernib', 'lexicon-1.bin'), 'whispernib'),",
                      read('packaging', 'windows', 'whisperwriter.spec'))
        self.assertIn("datas=_shared['datas']", read('packaging', 'linux', 'whispernib.spec'))
        self.assertIn('_internal/whispernib/lexicon-1.bin', read('packaging', 'linux', 'check_bundle.py'))
        self.assertEqual(ci.repo_dictionary(), lx.SHIPPED['sha256'])
        with redirect_stdout(io.StringIO()):
            good = {'dictionary': lx.SHIPPED['sha256'], 'candidate_model': ci.candidate_model_pin()}
            ci.check_dictionary(good)
            for key in good:
                for wrong in (None, '0' * 64):
                    with self.subTest(key), self.assertRaises(SystemExit):
                        ci.check_dictionary({**good, key: wrong})
            with self.assertRaises(SystemExit):
                ci.check_dictionary({})

    def test_the_self_test_says_which_one_it_has(self):
        from whispernib import selftest
        for path, wanted in ((FILE, lx.SHIPPED['sha256']), (FILE + '.none', None)):
            report = {}
            with mock.patch.object(hc, 'shipped_lexicon_path', lambda: path), redirect_stdout(io.StringIO()):
                selftest.add_dictionary(report)
            self.assertEqual(report['dictionary'], wanted)

    def test_its_licence_goes_with_it(self):
        entries = notices.hand_entries(None, '', None, REPO)
        (entry,) = [e for e in entries if e.name.startswith('Pronunciation dictionary')]
        self.assertEqual(entry.version, lx.SHIPPED['date'])
        texts = dict(entry.texts)
        self.assertIn('Attribution-ShareAlike 4.0 International', texts['LICENSE.txt'])
        self.assertIn('Section 8 -- Interpretation', texts['LICENSE.txt'], 'the whole text')
        for source in ('Changed: ', 'zh.wikipedia.org', 'commonvoice.mozilla.org'):
            self.assertIn(source, texts['changes'])
        self.assertNotIn(entry.name, ' '.join(notices.hand_problems(entries)))
        without = notices.Entry(entry.name, entry.version, entry.licence, [], entry.source)
        self.assertIn(entry.name, ' '.join(notices.hand_problems([without])), 'control')

    def test_the_repository_names_it(self):
        notice = read('NOTICE')
        for word in ('lexicon-1.bin', 'CC-CEDICT of ' + lx.SHIPPED['date'], 'CC BY-SA 4.0', 'zh.wikipedia.org'):
            self.assertIn(word, notice)
        rows = [line for line in read('LICENSING.md').split('\n') if 'lexicon-1.bin' in line]
        self.assertEqual(len(rows), 2, 'both languages')
        for row in rows:
            self.assertIn('CC BY-SA 4.0', row)
            self.assertIn(lx.SHIPPED['date'], row)
        self.assertIn('src/whispernib/lexicon-1.bin binary', read('.gitattributes'))


if __name__ == '__main__':
    unittest.main()
