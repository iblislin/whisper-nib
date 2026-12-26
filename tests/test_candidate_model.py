# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the language model of the list of candidates comes with the program. It is not in git, so these tests make
small files of the same format: the program takes its own model without a setting, goes on by frequency when it is
missing or damaged, `tools/fetch_candidate_model.py` never puts other bytes there, and both packages, the pin
and the licence texts name one and the same file.

Run: python -m unittest tests.test_candidate_model
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in ('src', 'tools', os.path.join('packaging', 'windows'), os.path.join('packaging', 'linux'),
               os.path.join('packaging', 'linux', 'smoke')):
    sys.path.insert(0, os.path.join(REPO, folder))

import check_bundle  # noqa: E402
import check_report  # noqa: E402
import ci  # noqa: E402
import fetch_candidate_model as fetcher  # noqa: E402
import notices  # noqa: E402
from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter.word_frequency import FrequencyRanker  # noqa: E402
import build_char_ngram  # noqa: E402
import test_char_ngram  # noqa: E402  (the module: its tests do not run here again)


def built(folder):
    """The path of a small model of the program's format."""
    arpa, path = os.path.join(folder, 'model.arpa'), os.path.join(folder, 'model.ngram')
    with open(arpa, 'w', encoding='utf-8') as f:
        f.write(test_char_ngram.ARPA)
    build_char_ngram.build(arpa, path, test_char_ngram.DUMP, say=lambda *_: None)
    return path


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = self._tmp.name

    def file(self, name, data):
        path = os.path.join(self.folder, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path


class TheProgramTakesIt(Case):
    def engine(self, shipped, env=''):
        """An engine with the real dictionary that finds `shipped` as the program's model."""
        patches = (mock.patch.object(hc, 'model_path', lambda: shipped), mock.patch.dict(os.environ, {hc.LM_ENV: env}))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        engine = hc.CandidateEngine(hc.load_lexicon, lambda: hc.default_ranker(engine.lexicon))
        with redirect_stdout(io.StringIO()) as said:
            engine.ready()
        self.said = said.getvalue()
        self.addCleanup(engine.lexicon.close)
        if isinstance(engine.ranker, hc.NgramRanker):
            self.addCleanup(engine.ranker.model.close)
        return engine

    def test_without_a_setting(self):
        engine = self.engine(built(self.folder))
        self.assertIsInstance(engine.ranker, hc.NgramRanker)
        self.assertEqual((engine.source, self.said), ('cedict+char-ngram', ''))

    def test_the_developers_file_goes_before_it(self):
        engine = self.engine('/nowhere.ngram', env=built(self.folder))
        self.assertIsInstance(engine.ranker, hc.NgramRanker)

    def test_missing_or_damaged_the_list_goes_on_by_frequency(self):
        with open(built(self.folder), 'rb') as f:
            data = f.read()
        for shipped, says in ((os.path.join(self.folder, 'none.ngram'), ''),
                              (self.file('cut.ngram', data[:len(data) // 2]), 'no language model')):
            with self.subTest(shipped):
                engine = self.engine(shipped)
                self.assertIsInstance(engine.ranker, FrequencyRanker)
                self.assertIn(says, self.said)
                self.assertEqual(engine.suggest('我覺得問提不大', 3, 5)[0].text, '問題')

    def test_one_with_a_right_head_and_damaged_numbers_is_left_at_the_first_list_that_meets_it(self):
        engine = self.engine(built(self.folder))
        for error in (IndexError, ValueError):
            with self.subTest(error):
                engine.ranker = ranker = hc.NgramRanker(built(self.folder))
                self.addCleanup(ranker.model.close)
                for start, end in ((3, 5), (4, 4)):     # a selection, and a click: it looks for the word first
                    engine.ranker = ranker
                    with mock.patch.object(ranker.model, 'step', side_effect=error('outside')), \
                            redirect_stdout(io.StringIO()) as said:
                        found = engine.suggest('我覺得問提不大', start, end)
                        self.assertEqual(engine.suggest('我覺得問提不大', start, end), found)
                    self.assertEqual(said.getvalue().count('damaged'), 1, 'said once')
                    self.assertIsInstance(engine.ranker, FrequencyRanker)
                    self.assertTrue(found)
                self.assertEqual(engine.suggest('我覺得問提不大', 3, 5)[0].text, '問題')

    def test_an_error_of_our_own_is_not_taken_for_a_damaged_model(self):
        engine = self.engine(built(self.folder))
        with mock.patch.object(engine, '_options', side_effect=IndexError('a bug')), self.assertRaises(IndexError):
            engine.suggest('我覺得問提不大', 3, 5)
        self.assertIsInstance(engine.ranker, hc.NgramRanker)

    def test_it_lies_beside_the_module_and_git_ignores_it(self):
        self.assertEqual(hc.model_path(), os.path.join(REPO, 'src', 'whisperwriter', hc.MODEL_FILE))
        for name in (hc.MODEL_FILE, hc.MODEL_FILE + '.part'):
            done = subprocess.run(['git', '-C', REPO, 'check-ignore', '-q', f'src/whisperwriter/{name}'])
            self.assertEqual(done.returncode, 0, name)


class Fetching(Case):
    DATA = b'the right bytes'

    def setUp(self):
        super().setUp()
        self.source = self.file('there.ngram', self.DATA)
        self.out = os.path.join(self.folder, 'out')
        self.pinned = ('file://' + self.source, hashlib.sha256(self.DATA).hexdigest())

    def test_from_its_address_and_from_a_file(self):
        for source in (None, self.source):
            with self.subTest(source):
                path = fetcher.fetch(self.out, source, self.pinned)
                self.assertEqual(path, os.path.join(self.out, 'there.ngram'))
                with open(path, 'rb') as f:
                    self.assertEqual(f.read(), self.DATA)
                self.assertEqual(os.listdir(self.out), ['there.ngram'])
                os.remove(path)

    def test_one_that_is_there_is_not_fetched_again(self):
        fetcher.fetch(self.out, None, self.pinned)
        os.remove(self.source)
        self.assertTrue(fetcher.fetch(self.out, None, self.pinned))

    def test_other_bytes_never_get_there_and_the_old_file_stays(self):
        wrong = self.file('wrong', b'something else')
        with self.assertRaisesRegex(ValueError, 'pinned'):
            fetcher.fetch(self.out, wrong, self.pinned)
        self.assertEqual(os.listdir(self.out), [])
        with open(os.path.join(self.out, 'there.ngram'), 'wb') as f:
            f.write(b'an older one')
        with self.assertRaises(ValueError):
            fetcher.fetch(self.out, wrong, self.pinned)
        with open(os.path.join(self.out, 'there.ngram'), 'rb') as f:
            self.assertEqual(f.read(), b'an older one')

    def test_the_command_says_what_went_wrong(self):
        with mock.patch.object(fetcher, 'pin', lambda: self.pinned), redirect_stdout(io.StringIO()) as said:
            fetcher.main(['--out', self.out, '--from', self.source])
            self.assertEqual(said.getvalue().strip(), os.path.join(self.out, 'there.ngram'))
            os.remove(said.getvalue().strip())
            with self.assertRaisesRegex(SystemExit, 'ERROR'):
                fetcher.main(['--out', self.out, '--from', os.path.join(self.folder, 'none')])


class OneFileEverywhere(unittest.TestCase):
    def test_the_pin_the_program_and_the_checks_name_the_same_file(self):
        url, digest = fetcher.pin()
        self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertTrue(url.startswith('https://github.com/iblislin/whisper-nib/releases/download/'), url)
        self.assertEqual(url.rsplit('/', 1)[1], hc.MODEL_FILE)
        self.assertEqual((ci.candidate_model_pin(), check_report.candidate_model_pin()), (digest, digest))
        self.assertIn('_internal/whisperwriter/' + hc.MODEL_FILE, check_bundle.REQUIRED)

    def test_both_builds_fetch_it_before_the_freeze(self):
        spec = read('packaging', 'windows', 'whisperwriter.spec')
        self.assertIn("candidate_model = os.environ['WW_CANDIDATE_MODEL']", spec)
        self.assertIn("(candidate_model, 'whisperwriter'),", spec)
        for text, fetch, freeze in (
                (read('.github', 'workflows', 'windows-msi.yml'),
                 '$env:WW_CANDIDATE_MODEL = (Resolve-Path (python tools/fetch_candidate_model.py --out build/cfg)).Path',
                 'python -m PyInstaller'),
                (read('packaging', 'linux', 'build-app.sh'),
                 'candidate_model="$(fetch "$CANDIDATE_MODEL_URL" "$CANDIDATE_MODEL_SHA256")"', '-m PyInstaller')):
            self.assertLess(text.index(fetch), text.index(freeze))
        self.assertIn('WW_CANDIDATE_MODEL="$candidate_model"', read('packaging', 'linux', 'build-app.sh'))

    def test_the_self_test_says_which_one_the_build_has(self):
        from whisperwriter import selftest
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'model')
            for data in (b'a model', None):
                if data is None:
                    os.remove(path)
                else:
                    with open(path, 'wb') as f:
                        f.write(data)
                report = {}
                with mock.patch.object(hc, 'model_path', lambda: path), redirect_stdout(io.StringIO()):
                    selftest.add_dictionary(report)
                self.assertEqual(report['candidate_model'], data and hashlib.sha256(data).hexdigest())

    def test_its_licence_goes_with_it(self):
        entries = notices.hand_entries(None, '', None, REPO)
        (entry,) = [e for e in entries if hc.MODEL_FILE in e.name]
        texts = dict(entry.texts)
        self.assertIn('Attribution-ShareAlike 4.0 International', texts['LICENSE.txt'])
        self.assertIn('Changed: ', texts['changes'])
        self.assertIn('CC-BY-SA-4.0', entry.licence)
        without = notices.Entry(entry.name, entry.version, entry.licence, [], entry.source)
        self.assertTrue(notices.hand_problems([without]), 'control: a build without the text fails')
        self.assertIn(hc.MODEL_FILE, read('NOTICE'))
        rows = [line for line in read('LICENSING.md').split('\n') if hc.MODEL_FILE in line]
        self.assertEqual(len(rows), 2, 'both languages')
        self.assertTrue(all('CC BY-SA 4.0' in row for row in rows))
        self.assertIn(hc.MODEL_FILE, read('docs', 'model-lineage.md'))


if __name__ == '__main__':
    unittest.main()
