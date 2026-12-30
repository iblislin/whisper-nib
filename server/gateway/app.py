# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's HTTP application: docs/api/openapi.yaml in front of a decoding upstream.

    GET  /health                    public: status, our version, capabilities, ready (and, when
                                    WHISPERNIB_ACCOUNTS_URL is set, where to sign in, #48)
    GET  /v1/models                 the upstream's models (key required)
    GET  /v1/capabilities           version, models, what each can do, and the optional interfaces
                                    (key required, #181, #466)
    POST /v1/audio/transcriptions   validate, drop what the upstream cannot honour, decode
                                    upstream, post-process when asked (#19)

Request fields are parsed and validated here, not by FastAPI's typed Form parameters: FastAPI's
default 422 body repeats the rejected input, and the contract says an error names the field,
never its value. Every error body is the contract's `Error` shape and is built here; an
upstream's error body is never passed on (gateway/backends.py).

PRIVACY: the log carries timing, sizes, status, the backend and the model id; never the audio,
the text, the prompt, the hotwords, the post-processing rules or a key. postprocess.py's log
sink is left silent (it would name replacement rules).

Run: PYTHONPATH=src:server python -m gateway.app (settings: gateway/config.py).
"""
import asyncio
import contextlib
import json
import logging
import math
import re
import time
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile
from starlette.requests import Request as StarletteRequest
from starlette.exceptions import HTTPException as StarletteHTTPException

import keyauth
from gateway import accounting as accounting_mod
from gateway import backends as backends_mod
from gateway import keys as keys_mod
from gateway import limits
from gateway import publicurl as publicurl_mod
from gateway import telemetry as telemetry_mod
from gateway.version import VERSION
from whispernib import postprocess

KeyConfigError = keyauth.KeyConfigError

log = logging.getLogger('whispernib.gateway')

RETRY_AFTER_S = 5
# A request that took longer than this from its key to its decode place has its key looked up again (#370)
ASK_AGAIN_S = 2.0
# The status that a request whose client hung up is booked and logged under (nginx's number for the
# same thing). Nobody receives it.
CLIENT_GONE = 499
# The multipart framing and the form's other parts (hotwords, post_processing rules, ...) ride in
# the same body as the file; this is what a body may exceed max_upload_bytes by before the
# stream is cut off. The file's own size is still checked against max_upload_bytes exactly.
BODY_ALLOWANCE_BYTES = 1024 * 1024
EXTENSIONS = ('hotwords', 'vad_filter', 'condition_on_previous_text', 'temperature_fallback')
# The members of a `model_details` entry that a backend fills in; anything else it says stays here (#466)
BACKEND_DETAILS = ('languages', 'punctuation', 'word_list', 'prompt', 'request_fields', 'window_s')
WAV_HEADER_BYTES = 44
RESPONSE_FORMATS = ('json', 'text', 'verbose_json')
# The model name OpenAI's own clients (and the app's API mode) send by default. It is not a model
# of ours: it means "this server's default model" (#109).
OPENAI_DEFAULT_MODEL = 'whisper-1'
_TRUE = frozenset({'true', '1', 'yes', 'on'})
_FALSE = frozenset({'false', '0', 'no', 'off'})
# The contract's pattern for temperature_fallback.
_TEMPERATURES = re.compile(r'^\s*\d+(\.\d+)?(\s*,\s*\d+(\.\d+)?)*\s*$')
# An OpenCC configuration is a name (s2twp, tw2sp, ...), never a path.
_OPENCC_NAME = re.compile(r'^[A-Za-z0-9_]{1,32}$')
_PP_BOOLS = ('fullwidth_comma', 'numerals_to_digits', 'exclamation_to_period',
             'collapse_punctuation', 'cjk_latin_spacing')
_PP_LISTS = ('opencc_keep', 'replacements')
# Limits on the post-processing settings a request may carry (docs/api/openapi.yaml, schema
# PostProcessing): each list has at most PP_MAX_ITEMS items of at most PP_MAX_ITEM_CHARS
# characters (the shipped settings use a few dozen items of under 40), and no replacement may
# take the text past PP_MAX_TEXT_CHARS (a clip of the 25 MiB upload limit transcribes to far
# less). Past any of them: 422 invalid_field. Without these a rule 'a=>aaaa...' chained a few
# times builds a text of gigabytes, and thousands of rules multiply the work per request.
PP_MAX_ITEMS = 500
PP_MAX_ITEM_CHARS = 256
PP_MAX_TEXT_CHARS = 1_000_000
_STATUS_MESSAGES = {400: 'the request is malformed', 401: 'invalid or missing API key',
                    404: 'not found', 405: 'method not allowed',
                    413: 'the upload is larger than this server accepts',
                    429: 'too many requests',
                    422: 'a field has an invalid value'}


class FieldError(Exception):
    """A request field is invalid. Carries the field NAME only."""

    def __init__(self, name, status=422):
        super().__init__(name)
        self.name = name
        self.status = status


def error(status, message, type_='invalid_request_error', code=None, headers=None):
    body = {'error': {'message': message, 'type': type_}}
    if code:
        body['error']['code'] = code
    response = JSONResponse(body, status_code=status, headers=headers)
    response.error_code = code      # which kind of refusal this is, for the accounting
    return response


# Which failure class (gateway/accounting.py OUTCOMES) an error body's `code` books under. A code
# not listed here (and no code at all) is an invalid request; every error this gateway makes
# names its code, so the table is the whole of the classification.
FAILURE_CLASS = {
    'invalid_api_key': 'refused', 'model_not_allowed': 'refused',
    'rate_limited': 'limited', 'quota_exceeded': 'limited',
    'queue_full': 'busy', 'queue_timeout': 'busy',
    'client_gone': 'busy',      # it did not wait for its turn or its text (#357)
    'backend_unavailable': 'upstream', 'backend_rejected': 'upstream',
}


def field_error(name, message=None):
    return error(422, message or 'invalid value for the field %s' % name, code='invalid_field')


def unavailable():
    return error(503, 'the transcription backend is unavailable; retry later',
                 type_='server_error', code='backend_unavailable',
                 headers={'Retry-After': str(RETRY_AFTER_S)})


def rate_limited(wait_s):
    return error(429, 'too many requests for this API key; retry later',
                 type_='rate_limit_error', code='rate_limited',
                 headers={'Retry-After': limits.retry_after_header(wait_s)})


def quota_exceeded(wait_s):
    return error(429, "this API key's daily audio quota is used up; it resets at 00:00 UTC",
                 type_='rate_limit_error', code='quota_exceeded',
                 headers={'Retry-After': limits.retry_after_header(wait_s)})


def queue_full(full):
    timed_out = full.reason == 'timeout'
    return error(503, 'the server is busy; retry later', type_='server_error',
                 code='queue_timeout' if timed_out else 'queue_full',
                 headers={'Retry-After': limits.retry_after_header(full.retry_after_s)})


def client_gone():
    return error(CLIENT_GONE, 'the client hung up', code='client_gone')


def upload_too_large():
    return error(413, _STATUS_MESSAGES[413], code='upload_too_large')


def _bool(name, value):
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise FieldError(name)


def _post_processing(value):
    """The validated options for postprocess.content_steps, from the part's JSON text."""
    if not isinstance(value, str):
        raise FieldError('post_processing')
    try:
        options = json.loads(value)
    except ValueError:
        raise FieldError('post_processing')
    if not isinstance(options, dict):
        raise FieldError('post_processing')
    out = {}
    config = options.get('opencc_config')
    if config is not None:
        if not isinstance(config, str) or not _OPENCC_NAME.match(config):
            raise FieldError('post_processing.opencc_config')
        out['opencc_config'] = config
    for name in _PP_LISTS:
        items = options.get(name)
        if items is not None:
            if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                raise FieldError('post_processing.' + name)
            if len(items) > PP_MAX_ITEMS or any(len(i) > PP_MAX_ITEM_CHARS for i in items):
                raise FieldError('post_processing.' + name)
            out[name] = items
    for name in _PP_BOOLS:
        flag = options.get(name)
        if flag is not None:
            if not isinstance(flag, bool):
                raise FieldError('post_processing.' + name)
            out[name] = flag
    return out   # members the contract does not name are ignored (tolerant reader)


def parse_fields(form):
    """(fields, post_processing options or None, response_format) from the form, validated.
    Unknown fields are ignored. Raises FieldError naming the first bad field."""
    def text(name):
        value = form.get(name)
        if value is None:
            return None
        if not isinstance(value, str):
            raise FieldError(name)
        return value

    fields = {}
    for name in ('model', 'language', 'prompt', 'hotwords'):
        value = text(name)
        if value is not None and value != '':
            fields[name] = value
    temperature = text('temperature')
    if temperature is not None:
        try:
            value = float(temperature)
        except ValueError:
            raise FieldError('temperature')
        # docs/api/openapi.yaml, temperature: "a finite number, 0 or more". No upper limit: the
        # contract names none.
        if not math.isfinite(value) or value < 0:
            raise FieldError('temperature')
        fields['temperature'] = value
    for name in ('vad_filter', 'condition_on_previous_text'):
        value = text(name)
        if value is not None:
            fields[name] = _bool(name, value)
    fallback = text('temperature_fallback')
    if fallback is not None:
        if not _TEMPERATURES.match(fallback):
            raise FieldError('temperature_fallback')
        fields['temperature_fallback'] = fallback
    response_format = text('response_format') or 'json'
    if response_format not in RESPONSE_FORMATS:
        raise FieldError('response_format')
    pp = form.get('post_processing')
    options = None if pp is None else _post_processing(pp)
    return fields, options, response_format


@dataclass
class Usage:
    """What a transcription request cost, filled in as it runs and booked once it is answered.
    `key_id` stays None for a request with no store key (unauthenticated, the static key file,
    an open server): there is nothing to book it under."""
    key_id: int | None = None
    audio_s: float = 0.0     # the audio that was decoded (0 for a request that was not)
    decode_s: float = 0.0    # the time the decoder spent, including a decode that failed
    queue_s: float | None = None   # the wait for a decode slot; None until a slot was taken
    tokens: int = 0          # the output tokens (an estimate from the text), 0 if none came out
    model: str = ''          # the model that decoded, only once it did
    request_bytes: int | None = None   # the size of the uploaded file, once it was read
    sign_in_by: int | None = None      # the key stops then unless its owner signs in again (#29)


def server_timing_header(queue_s, decode_s):
    """The `Server-Timing` header value (W3C Server Timing; `dur` is milliseconds): how long
    the request waited for a decode slot and how long the decoder then took. Durations only:
    the client subtracts them from its own total to get its network time, so no clock has to
    agree (docs/api/openapi.yaml, #47)."""
    return 'queue;dur=%.1f, decode;dur=%.1f' % (queue_s * 1000.0, decode_s * 1000.0)


def create_app(settings, backend, clock=None, accounting_obj=None, telemetry_obj=None):
    """The FastAPI app for `settings` in front of `backend`. Raises KeyConfigError when there
    is no API key and authentication was not explicitly switched off (ALLOW_NO_AUTH=1), or when
    the configured key database does not exist, or when accounts_url is not an https address
    without a path (http for a loopback host only); TelemetryConfigError when the OTEL_*
    environment asks for something the gateway refuses. `clock` replaces time.time for the key
    store and the accounting (tests); `accounting_obj` replaces the Accounting the settings
    name; `telemetry_obj` replaces the Telemetry the OTEL_* environment describes (gateway/
    telemetry.py: NOOP, and nothing imported, when nothing is configured)."""
    authenticator = keys_mod.Authenticator.from_settings(settings, clock=clock)
    capabilities = sorted(set(backend.capabilities) | {'post_processing'})
    accounts_origin = None
    if settings.accounts_url:
        accounts_origin = publicurl_mod.origin_of(settings.accounts_url)
        if accounts_origin is None:
            raise KeyConfigError(
                'refusing to start: WHISPERNIB_ACCOUNTS_URL (accounts_url) must be an https '
                'address without a path (http only for a loopback host), for example '
                'https://whisper.example.com')
        capabilities = sorted(set(capabilities) | {'accounts'})
    # The administrator's number wins over the backend's; None: nobody said one
    parallel = settings.max_concurrent or getattr(backend, 'parallel_transcriptions', None)
    queue = limits.DecodeQueue(parallel or 1, settings.queue_max,
                               settings.queue_timeout_s, retry_after_s=RETRY_AFTER_S)
    limiter = (limits.RateLimiter(settings.rate_limit_per_minute, clock=clock or time.monotonic)
               if settings.rate_limit_per_minute else None)
    quota = (limits.Quota(settings.daily_audio_seconds, clock=clock or time.time)
             if settings.daily_audio_seconds else None)
    max_body = settings.max_upload_bytes + BODY_ALLOWANCE_BYTES
    accounting = accounting_obj or accounting_mod.Accounting.from_settings(settings, clock=clock)
    tel = telemetry_obj or telemetry_mod.configure(version=VERSION)
    tel.bind_queue(queue)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        yield
        await asyncio.to_thread(tel.shutdown)       # flush what has not been exported yet

    app = FastAPI(title='WhisperNib gateway', version=VERSION, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.decode_queue = queue     # tests watch it; nothing else reads it
    app.state.telemetry = tel

    async def authenticate(request, fresh=False):
        """The request's Principal, or None for a missing, wrong, revoked or expired key. The
        store is SQLite: a cache miss (always one with `fresh`) blocks, so the lookup runs off
        the event loop."""
        return await asyncio.to_thread(authenticator.authenticate,
                                       request.headers.get('authorization'), fresh)

    def unauthorised():
        return error(401, _STATUS_MESSAGES[401], type_='authentication_error',
                     code='invalid_api_key', headers={'WWW-Authenticate': 'Bearer'})

    async def served_models():
        """The upstream's model ids (what /v1/models lists), or None when it cannot say."""
        try:
            return await backend.models()
        except backends_mod.BackendError:
            return None

    # Whole seconds of the app's WAV, rounded down: one that long is taken, one a second longer is not
    longest_s = (settings.max_upload_bytes - WAV_HEADER_BYTES) // limits.WAV_BYTES_PER_SECOND

    def details_of(model, served):
        """The `model_details` entry of `model` (#466): what the backend says about it, and what the
        gateway knows by itself."""
        entry = {'id': model}
        aliases = [name for name, target in settings.model_aliases.items()
                   if target == model and name not in served]
        if aliases:
            entry['aliases'] = aliases
        describe = getattr(backend, 'model_details', None)
        said = describe(model) if describe else {}
        entry.update((name, said[name]) for name in BACKEND_DETAILS if name in said)
        if longest_s >= 1:
            entry['max_audio_s'] = longest_s
        # Whatever the backend can: this gateway answers with the text alone, and takes no corrections
        entry.update(timestamps=False, corrections=False)
        return entry

    def unknown_model(ids):
        # Names the models that can be asked for, never the one that was: an error body does not
        # echo field values.
        return field_error('model', 'this server does not serve the requested model; models '
                                    'served: ' + (', '.join(ids) if ids else '(none)'))

    def model_not_allowed():
        # Never names the model: an error body does not echo field values.
        return error(403, 'this API key may not use the requested model',
                     type_='permission_error', code='model_not_allowed')

    @app.exception_handler(StarletteHTTPException)
    async def http_exception(request, exc):
        # Starlette's detail may quote what it could not parse; answer with a fixed message.
        return error(exc.status_code, _STATUS_MESSAGES.get(exc.status_code, 'request failed'),
                     headers=getattr(exc, 'headers', None))

    @app.exception_handler(RequestValidationError)
    async def validation_exception(request, exc):
        return error(422, _STATUS_MESSAGES[422], code='invalid_field')

    @app.get('/health')
    async def health():
        body = {'status': 'ok', 'version': VERSION, 'ready': await backend.ready(),
                'capabilities': capabilities,
                # Always answered well within 2 s, also while a decode runs or the backend is stuck
                # (READY_TIMEOUT_S). Only then does the app take silence here for a server that is
                # gone (#357); a gateway that cannot promise it must not say so.
                'quick': True}
        if settings.default_model:
            body['model'] = settings.default_model
        if accounts_origin:
            body['accounts'] = {'url': accounts_origin, 'app_sign_in': True}
        return body

    @app.get('/v1/models')
    async def models(request: Request):
        principal = await authenticate(request)
        if principal is None:
            return unauthorised()
        try:
            ids = await backend.models()
        except backends_mod.BackendError:
            return unavailable()
        ids = [i for i in ids if principal.allows_model(i)]
        return {'object': 'list',
                'data': [{'id': i, 'object': 'model', 'owned_by': 'whispernib'} for i in ids]}

    @app.get('/v1/capabilities')
    async def server_capabilities(request: Request):
        """What this key can use here. It needs a key because it names the models, which /health
        does not. There is no `streaming_preview`: that object says a preview worker is up, and
        none exists yet (#181, docs/server-streaming-preview.md)."""
        principal = await authenticate(request)
        if principal is None:
            return unauthorised()
        try:
            ids = await backend.models()
        except backends_mod.BackendError:
            return unavailable()
        allowed = [i for i in ids if principal.allows_model(i)]
        body = {'version': VERSION, 'transcription_models': allowed,
                'model_details': [details_of(i, ids) for i in allowed]}
        if parallel:
            body['parallel_transcriptions'] = parallel
        return body

    @app.post('/v1/audio/transcriptions')
    async def transcriptions(request: Request):
        usage = Usage()
        # The app's `traceparent`, when it sent a valid one, is the parent of this request's
        # span (gateway/telemetry.py); with telemetry off this is a few calls that do nothing.
        trace = tel.start_request(request.headers)
        with trace.active():
            response = await transcribe(request, usage, trace)
        trace.finish(response.status_code, outcome_of(response), request_bytes=usage.request_bytes,
                     audio_s=usage.audio_s if response.status_code == 200 else None,
                     queue_s=usage.queue_s,
                     decode_s=usage.decode_s if usage.queue_s is not None else None,
                     model=usage.model if response.status_code == 200 else '',
                     backend=backend.name, device=settings.backend_device,
                     tokens=usage.tokens if response.status_code == 200 else None)
        if response.status_code == 200 and usage.queue_s is not None:
            # A decoded reply says where the server's time went; an error reply has no decode
            # to report.
            response.headers['Server-Timing'] = server_timing_header(usage.queue_s,
                                                                      usage.decode_s)
        if response.status_code == 200 and usage.sign_in_by is not None:
            # #29: this key's owner has to sign in again before this time, or the key stops
            response.headers['X-WhisperNib-Sign-In-By'] = time.strftime(
                '%Y-%m-%dT%H:%M:%SZ', time.gmtime(usage.sign_in_by))
        if accounting is not None:
            # Booked after the response has been sent: a slow database never slows a request.
            # A request with no key (a refused 401, the static key file, an open server) is
            # booked in the server-wide totals only.
            response.background = BackgroundTask(
                record_usage, usage.key_id, usage.audio_s, usage.decode_s,
                response.status_code, outcome_of(response), usage.queue_s or 0.0, usage.tokens,
                # a decode that went to its end for a client that was gone has a model too
                usage.model if response.status_code in (200, CLIENT_GONE) else '')
        return response

    def outcome_of(response):
        if response.status_code == 200:
            return 'ok'
        return FAILURE_CLASS.get(getattr(response, 'error_code', None), 'invalid')

    def record_usage(key_id, audio_s, decode_s, status, outcome, queue_s, tokens, model):
        try:
            accounting.record_usage(key_id, audio_s, decode_s, status, outcome=outcome,
                                    queue_s=queue_s, tokens=tokens, model=model,
                                    device=settings.backend_device)
        except Exception as err:   # best effort: never fails the request, never logs a message
            log.warning('usage record failed: %s', type(err).__name__)

    async def transcribe(request, usage, trace):
        started = time.monotonic()
        principal = await authenticate(request)
        if principal is None:
            return unauthorised()
        usage.key_id = principal.key_id
        usage.sign_in_by = principal.sign_in_by
        # Refused before the body is touched: a key over its rate costs the server nothing.
        key = limits.limit_key(principal)
        if limiter is not None:
            wait = limiter.acquire(key)
            if wait:
                return rate_limited(wait)
        if not request.headers.get('content-type', '').lower().startswith('multipart/form-data'):
            return error(400, 'the request must be multipart/form-data', code='not_multipart')
        declared = request.headers.get('content-length', '')
        if declared.isdigit() and int(declared) > max_body:
            return upload_too_large()

        # The body is cut off as soon as it passes max_body, not after it has been spooled.
        capped = StarletteRequest(request.scope, limits.capped_receive(request.receive, max_body))
        try:
            # The spooled upload is closed (and so deleted) when this block ends, before decoding.
            async with capped.form(max_files=1, max_fields=64) as form:
                try:
                    fields, options, response_format = parse_fields(form)
                except FieldError as err:
                    return field_error(err.name)
                served = None       # the upstream's model ids, fetched at most once, lazily
                if fields.get('model') in settings.model_aliases:
                    # Another name of a model (#466): from here on the request carries the model's
                    # own, for the key's check too. A model that really has the name goes first.
                    served = await served_models()
                    if served is None or fields['model'] not in served:
                        fields['model'] = settings.model_aliases[fields['model']]
                if fields.get('model') == OPENAI_DEFAULT_MODEL:
                    # The name every OpenAI client sends: it means this server's default, and
                    # from here on (the key's model check, the upstream, the accounting) the
                    # request carries the mapped name. Without a configured default the upstream
                    # picks its own, unless it really serves a model called that.
                    if settings.default_model:
                        fields['model'] = settings.default_model
                    else:
                        served = await served_models()
                        if served is None or OPENAI_DEFAULT_MODEL not in served:
                            del fields['model']
                # The model this request would use: the one it names, else the gateway's default
                # (a restricted key must therefore name a model unless a default is configured).
                model = fields.get('model') or settings.default_model
                if not principal.allows_model(model):
                    return model_not_allowed()
                upload = form.get('file')
                if not isinstance(upload, UploadFile):
                    return field_error('file')
                if fields.get('model') not in (None, settings.default_model):
                    if served is None:
                        served = await served_models()
                    # An upstream that cannot list its models keeps the old pass-through: it
                    # answers for itself.
                    if served is not None and fields['model'] not in served:
                        return unknown_model([i for i in served if principal.allows_model(i)])
                audio = await upload.read(settings.max_upload_bytes + 1)
                filename = upload.filename or 'audio.wav'
        except limits.BodyTooLarge:
            return upload_too_large()
        if len(audio) > settings.max_upload_bytes:
            return upload_too_large()
        usage.request_bytes = len(audio)

        for name in EXTENSIONS:   # never claim what the upstream cannot honour
            if name not in backend.capabilities:
                fields.pop(name, None)

        # The daily quota is charged on admission and refunded only for work that provably never
        # reached the decoder: a refusal by the queue, a client that hung up while it waited, or an
        # upstream failure that says nothing was started (BackendError.processed False). A
        # timeout, a dropped connection or a malformed reply may follow a finished decode, so
        # those stay charged: a client must not be able to get audio decoded and the seconds back.
        charge = None
        forwarded = False
        if quota is not None:
            seconds = limits.audio_seconds(audio)
            wait = quota.reserve(key, seconds)
            if wait:
                return quota_exceeded(wait)
            charge = (seconds, quota.today())

        status = 200
        try:
            wait_span = trace.begin('queue')      # ends when a slot is taken, or the wait fails
            try:
                queued = time.monotonic()
                # A client that hangs up ends this block at whatever it waits for (ClientGone).
                async with limits.Caller(request.receive) as caller:
                    # Asked here and not above: Caller lets another request run, and that one may
                    # take the slot. Between here and the queue nothing does.
                    waited = queue.must_wait
                    async with queue:    # only the decode holds a slot; post-processing does not
                        # Its turn has come. Until hold(), a hang-up still gives the slot back.
                        # A key may have been revoked while the request waited, or was sent slowly:
                        # ask again, past the cache. Nothing was forwarded yet, so the quota is
                        # refunded.
                        if ((waited or time.monotonic() - started > ASK_AGAIN_S)
                                and await authenticate(request, fresh=True) is None):
                            status = 401
                            return unauthorised()
                        if not getattr(backend, 'stops_on_hang_up', False):
                            # The backend would go on for a client that is gone: wait for its end,
                            # because the slot is free only then (gateway/backends.py).
                            caller.hold()
                        forwarded = True
                        decode_started = time.monotonic()
                        usage.queue_s = decode_started - queued
                        wait_span.end()
                        try:
                            with trace.stage('decode'):     # current: the backend call carries it
                                raw = await backend.transcribe(audio, filename, fields)
                        except asyncio.CancelledError as gone:
                            # it hung up while the gateway still connected: nothing was sent (#370)
                            forwarded = getattr(gone, 'processed', True)
                            raise
                        finally:
                            usage.decode_s = time.monotonic() - decode_started
            except limits.ClientGone:
                status = CLIENT_GONE
                return client_gone()
            except limits.QueueFull as full:
                status = 503
                return queue_full(full)
            except backends_mod.BackendError as err:
                forwarded = err.processed
                if err.kind == 'no_model':
                    status = 422
                    return field_error('model')
                if err.kind == 'rejected':
                    status = 422
                    return error(422, 'the transcription backend rejected the request',
                                 code='backend_rejected')
                if err.kind == 'too_large':
                    status = 413
                    return upload_too_large()
                status = 503
                return unavailable()
            usage.audio_s = limits.audio_seconds(audio)   # decoded: the clip counts
            # What the decoder wrote, counted as tokens (an estimate; the text itself is not kept)
            usage.tokens = accounting_mod.estimate_tokens(raw)
            usage.model = fields.get('model') or settings.default_model or ''
            if caller.gone:         # decoded to the end for nobody: the audio counts, no text goes
                status = CLIENT_GONE
                return client_gone()
            if options is None:
                text, body = raw, {'text': raw}
            else:
                try:
                    with trace.stage('post_process'):
                        text = await asyncio.to_thread(
                            postprocess.content_steps, raw, options, PP_MAX_TEXT_CHARS)
                except postprocess.PostProcessTooLong:
                    status = 422
                    return field_error('post_processing.replacements')
                body = {'text': text, 'raw_text': raw}
            if response_format == 'text':
                return PlainTextResponse(text)
            return JSONResponse(body)
        finally:
            wait_span.end()        # a no-op unless the queue refused or the wait was cancelled
            if charge is not None and not forwarded:
                quota.refund(key, *charge)
            seconds = time.monotonic() - started
            # The `whispernib_*` extras become attributes of the log record when logs are
            # exported (telemetry._LogHandler): numbers only, the same facts as the message.
            log.info('transcribe status=%d bytes=%d backend=%s model=%s post_processing=%s '
                     'seconds=%.2f', status, len(audio), backend.name,
                     'default' if 'model' not in fields else 'named',
                     'yes' if options is not None else 'no', seconds,
                     extra={'whispernib_status': status, 'whispernib_bytes': len(audio),
                            'whispernib_seconds': round(seconds, 3)})
    return app


def main():
    import uvicorn

    from gateway.config import Settings
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)   # one line per upstream call is noise
    settings = Settings()
    backend = backends_mod.from_settings(settings)
    app = create_app(settings, backend)
    log.info('WhisperNib gateway %s, backend %s, listening on %s:%d', VERSION, backend.name,
             settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level='info')


if __name__ == '__main__':
    main()
