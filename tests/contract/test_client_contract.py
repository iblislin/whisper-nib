# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's real transcription request, checked against docs/api/openapi.yaml (#19, server plan
Task 5). `transcription.transcribe_api` runs unchanged with the real `openai.OpenAI` client; only
the HTTP transport is replaced by an httpx.MockTransport that records the request the SDK would
have put on the wire. The recorded bytes go through the Task 4 validator, so a client change that
sends an undeclared field or a wrong type fails here before any server sees it.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest \
         discover -s tests/contract -t . -p 'test_client_contract.py' -v
"""
import os
import sys
import unittest
from email.parser import BytesParser
from email.policy import HTTP
from unittest import mock

import httpx
import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# tools/run_tests_parallel.py discovers this module with tests/ as the top level, where
# `tests.contract` is not importable unless the repository root is on the path.
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from tests.contract.openapi_contract import load_spec, validate_request  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PATH = '/v1/audio/transcriptions'
AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7   # 0.2 s of int16 samples
EXTENSION_FIELDS = ('vad_filter', 'condition_on_previous_text', 'temperature_fallback',
                    'hotwords')


def field_names(content_type, body):
    """Names of the multipart form fields of a request body."""
    head = b'Content-Type: ' + content_type.encode() + b'\r\nMIME-Version: 1.0\r\n\r\n'
    message = BytesParser(policy=HTTP).parsebytes(head + body)
    return [part.get_param('name', header='content-disposition')
            for part in message.iter_parts()]


class ClientContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = load_spec()

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.mo = cm.config['model_options']
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda m: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def capture(self, base_url, **common):
        """Run transcribe_api against a mock transport; return the one request it sent."""
        self.mo['api'].update(model='whisper-1', base_url=base_url)
        self.mo['common'].update(language='zh', initial_prompt='prompt', temperature=0.2)
        self.mo['common'].update(common)
        self.mo['local'].update(vad_filter=True, condition_on_previous_text=False)
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={'text': 'x'})

        def factory(**kwargs):
            return openai.OpenAI(**kwargs,
                                 http_client=httpx.Client(transport=httpx.MockTransport(handler)))

        with mock.patch.object(tr, 'OpenAI', factory), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'dummy-key-for-tests'}):
            self.assertEqual(tr.transcribe_api(AUDIO), 'x')
        self.assertEqual(len(seen), 1, 'expected exactly one request')
        return seen[0]

    def errors(self, request):
        self.assertEqual(request.url.path, PATH)
        return validate_request(self.spec, request.method, request.url.path,
                                request.headers['content-type'], request.content)

    def test_self_hosted_request_conforms(self):
        request = self.capture('http://127.0.0.1:9/v1', hotwords='Kafka, Docker')
        self.assertEqual(self.errors(request), [])
        names = field_names(request.headers['content-type'], request.content)
        for name in EXTENSION_FIELDS:
            self.assertIn(name, names)
        self.assertIn('file', names)

    def test_openai_request_has_no_extensions_and_conforms(self):
        request = self.capture('https://api.openai.com/v1', hotwords='Kafka, Docker')
        self.assertEqual(self.errors(request), [])
        names = field_names(request.headers['content-type'], request.content)
        for name in EXTENSION_FIELDS:
            self.assertNotIn(name, names)
        self.assertIn('file', names)

    # TODO(Task 22): test_post_processing_part_is_json_and_conforms, once the app sends the
    # `post_processing` multipart part (Task 22 has not landed in this branch).


if __name__ == '__main__':
    unittest.main()
