# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#381: the table of Whisper's tokens (token_table.py, assets/whisper-tokens.bin, tools/make_token_table.py).

- The file is the one that the tool makes of assets/whisper-tokenizer.json, and has the vocabulary of every
  multilingual ggml model (its digest was taken from real files: ggml-base, whisper-turbo-zhtw r4 and others).
- With it nothing is read into a dictionary: neither the tokenizer nor the vocabulary of the model.
- It counts as the engine does (the recorded ids and counts) and as the reading did.
- Another tokenizer, another vocabulary, a missing or damaged table: read as before.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_token_table
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import random
import shutil
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import make_token_table  # noqa: E402
import test_whispercpp_tokens as recorded  # noqa: E402
from test_token_count_stall import BUNDLED, texts  # noqa: E402
from whisperwriter import app_paths, prompt_budget, token_table, whispercpp_tokens as wt  # noqa: E402

# the vocabulary block (508,089 bytes) of every multilingual ggml model that was looked at
BLOCK = '358bdf83c2253dea'
PROBE = ' Claude Code, glab snippet, MCP'       # 11 tokens


class Case(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.forget)
        self.forget()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    @staticmethod
    def forget():
        token_table.forget()
        prompt_budget.forget_tokenizers()
        wt._cache.clear()

    def refuse_to_read(self):
        """From here on a reading into a dictionary raises."""
        for owner, name in ((wt, 'read_merges'), (wt.struct, 'unpack')):
            real = getattr(owner, name)

            def refused(form, *rest, real=real, name=name):
                if name == 'unpack' and form != '<I':       # (a token's length; the magic number is one too)
                    return real(form, *rest)
                self.reads += 1
                if self.reads > 1:
                    raise AssertionError('it reads the vocabulary')
                return real(form, *rest)
            patch = mock.patch.object(owner, name, refused)
            patch.start()
            self.addCleanup(patch.stop)
        self.reads = 0

    def model(self, tokens, name='ggml-x.bin'):
        path = os.path.join(self.folder, name)
        recorded.write_ggml(path, tokens, n_mel=80, n_fft=201)
        return path

    @staticmethod
    def whispers():
        with open(BUNDLED, 'rb') as f:
            return make_token_table.tokens_of(f.read())


class TheFile(Case):
    def test_it_is_what_the_tool_makes_of_the_tokenizer(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(make_token_table.main(['--check']), 0, 'run tools/make_token_table.py')

    def test_it_has_the_vocabulary_of_the_multilingual_models(self):
        table = token_table.shipped()
        self.assertEqual((table.block_digest.hex()[:16], table.block_size), (BLOCK, 508_089))
        self.assertEqual((len(table), table.longest), (50_257, 33))

    def test_the_checkout_keeps_the_bytes(self):
        """A Windows checkout made the tokenizer CRLF: another digest, and the table would not be used."""
        with open(os.path.join(REPO, '.gitattributes'), encoding='utf-8') as f:
            lines = f.read().splitlines()
        self.assertIn('assets/whisper-tokenizer.json text eol=lf', lines)
        self.assertIn('assets/whisper-tokens.bin binary', lines)


class AsADictionary(Case):
    def test_every_token_and_nothing_else(self):
        table, tokens = token_table.shipped(), self.whispers()
        wanted = {token: number for number, token in enumerate(tokens)}
        self.assertEqual([token for token, number in wanted.items() if table.get(token) != number], [])
        rng = random.Random(381)
        others = [rng.choice(tokens)[:rng.randint(1, 9)] + rng.choice(tokens)[:rng.randint(0, 6)] for _ in range(50_000)]
        self.assertGreater(sum(token not in wanted for token in others), 10_000, 'control')
        self.assertEqual([token for token in others if table.get(token) != wanted.get(token)
                          or (token in table) != (token in wanted)], [])

    def test_two_tokens_in_one_bucket(self):
        with mock.patch.object(token_table, 'BUCKETS', 2):
            tokens = [b'a', b'b', b'ab', b'ba', b'aba', b'', b'\xff\x00']
            table = token_table.TokenTable(token_table.build(tokens, b'{}'))
            self.assertEqual([table.get(token) for token in tokens], list(range(7)))
            for other in (b'c', b'aa', b'abab', b'\xff', b'\x00', b'b\xff'):
                self.assertIsNone(table.get(other), other)

    def test_a_damaged_one_is_refused(self):
        with open(os.path.join(REPO, 'assets', token_table.FILE), 'rb') as f:
            whole = f.read()
        for name, data in (('empty', b''), ('short', whole[:60]), ('cut', whole[:-1]), ('another kind', b'x' + whole[1:]),
                           ('one byte', whole[:500_000] + bytes([whole[500_000] ^ 1]) + whole[500_001:])):
            with self.subTest(name), self.assertRaises(ValueError):
                token_table.TokenTable(data)
        self.assertEqual(len(token_table.TokenTable(whole)), 50_257, 'control')


class NothingIsRead(Case):
    def test_neither_the_tokenizer_nor_the_vocabulary_of_the_model(self):
        path = self.model(self.whispers())
        self.refuse_to_read()
        ours = prompt_budget.load_tokenizer(BUNDLED)
        self.assertTrue(ours.with_table)
        self.assertEqual(ours.count(PROBE), 11)
        self.reads = 0
        vocabulary = wt.vocabulary_for(path, gently=True)
        self.assertIs(vocabulary.token_to_id, token_table.shipped())
        self.assertEqual(wt.count_tokens(vocabulary, PROBE), 11)

    def test_control_the_reading_is_seen(self):
        path = self.model(self.whispers())
        with mock.patch.object(token_table, 'shipped', return_value=None):
            self.refuse_to_read()
            with self.assertRaises(AssertionError):
                wt.read_vocabulary(path)
            with self.assertRaises(AssertionError):
                wt.read_merges(BUNDLED)

    def test_the_table_is_read_once(self):
        with mock.patch.object(token_table, 'TokenTable', wraps=token_table.TokenTable) as made:
            for _ in range(3):
                token_table.shipped()
        self.assertEqual(made.call_count, 1)


def with_the_table():
    table = token_table.shipped()
    return wt.Vocabulary(table, table.longest)


class AsTheUnpatchedEngine(recorded.GoldenCounts):
    """The recorded counts of whisper.cpp v1.9.6, counted with the table."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vocabulary = with_the_table()


class AsOurEngine(recorded.TheModelsCutting):
    """The recorded ids of the model's own tokenizer, which are those of the fork's whisper.cpp."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vocabulary = with_the_table()


class TheSameCount(Case):
    def setUp(self):
        super().setUp()
        self.ours = with_the_table()

    def test_as_the_reading_did(self):
        merges, vocabulary = wt.read_merges(BUNDLED), recorded.bundled_vocabulary()
        every = texts()
        self.assertGreater(len(every), 4000)
        for text in every:
            ids = wt.tokenize(self.ours, text)
            self.assertEqual(ids, wt.tokenize(vocabulary, text), text)
            self.assertEqual(len(ids), wt.count_tokens(merges, text), text)
        for text in every[::5]:
            self.assertEqual(wt.count_stock(self.ours, text), wt.count_stock(vocabulary, text), text)


class ReadAsBefore(Case):
    def test_another_tokenizer(self):
        with open(BUNDLED, encoding='utf-8') as f:
            text = f.read()
        path = os.path.join(self.folder, 'tokenizer.json')
        for name, changed in (('another size', text + '\n'), ('the same size', text.replace('"version"', '"Version"', 1))):
            with self.subTest(name):
                self.assertNotEqual(changed, text, 'control')
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    f.write(changed)
                prompt_budget.forget_tokenizers()
                ours = prompt_budget.load_tokenizer(path)
                self.assertFalse(ours.with_table)
                self.assertEqual(ours.count(PROBE), 11)

    def test_another_vocabulary(self):
        tokens = self.whispers()
        tokens[300], tokens[301] = tokens[301], tokens[300]
        for path in (self.model(tokens), self.model([b'a', b'b'], 'small.bin')):
            self.assertIsInstance(wt.read_vocabulary(path).token_to_id, dict)
        self.assertEqual(wt.read_vocabulary(self.model(tokens)).token_to_id[tokens[300]], 300)

    def test_a_missing_or_damaged_table(self):
        os.makedirs(os.path.join(self.folder, 'assets'))
        shutil.copy(BUNDLED, os.path.join(self.folder, 'assets'))
        path = os.path.join(self.folder, 'assets', token_table.FILE)
        with mock.patch.object(app_paths, 'bundle_dir', return_value=self.folder):
            for content in (None, b'not a table'):
                if content is not None:
                    with open(path, 'wb') as f:
                        f.write(content)
                self.forget()
                said = io.StringIO()
                with contextlib.redirect_stdout(said):
                    ours = prompt_budget.load_tokenizer(BUNDLED)
                self.assertFalse(ours.with_table)
                self.assertEqual(ours.count(PROBE), 11)
                self.assertIn('cannot be used', said.getvalue())
                self.assertNotIn(self.folder, said.getvalue())


if __name__ == '__main__':
    unittest.main()
