# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/decode_round.py (#288, #293): what each request of a round holds, stopping and going on, whose texts they are.

Run:  python -m unittest tests.test_decode_round
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
import wave  # noqa: E402
from unittest import mock  # noqa: E402

import numpy as np  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'gpu-train'))

import decode_round  # noqa: E402
import score_round  # noqa: E402
from whisperwriter import whispercpp_backend  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

ROWS = [('a', 0, 1), ('a', 1, 2), ('b', 0, 3), ('a', 2, 4), ('b', 1, 5)]


class FakeEngine:
    """Writes the length of the sound as its text, and notes what it was asked."""

    def __init__(self, stop_after=None):
        self.asked, self.stop_after = [], stop_after

    def fit(self, words, limit):
        return words[:limit]

    def ask(self, audio, words, before, spec):
        if self.stop_after is not None and len(self.asked) == self.stop_after:
            raise KeyboardInterrupt
        self.asked.append((words, before))
        text = '' if len(audio) == 1600 * 4 else f'第{len(audio) // 1600}句'
        return {'raw': text, 'text': text}

    def close(self):
        pass


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = folder.name
        for name in ('server', 'vad', 'm.bin'):
            self.put(name, name)
        self.put('terms.txt', 'x\ny\nz\n')
        rows = []
        for lecture, n, tenths in ROWS:
            wav = f'{lecture}{n}.wav'
            with wave.open(os.path.join(self.at, wav), 'wb') as w:
                w.setparams((1, 2, 16000, 0, 'NONE', ''))
                w.writeframes(np.zeros(1600 * tenths, np.int16).tobytes())
            rows.append({'lecture': lecture, 'n': n, 'audio': wav, 'text': f'第{tenths}句', 'listed': [wav], 'said': f'before {wav}'})
        self.put('refs.jsonl', ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))

    def put(self, name, text):
        with open(os.path.join(self.at, name), 'w', encoding='utf-8') as f:
            f.write(text)

    def job(self, **output):
        spec = {'file': 'out', 'set': 's', 'engine': 'server', **output}
        self.put('job.json', json.dumps({
            'round': 'x', 'run': 'new', 'base': 'new', 'models': ['new'], 'texts': 'texts/{model}/{file}.jsonl',
            'sets': {'s': {'refs': 'refs.jsonl', 'id': ['lecture', 'n']}}, 'measures': [{'key': 'm', 'kind': 'mer', 'set': 's', 'file': 'out'}],
            'decode': {'server': 'server', 'vad': 'vad', 'words': 'terms.txt', 'models': {'new': {'ggml': 'm.bin'}}, 'outputs': [spec]}}))
        return decode_round.Job(os.path.join(self.at, 'job.json'))

    def run_it(self, engine, limit=0, **output):
        job = self.job(**output)
        with mock.patch.object(decode_round, 'Server', lambda *_: engine), contextlib.redirect_stdout(io.StringIO()):
            decode_round.one_model(job, 'server', 'new', limit)
        with open(job.out('new', 'out'), encoding='utf-8') as f:
            return [json.loads(line) for line in f]


class Requests(Folder):
    def test_a_list_and_a_text_of_the_row(self):
        engine = FakeEngine()
        self.run_it(engine, list={'field': 'listed'}, before={'field': 'said'})
        self.assertEqual(engine.asked[0], (['a0.wav'], 'before a0.wav'))
        self.assertEqual(engine.asked[-1], (['b1.wav'], 'before b1.wav'))

    def test_nothing_and_the_common_list(self):
        engine = FakeEngine()
        self.run_it(engine)
        self.assertEqual(engine.asked, [([], '')] * 5)
        engine = FakeEngine()
        os.unlink(os.path.join(self.at, 'texts/new/out.jsonl'))
        self.run_it(engine, list={'tokens': 2})
        self.assertEqual(engine.asked, [(['x', 'y'], '')] * 5)

    def test_the_own_text_before_stays_in_its_lecture_and_skips_silence(self):
        engine = FakeEngine()
        self.run_it(engine, before={'own': 200, 'within': 'lecture'})
        self.assertEqual([b for _, b in engine.asked], ['', '第1句', '', '第1句第2句', '第3句'])       # a2 wrote nothing
        self.assertEqual(decode_round.tail(['第1句', '第2句'], 4), '句第2句')
        self.assertEqual(decode_round.tail(['one', 'two'], 9), 'one two')

    def test_the_window_is_never_shorter_than_the_sound(self):
        second = 16000
        self.assertEqual([decode_round.frames(s * second, w) for s, w in ((3, None), (3, [4, 15]), (13, [4, 15]), (27, [4, 15]))], [0, 750, 850, 0])
        self.assertEqual(decode_round.frames(5 * second + 1, [0, 0]), 251)


class StoppingAndGoingOn(Folder):
    def test_the_second_run_goes_on_and_gives_the_same(self):
        spec = {'before': {'own': 200, 'within': 'lecture'}}
        with self.assertRaises(KeyboardInterrupt):
            self.run_it(FakeEngine(stop_after=3), **spec)
        folder = os.path.join(self.at, 'texts/new')
        (part,) = os.listdir(folder)
        with open(os.path.join(folder, part), 'a') as f:
            f.write('{"lecture": "a", "n"')          # the stop came in the middle of a line
        second = FakeEngine()
        rows = self.run_it(second, **spec)
        self.assertEqual([b for _, b in second.asked], ['第1句第2句', '第3句'])
        self.assertEqual([(r['lecture'], r['n'], r['text']) for r in rows], [('a', 0, '第1句'), ('a', 1, '第2句'), ('b', 0, '第3句'), ('a', 2, ''), ('b', 1, '第5句')])
        self.assertEqual(sorted(os.listdir(folder)), ['out.jsonl', 'out.jsonl.meta.json'])
        self.assertEqual(os.stat(os.path.join(folder, 'out.jsonl')).st_mode & 0o77, 0) if os.name != 'nt' else None

    def test_a_whole_file_is_left_alone_and_a_foreign_one_stops_the_run(self):
        self.run_it(FakeEngine())
        idle = FakeEngine()
        self.run_it(idle)
        self.assertEqual(idle.asked, [])
        for change in (lambda: self.put('m.bin', 'other weights'), lambda: self.put('server', 'other server'), lambda: self.put('refs.jsonl', '')):
            with self.subTest(), self.assertRaisesRegex(decode_round.Wrong, 'made in another way'):
                self.setUp()
                self.run_it(FakeEngine())
                change()
                self.run_it(idle)
        self.setUp()
        self.run_it(FakeEngine(), limit=2)
        with self.assertRaisesRegex(decode_round.Wrong, 'made in another way'):      # a trial is not the whole set
            self.run_it(idle)

    def test_another_library_beside_the_server_is_another_server(self):
        self.put('libwhisper.so', 'one')
        self.run_it(FakeEngine())
        self.put('libwhisper.so', 'two')
        with self.assertRaisesRegex(decode_round.Wrong, 'made in another way'):
            self.run_it(FakeEngine())

    def test_the_scorer_reads_it_and_knows_whose_it_is(self):
        self.run_it(FakeEngine())
        with open(os.path.join(self.at, 'job.json'), encoding='utf-8') as f:
            job = json.load(f)
        results, _ = score_round.score(job, self.at, {'ggml_q8_0_sha256': decode_round.sha256(os.path.join(self.at, 'm.bin'))})
        self.assertEqual(results[0]['counts'], [[3, 15]])
        with self.assertRaisesRegex(score_round.Wrong, 'not from the weights'):
            score_round.score(job, self.at, {'ggml_q8_0_sha256': 'x'})

    def test_a_job_that_asks_for_something_unknown(self):
        for output in ({'lists': 1}, {'engine': 'x'}, {'engine': 'greedy', 'segments': True}):
            with self.subTest(output=output), self.assertRaises(decode_round.Wrong):
                self.job(**output)


class FakeBackend:
    vendor, restarts, prompt_bpe = 'cuda', 0, True

    def __init__(self, opts, **_kwargs):
        self.opts, self.sent = opts, []

    def update_options(self, opts):
        self.opts = opts

    def _fields(self, form):
        self.sent.append(dict(whispercpp_backend.build_request_fields(self.opts, 5, form)))

    def transcribe(self, audio, _rate=16000):
        self._fields('text')
        self.peak = int(np.abs(audio.astype(int)).max())
        return ' 好的 '

    def transcribe_segments(self, audio, _rate=16000):
        self._fields('verbose_json')
        return [(0.0, 1.0, ' 好'), (1.0, 2.0, '的')]

    def close(self):
        pass


class TheProgramsOwnRequest(Folder):
    def test_list_text_window_times_and_gain_reach_the_server(self):
        usual, old = whispercpp_backend.build_request_fields, ConfigManager._instance
        self.addCleanup(setattr, whispercpp_backend, 'build_request_fields', usual)
        self.addCleanup(setattr, ConfigManager, '_instance', old)
        from whisperwriter import whispercpp_tokens
        with mock.patch.object(whispercpp_backend, 'WhisperCppBackend', FakeBackend), mock.patch.object(whispercpp_tokens, 'vocabulary_for', lambda _path: None), \
                mock.patch.object(whispercpp_tokens, 'count_tokens', lambda _vocabulary, text, _bpe: len(text)):
            with mock.patch.object(FakeBackend, 'prompt_bpe', False), self.assertRaisesRegex(decode_round.Wrong, 'cuts a prompt in another way'):
                decode_round.Server(self.job(), os.path.join(self.at, 'm.bin'))         # a build without patch 0016
            server = decode_round.Server(self.job(), os.path.join(self.at, 'm.bin'))
            sound = np.full(3 * 16000, 1000, np.int16)
            out = server.ask(sound, ['林小華', '陳大文'], '剛才說的話', {'window': [4, 15]})
            sent = server.backend.sent[-1]
            self.assertEqual((sent['prompt'], sent['audio_ctx'], sent['response_format']), ('林小華, 陳大文 剛才說的話', '750', 'text'))
            self.assertEqual((out['raw'], out['text'], out['sent']), (' 好的 ', '好的', 5))
            self.assertGreater(server.backend.peak, 20000)
            server.ask(sound, [], '', {'gain': False})
            sent = server.backend.sent[-1]
            self.assertFalse({'prompt', 'audio_ctx'} & set(sent))
            self.assertEqual(server.backend.peak, 1000)
            out = server.ask(sound, [], '', {'segments': True})
            self.assertEqual((out['segments'], server.backend.sent[-1]['response_format']), ([[0.0, 1.0, ' 好'], [1.0, 2.0, '的']], 'verbose_json'))
            self.assertEqual(server.fit(['ab', 'cd', 'ef'], 6), ['ab', 'cd'])


if __name__ == '__main__':
    unittest.main()
