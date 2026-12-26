# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The cases of the contract suite about what a model says it can do (`model_details`, #383): the local engine
passes them, and a server that claims something false fails the case that asks for it.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.contract.test_model_claims -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import struct
import tempfile
import threading
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [REPO, os.path.join(REPO, 'src')]

import fake_bare_backend  # noqa: E402
import local_engine_bridge  # noqa: E402
import test_whispercpp_backend as twb  # noqa: E402
from fake_bare_backend import DETAILS, MODEL, BareBackend, refusal  # noqa: E402
from tools import contract_check  # noqa: E402
from whisperwriter import model_details  # noqa: E402

CASES = ('test_model_details_are_of_listed_models', 'test_a_word_list_up_to_its_limit_and_beyond',
         'test_a_field_the_model_does_not_take_changes_nothing', 'test_the_languages_and_no_other',
         'test_the_listed_request_fields', 'test_time_stamps', 'test_a_recording_longer_than_the_longest_413',
         'test_as_many_at_once_as_it_says', 'test_no_punctuation_when_it_says_so')
LONGEST_S = 2


def outcomes(server, *options):
    """(exit status, {case: 'PASS' | 'FAIL' | 'ERROR' | 'SKIP'}, the output) of the suite."""
    with tempfile.TemporaryDirectory() as folder:
        key, audio = os.path.join(folder, 'key'), os.path.join(folder, 'a.wav')
        with open(key, 'w', encoding='utf-8') as f:
            f.write(fake_bare_backend.KEY)
        with wave.open(audio, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(bytes(3200))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = contract_check.main(['--url', server.url, '--key-file', key, '--audio', audio, *options])
    lines = [line.split(' ', 1) for line in out.getvalue().splitlines() if ' test_' in line]
    return code, {rest.split(':')[0]: word for word, rest in lines}, out.getvalue()


class Able:
    """A server whose model can do all that is asked for; `faults` name what it does not keep."""

    ENTRY = {'id': MODEL, 'languages': ['zh', 'en'], 'punctuation': True,
             'word_list': {'limit': 20, 'unit': 'whisper_tokens', 'keeps': 'end'},
             'prompt': {'limit': 20, 'unit': 'whisper_tokens', 'shared_with_word_list': True},
             'request_fields': ['temperature', 'vad_filter'], 'window_s': 30, 'max_audio_s': LONGEST_S,
             'timestamps': 'segment', 'corrections': False}

    def __init__(self, *faults, **said):
        self.faults = faults
        self.both = threading.Barrier(2)
        entry = dict(self.ENTRY, **said)
        self.server = BareBackend(said={'model_details': [entry], 'parallel_transcriptions': 2},
                                  transcribe=self.transcribe)

    def transcribe(self, fields, audio):
        if 'no word list' in self.faults and 'hotwords' in fields:
            return 500, refusal('server_error', 'internal error')
        if 'short word list' in self.faults and len(fields.get('hotwords', '')) > 40:
            return 422, refusal('invalid_request_error', 'invalid field: hotwords')
        if fields.get('language', 'zh') not in ('zh', 'en') and 'any language' not in self.faults:
            return 422, refusal('invalid_request_error', 'invalid field: language')
        if 'one language' in self.faults and fields.get('language') == 'en':
            return 422, refusal('invalid_request_error', 'invalid field: language')
        if 'no vad_filter' in self.faults and 'vad_filter' in fields:
            return 422, refusal('invalid_request_error', 'invalid field: vad_filter')
        if len(audio) > 44 + LONGEST_S * 32000 and 'any length' not in self.faults:
            return 413, refusal('invalid_request_error', 'the file is too large')
        if 'one at a time' in self.faults:
            try:
                if self.both.wait(0.3):
                    return 503, refusal('server_error', 'busy')
            except threading.BrokenBarrierError:        # no second request came
                self.both.reset()
        text = 'And so, my fellow Americans.'
        if 'hotwords' in fields and 'the list counts' in self.faults:
            text = fields['hotwords']
        body = {'text': text}
        if fields.get('response_format') == 'verbose_json' and 'no segments' not in self.faults:
            times = [(0.0, 1.0), (1.0, 2.0)]
            body['segments'] = [{'start': start, 'end': end, 'text': 'x'} for start, end in
                                (reversed(times) if 'times go back' in self.faults else times)]
        return 200, body


class ARightServer(unittest.TestCase):
    def test_everything_that_it_says_is_asked_for(self):
        with Able().server as server:
            code, cases, out = outcomes(server)
        self.assertEqual(code, 0, out)
        self.assertEqual({case for case in CASES if cases[case] != 'PASS'},
                         {'test_a_field_the_model_does_not_take_changes_nothing',
                          'test_no_punctuation_when_it_says_so'}, out)

    def test_the_bare_one(self):
        with BareBackend() as server:
            code, cases, out = outcomes(server)
        self.assertEqual(code, 0, out)
        self.assertEqual({case for case in CASES if cases[case] != 'PASS'},
                         {'test_a_word_list_up_to_its_limit_and_beyond', 'test_as_many_at_once_as_it_says',
                          'test_a_recording_longer_than_the_longest_413'}, out)

    def test_one_that_says_nothing_is_skipped_visibly(self):
        with BareBackend(details=False) as server:
            code, cases, out = outcomes(server)
        self.assertEqual((code, {cases[case] for case in CASES}), (0, {'SKIP'}), out)

    def test_a_name_that_is_an_alias(self):
        with BareBackend(said={'model_details': [dict(DETAILS, aliases=['old'])]}) as server:
            for name, word in (('old', 'PASS'), ('of-another', 'SKIP')):
                self.assertEqual(outcomes(server, '--model', name)[1]['test_time_stamps'], word, name)


class AWrongServer(unittest.TestCase):
    """Each claims one thing that is false, and only the case that asks for it fails."""

    def fails(self, server, *cases):
        with server:
            code, got, out = outcomes(server)
        self.assertEqual((code, {case for case, word in got.items() if word in ('FAIL', 'ERROR')}),
                         (1, set(cases)), out)

    def test_the_faults(self):
        for fault, case in (
                ('no word list', 'test_a_word_list_up_to_its_limit_and_beyond'),
                ('short word list', 'test_a_word_list_up_to_its_limit_and_beyond'),
                ('any language', 'test_the_languages_and_no_other'),
                ('one language', 'test_the_languages_and_no_other'),
                ('no vad_filter', 'test_the_listed_request_fields'),
                ('any length', 'test_a_recording_longer_than_the_longest_413'),
                ('one at a time', 'test_as_many_at_once_as_it_says'),
                ('no segments', 'test_time_stamps'),
                ('times go back', 'test_time_stamps')):
            with self.subTest(fault):
                self.fails(Able(fault).server, case)

    def test_false_where_it_can(self):
        self.fails(Able('the list counts', word_list=False).server,
                   'test_a_field_the_model_does_not_take_changes_nothing')
        self.fails(Able(timestamps=False).server, 'test_time_stamps')
        self.fails(Able(punctuation=False).server, 'test_no_punctuation_when_it_says_so')

    def test_a_foreign_model_and_one_named_twice(self):
        for entries in ([DETAILS, dict(DETAILS, id='of-another-key')], [DETAILS, DETAILS]):
            self.fails(BareBackend(said={'model_details': entries}), 'test_model_details_are_of_listed_models')


class TheLocalEngine(twb.FakeServerCase):
    """WhisperCppBackend behind the bridge, with a stand-in for whisper-server."""

    def engine(self, **control):
        model = os.path.join(self.tmp.name, 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin')
        with open(model, 'wb') as f:
            f.write(struct.pack('<I11i', 0x67676d6c, 51866, 1500, 1280, 20, 32, 448, 1280, 20, 4, 128, 7))
        options = self.opts({'model_path': model}, prompt_tokens=3, **control)
        self.section = twb.model_options(
            server_path=self.binary, vad_model_path=twb.SILERO, model_path=model,
            extra_args=f"--fake-control {os.path.join(self.tmp.name, 'control.json')}")
        engine = twb.wcpp.WhisperCppBackend(options, log=twb.quiet, log_dir=self.log_dir)
        self.backends.append(engine)
        return engine

    def test_it_keeps_the_contract(self):
        engine = self.engine()
        with local_engine_bridge.bridge(engine, self.section) as server:
            code, cases, out = outcomes(server)
        self.assertEqual(code, 0, out)
        self.assertEqual({case for case in CASES if cases[case] == 'PASS'}, {
            'test_model_details_are_of_listed_models', 'test_a_word_list_up_to_its_limit_and_beyond',
            'test_the_listed_request_fields', 'test_time_stamps', 'test_as_many_at_once_as_it_says'}, out)

    def test_control_the_fields_reach_the_engine(self):
        engine = self.engine()
        with local_engine_bridge.bridge(engine, self.section) as server:
            outcomes(server)
        sent = [request['fields'] for request in self.requests()]
        self.assertIn('0.20', {fields['temperature'] for fields in sent})
        self.assertIn('true', {fields['vad'] for fields in sent})
        self.assertIn('JFK', {fields.get('prompt') for fields in sent})

    def test_the_program_reads_the_same_from_that_answer(self):
        engine = self.engine()
        self.assertEqual(model_details.from_answer(local_engine_bridge.answer_of(engine), engine.details.id),
                         engine.details)
        self.assertIs(engine.details.punctuation, True)
        self.assertEqual(engine.details.word_list, model_details.WordList(223, 'whisper_tokens', 'end'))

    def test_the_features_of_the_server(self):
        for health, features in (
                ('{"status":"ok"}', ()), ('{"status":"ok","features":["start_prompt"]}', ('start_prompt',)),
                ('{"status":"ok","features":"start_prompt"}', ()), ('{"features":[1,"a",null]}', ('a',)),
                ('[]', ()), ('not json', ()), ('\ufffd' * 40000, ())):
            with self.subTest(health[:30]):
                self.assertEqual(self.engine(health=health).features, frozenset(features))


if __name__ == '__main__':
    unittest.main()
