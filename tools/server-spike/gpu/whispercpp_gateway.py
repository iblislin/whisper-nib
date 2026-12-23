# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
SPIKE ONLY (#41): the released gateway in front of our whisper.cpp server, to measure that pair.

Run inside the gateway image, which has the `gateway` package:

    python /spike/whispercpp_gateway.py        with the gateway's usual WHISPERNIB_* settings and
                                               SPIKE_MODEL_ID, the one model the server has loaded

`WhisperCppBackend` is what the gateway would need for candidate (b); it is not part of the product.
The request fields are the ones the app sends its own local whisper-server
(src/whisperwriter/whispercpp_backend.py, build_request_fields).
"""
import logging
import os

import httpx

from gateway import app as gateway_app
from gateway import backends
from gateway.config import Settings


class WhisperCppBackend(backends._HttpBackend):
    """whisper.cpp's whisper-server: one process, one model, one request at a time, `/inference`.

    Per request it can do: `vad_filter` (with a VAD model loaded at start), `temperature_fallback`
    (as a start and ONE step, the form of every list the app sends), `condition_on_previous_text`
    (`false` exactly only without a prompt: with one it needs the prompt's token count, and the
    server has no route for that), and `hotwords` as the prompt of every window, which is what the
    app's local whisper.cpp engine does with them.
    """

    name = 'whispercpp'
    capabilities = frozenset({'hotwords', 'vad_filter', 'condition_on_previous_text',
                              'temperature_fallback'})
    ready_path = '/health'

    def __init__(self, base_url, model_id, **kwargs):
        super().__init__(base_url, default_model=model_id, **kwargs)

    async def models(self):
        return [self.default_model]

    def _upstream_fields(self, fields):
        temperature, step = fields.get('temperature') or 0.0, 0.0
        if fields.get('temperature_fallback'):
            values = [float(v) for v in str(fields['temperature_fallback']).split(',') if v.strip()]
            if values:
                temperature = values[0]
            if len(values) > 1:
                step = values[1] - values[0]
        prompt = ' '.join(p for p in (fields.get('hotwords'), fields.get('prompt')) if p)
        previous = fields.get('condition_on_previous_text')
        form = {'language': fields.get('language') or 'auto', 'temperature': '%.2f' % temperature,
                'temperature_inc': '%.2f' % step, 'beam_size': '5', 'best_of': '5',
                'no_timestamps': 'false', 'suppress_nst': 'true',
                'max_context': '0' if previous is False and not prompt else '224',
                'vad': 'true' if fields.get('vad_filter') else 'false',
                # the app's values (faster-whisper's); the server's own cut the edges of speech
                'vad_threshold': '0.5', 'vad_min_speech_duration_ms': '0',
                'vad_min_silence_duration_ms': '2000', 'vad_speech_pad_ms': '400'}
        if prompt:
            form['prompt'] = prompt
            form['carry_initial_prompt'] = 'true' if fields.get('hotwords') else 'false'
        return form

    async def transcribe(self, audio, filename, fields):
        model = fields.get('model')
        if model and model != self.default_model:
            raise backends.BackendError('no_model', 404, processed=False)
        form = self._upstream_fields(fields)
        form['response_format'] = 'json'
        try:
            async with self._client() as client:
                # a fixed name: the server prints the name of every upload
                reply = await client.post('/inference', data=form, files={
                    'file': ('audio.wav', audio, 'application/octet-stream')})
        except httpx.HTTPError as err:
            raise backends.BackendError('unavailable',
                                        processed=not isinstance(err, backends._NOT_SENT))
        if reply.status_code != 200:
            raise self._error(reply.status_code)
        try:
            text = reply.json()['text']
        except (ValueError, KeyError, TypeError):
            raise backends.BackendError('unavailable')
        # one line per segment; the contract's text is one line
        return ''.join(text.split('\n'))


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    settings = Settings()
    backend = WhisperCppBackend(settings.backend_url, os.environ['SPIKE_MODEL_ID'],
                                timeout_s=settings.request_timeout_s)
    uvicorn.run(gateway_app.create_app(settings, backend), host=settings.host, port=settings.port,
                log_level='info')


if __name__ == '__main__':
    main()
