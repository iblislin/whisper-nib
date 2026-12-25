# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#354: a line that was cut off at the end of a file (a killed program, a full disk) swallows neither
the next label nor the next exclusion, in any of the files that are written line by line.

Every writer runs against a file whose last line is torn inside a Chinese character, which is the
worst case for the readers as well.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_line_files
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import decode_log, line_files, training_exclusion, transcription  # noqa: E402
from whisperwriter.evalset import store  # noqa: E402

A, B = '20261201-100000-001.wav', '20261201-100001-002.wav'
# cut inside the second character
TORN = ('{"wav": "%s", "action": "edit", "corrected": "沒說' % A).encode('utf-8')[:-1]


def load_path(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rec = tmp.name
        env = mock.patch.dict(os.environ, {
            'WHISPER_RECORDINGS_DIR': self.rec,
            'WHISPER_REVIEW_DRAFTS': self.path('drafts.jsonl'),
            'WHISPER_REVIEW_CORRECTIONS': self.path('corrections.jsonl'),
            'WHISPER_REVIEW_WAVS': self.rec, 'WHISPER_REVIEW_SKIP_SENT_MATCH': '1'})
        env.start()
        self.addCleanup(env.stop)

    def path(self, *parts):
        return os.path.join(self.rec, *parts)

    def put(self, name, data):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), 'wb') as f:
            f.write(data)

    def lines(self, name):
        with open(self.path(name), 'rb') as f:
            return f.read().split(b'\n')


class Append(Case):
    def test_whole_lines_follow_each_other(self):
        line_files.append(self.path('x'), '一\n')
        line_files.append(self.path('x'), '二\n三\n')
        self.assertEqual(self.lines('x'), ['一'.encode(), '二'.encode(), '三'.encode(), b''])

    def test_a_torn_line_is_ended_first(self):
        self.put('x', TORN)
        line_files.append(self.path('x'), 'next\n')
        self.assertEqual(self.lines('x'), [TORN, b'next', b''])

    def test_a_text_that_utf8_cannot_hold_writes_nothing(self):
        self.put('x', b'one\n')
        with self.assertRaises(UnicodeEncodeError):
            line_files.append(self.path('x'), 'good \ud800\n')
        self.assertEqual(self.lines('x'), [b'one', b''])


class EveryWriter(Case):
    """After a torn line the new row stands on a line of its own, and its reader finds it."""

    def check(self, name, write):
        self.put(name, TORN)
        write()
        lines = self.lines(name)
        self.assertEqual(lines[0], TORN, name)
        self.assertEqual((len(lines), lines[-1]), (3, b''), name)

    def test_the_index(self):
        self.check('index.tsv', lambda: transcription.log_recording(B, 1.0, '好'))
        self.assertEqual(list(store._index_wavs(self.rec)), [B])

    def test_the_sessions(self):
        self.check('sessions.tsv', lambda: transcription.log_session_segment(B, 's', 1, ''))

    def test_an_exclusion(self):
        self.check('training-exclusions.jsonl', lambda: training_exclusion.set_excluded(self.rec, B))
        self.assertEqual(training_exclusion.excluded_wavs(self.rec), {B})

    def test_the_decode_rows_and_the_prompts(self):
        self.put(B, b'RIFF')
        self.put('prompts.jsonl', TORN)
        self.check('decode.jsonl', lambda: decode_log.record(self.rec, B, {}, hotwords='詞'))
        self.assertEqual(len(self.lines('prompts.jsonl')), 3)

    def test_a_torn_line_does_not_stop_the_decode_rows_from_being_pruned(self):
        self.put(A, b'RIFF')
        self.put(B, b'RIFF')
        self.put('decode.jsonl', b'{"wav": "\xe6\n')
        for wav in (A, B):
            decode_log.record(self.rec, wav, {}, hotwords='詞 ' + wav)
        self.assertEqual(decode_log.prune(self.rec, [A]), 1)
        lines = self.lines('decode.jsonl')
        self.assertEqual(lines[0], b'{"wav": "\xe6', 'the torn line is kept as it is')
        self.assertEqual(json.loads(lines[1])['wav'], B)
        self.assertEqual(len(lines), 3)

    def test_the_evaluation_set(self):
        self.check('evalset/evalset.jsonl', lambda: store.skip_clip(self.rec, B))
        self.assertEqual(store._skipped_wavs(self.rec), {B})

    def test_a_label_of_the_correction_window(self):
        from whisperwriter.ui import correction_panel as cpn
        self.check('corrections-weak.jsonl', lambda: cpn.record_weak(B, '草稿'))
        self.check('corrections.jsonl', lambda: cpn.record_edit(B, '草稿', '改好的'))
        self.assertEqual(cpn.label_statuses(), {B: 'edit'})
        self.assertEqual(cpn.committed_texts([A, B]), {B: '改好的'})
        cpn.record_silence(B, '草稿')
        self.assertEqual(cpn.undo_silence(B), 'edit')
        self.assertEqual(cpn.committed_texts([B]), {B: '改好的'})

    def test_the_lists_of_the_correction_window(self):
        from whisperwriter.ui import correction_panel as cpn
        torn = f'{A}\t1.00\t沒說'.encode('utf-8')[:-1]
        self.put('index.tsv', torn)
        self.put('sessions.tsv', f'{A}\ts\t1\t沒說'.encode('utf-8')[:-1])
        transcription.log_session_segment(B, 's', 2, '沒')
        transcription.log_recording(B, 1.0, '好')
        self.assertEqual(cpn.read_recent(1), [(B, '好')])
        self.assertEqual(cpn.read_sessions([B])[B], ('s', 2, '沒'))
        self.assertEqual(cpn.read_session('s').segments[-1], (B, '好'))

    def test_the_review_in_the_terminal(self):
        cli = load_path('whisper_review_354', os.path.join(REPO, 'bin', 'whisper-review'))
        self.check('corrections.jsonl', lambda: cli.append_correction(B, 'x', 'y', 'edit'))
        self.assertEqual(cli.already_reviewed(self.path('corrections.jsonl')), {B})

    def test_the_review_in_the_browser(self):
        web = load_path('whisper_review_web_354', os.path.join(REPO, 'bin', 'whisper-review-web'))
        state = web.ReviewState()
        self.check('corrections.jsonl', lambda: state.append_correction(B, 'x', 'y', 'edit'))
        self.assertEqual([r['wav'] for r in web.load_jsonl(self.path('corrections.jsonl'))], [B])


if __name__ == '__main__':
    unittest.main()
