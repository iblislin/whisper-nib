# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The local engine behind the routes of docs/api/openapi.yaml (#383), so that the contract suite which every
server has to pass can ask it too: whisper-server speaks /inference, and WhisperCppBackend translates.

For the tests, with tests/fake_whisper_server.py as the server (tests/contract/test_model_claims.py), and as a
command for a real one:

    python tests/local_engine_bridge.py --server <whisper-server> --model <ggml file> --audio <speech.wav> \\
                                        [--vad <ggml silero file>] [--device cpu] [--logs DIR]

It prints what tools/contract_check.py prints and exits as that does. The Python needs the program's packages.
"""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import wave

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [REPO, os.path.join(REPO, 'src'), os.path.join(REPO, 'tests')]

from fake_bare_backend import KEY, BareBackend, refusal  # noqa: E402
from whisperwriter import model_details, whispercpp_backend  # noqa: E402

VERSION = '0.5.0'
CAPABILITIES = ['hotwords', 'vad_filter', 'condition_on_previous_text']


def answer_of(engine):
    """What a server with this engine says in GET /v1/capabilities, beside its version and its models."""
    return {'parallel_transcriptions': 1, 'model_details': [model_details.to_entry(engine.details)]}


def options_of(model_options, fields):
    """`model_options` as the program would have them for a request with these fields."""
    common = dict(model_options.get('common') or {}, language=fields.get('language'),
                  hotwords=fields.get('hotwords'), initial_prompt=fields.get('prompt'),
                  temperature=float(fields.get('temperature', 0)))
    local = dict(model_options.get('local') or {}, vad_filter=fields.get('vad_filter') == 'true',
                 condition_on_previous_text=fields.get('condition_on_previous_text') != 'false')
    return whispercpp_backend.parse_options(dict(model_options, common=common, local=local))


def bridge(engine, model_options):
    """A BareBackend that has `engine`, started with these model_options, transcribe."""
    one_at_a_time = threading.Lock()        # the options are the engine's, not the request's

    def transcribe(fields, audio):
        try:
            with wave.open(io.BytesIO(audio)) as sound:
                samples = np.frombuffer(sound.readframes(sound.getnframes()), dtype=np.int16)
        except (wave.Error, EOFError):
            return 422, refusal('invalid_request_error', 'invalid field: file')
        with one_at_a_time:
            engine.update_options(options_of(model_options, fields))
            if fields.get('response_format') != 'verbose_json':
                return 200, {'text': engine.transcribe(samples)}
            segments = engine.transcribe_segments(samples)
        return 200, {'text': ''.join(text for _, _, text in segments),
                     'segments': [{'start': start, 'end': end, 'text': text} for start, end, text in segments]}

    health = {'status': 'ok', 'version': VERSION, 'ready': True, 'capabilities': CAPABILITIES,
              'model': engine.details.id}
    return BareBackend(version=VERSION, model=engine.details.id, said=answer_of(engine), transcribe=transcribe,
                       answers={'/health': (200, (), json.dumps(health).encode())})


def main(argv=None):
    p = argparse.ArgumentParser(description='The contract suite over a local whisper-server.')
    p.add_argument('--server', required=True)
    p.add_argument('--model', required=True)
    p.add_argument('--audio', required=True)
    p.add_argument('--vad')
    p.add_argument('--device', choices=('gpu', 'cpu'), default='gpu')
    p.add_argument('--logs', help="folder for whisper-server.log (default: none is kept)")
    a = p.parse_args(argv)
    from tools import contract_check
    model_options = {'whispercpp': {'server_path': os.path.abspath(a.server), 'device': a.device,
                                    'model_path': os.path.abspath(a.model),
                                    'vad_model_path': os.path.abspath(a.vad) if a.vad else None}}
    engine = whispercpp_backend.WhisperCppBackend(options_of(model_options, {}), log_dir=a.logs or False)
    try:
        print('features:', ', '.join(sorted(engine.features)) or 'none')
        with bridge(engine, model_options) as server, tempfile.TemporaryDirectory() as folder:
            key = os.path.join(folder, 'key')
            with open(key, 'w', encoding='utf-8') as f:
                f.write(KEY)
            return contract_check.main(['--url', server.url, '--key-file', key, '--audio', a.audio])
    finally:
        with contextlib.suppress(OSError):
            engine.close()


if __name__ == '__main__':
    sys.exit(main())
