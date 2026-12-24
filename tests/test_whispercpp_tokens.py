# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for src/whisperwriter/whispercpp_tokens.py (#49): the prompt token count whisper.cpp would report,
computed from the ggml model file instead of by a whisper-server request.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispercpp_tokens

The golden counts in tests/fixtures/whispercpp_token_counts.json were produced by calling
whisper_tokenize() of an unpatched whisper.cpp v1.9.6 build on the multilingual vocabulary. The
ids in tests/fixtures/whispercpp_token_ids.json are the model's own tokenizer's, which the fork
(patch 0016, #294) matches. The vocabulary used here is the bundled assets/whisper-tokenizer.json, whose entries were checked
to be identical (50257 strings, same ids) to the `vocab` block of ggml-breeze-turbo-r32-q8_0.bin,
so a repository checkout needs no model file.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import struct
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import whispercpp_tokens as wt  # noqa: E402

FIXTURE = os.path.join(REPO, 'tests', 'fixtures', 'whispercpp_token_counts.json')
IDS = os.path.join(REPO, 'tests', 'fixtures', 'whispercpp_token_ids.json')
BUNDLED = os.path.join(REPO, 'assets', 'whisper-tokenizer.json')


def write_ggml(path, tokens, n_mel=2, n_fft=3, magic=wt.GGML_FILE_MAGIC, truncate=None):
    """A ggml whisper file with only what whisper_model_load reads before the weights."""
    blob = struct.pack('<I', magic) + struct.pack('<11i', len(tokens), *range(10))
    blob += struct.pack('<ii', n_mel, n_fft) + bytes(4 * n_mel * n_fft)
    blob += struct.pack('<i', len(tokens))
    for token in tokens:
        blob += struct.pack('<I', len(token)) + token
    if truncate is not None:
        blob = blob[:truncate]
    with open(path, 'wb') as f:
        f.write(blob)


def small_vocabulary_tokens(*merged):
    """All 256 single bytes (id = byte value), then `merged` entries."""
    return [bytes([b]) for b in range(256)] + list(merged)


def bundled_vocabulary():
    """assets/whisper-tokenizer.json as a Vocabulary (GPT-2 byte-level strings decoded to bytes)."""
    with open(BUNDLED, encoding='utf-8') as f:
        vocab = json.load(f)['model']['vocab']
    printable = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    codepoints, extra = printable[:], 0
    for b in range(256):
        if b not in printable:
            printable.append(b)
            codepoints.append(256 + extra)
            extra += 1
    decode = {chr(c): b for b, c in zip(printable, codepoints)}
    return wt.Vocabulary({bytes(decode[ch] for ch in token): i for token, i in vocab.items()})


class GoldenCounts(unittest.TestCase):
    """count_stock() equals the tokenizer of an unpatched whisper.cpp on every recorded prompt."""

    @classmethod
    def setUpClass(cls):
        cls.vocabulary = bundled_vocabulary()
        with open(FIXTURE, encoding='utf-8') as f:
            cls.cases = json.load(f)['cases']

    def test_the_fixture_is_not_empty_and_has_long_prompts(self):
        self.assertGreater(len(self.cases), 300)
        self.assertGreater(sum(1 for _, n in self.cases if n > 50), 50)

    def test_every_recorded_prompt_has_the_servers_count(self):
        wrong = [(prompt, n, wt.count_stock(self.vocabulary, prompt)) for prompt, n in self.cases
                 if wt.count_stock(self.vocabulary, prompt) != n]
        self.assertEqual(wrong, [])

    def test_it_is_not_byte_pair_merging(self):
        # A control for the fixture: the Hugging Face count (prompt_budget) is another number
        # on part of these prompts, so agreeing with whisper.cpp is a property of the port.
        try:
            from tokenizers import Tokenizer
        except ImportError:
            self.skipTest('tokenizers is not installed')
        from whisperwriter import prompt_budget
        hf = Tokenizer.from_file(BUNDLED)
        differing = [p for p, n in self.cases
                     if p.strip() and prompt_budget.count_tokens(p, hf) != n]
        self.assertGreater(len(differing), 0)


class TheModelsCutting(unittest.TestCase):
    """#294: tokenize() is the cutting of the fork's whisper.cpp (patch 0016), which is the model's own. The
    expected ids were made with the `tokenizers` package from the model's tokenizer.json; patch 0016's
    whisper_tokenize() gave the same ids for them."""

    @classmethod
    def setUpClass(cls):
        cls.vocabulary = bundled_vocabulary()
        with open(IDS, encoding='utf-8') as f:
            cls.cases = json.load(f)['cases']

    def test_every_case_has_the_tokenizers_ids(self):
        self.assertGreater(len(self.cases), 30)
        self.assertGreaterEqual(max(len(text) for text, _ in self.cases), 2000)
        wrong = [(text[:60], ids[:20], wt.tokenize(self.vocabulary, text)[:20]) for text, ids in self.cases
                 if wt.tokenize(self.vocabulary, text) != ids]
        self.assertEqual(wrong, [])

    def test_the_programs_count_is_the_engines(self):
        differ = 0
        for text, ids in self.cases:
            self.assertEqual(wt.count_tokens(self.vocabulary, text), len(ids), text[:60])
            stock = wt.count_stock(self.vocabulary, text)
            self.assertEqual(wt.count_tokens(self.vocabulary, text, bpe=False), stock, text[:60])
            differ += stock != len(ids)
        self.assertGreater(differ, 0)       # control: the two cuttings are not the same thing

    def test_the_settings_counter_counts_as_the_engine(self):
        try:
            from tokenizers import Tokenizer
        except ImportError:
            self.skipTest('tokenizers is not installed')
        from whisperwriter import prompt_budget
        hf = Tokenizer.from_file(BUNDLED)
        self.assertFalse(prompt_budget.leading_space(False, 'whispercpp'))
        self.assertTrue(prompt_budget.leading_space(False, 'faster_whisper'))
        self.assertTrue(prompt_budget.leading_space(True, 'whispercpp'))
        # a setting's text has no spaces at its ends (the counter cuts them off)
        cases = [(text, ids) for text, ids in self.cases if text == text.strip()]
        self.assertGreater(len(cases), 25)
        for text, ids in cases:
            self.assertEqual(prompt_budget.count_tokens(text, hf, leading_space=False), len(ids), text[:60])
        # control: with faster-whisper's space the first word of a list is another one
        self.assertNotEqual(prompt_budget.count_tokens('Kubernetes', hf),
                            prompt_budget.count_tokens('Kubernetes', hf, leading_space=False))

    def test_bytes_that_are_no_utf_8_are_kept_one_by_one(self):
        vocabulary = wt.Vocabulary({bytes([b]): b for b in range(256)})
        data = b'a\xff\xe5\x8f b'
        self.assertEqual(wt.tokenize(vocabulary, data), list(data))


class StockTokenizer(unittest.TestCase):
    """count_stock(): the longest-prefix cutting of an unpatched whisper.cpp."""

    def setUp(self):
        self.vocabulary = wt.Vocabulary({t: i for i, t in enumerate(
            small_vocabulary_tokens(b' Kafka', b',', b' Docker', b'Ka', b'\xe5\x8f\xb0'))})

    def count(self, text):
        return wt.count_stock(self.vocabulary, text)

    def test_empty_text_is_zero(self):
        self.assertEqual(self.count(''), 0)

    def test_longest_prefix_wins(self):
        self.assertEqual(self.count(' Kafka'), 1)            # one token, not ' ' + 'Ka' + ...
        self.assertEqual(self.count('Kafka'), 4)             # 'Ka' + 'f' + 'k' + 'a'
        self.assertEqual(self.count(' Kafka, Docker'), 3)    # ' Kafka' ',' ' Docker'

    def test_a_word_without_merges_is_one_token_per_byte(self):
        self.assertEqual(self.count('Kubernetes'), 10)

    def test_non_ascii_counts_bytes_unless_merged(self):
        self.assertEqual(self.count('台'), 1)                 # merged entry
        self.assertEqual(self.count('灣'), 3)                 # three UTF-8 bytes

    def test_bytes_are_accepted_as_sent(self):
        self.assertEqual(wt.count_stock(self.vocabulary, ' Kafka'.encode()), 1)

    def test_a_byte_missing_from_the_vocabulary_is_skipped(self):
        vocabulary = wt.Vocabulary({b'a': 0})
        self.assertEqual(wt.count_stock(vocabulary, 'abca'), 2)
        self.assertEqual(wt.tokenize(vocabulary, 'abca'), [0, 0])


class ReadVocabulary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def path(self, name='ggml-x.bin'):
        return os.path.join(self.dir, name)

    def test_reads_the_vocab_block_after_the_mel_filters(self):
        write_ggml(self.path(), small_vocabulary_tokens(b' Kafka', b''), n_mel=80, n_fft=201)
        vocabulary = wt.read_vocabulary(self.path())
        self.assertEqual(vocabulary.token_to_id[b' Kafka'], 256)
        self.assertEqual(vocabulary.token_to_id[b'a'], 97)
        self.assertEqual(vocabulary.token_to_id[b''], 257)
        self.assertEqual(vocabulary.longest, 6)

    def test_a_repeated_string_keeps_the_last_id_like_whisper_cpp(self):
        write_ggml(self.path(), [b'a', b'b', b'a'])
        self.assertEqual(wt.read_vocabulary(self.path()).token_to_id[b'a'], 2)

    def test_bad_magic_truncation_and_missing_file_are_refused(self):
        write_ggml(self.path('magic.bin'), [b'a'], magic=0x12345678)
        with self.assertRaises(ValueError):
            wt.read_vocabulary(self.path('magic.bin'))
        write_ggml(self.path('cut.bin'), [b'abc', b'def'], truncate=-2)
        with self.assertRaises(ValueError):
            wt.read_vocabulary(self.path('cut.bin'))
        with self.assertRaises(OSError):
            wt.read_vocabulary(self.path('missing.bin'))

    def test_vocabulary_for_returns_none_instead_of_raising(self):
        write_ggml(self.path('magic.bin'), [b'a'], magic=1)
        self.assertIsNone(wt.vocabulary_for(self.path('magic.bin')))
        self.assertIsNone(wt.vocabulary_for(self.path('missing.bin')))
        self.assertIsNone(wt.vocabulary_for(None))
        self.assertIsNone(wt.vocabulary_for(''))

    def test_vocabulary_for_reads_a_file_once_and_rereads_a_changed_one(self):
        write_ggml(self.path(), [b'a'])
        first = wt.vocabulary_for(self.path())
        self.assertIs(wt.vocabulary_for(self.path()), first)
        write_ggml(self.path(), [b'a', b'bb'])
        self.assertIsNot(wt.vocabulary_for(self.path()), first)


class PinnedVersion(unittest.TestCase):
    """The golden counts are evidence only for the whisper.cpp the MSI actually builds. Bumping
    WHISPER_CPP_TAG without regenerating the fixture against the new whisper_tokenize() would let
    a changed tokenizer under-count the hotwords prompt, and -mc N+1 would then silently cut the
    hotwords. This test makes such a bump fail until the fixture is regenerated."""

    def test_the_fixture_was_made_with_the_pinned_whisper_cpp(self):
        workflow = os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml')
        with open(workflow, encoding='utf-8') as f:
            tags = [line.split(':', 1)[1].strip() for line in f
                    if line.strip().startswith('WHISPER_CPP_TAG:')]
        self.assertEqual(len(tags), 1, tags)        # control: the pin was found
        with open(FIXTURE, encoding='utf-8') as f:
            source = json.load(f)['source']
        self.assertIn(f'whisper.cpp {tags[0]} ', source,
                      'whisper.cpp was bumped: regenerate tests/fixtures/whispercpp_token_counts.json '
                      'with the new whisper_tokenize() (see the module docstring), then its "source"')


if __name__ == '__main__':
    unittest.main()
