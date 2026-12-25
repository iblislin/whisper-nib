# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A recording that is longer than the server says it takes (#383) is not lost: it is not sent, stands in the
list of the correction page with its reason (#296), and the button there sends it all the same.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_too_long_for_the_server
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

import httpx
import openai

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_kept_recordings import AUDIO, WAIT, Folder  # noqa: E402
from whisperwriter import (credentials, engine_gate, error_log, server_details, server_version,  # noqa: E402
                           unfinished)
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

OWN = 'http://127.0.0.1:9/v1'
OPENAI = 'https://api.openai.com/v1'
SECONDS = len(AUDIO) / 16000
FAILED_LONG = {'failed': True, 'reason': unfinished.TOO_LONG}


class Server(Folder):
    def setUp(self):
        super().setUp()
        self.posts, self.status = 0, 200
        options = ConfigManager.get_config_section('model_options')
        options['use_api'] = True
        self.api = options['api']
        self.api.update(model='whisper-1', base_url=OWN)
        server_version.reset()
        self.addCleanup(server_version.reset)
        server_version.record(OWN, {'status': 'ok', 'version': '0.5.0', 'ready': True, 'quick': True,
                                    'capabilities': ['hotwords', 'vad_filter']})
        for patch in (mock.patch.dict(server_details._kept, clear=True),
                      mock.patch.object(server_details, '_key_now', lambda base_url: None),
                      mock.patch.object(credentials, 'effective_key', lambda *a, **k: ('dummy', 'file')),
                      mock.patch.object(unfinished, 'program_ends', False),
                      mock.patch.object(engine_gate, 'GATE', engine_gate.EngineGate()),
                      mock.patch.object(tr, 'OpenAI', self.client)):
            patch.start()
            self.addCleanup(patch.stop)

    def client(self, **kwargs):
        def handler(_request):
            self.posts += 1
            return httpx.Response(self.status, json={'text': 'the text'})
        return openai.OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handler)))

    def says(self, seconds, base_url=OWN):
        entry = {'id': 'whisper-1', 'max_audio_s': seconds}
        server_details._kept[base_url] = server_details._Kept(None, {'model_details': [entry]})

    def refused(self, error=tr.RecordingTooLong):
        with self.assertRaises(error) as caught:
            tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(error_log.classify(caught.exception), ('transcribe', 'recording-too-long'))
        [wav] = self.clips()
        return wav

    def send_all_the_same(self, wav):
        return tr.transcribe_waiting(wav, lambda: None, lambda: False, lambda: False)


class BeforeTheUpload(Server):
    def test_it_is_kept_with_its_reason_and_the_button_sends_it(self):
        self.says(SECONDS / 2)
        wav = self.refused()
        self.assertEqual((self.posts, unfinished.read(self.dir, wav)), (0, FAILED_LONG))
        self.assertEqual(self.rows(), [])
        self.assertEqual(unfinished.look(self.dir), {}, 'the control: it is of this run')
        self.assertEqual(self.send_all_the_same(wav).strip(), 'the text')
        self.assertEqual(self.posts, 1)

    def test_the_list_hears_the_reason(self):
        self.says(SECONDS / 2)
        told = []
        with mock.patch.object(unfinished, 'listener', lambda _folder, wav, place: told.append((wav, place))):
            wav = self.refused()
        self.assertEqual(told, [(wav, FAILED_LONG)])

    def test_one_that_is_as_long_as_that_is_sent(self):
        for says in (SECONDS, SECONDS * 2, None):
            self.says(says)
            self.assertEqual(tr.transcribe(AUDIO).strip(), 'the text')
        self.assertEqual(self.posts, 3)

    def test_one_that_is_not_kept_is_sent(self):
        """It would be lost here; and what the server says may be wrong."""
        self.says(SECONDS / 2)
        self.misc['save_recordings'] = 0
        self.assertEqual(tr.transcribe(AUDIO).strip(), 'the text')
        self.misc['save_recordings'] = 50
        with mock.patch.object(tr, 'save_recording', side_effect=OSError('No space left')):
            self.assertEqual(tr.transcribe(AUDIO).strip(), 'the text')
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual((self.posts, self.clips()), (2, []))

    def test_openai_and_the_engine_here_are_not_asked(self):
        self.says(SECONDS / 2, OPENAI)
        self.api['base_url'] = OPENAI
        self.assertEqual(tr.transcribe(AUDIO).strip(), 'the text')
        self.api['base_url'] = OWN
        self.says(SECONDS / 2)
        ConfigManager.get_config_section('model_options')['use_api'] = False
        self.assertEqual(tr.transcribe(AUDIO).strip(), 'text')
        self.assertEqual(self.posts, 1)


class TheServerRefuses(Server):
    def test_a_413_says_the_same(self):
        self.status = 413
        wav = self.refused(openai.APIStatusError)
        self.assertEqual((self.posts, unfinished.read(self.dir, wav)), (1, FAILED_LONG))

    def test_control_another_refusal_has_no_reason(self):
        self.status = 400
        with self.assertRaises(openai.APIStatusError) as caught:
            tr.transcribe(AUDIO)
        self.assertNotEqual(error_log.classify(caught.exception)[1], 'recording-too-long')
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(unfinished.read(self.dir, self.clips()[0]), {'failed': True})


class TheSign(Folder):
    def test_the_last_reason_counts_and_the_same_one_is_written_once(self):
        with mock.patch.object(unfinished, 'program_ends', False):
            for first in (None, tr.SessionSegment('20261225-101112-000', 3)):
                wav = tr.hand_in_recording(AUDIO, 5, session=first).result(WAIT)
                place = unfinished.read(self.dir, wav)
                sizes = []
                for reason in (None, None, unfinished.TOO_LONG, unfinished.TOO_LONG, None):
                    unfinished.mark_failed(self.dir, wav, reason=reason)
                    sizes.append(os.path.getsize(unfinished.path(self.dir, wav)))
                    self.assertEqual(unfinished.read(self.dir, wav),
                                     {**place, 'failed': True, **({'reason': reason} if reason else {})})
                self.assertEqual((sizes[0], sizes[2]), (sizes[1], sizes[3]))

    def test_a_reason_of_a_later_version_is_a_failure(self):
        wav = tr.hand_in_recording(AUDIO, 5).result(WAIT)
        with open(unfinished.path(self.dir, wav), 'a', encoding='utf-8') as f:
            f.write('\nfailed something-new')
        self.assertEqual(unfinished.read(self.dir, wav), {'failed': True})


if __name__ == '__main__':
    unittest.main()
