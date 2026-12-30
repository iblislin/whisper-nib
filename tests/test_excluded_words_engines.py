# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#507: a word that the user excluded reaches no engine, whichever way the list in use changed (another
model, another profile, an import), and the stored list is not changed for it. All words are made up.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from test_model_overrides import Case, R32, at, deep  # noqa: E402
from test_whispercpp_tokens import small_vocabulary_tokens, write_ggml  # noqa: E402
from whispernib import (  # noqa: E402
    config_transfer, credentials, model_details, server_details, server_version, whispercpp_backend)
from whispernib import personal_dictionary as pd  # noqa: E402
from whispernib import transcription as tr  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(1600, dtype=np.int16)
HOTWORDS = ('model_options', 'common', 'hotwords')
MODEL_PATH = ('model_options', 'whispercpp', 'model_path')
BOTH = ['Kafka', 'Redis']
SERVER = 'http://10.0.0.5:9000/v1'


class Engine:
    """What the app touches of WhisperCppBackend; keeps the prompt field of each request."""
    prompt_source = 'local'

    def __init__(self, opts, log=None):
        self.opts = opts
        self.sent = []

    def update_options(self, opts):
        self.opts = opts

    def _request(self):
        fields = dict(whispercpp_backend.build_request_fields(
            dict(self.opts, condition_on_previous_text=True), 1))
        self.sent.append(fields.get('prompt', ''))

    def transcribe(self, audio, sample_rate=16000):
        self._request()
        return ' text'

    def transcribe_segments(self, audio, sample_rate=16000):
        self._request()
        return [(0.0, 1.0, ' text')]


class Excluding(Case):
    """A configuration with two models, and a dictionary file in this test's folder."""

    def setUp(self):
        super().setUp()
        self.hand_path = self.path('personal-dictionary.json')
        for patcher in (mock.patch('whispernib.app_paths.personal_dictionary_path',
                                   return_value=self.hand_path),
                        mock.patch.object(tr, '_say')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.first = self.model_file('ggml-breeze-turbo-r3.bin')
        self.second = self.model_file('ggml-breeze-turbo-r32.bin')
        tr.decode_log.take_note()

    def model_file(self, name):
        path = self.path(name)
        write_ggml(path, small_vocabulary_tokens())
        return path

    def data(self, hotwords, *more):
        return deep({'model_options': {
            'local': {'backend': 'whispercpp'}, 'common': {'hotwords': list(hotwords)},
            'whispercpp': {'server_path': '/opt/whisper-server', 'model_path': self.first}}}, *more)

    def exclude(self, word, state=pd.BLOCKED):
        pd.HandFile(self.hand_path).change(word, state)

    def dictate(self, engine):
        """The prompt field of one dictation, which the decode log must name too."""
        tr.transcribe_local(AUDIO, engine)
        note = tr.decode_log.take_note()
        self.assertEqual(note['_hotwords'] or '', engine.sent[-1])
        return engine.sent[-1]

    def engine(self):
        return Engine(tr.whispercpp_options())


class EveryWayToAnotherList(Excluding):
    def test_another_model(self):
        self.load(self.data(['Kafka'], {'model_overrides': {R32: {'model_options': {'common': {
            'hotwords': BOTH}}}}}))
        self.exclude('Redis')
        engine = self.engine()
        ConfigManager.set_config_value(self.second, *MODEL_PATH)
        ConfigManager.save_config()
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), BOTH, 'the control: her list')
        self.assertEqual(self.dictate(engine), 'Kafka')
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), BOTH)
        self.assertEqual(at(self.saved()['model_overrides'][R32], HOTWORDS), BOTH)

    def test_another_profile(self):
        profile = {'model_options': {'common': {'hotwords': BOTH}}}
        self.write(profile, os.path.join('profiles', 'work.yaml'))
        self.exclude('Redis')
        self.load(self.data(['Kafka']), profile='work')
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), BOTH, 'the control')
        self.assertEqual(self.dictate(self.engine()), 'Kafka')
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), BOTH)
        with open(self.path(os.path.join('profiles', 'work.yaml')), encoding='utf-8') as f:
            self.assertIn('Redis', f.read())

    def test_an_import(self):
        cm = self.load(self.data(['Kafka']))
        self.exclude('Redis')
        engine = self.engine()
        imported = self.write(self.data(BOTH), 'imported.yaml')
        rows = config_transfer.import_review_rows(cm, config_transfer.read_import(imported))
        for row in rows:
            row.checked = row.keys == HOTWORDS
        config_transfer.apply_import(cm, rows)
        ConfigManager.save_config()
        self.assertEqual(at(self.saved(), HOTWORDS), BOTH, 'the control: the import took place')
        self.assertEqual(self.dictate(engine), 'Kafka')
        self.assertEqual(at(self.saved(), HOTWORDS), BOTH)


class TheSameCheckForEveryRequest(Excluding):
    def test_the_engine_is_started_with_the_list_as_it_is_sent(self):
        self.load(self.data(BOTH))
        self.exclude('Redis')
        with mock.patch.object(whispercpp_backend, 'WhisperCppBackend', Engine):
            self.assertEqual(tr.create_local_model().opts['hotwords'], 'Kafka')

    def test_capitals_do_not_count(self):
        self.load(self.data(['Kafka', 'REDIS']))
        self.exclude('redis')
        self.assertEqual(self.dictate(self.engine()), 'Kafka')

    def test_a_word_included_again_comes_back(self):
        self.load(self.data(BOTH))
        engine = self.engine()
        self.assertEqual(self.dictate(engine), 'Kafka, Redis')
        self.exclude('Redis')       # the file changed between two requests
        self.assertEqual(self.dictate(engine), 'Kafka')
        self.exclude('Redis', pd.ADDED)
        self.assertEqual(self.dictate(engine), 'Kafka, Redis')

    def test_every_word_excluded_sends_no_list(self):
        self.load(self.data(['Redis']))
        self.exclude('Redis')
        self.assertEqual(self.dictate(self.engine()), '')

    def test_the_text_before_goes_behind_the_words_that_are_left(self):
        self.load(self.data(BOTH))
        self.exclude('Redis')
        engine = self.engine()
        with mock.patch.object(tr, '_whispercpp_token_counter', return_value=len):
            tr.transcribe_local(AUDIO, engine, context='before')
        self.assertEqual(engine.sent, ['Kafka before'])

    def test_a_transcript_of_a_file(self):
        self.load(self.data(BOTH))
        self.exclude('Redis')
        engine = Engine(dict(self.engine().opts, hotwords='Kafka, Redis'))
        tr.transcribe_timed(AUDIO, engine)
        self.assertEqual(engine.sent, ['Kafka'])

    def test_the_file_is_read_again_only_when_it_changed(self):
        self.load(self.data(BOTH))
        self.exclude('Redis')
        engine = self.engine()
        self.dictate(engine)
        with mock.patch.object(pd.HandFile, '_load', side_effect=AssertionError('read again')):
            self.assertEqual(self.dictate(engine), 'Kafka')


class AFileThatCannotBeRead(Excluding):
    def setUp(self):
        super().setUp()
        self.load(self.data(BOTH))
        self.exclude('Redis')
        self.sends = self.engine()
        self.assertEqual(self.dictate(self.sends), 'Kafka', 'the control')

    def assertNothingLeftOut(self):
        with self.assertLogs('personal_dictionary', 'WARNING') as logs:
            self.assertEqual(self.dictate(self.sends), 'Kafka, Redis')
        self.assertNotIn('Redis', '\n'.join(logs.output))

    def test_a_half_written_file(self):
        with open(self.hand_path, 'w', encoding='utf-8') as f:
            f.write('{"format": 1, "words": [{"te')
        self.assertNothingLeftOut()

    def test_a_file_of_a_newer_version(self):
        with open(self.hand_path, 'w', encoding='utf-8') as f:
            f.write('{"format": 99, "words": []}')
        self.assertNothingLeftOut()

    def test_it_is_tried_again_when_it_could_not_be_opened(self):
        os.utime(self.hand_path, ns=(1, 1))     # another stamp: it is read again
        with mock.patch('builtins.open', side_effect=PermissionError()), \
                self.assertLogs('personal_dictionary', 'WARNING'):
            self.assertEqual(pd.excluded_keys(), frozenset())
        self.assertEqual(self.dictate(self.sends), 'Kafka')


class ARemoteServer(Excluding):
    def post(self):
        """The hotwords field of one request to a self-hosted server."""
        record = {}

        def request(client, fields, *args, **kwargs):
            record.update(fields)
            return SimpleNamespace(text='x')

        with mock.patch.object(tr, 'OpenAI', lambda **kwargs: SimpleNamespace()), \
                mock.patch.object(tr, '_timed_api_request', request), \
                mock.patch.object(server_version, 'capabilities', return_value=frozenset()), \
                mock.patch.object(server_details, 'details', return_value=model_details.unknown('m')), \
                mock.patch.object(credentials, 'effective_key', return_value=('k', 'store')):
            tr.transcribe_api(AUDIO)
        sent = record['extra_body'].get('hotwords')
        self.assertEqual(tr.decode_log.take_note()['_hotwords'], sent)
        return sent

    def test_the_request(self):
        self.load(self.data(BOTH, {'model_options': {'use_api': True, 'api': {
            'base_url': SERVER, 'model': 'm'}}}))
        self.assertEqual(self.post(), 'Kafka, Redis')
        self.exclude('Redis')
        self.assertEqual(self.post(), 'Kafka')
        self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), BOTH)


if __name__ == '__main__':
    unittest.main()
