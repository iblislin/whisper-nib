# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The decoding upstreams behind the gateway, and the mapping of the contract's request fields to
what each one honours (docs/server-spike-report.md, "What the gateway must map").

A backend receives fields the gateway has already validated and typed (see app.py):
`model`, `language`, `prompt`, `temperature` (float), and the extension fields the backend
lists in `capabilities` (`hotwords` str, `vad_filter` / `condition_on_previous_text` bool,
`temperature_fallback` str). An extension field an upstream cannot honour per request is not in
its `capabilities`; the gateway drops it before the backend sees it, so a capability is never
claimed silently.

When the client hangs up during its decode (#357), `stops_on_hang_up` says what the gateway may do.
True: the backend ends a decode whose caller is gone, so the gateway cancels `transcribe()`, which
closes the connection. False: it decodes to the end whatever its caller does, so the gateway waits
for that end. Its decode place must stay taken until then, or two decodes would run where one is
allowed. A backend that does not say is taken as False.

What a model can do (`model_details` of GET /v1/capabilities, #466) is said here too, because neither
upstream describes itself: `model_details(model)` gives the members of the entry that follow from how the
upstream treats a request. Only what was read in its sources or measured is said; a member that is not
known is left out, and never guessed. `parallel_transcriptions` is how many decodes it runs at once, None
when it does not say; both are optional. The gateway adds its own members (app.py).

The gateway always asks the upstream for JSON and shapes the response itself (it needs the text
to post-process it, and LocalAI has no `text` format: it calls it `txt`).

PRIVACY: an upstream's error body is never passed on or logged. speaches echoes a field value in
its 422 body (the spike's sentinel finding), so only the upstream's status is kept.
"""
import asyncio
import logging
import re
from typing import Protocol

import httpx

from gateway import telemetry

log = logging.getLogger('whispernib.gateway')

# In all, not for each step: the app takes a server whose /health needs 2 s for one that is gone (#357),
# and a backend that is busy or stuck must not make the gateway look like that.
READY_TIMEOUT_S = 1.0
# httpx failures that prove the request body never reached the upstream.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class BackendError(Exception):
    """The upstream did not produce a transcription. `kind` is what the gateway answers with:

    unavailable  503 + Retry-After (unreachable, 5xx, refused the gateway's own key, bad reply)
    rejected     422 (the upstream refused the request's values)
    no_model     422 naming `model` (the upstream does not have the requested model)
    too_large    413

    `processed` says whether the upstream may have done the work. It is False only when the
    failure proves it never started (the connection was never made, the upstream refused the
    gateway's key or the model or the upload size before decoding, or the gateway never sent
    the request): the daily quota is refunded for those and for nothing else. A timeout, a
    dropped connection, a 5xx or a malformed reply can all follow a finished decode, so the
    default is True and the seconds stay charged.
    """

    def __init__(self, kind, status=None, processed=True):
        super().__init__(kind)
        self.kind = kind
        self.status = status
        self.processed = processed


class Backend(Protocol):
    name: str
    capabilities: frozenset
    stops_on_hang_up: bool

    async def models(self) -> list: ...

    async def transcribe(self, audio: bytes, filename: str, fields: dict) -> str: ...

    async def ready(self) -> bool: ...


def _form_value(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


class _HttpBackend:
    """Shared HTTP plumbing. `transport` is for tests (httpx.MockTransport)."""

    name = 'http'
    capabilities = frozenset()
    stops_on_hang_up = False
    parallel_transcriptions = None
    ready_path = '/health'

    def __init__(self, base_url, api_key=None, default_model=None, transport=None,
                 timeout_s=300.0):
        self.base_url = base_url.rstrip('/')
        self.default_model = default_model
        self._headers = {'Authorization': 'Bearer ' + api_key} if api_key else {}
        self._transport = transport
        self._timeout = timeout_s

    def _client(self, timeout=None):
        return httpx.AsyncClient(base_url=self.base_url, headers=self._headers,
                                 transport=self._transport,
                                 timeout=self._timeout if timeout is None else timeout)

    async def ready(self):
        try:
            async with asyncio.timeout(READY_TIMEOUT_S), self._client(READY_TIMEOUT_S) as client:
                reply = await client.get(self.ready_path)
        except (httpx.HTTPError, TimeoutError):
            return False
        return reply.status_code == 200

    async def models(self):
        try:
            async with self._client() as client:
                reply = await client.get('/v1/models')
        except httpx.HTTPError as err:
            log.warning('%s upstream unreachable (%s)', self.name, type(err).__name__)
            raise BackendError('unavailable')
        if reply.status_code != 200:
            raise self._error(reply.status_code)
        try:
            data = reply.json()['data']
            return [entry['id'] for entry in data if isinstance(entry.get('id'), str)]
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning('%s upstream: /v1/models reply is not a model list', self.name)
            raise BackendError('unavailable')

    def _error(self, status):
        """Map an upstream status to a BackendError. Only the status is logged, never the body."""
        if status in (401, 403):
            log.error("%s upstream refused the gateway's key (HTTP %d): check "
                      'WHISPERNIB_BACKEND_KEY_FILE', self.name, status)
            return BackendError('unavailable', status, processed=False)
        if status == 404:
            return BackendError('no_model', status, processed=False)
        if status == 413:
            return BackendError('too_large', status, processed=False)
        if status in (400, 422):
            log.info('%s upstream rejected a request (HTTP %d)', self.name, status)
            return BackendError('rejected', status)
        log.warning('%s upstream failed (HTTP %d)', self.name, status)
        return BackendError('unavailable', status)

    def model_details(self, model):
        return {}

    def _upstream_fields(self, fields):
        raise NotImplementedError

    async def _model_for(self, fields):
        return fields.get('model') or self.default_model

    async def transcribe(self, audio, filename, fields):
        form = self._upstream_fields(fields)
        try:
            model = await self._model_for(fields)
        except BackendError as err:
            err.processed = False       # nothing was sent yet
            raise
        if model:
            form['model'] = model
        form['response_format'] = 'json'
        steps = []

        async def trace(step, _info):       # what httpcore is doing, for example connection.connect_tcp.started
            steps.append(step)
        try:
            async with self._client() as client:
                reply = await client.post(
                    '/v1/audio/transcriptions', data=form, extensions={'trace': trace},
                    files={'file': (filename or 'audio.wav', audio, 'application/octet-stream')},
                    # the decode span's `traceparent` when telemetry is on, so a backend that
                    # traces joins this request's trace; nothing otherwise (#44)
                    headers=telemetry.propagation_headers())
        except asyncio.CancelledError as gone:
            # The client hung up. As in BackendError: False only when it is proven that nothing was sent
            gone.processed = not steps or any('send_request' in step for step in steps)
            raise
        except httpx.HTTPError as err:
            log.warning('%s upstream unreachable (%s)', self.name, type(err).__name__)
            raise BackendError('unavailable', processed=not isinstance(err, _NOT_SENT))
        if reply.status_code != 200:
            raise self._error(reply.status_code)
        try:
            text = reply.json()['text']
        except (ValueError, KeyError, TypeError):
            text = None
        if not isinstance(text, str):
            log.warning('%s upstream: the transcription reply has no text', self.name)
            raise BackendError('unavailable')
        return text


# faster-whisper keeps 448 // 2 - 1 tokens of each text and puts a space in front of it, which can be a
# token of its own. The contract counts the text as it is sent, so one less is sure to be kept.
_FASTER_WHISPER_LIMIT = 448 // 2 - 2
# The name of an English-only model (`...-small.en`): its tokenizer is another one, and no unit fits.
_ENGLISH_ONLY = re.compile(r'\.en(?![a-z])', re.IGNORECASE)


class SpeachesBackend(_HttpBackend):
    """speaches (faster-whisper; the CUDA image), as measured for v0.8.3.

    - `model` is required upstream: the gateway fills the default (configured, else the first
      model the upstream lists).
    - `hotwords` and `vad_filter` are honoured per request. VAD is ON upstream when the request
      has no vad_filter, while the contract (and the 0.2.x snapshot) say an absent field means
      off, so the gateway always sends vad_filter, `false` when the request has none.
    - `condition_on_previous_text` and `temperature_fallback` are ignored upstream: not listed.
    - A decode goes on to its end when the caller hangs up (read in v0.8.3, routers/stt.py): the
      endpoint is a plain function in a worker thread that reads all segments and never looks at
      the connection.
    - Of a `hotwords` that is too long the start is kept, of a `prompt` the end (read in
      faster-whisper 1.1.1, WhisperModel.get_prompt and generate_segments).
    """

    name = 'speaches'
    capabilities = frozenset({'hotwords', 'vad_filter'})
    ready_path = '/health'

    def model_details(self, model):
        """Not said: `shared_with_word_list` (each text is cut by itself, but nobody has measured a
        request with both full, which leaves the decoder no room), punctuation, languages, window."""
        details = {'request_fields': ['temperature', 'vad_filter']}
        if not _ENGLISH_ONLY.search(model):
            limit = {'limit': _FASTER_WHISPER_LIMIT, 'unit': 'whisper_tokens'}
            details.update(word_list={**limit, 'keeps': 'start'}, prompt=limit)
        return details

    def _upstream_fields(self, fields):
        form = {k: _form_value(fields[k]) for k in ('language', 'prompt', 'temperature', 'hotwords')
                if fields.get(k) is not None}
        form['vad_filter'] = _form_value(bool(fields.get('vad_filter', False)))
        return form

    async def _model_for(self, fields):
        model = fields.get('model') or self.default_model
        if model:
            return model
        models = await self.models()
        if not models:
            log.error('speaches upstream lists no model and no WHISPERNIB_DEFAULT_MODEL is set')
            raise BackendError('unavailable')
        return models[0]


class LocalAIBackend(_HttpBackend):
    """LocalAI (whisper.cpp; the Vulkan image), as measured for v5.2.0.

    - `model` is optional upstream; the configured default is sent when there is one.
    - none of the four extension fields is honoured (hotwords is not folded into `prompt`: that
      would be a different behaviour under the same name), so none is listed.
    - readiness is the public `/readyz`.
    - A decode stops when the caller hangs up (read in v5.2.0, not measured): the request's context
      reaches the whisper backend, which sets whisper.cpp's abort flag. whisper.cpp looks at it
      after each run of the encoder and each token, so the end comes a moment after the hang-up.
      A next request for the same model waits for that end inside LocalAI (its whisper backend
      takes one request at a time); one for ANOTHER model may overlap with it for that moment.
    """

    name = 'localai'
    capabilities = frozenset()
    stops_on_hang_up = True
    ready_path = '/readyz'

    def model_details(self, model):
        """No field of the list has an effect, `temperature` neither (measured, docs/server-spike-report.md).
        `prompt` has one; how much of it is kept was not looked at."""
        return {'word_list': False, 'request_fields': []}

    def _upstream_fields(self, fields):
        return {k: _form_value(fields[k]) for k in ('language', 'prompt', 'temperature')
                if fields.get(k) is not None}


class FakeBackend:
    """An in-process backend for tests and the CI contract run: returns `text` for any audio,
    lists every extension capability, and records what it was given (fields only)."""

    name = 'fake'
    capabilities = frozenset({'hotwords', 'vad_filter', 'condition_on_previous_text',
                              'temperature_fallback'})
    stops_on_hang_up = False
    parallel_transcriptions = None

    def __init__(self, text='And so, my fellow Americans, ask not what your country can do for '
                            'you, ask what you can do for your country.',
                 model_ids=('fake-whisper',), gate=None, started=None):
        self.text = text
        self.model_ids = list(model_ids)
        self.gate = gate          # threading.Event: the decode waits for it
        self.started = started    # threading.Event: set when a decode begins
        self.calls = []

    async def models(self):
        return list(self.model_ids)

    async def ready(self):
        return True

    def model_details(self, model):
        limit = {'limit': 223, 'unit': 'whisper_tokens'}
        return {'punctuation': True, 'word_list': {**limit, 'keeps': 'end'},
                'prompt': {**limit, 'shared_with_word_list': True}, 'window_s': 30,
                'request_fields': ['temperature', 'temperature_fallback', 'vad_filter',
                                   'condition_on_previous_text']}

    async def transcribe(self, audio, filename, fields):
        self.calls.append(dict(fields))
        if self.started is not None:
            self.started.set()
        if self.gate is not None:
            await asyncio.to_thread(self.gate.wait, 30)
        return self.text


def from_settings(settings):
    """The backend the settings name. Reads the upstream key file (never logs it)."""
    if settings.backend == 'fake':
        return FakeBackend()
    api_key = None
    if settings.backend_key_file:
        with open(settings.backend_key_file, encoding='utf-8') as f:
            api_key = f.read().strip() or None
    cls = SpeachesBackend if settings.backend == 'speaches' else LocalAIBackend
    return cls(settings.backend_url, api_key=api_key, default_model=settings.default_model,
               timeout_s=settings.request_timeout_s)
