# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
From one recording (16 kHz mono int16 samples) to the text that gets typed.

The module saves the recording when asked to, hands the audio to one of three engines
(faster-whisper in process, a resident whisper.cpp server, or an OpenAI-compatible HTTP API)
and runs the post-processing pipeline over the raw text. The individual passes are public
because other modules (selftest, evalset, the settings window, config validation) call them
directly.

Specification: docs/rewrite-specs/transcription.md; the replacements DSL is specified by
docs/replacements-dsl.md and tests/replacements_dsl_cases.json. Behaviour marked
"(spec quirk, kept)" is reproduced on purpose and pinned by a test.

Heavy or optional dependencies (faster_whisper, whispercpp_backend, the opencc package,
app_paths) are imported inside the functions that need them, so that importing this module
never requires faster-whisper (the Windows MSI does not ship it).
"""
import functools
import io
import json
import os
import re
import shutil       # shutil, subprocess and sys stay imported: tests patch them through
import subprocess   # transcription.shutil / .subprocess / .sys (the same stdlib modules the
import sys          # OpenCC code in postprocess uses)
import threading
import time
import unicodedata
from collections import namedtuple
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import soundfile as sf

from whisperwriter import api_timing
from whisperwriter import api_watch
from whisperwriter import audio_clip
from whisperwriter import audio_gain
from whisperwriter import config_models
from whisperwriter import credentials
from whisperwriter import decode_log
from whisperwriter import engine_gate
from whisperwriter import error_log
from whisperwriter import key_health
from whisperwriter import line_files
from whisperwriter import local_http
from whisperwriter import postprocess
from whisperwriter import record_delete
from whisperwriter import server_version
from whisperwriter import simulate
from whisperwriter import transcribe_progress
from whisperwriter import unfinished
from whisperwriter.config_models import SAMPLE_RATE
from whisperwriter.postprocess import (  # noqa: F401
    OPENCC_CLI_TIMEOUT_SECONDS, REPLACEMENT_LOOSE_NON_ASCII, REPLACEMENT_MALFORMED,
    _clear_opencc_converters, _convert_with_opencc_package, _opencc_converter,
    _simplified_form, apply_replacements, cjk_latin_spacing, collapse_punctuation,
    convert_keeping, convert_with_opencc, drop_unmatched_close_paren, exclamation_to_period,
    fullwidth_comma, opencc_uses_package, parse_replacement_rules, replacement_items)
from whisperwriter.utils import ConfigManager

TEMPERATURE_FALLBACK_STEP = 0.2
TEMPERATURE_FALLBACK_MAX = 1.0

RECORDINGS_DIR_ENV = 'WHISPER_RECORDINGS_DIR'

OPENAI_DEFAULT_BASE_URL = 'https://api.openai.com/v1'


def OpenAI(*args, **kwargs):
    """The `openai.OpenAI` client, imported on first use (#36).

    The openai package takes about 0.6 s to import and only API mode needs it, so it is not
    imported at start-up. The name stays a module-level callable so the tests can still replace
    `transcription.OpenAI`; the import is a plain statement so PyInstaller's analysis sees it.
    """
    from openai import OpenAI as client_class
    if 'http_client' not in kwargs:
        kwargs.update(_proxy_options(kwargs.get('base_url')))
    return _patient_client_class(client_class)(*args, **kwargs)


@functools.lru_cache(maxsize=1)
def _patient_client_class(client_class):
    """`client_class` that waits longer before it sends a request again after a TIMEOUT (#357).

    The library sends it again after 0.5, 1 and 2 seconds. A server that is only slow still works on
    the one before, so that makes a busy server busier. Here the waits after a timeout are
    `timeout_waits`, one for each further try, and then the timeout is raised. Everything else (a 503
    with its Retry-After, a refused connection) stays with the library. A connection that is not
    made in time is not tried again: the server is not there (api_watch). The hooks are private
    methods of the library, because it has no public ones: tests/test_api_timeout_waits.py and
    tests/test_api_watch.py run the real library and fail when an update moves them."""
    class PatientClient(client_class):
        timeout_waits = API_TIMEOUT_WAITS_S
        timeouts = 0
        watch = None            # the api_watch.Watch over this client's one request

        def _prepare_request(self, request):
            super()._prepare_request(request)
            if self.watch is not None:
                self.watch.prepare(request)

        def _sleep_for_retry(self, **kwargs):
            import httpx
            error = sys.exc_info()[1]       # called from the library's `except`
            if self.watch is not None:
                self.watch.check()          # no further try after the wait was ended
                final = self.watch.no_connection(error)
                if final is None and not isinstance(error, httpx.TimeoutException):
                    final = self.watch.too_late(kwargs.get('response'))
                if final is not None:
                    raise final from error
            if not isinstance(error, httpx.TimeoutException):
                return super()._sleep_for_retry(**kwargs)
            if self.timeouts >= len(self.timeout_waits):
                from openai import APITimeoutError
                raise APITimeoutError(request=error.request) from error
            wait = self.timeout_waits[self.timeouts]
            self.timeouts += 1
            _say(f'The transcription server did not answer in time; trying again in {wait:g} s.')
            time.sleep(wait)
    return PatientClient


def _direct_http_client():
    """The openai library's own httpx client with no proxy from the environment (#157)."""
    from openai import DefaultHttpxClient
    return DefaultHttpxClient(trust_env=False)


def _proxy_options(base_url):
    """The extra client options for `base_url`: a server on this computer is never reached
    through a proxy (#157); any other server keeps the library's client, proxy and all."""
    if local_http.is_this_computer(base_url):
        return {'http_client': _direct_http_client()}
    return {}


# #129: what a server that needs no key is sent when none is stored. It is not a key: never
# stored, never shown, never written to a log; `key_source` stays None so nothing downstream
# treats it as one.
NO_KEY_PLACEHOLDER = 'no-key-needed'
API_KEY_MISSING = ('An API key is needed for api.openai.com, and none is set. '
                   'Enter one in Settings > API.')


class ApiKeyMissing(Exception):
    """The OpenAI API was asked for without a key. error_log words it (`api_key_missing`)."""
    api_key_missing = True


def _environment_headers_withheld(api_key):
    """`default_headers` for a client of a server that is not the OpenAI API (#132).

    The openai library fills what it is not given from the environment: `OPENAI_ORG_ID` and
    `OPENAI_PROJECT_ID` become the headers OpenAI-Organization / OpenAI-Project, and every line
    of `OPENAI_CUSTOM_HEADERS` ('Name: value', one per line) becomes a header of its own. Like
    the key, they are meant for OpenAI and must not reach another server. A header given as
    `Omit()` is dropped by the library, whatever the environment says; the names are read the
    way the library reads them (up to the first colon, trimmed). One name cannot be omitted:
    `Authorization`, because dropping it drops the real key too (measured: the library then
    refuses to build the request). A custom `Authorization` line of the environment is therefore
    overwritten with the key this call sends, under the same spelling.

    The key itself is always passed explicitly, so `OPENAI_API_KEY` is never read by the library
    (`OPENAI_ADMIN_KEY` and `OPENAI_WEBHOOK_SECRET` do not become a header of a transcription
    request): all of it is pinned by tests/test_env_key_scope.py, which records what a local
    server receives."""
    from openai import Omit
    headers = {'OpenAI-Organization': Omit(), 'OpenAI-Project': Omit()}
    for line in (os.environ.get('OPENAI_CUSTOM_HEADERS') or '').split('\n'):
        colon = line.find(':')
        if colon < 0:
            continue
        name = line[:colon].strip()        # '' too: the library makes a header of it as well
        headers[name] = f'Bearer {api_key}' if name.lower() == 'authorization' else Omit()
    return headers


HIDDEN_KEY = '[API key]'


def _hide_key(error, key):
    """Take `key` out of what the exception and its causes say (#389): a server may repeat in its answer
    the key it was sent, and the library puts the answer into the text of the exception, which goes to
    the errors of the Diagnostics page, to the log file and to the row of a transcript that failed. Done
    here, where the key is known, and not in each of those places."""
    def clean(value):
        if isinstance(value, str):
            return value.replace(key, HIDDEN_KEY)
        if isinstance(value, dict):
            return {clean(name): clean(item) for name, item in value.items()}
        if type(value) in (list, tuple):
            return type(value)(clean(item) for item in value)
        return value
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error.args = clean(error.args)
        for name in ('message', 'body'):
            if isinstance(getattr(error, name, None), (str, dict, list)):
                setattr(error, name, clean(getattr(error, name)))
        error = error.__cause__ or error.__context__


def _authentication_error():
    """`openai.AuthenticationError`, for the `except` of the API request (#36). Only evaluated
    once an exception is already propagating, by which time openai is imported."""
    from openai import AuthenticationError
    return AuthenticationError

# How long the app waits for an answer (#357). The limit is short because a request can hang in a dead
# tunnel; sent again, it goes over a new connection. But a server that is only slow must not get the
# same recording again and again, so:
# - whether the server is THERE is asked beside the request and decided in seconds (api_watch):
#   connecting takes at most 2 s for each address of its name, 4 s in all, and two health checks in
#   a row without a reply end the wait. A server that promises a quick /health (our gateway from
#   0.4.1) and answers these checks is waited for: the recording is sent once, and the limit below
#   does not count. That ends after 5 minutes (api_watch.FAR_S), or after the recording's own length
#   when that is longer; the user can end it before;
# - for every other server the limit is 15 s, or the length of the recording when that is longer: a
#   server that decodes in real time still answers in time. At most 120 s;
# - after a timeout the app waits 5 s, then 10 s. A recording above 30 s is sent again only once.
# The longest wait before an error, sending not counted (at most 15 s without progress):
#     the server answers its checks, no text  300 s, or the recording's length when that is longer
#     a proxy cuts the request off (504)      the proxy's limit, once (nginx: 60 s)
#     the server is gone: no connection       2 s with one address, 4 s with two or more, 4 s when
#                                             the name is not resolved (refused at once: tried 4
#                                             times within 3.5 s)
#     it connects and then says nothing       8 s (checks at 3 s and 6 s, 2 s each); 13 s when its
#                                             first address is dead (2 s more for each connection)
#     it promises nothing: slow or silent     to 15 s of recording   15+5+15+10+15 = 60 s
#                                             30 s                   30+5+30+10+30 = 105 s
#                                             60 s                   60+5+60       = 125 s
#                                             from 120 s             120+5+120     = 245 s
API_TIMEOUT_SECONDS = 15.0
API_TIMEOUT_MAX_SECONDS = 120.0
API_TIMEOUT_WAITS_S = (5.0, 10.0)
API_ONE_RESEND_ABOVE_S = 30.0
API_MAX_RETRIES = 3         # the library's own, for a 503, a refused connection and the like


def _answer_limits(audio_seconds):
    """(the client's `timeout`, the waits after a timeout) for a recording of that length."""
    import httpx
    answer = max(API_TIMEOUT_SECONDS, min(audio_seconds, API_TIMEOUT_MAX_SECONDS))
    limit = httpx.Timeout(API_TIMEOUT_SECONDS, connect=api_watch.CONNECT_S, read=answer)
    waits = API_TIMEOUT_WAITS_S
    return limit, waits[:1] if audio_seconds > API_ONE_RESEND_ABOVE_S else waits


# The most characters of the previous segment's text that go into the next prompt. It is an upper
# limit only: Whisper keeps the END of a prompt longer than 223 tokens (PROMPT_TOKEN_CAP), and the
# configured prompt stands in front of this text, so context_to_send() gives the text no more
# tokens than that prompt leaves of the 223 (#283; 200 Chinese characters are about 205 tokens).
CONTEXT_MAX_CHARS = 200


def _say(message):
    """Log through ConfigManager.console_print, looked up at call time so tests can patch it."""
    ConfigManager.console_print(message)


# ---------------------------------------------------------------------------------------------
# Temperature ladder
# ---------------------------------------------------------------------------------------------

def temperature_ladder(base_temperature):
    """Temperatures to decode a segment at, from base_temperature up to 1.0 in 0.2 steps.

    faster-whisper's repetition and silence guards only act by retrying at a higher
    temperature, so they need a sequence; a single value silently turns them off.
    A base above the maximum yields just (base_temperature,).
    """
    if base_temperature > TEMPERATURE_FALLBACK_MAX:
        return (base_temperature,)
    ladder = []
    value = base_temperature
    # The epsilon keeps 1.0 in the ladder despite accumulated float error.
    while value <= TEMPERATURE_FALLBACK_MAX + 1e-9:
        ladder.append(round(value, 2))
        value += TEMPERATURE_FALLBACK_STEP
    return tuple(ladder)


# ---------------------------------------------------------------------------------------------
# Content steps (moved to postprocess.py, which the server shares)
# ---------------------------------------------------------------------------------------------

# The passes live in whisperwriter.postprocess, a module with no application imports. They are
# re-exported by the import at the top because selftest, evalset, config validation and the
# tests call them as transcription.<name>.


def _log_content_step(message):
    """The postprocess log sink: ConfigManager.console_print through _say, so a test that
    patches either one sees the message."""
    _say(message)


postprocess.set_logger(_log_content_step)


def warm_opencc(opencc_config):
    """Build the converters the current settings need, so the first transcription finds them.

    Builds opencc_config, and t2s too when opencc_keep is set (the kept-word check converts
    with it). Meant for a background thread at engine load. Never raises: a converter that
    cannot be built is left to the first real conversion, which logs the failure as before.
    """
    try:
        if not opencc_config or opencc_config == 'off':
            return
        postprocess._opencc_converter(opencc_config)
        if ConfigManager.get_config_value('post_processing', 'opencc_keep'):
            postprocess._opencc_converter('t2s')
    except Exception:   # warm-up is an optimisation; the conversion reports any failure
        pass


# ---------------------------------------------------------------------------------------------
# Post-processing pipeline
# ---------------------------------------------------------------------------------------------

def post_process_content(text):
    """The content steps of the post_processing pipeline, without the typing steps.

    Drop U+FFFD and strip, OpenCC with the keep list, replacements, full-width comma,
    exclamation-to-period, collapse, CJK-Latin spacing. What a transcript (a file, not typed text) wants: it never
    gets the trailing period removed, a trailing space added or the case lowered.
    """
    return postprocess.content_steps(text, ConfigManager.get_config_section('post_processing'))


class ServerProcessedText(str):
    """Text a server has already post-processed (its content steps), as a str.

    It is what transcribe_api() returns when the server ran the content steps, so that
    post_process_transcription() runs only the typing steps over it and a step that is not
    idempotent (a replacement such as a=>ab) is never applied twice. `raw_text` is the text as
    the server recognised it, before its post-processing.
    """

    def __new__(cls, text, raw_text):
        instance = super().__new__(cls, text)
        instance.raw_text = raw_text
        return instance


def post_process_transcription(transcription):
    """Run the post_processing pipeline over a raw transcription.

    Order: drop U+FFFD and strip (the only strip), OpenCC with the keep list, replacements,
    full-width comma, exclamation-to-period, collapse, CJK-Latin spacing (post_process_content),
    then trailing
    period, trailing space, lower case. remove_trailing_period, add_trailing_space and
    remove_capitalization are required keys (KeyError when missing); the rest default to off.
    (spec quirk, kept) Spacing runs after collapse and can recreate a run collapse already
    passed; '.' is not collapsible, so 'Wow!!' with steps 4 and 5 ends as 'Wow..'; whitespace
    produced by a replacement survives because the strip came first.

    A ServerProcessedText has had the content steps applied by the server: only the three typing
    steps run over it (they depend on how the text is inserted, so the server never does them).
    """
    options = ConfigManager.get_config_section('post_processing')
    if isinstance(transcription, ServerProcessedText):
        text = str(transcription)
    else:
        text = postprocess.content_steps(transcription, options)
    return typing_steps(text, options)


def typing_steps(text, options):
    """The steps that depend on how the text is inserted: trailing period, trailing space, lower case."""
    if options['remove_trailing_period'] and text.endswith('.'):
        text = text[:-1]
    if options['add_trailing_space']:
        text += ' '
    if options['remove_capitalization']:
        text = text.lower()
    return text


# ---------------------------------------------------------------------------------------------
# Local engines: faster-whisper (ctranslate2) and whisper.cpp
# ---------------------------------------------------------------------------------------------

BACKEND_CTRANSLATE2 = 'ctranslate2'
BACKEND_WHISPERCPP = 'whispercpp'


def local_backend():
    """The configured local engine: 'whispercpp' or 'ctranslate2' (the default)."""
    return ConfigManager.get_config_value('model_options', 'local', 'backend') or \
        BACKEND_CTRANSLATE2


def engine_key():
    """Which engine transcribes now: 'api', or the local backend's name. What the progress bar's
    estimate remembers a window's cost by."""
    if ConfigManager.get_config_value('model_options', 'use_api'):
        return 'api'
    return local_backend()


# What the live preview (#208) adds to the options: the model file the user selected, where
# model_path is that model in the preview's precision, the files the server is started with, and the
# language of the stream when the user set one (None: the server's own default, zh).
# stream_earlier, only when q8_0 stands in for what was asked (#308): the State that says why.
STREAM_OPTIONS = ('selected_model', 'stream_adapter', 'stream_fallback', 'stream_language',
                  'stream_earlier')


def whispercpp_options(model_options=None, running_path=None, running=None):
    """whispercpp_backend.parse_options() with the model resolved the way rc.5 item 22 says:
    the configured path, else the models directory, else the model the full MSI bundles
    (models.resolve_model). Raises models.NoModel when there is none -- a normal state of an
    app-only install, not a configuration error. `running_path` is the model an engine that is
    already running uses: when nothing resolves any more (the file was deleted under it) that
    path stays, so a running engine is never torn down for want of a file.

    With the live preview on (#208) and possible, STREAM_OPTIONS name its files
    (whispercpp_preview.plan). That is decided when an engine is built: with `running`, the options
    of the engine a take is about to use, its files stay while the selected model is the same, so
    neither the setting nor a download restarts the server in the middle of a take
    (main.on_settings_applied rebuilds the engine for the setting)."""
    from whisperwriter import models
    from whisperwriter import shipped_files
    from whisperwriter import whispercpp_backend
    from whisperwriter import whispercpp_preview
    if model_options is None:
        model_options = ConfigManager.get_config_section('model_options')
    section = dict(model_options.get('whispercpp') or {})
    choice = models.resolve_model(section.get('model_path'))
    path = choice.path or running_path
    if path is None:
        raise models.NoModel(models.no_model_notice())
    section['model_path'] = path
    opts = whispercpp_backend.parse_options(dict(model_options, whispercpp=section))
    configured = opts.get('configured_files')
    if running and configured and running.get('configured_files') == configured:
        # #252: a path on a sleeping disk is answered late, and the engine that started with the
        # shipped file meanwhile is not started again for it while the settings say the same
        opts.update({key: running[key] for key in shipped_files.SHIPPED if running.get(key)})
        local = model_options.get('local') or {}
        opts['vad'] = bool(opts['vad_model_path']) and bool(local.get('vad_filter'))
    if running and running.get('selected_model', running.get('model_path')) == path:
        kept = {k: running[k] for k in STREAM_OPTIONS if k in running}
        return dict(opts, model_path=running['model_path'], **kept) if kept else opts
    if ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True:
        plan = whispercpp_preview.plan(
            path, section.get('stream_precision') or whispercpp_preview.DEFAULT_PRECISION,
            opts['use_gpu'], language=opts['language'])
        if plan.adapter:
            opts.update(model_path=plan.model, selected_model=path, stream_adapter=plan.adapter,
                        stream_fallback=plan.fallback,
                        stream_language=whispercpp_preview.fixed_language(opts['language']))
            if plan.earlier:
                opts['stream_earlier'] = plan.earlier
    return opts


def _start_whispercpp_server():
    from whisperwriter import whispercpp_backend
    _say('Starting whisper.cpp server...')
    opts = whispercpp_options()
    # The first load only (a reporter is set): read the model into the OS cache before the
    # server opens it, showing the percentage (#51). It never stops the engine being built.
    from whisperwriter import load_progress
    load_progress.preread(opts.get('model_path'))
    return whispercpp_backend.WhisperCppBackend(opts, log=ConfigManager.console_print)


def _cuda_device_count():
    """How many CUDA devices CTranslate2 sees (0 when it cannot be asked)."""
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


def faster_whisper_device(device):
    """Where CTranslate2 runs a configured device: 'cuda' or 'cpu' ('auto' takes the card when
    one is visible, as CTranslate2 itself does)."""
    if device in ('cuda', 'cpu'):
        return device
    return 'cuda' if _cuda_device_count() > 0 else 'cpu'


def effective_compute_type(compute_type, device):
    """The compute type passed to CTranslate2 for `device` ('cuda' or 'cpu'): on CUDA an old
    configuration's plain int8 is int8_float16 (#51, config_models.CUDA_COMPUTE_TYPES); every
    other value, and every value on the CPU, is passed through unchanged."""
    if device == 'cuda':
        return config_models.CUDA_COMPUTE_TYPES.get(compute_type, compute_type)
    return compute_type


def _engine_line(model, configured_device, configured_type, device, compute_type):
    """One startup line naming the device and compute type the engine really runs with (as the
    server's backend logs, #30), and what was configured when that differs."""
    engine = getattr(model, 'model', None)
    device = getattr(engine, 'device', None) or device
    compute_type = getattr(engine, 'compute_type', None) or compute_type
    configured = []
    if configured_device not in (None, device):
        configured.append(f'device={configured_device}')
    if configured_type not in (None, compute_type):
        configured.append(f'compute_type={configured_type}')
    line = f'Local model: device={device} compute_type={compute_type}'
    return f"{line} (configured: {' '.join(configured)})" if configured else line


# A window's prompt budget, the same in both engines: Whisper's 448-token context over two,
# less one (faster-whisper's max_length // 2 - 1; whisper.cpp's n_text_ctx / 2 - 1).
PROMPT_TOKEN_CAP = 223


def previous_text_budget(hotword_tokens):
    """How many tokens of previous text a faster-whisper window may carry next to hotwords of
    `hotword_tokens` tokens (#51): what the hotwords leave of the 223, none once they fill it."""
    return max(0, PROMPT_TOKEN_CAP - min(hotword_tokens, PROMPT_TOKEN_CAP))


_CAPPED_MODELS = {}


def capped_prompt_model(base):
    """`base` (faster_whisper.WhisperModel) with hotwords + previous text capped at 223 tokens
    together, as whisper.cpp does (#51, maintainer 2026-12-10).

    faster-whisper 1.2.1 prepends the hotwords (at most 223 tokens) and then up to 223 tokens of
    previous text, so a long hotword list plus a dense previous window can take most of the
    448-token context and truncate the output (temperature fallback, up to 2x slower). The
    override keeps the hotwords whole and gives the previous text what is left. Everything
    else is faster-whisper's own get_prompt; tests/test_ct2_prompt_cap.py pins its shape.
    """
    if not isinstance(base, type):
        return base         # a stand-in that is no class (a test double) is used as it is
    if base not in _CAPPED_MODELS:
        class CappedPromptWhisperModel(base):
            def get_prompt(self, tokenizer, previous_tokens, without_timestamps=False,
                           prefix=None, hotwords=None):
                if previous_tokens and hotwords and not prefix:
                    used = len(tokenizer.encode(' ' + hotwords.strip()))
                    budget = previous_text_budget(used)
                    previous_tokens = previous_tokens[-budget:] if budget else []
                return super().get_prompt(tokenizer, previous_tokens,
                                          without_timestamps=without_timestamps, prefix=prefix,
                                          hotwords=hotwords)

        _CAPPED_MODELS[base] = CappedPromptWhisperModel
    return _CAPPED_MODELS[base]


def _previous_text_budget_of(local_model, hotwords, condition_on_previous_text):
    """The decode note's previous-text budget (tokens): 0 while previous text is off; with the
    model's own tokenizer when it has one, else None (unknown)."""
    if not condition_on_previous_text:
        return 0
    if not hotwords:
        return PROMPT_TOKEN_CAP
    tokenizer = getattr(local_model, 'hf_tokenizer', None)
    if tokenizer is None:
        return None
    try:
        ids = tokenizer.encode(' ' + hotwords.strip(), add_special_tokens=False).ids
        return previous_text_budget(len(ids))
    except (AttributeError, TypeError):     # not a `tokenizers` tokenizer: unknown
        return None


_removal_said = False       # the line of _say_removal was written in this run


def _say_removal():
    """One line in the log, once in a run of the program: this engine goes in 0.5.0 (#272)."""
    global _removal_said
    if not _removal_said:
        _removal_said = True
        _say('Warning: the faster-whisper (CTranslate2) engine will be removed in 0.5.0; '
             'whispercpp takes its place (docs/whispercpp-backend.md).')


def _load_faster_whisper_model():
    from faster_whisper import WhisperModel
    WhisperModel = capped_prompt_model(WhisperModel)     # #51: hotwords + previous text <= 223
    local = ConfigManager.get_config_section('model_options', 'local')
    _say_removal()
    _say('Creating local model...')
    configured_type = local.get('compute_type')
    device = local.get('device')
    # #51: int8 no longer forces the CPU (legacy upstream logic); on CUDA it is int8_float16
    runs_on = faster_whisper_device(device)
    compute_type = effective_compute_type(configured_type, runs_on)
    model_path = local.get('model_path')
    # The first load only (a reporter is set): read the model into the OS cache first (#51).
    from whisperwriter import load_progress
    load_progress.preread(model_path)
    load_progress.report(load_progress.STAGE_START)
    # #69: the dev switch's `model-load` failure: before the try, so it is not swallowed by the
    # CPU fallback below (that one is for a card that cannot hold the model, this one is the
    # model not loading at all)
    simulate.fire('model-load')
    try:
        if model_path:
            _say(f'Loading model from: {model_path}')
            model = WhisperModel(model_path, device=device, compute_type=compute_type,
                                 download_root=None)
        else:
            model = WhisperModel(local.get('model'), device=device, compute_type=compute_type)
    except Exception as error:
        _say(f'Error initializing WhisperModel: {error}')
        _say('Falling back to CPU.')
        runs_on = 'cpu'
        compute_type = effective_compute_type(configured_type, runs_on)
        model = _build_cpu_whisper_model()
    _say(_engine_line(model, device, configured_type, runs_on, compute_type))
    _say('Local model created.')
    from whisperwriter import model_use
    model_use.note_ct2_start(model_path, local.get('model'))    # the day (#309)
    return model


def _build_cpu_whisper_model():
    """The configured faster-whisper model, built on the CPU: the engine a failed load falls back
    to, and the one a take is retried on when the card fails while decoding (#69)."""
    from faster_whisper import WhisperModel
    WhisperModel = capped_prompt_model(WhisperModel)
    local = ConfigManager.get_config_section('model_options', 'local')
    compute_type = effective_compute_type(local.get('compute_type'), 'cpu')
    return WhisperModel(local.get('model_path') or local.get('model'), device='cpu',
                        compute_type=compute_type, download_root=None)


# ---------------------------------------------------------------------------------------------
# The CPU retry (#69)
# ---------------------------------------------------------------------------------------------

GPU_RETRY_S = 300       # while on the CPU, the card is tried again by a take this often
_fallback_clock = time.monotonic        # looked up at call time: the tests' seam


class CpuRetryFailed(RuntimeError):
    """The take failed on the card and again on the CPU: the one case a CUDA failure is given up
    on. error_log.classify reads `cpu_retry_failed` and calls it a transcription failure, not a
    GPU one (the CPU failed too, so the card is not the whole story)."""
    cpu_retry_failed = True


class _CpuFallback:
    """The CPU engine the dictation uses after the card failed, and when to try the card again.

    Bound to the engine that failed (`primary`): a different engine object (the model was
    reloaded) is a fresh start, so the fallback never outlives the engine it stands in for."""

    def __init__(self):
        self.lock = threading.Lock()
        self.build_lock = threading.Lock()      # one CPU engine is built, however many workers
        self.engine = None
        self.primary = None
        self.next_try = 0.0

    def active(self):
        with self.lock:
            return self.engine is not None

    def clear(self):
        with self.lock:
            self.engine = self.primary = None

    def engine_for(self, primary):
        """(engine to decode on, whether this take is the card's retry). The card (`primary`)
        unless the fallback is on for it and the retry interval has not run out."""
        with self.lock:
            if self.engine is None or self.primary is not primary:
                self.engine = self.primary = None
                return primary, False
            if _fallback_clock() >= self.next_try:
                return primary, True
            return self.engine, False

    def probe_failed(self):
        with self.lock:
            self.next_try = _fallback_clock() + GPU_RETRY_S

    def set(self, primary, engine):
        with self.lock:
            self.primary, self.engine = primary, engine
            self.next_try = _fallback_clock() + GPU_RETRY_S


_CPU = _CpuFallback()


def reset_cpu_fallback():
    """The model was reloaded (or a test starts over): decode on the configured device again."""
    _CPU.clear()


def cpu_fallback_active():
    """Whether takes are being decoded on the CPU because the card failed (#69)."""
    return _CPU.active()


def _engine_device(engine):
    """'cuda' / 'cpu' as the engine says it (CTranslate2's `model.device`); None when unknown."""
    return getattr(getattr(engine, 'model', None), 'device', None)


def _cpu_engine_for(primary):
    """The engine a take that failed on `primary` is retried on: `primary` itself when it already
    runs on the CPU (the dev switch on a machine with no card), else the one CPU engine built for
    it (and kept: the next takes use it, see _CpuFallback)."""
    if _engine_device(primary) == 'cpu':
        return primary
    with _CPU.build_lock:
        with _CPU.lock:
            if _CPU.engine is not None and _CPU.primary is primary:
                return _CPU.engine
        _say('Building the CPU engine for the retry...')
        engine = _build_cpu_whisper_model()
        _CPU.set(primary, engine)
        return engine


def create_local_model():
    """Create the resident local engine for the configured backend.

    whisper.cpp: a WhisperCppBackend (it starts and supervises the server itself), or None when
    there is no model to load (an app-only install before the first download, rc.5 item 22):
    no server is started and nothing is raised.
    faster-whisper: a WhisperModel; if building it fails it is retried once on the CPU and
    an error from that second attempt propagates.

    A new engine ends the CPU retry mode (#69): takes are decoded on the configured device again.
    """
    reset_cpu_fallback()
    if local_backend() == BACKEND_WHISPERCPP:
        from whisperwriter import models
        try:
            return _start_whispercpp_server()
        except models.NoModel:
            _say('No whisper.cpp model yet: the local engine is not started.')
            return None
    return _load_faster_whisper_model()


def prompt_with_context(prompt, context):
    """The prompt to send: the configured one, then the end of `context` (the text before).

    Without a context the configured prompt is returned untouched (None stays None). Only the
    CONTEXT_MAX_CHARS limit is applied here: the callers pass what context_to_send() left.
    """
    if not context:
        return prompt
    context = context[-CONTEXT_MAX_CHARS:]
    return f'{prompt} {context}' if prompt else context


def context_to_send(prompt, context, count=None, limit=PROMPT_TOKEN_CAP):
    """The end of `context` to put behind `prompt` (#283), '' for none.

    At most CONTEXT_MAX_CHARS characters. With `count` (text -> tokens) the joined prompt, counted
    as one string because a tokeniser may split differently at the join, is at most `limit` tokens:
    the model drops the START of a longer prompt, which is the configured part. So `context` is
    cut from its old end, and a `prompt` that fills the limit by itself gets no context at all.

    The length is found by bisection (at most 10 counts). A longer tail does not always count
    more tokens, so the result fits but may be a character or so short of the longest that would.
    """
    tail = (context or '')[-CONTEXT_MAX_CHARS:]
    if not tail or count is None:
        return tail
    if count(prompt_with_context(prompt, tail)) <= limit:
        return tail
    if prompt and count(prompt) >= limit:
        return ''
    fits, too_long = 0, len(tail)
    while too_long - fits > 1:
        middle = (fits + too_long) // 2
        if count(prompt_with_context(prompt, tail[-middle:])) <= limit:
            fits = middle
        else:
            too_long = middle
    return tail[len(tail) - fits:]


def _byte_bound(text):
    """A token count that needs no vocabulary and is never too low: every token of Whisper's
    tokeniser covers at least one byte."""
    return len(text.encode('utf-8', 'replace'))


def _whispercpp_token_counter(model, bpe=True):
    """text -> whisper.cpp's tokens of it, counted as the backend counts for max_context (the
    string as sent, whispercpp_tokens); _byte_bound when the model file has no readable
    vocabulary. No request to the server either way."""
    from whisperwriter import whispercpp_tokens
    vocabulary = whispercpp_tokens.vocabulary_for(model)
    if vocabulary is None:
        return _byte_bound
    return lambda text: whispercpp_tokens.count_tokens(
        vocabulary, text.encode('utf-8', 'replace'), bpe)


def _faster_whisper_context(engine, prompt, hotwords, context):
    """context_to_send() for faster-whisper: the initial prompt and the text before are one run of
    previous tokens, which gets what the hotwords (a field of their own) leave of the 223 (#51).
    Without an initial prompt the model's own cap already drops the old end of the text."""
    if prompt and context:
        from whisperwriter import prompt_budget
        tokenizer = getattr(engine, 'hf_tokenizer', None)
        try:
            limit = previous_text_budget(prompt_budget.count_tokens(hotwords, tokenizer))
            return context_to_send(
                prompt, context,
                lambda text: prompt_budget.count_tokens(text, tokenizer), limit)
        except (AttributeError, TypeError):     # not a `tokenizers` tokenizer: nobody can count
            pass
    return context_to_send(prompt, context)


def _server_context(prompt, context):
    """context_to_send() for a server (or OpenAI): `prompt` is the initial prompt and the text
    before; the hotwords go in a field of their own. Counted with the tokeniser shipped with the
    program, since the server's model is not here. Without an initial prompt nothing can be
    pushed out but the old end of the text itself, so the request stays as it was."""
    if not (prompt and context):
        return context_to_send(prompt, context)
    from whisperwriter import prompt_budget
    try:
        tokenizer = prompt_budget.load_tokenizer(prompt_budget.bundled_tokenizer_file())
    except prompt_budget.TokenizerUnavailable:
        return context_to_send(prompt, context, _byte_bound)
    return context_to_send(prompt, context,
                           lambda text: prompt_budget.count_tokens(text, tokenizer))


def _context_note(sent):
    """The decode-log fields for the previous-segment context an engine call really got: `sent`,
    what context_to_send() returned. `_context_sent` is for sessions.tsv, not for decode.jsonl."""
    return {'previous_context': bool(sent), 'previous_context_chars': len(sent),
            '_context_sent': sent}


def levelled(audio_data):
    """The audio an engine is given: peak-normalised to -1 dBFS (#83) unless
    recording_options.normalise_audio is off. The saved recording never goes through this."""
    if ConfigManager.get_config_value('recording_options', 'normalise_audio'):
        return audio_gain.peak_normalise(audio_data)
    return audio_data


def transcribe_local(audio_data, local_model=None, context=None):
    """Raw text of int16 audio from the local engine (a new one when none is given).

    `context` is the text of the segment before (continuous mode, opt-in): its end, as far as the
    configured prompt leaves room for it (context_to_send), is appended to
    the prompt of this one request. For whisper.cpp the prompt is the hotwords string, so the
    backend adopts the changed hotwords (its token count is recomputed locally) and the next call without a context
    adopts the configured ones again.

    The engine hears the audio after `levelled` (#83).
    """
    if local_model is None:
        local_model = create_local_model()
        if local_model is None:      # whisper.cpp with no model on disk
            from whisperwriter import models
            raise models.NoModel(models.no_model_notice())
    model_options = ConfigManager.get_config_section('model_options')
    audio_data = levelled(audio_data)

    if local_backend() == BACKEND_WHISPERCPP:
        _adopt_whispercpp_options(local_model, model_options, context)
        return local_model.transcribe(audio_data, SAMPLE_RATE)

    return _faster_whisper_text(audio_data, local_model, model_options, context)


def _decode_faster_whisper(engine, local_model, audio_data, model_options, context):
    """One take decoded on `engine`, as text. `local_model` is the engine the configuration
    built (the card, normally): only a decode on that one is where the dev switch's CUDA errors
    are raised, as the runtime raises them from the encoder."""
    if engine is local_model:
        simulate.fire('cuda-oom', 'cuda-device')
    segments = _faster_whisper_segments(
        audio_data, engine, model_options, context,
        without_timestamps=bool(model_options['local'].get('without_timestamps')))
    # Segment texts carry their own leading spaces; post-processing strips the ends. The segments
    # arrive one by one as the decoder gets through the recording: each one's end is the progress
    # a long take's bar shows (0.3.0).
    progress = transcribe_progress.current()
    reporting = progress is not None and progress.active     # only a take longer than one window
    texts = []
    for segment in segments:
        texts.append(segment.text)
        if reporting:
            progress.report_position(segment.end)
    return ''.join(texts)


def _faster_whisper_text(audio_data, local_model, model_options, context):
    """A take's text from the faster-whisper engine, retried on the CPU when the card fails.

    A CUDA runtime failure (out of memory, invalid device ordinal, a driver that does not match:
    error_log.is_cuda_error) while decoding is not the end of the take: it is decoded again on a
    CPU engine, which the next takes keep using until the model is reloaded
    (`reset_cpu_fallback`, called by create_local_model) or the card answers again (one take
    every GPU_RETRY_S is tried on it, quietly). The retry is reported (error_log, so the user's
    toast says 「已改用 CPU」); a failure on the CPU too is CpuRetryFailed. Any other error goes
    up untouched."""
    engine, probing = _CPU.engine_for(local_model)
    try:
        text = _decode_faster_whisper(engine, local_model, audio_data, model_options, context)
    except Exception as error:
        if engine is not local_model or not error_log.is_cuda_error(error):
            raise
        return _retry_on_cpu(error, probing, local_model, audio_data, model_options, context)
    if probing:
        _say('The GPU answers again; back on it.')
        _CPU.clear()
    return text


def _retry_on_cpu(gpu_error, probing, local_model, audio_data, model_options, context):
    if probing:     # the periodic try on the card failed again: stay on the CPU, say nothing new
        _CPU.probe_failed()
        _say(f'The GPU still fails ({gpu_error}); staying on the CPU.')
        return _decode_faster_whisper(_CPU.engine_for(local_model)[0], local_model, audio_data,
                                      model_options, context)
    _say(f'The GPU failed ({gpu_error}); retrying this take on the CPU.')
    try:
        engine = _cpu_engine_for(local_model)
        text = _decode_faster_whisper(engine, local_model, audio_data, model_options, context)
    except Exception as cpu_error:
        _CPU.clear()        # a CPU engine that cannot decode is not kept
        raise CpuRetryFailed(
            f'The take failed on the GPU ({gpu_error}) and again on the CPU ({cpu_error})'
        ) from cpu_error
    error_log.report(gpu_error, stage='transcribe', fallback=error_log.FALLBACK_CPU)
    return text


def _adopt_whispercpp_options(local_model, model_options, context, drop_costly_context=False):
    """Give the running whisper.cpp backend the options of this request (shared by dictation and
    transcripts).

    The decode note is set from the configured options, then the end of `context` is appended to
    the hotwords string, in the tokens the hotwords leave of the 223 (#283, context_to_send). The
    initial prompt goes in a field of its own, and not at all beside such a context (#315). `drop_costly_context` (transcripts): leave the
    context out when the backend cannot count the prompt tokens itself, because every distinct
    prompt would then cost one extra full-window server request per sentence.
    """
    running = getattr(local_model, 'opts', None)
    if not isinstance(running, dict):
        running = {}
    opts = whispercpp_options(
        model_options, running.get('selected_model', running.get('model_path')), running)
    # the file the server really runs: the q8_0 one after an f16 preview did not fit (#208)
    model = opts.get('model_path')
    loaded = getattr(local_model, 'running_model', None)
    if isinstance(loaded, str) and running.get('model_path') == model:
        model = loaded
    if context and drop_costly_context and _prompt_needs_the_server(local_model, opts):
        context = None
    sent = ''
    if context:
        counter = _whispercpp_token_counter(model, getattr(local_model, 'prompt_bpe', True))
        sent = context_to_send(opts['hotwords'], context, counter)
        if sent:
            # #315: the initial prompt stands for the text before; here is the real one. The engine
            # would put it between that text and the sound
            opts['initial_prompt'] = ''
    # condition_on_previous_text chooses max_context (whispercpp_backend.max_context_for)
    decode_log.note_decode(
        backend=BACKEND_WHISPERCPP, model=model,
        language=opts.get('language'), temperature=opts.get('temperature'),
        condition_on_previous_text=opts.get('condition_on_previous_text'),
        vad=opts.get('vad'), **_context_note(sent),
        _initial_prompt=opts.get('initial_prompt') or None, _hotwords=opts.get('hotwords') or None)
    if sent:
        opts['hotwords'] = prompt_with_context(opts['hotwords'], sent)
    if opts != local_model.opts:
        local_model.update_options(opts)


def _prompt_needs_the_server(local_model, opts):
    """True when the backend counts prompt tokens by asking the server (the model file's
    vocabulary is unreadable): the backend says so, or the file itself cannot be read (which
    covers a backend that has no prompt yet and so still reports 'none')."""
    from whisperwriter import whispercpp_tokens
    return (getattr(local_model, 'prompt_source', None) == 'server probe'
            or whispercpp_tokens.vocabulary_for(opts.get('model_path')) is None)


def _faster_whisper_segments(audio_data, local_model, model_options, context, without_timestamps):
    """Start one faster-whisper decode of int16 audio; the (lazy) segment iterator."""
    common = model_options['common']
    local = model_options['local']
    samples = audio_data.astype(np.float32) / 32768.0
    hotwords = config_models.items_text(common.get('hotwords')) or None
    prompt = common.get('initial_prompt')
    sent = _faster_whisper_context(local_model, prompt, hotwords, context)
    decode_log.note_decode(
        backend=BACKEND_CTRANSLATE2, model=local.get('model_path') or local.get('model'),
        language=common.get('language'),
        temperature=list(temperature_ladder(common.get('temperature'))),
        condition_on_previous_text=local.get('condition_on_previous_text'),
        # #51: tokens of previous text a window may carry next to the hotwords (capped model)
        previous_text_budget_tokens=_previous_text_budget_of(
            local_model, hotwords, local.get('condition_on_previous_text')),
        vad=bool(local.get('vad_filter')), **_context_note(sent),
        _initial_prompt=common.get('initial_prompt'), _hotwords=hotwords)
    segments, _info = local_model.transcribe(
        audio=samples,
        language=common.get('language'),
        initial_prompt=prompt_with_context(prompt, sent),
        hotwords=hotwords,
        condition_on_previous_text=local.get('condition_on_previous_text'),
        temperature=temperature_ladder(common.get('temperature')),
        vad_filter=local.get('vad_filter'),
        without_timestamps=without_timestamps,
    )
    return segments


TimedText = namedtuple('TimedText', 'start end text')


def transcribe_timed(audio_data, local_model, context=None):
    """Timed, post-processed sentences of int16 audio from the local engine (the transcriber's
    entry point, issue #14).

    Unlike transcribe() this saves no recording, writes no index.tsv / decode log / daily
    statistics and takes no progress bar: it returns data and nothing else.

    Args:
        audio_data (np.ndarray): int16 mono audio at SAMPLE_RATE.
        local_model: the running engine (WhisperCppBackend or a faster-whisper model); never
            created here, so a transcript cannot start a second engine beside the dictation one.
        context (str | None): the text before, as a prompt; only its end that the configured
            prompt leaves room for is sent (context_to_send). whisper.cpp drops it when the
            backend cannot count prompt tokens itself (see _adopt_whispercpp_options).

    Returns:
        list[TimedText]: start / end in seconds from the start of `audio_data`; the text through
            post_process_content (no typing steps); segments whose text ends up empty are dropped.

    Raises:
        RuntimeError: API mode ('transcripts need the local engine').
        models.NoModel: no engine.
    """
    if ConfigManager.get_config_value('model_options', 'use_api'):
        raise RuntimeError('transcripts need the local engine')
    if local_model is None:
        from whisperwriter import models
        raise models.NoModel(models.no_model_notice())
    if audio_data is None or len(audio_data) == 0:
        return []
    model_options = ConfigManager.get_config_section('model_options')
    decode_log.take_note()            # a note a failed earlier call on this thread left
    try:
        if local_backend() == BACKEND_WHISPERCPP:
            _adopt_whispercpp_options(local_model, model_options, context,
                                      drop_costly_context=True)
            raw = [(start, end, text) for start, end, text in
                   local_model.transcribe_segments(audio_data, SAMPLE_RATE)]
        else:
            segments = _faster_whisper_segments(audio_data, local_model, model_options, context,
                                                without_timestamps=False)
            raw = [(segment.start, segment.end, segment.text) for segment in segments]
    finally:
        decode_log.take_note()        # this decode is not a dictation: nothing may log it
    sentences = []
    for start, end, text in raw:
        text = post_process_content(text)
        if text:
            sentences.append(TimedText(start, end, text))
    return sentences


# ---------------------------------------------------------------------------------------------
# API engine
# ---------------------------------------------------------------------------------------------

def _wav_bytes(audio_data):
    """The samples as an in-memory 16 kHz mono WAV file, rewound for reading."""
    buffer = io.BytesIO()
    sf.write(buffer, audio_data, SAMPLE_RATE, format='WAV')
    buffer.seek(0)
    return buffer


def _bool_field(value):
    return 'true' if value else 'false'


def _extension_fields(base_url, model_options):
    """Decoding options for a self-hosted whisper-server, or None for OpenAI itself.

    OpenAI is recognised by `server_version.is_openai`: an https URL whose parsed host is
    api.openai.com (#132; it used to be a substring test, which made a look-alike host "OpenAI").
    """
    if server_version.is_openai(base_url):
        return None
    local = model_options['local']
    common = model_options['common']
    fields = {
        'vad_filter': _bool_field(local.get('vad_filter')),
        'condition_on_previous_text': _bool_field(local.get('condition_on_previous_text')),
        'temperature_fallback': ','.join(
            str(t) for t in temperature_ladder(common.get('temperature'))),
    }
    hotwords = config_models.items_text(common.get('hotwords'))
    if hotwords:
        fields['hotwords'] = hotwords
    return fields


def _post_processing_part(section):
    """The `post_processing` request field (docs/api/openapi.yaml, schema PostProcessing): the
    content steps' settings as a JSON object. The typing steps are not part of it: they stay in
    the app."""
    return json.dumps({
        'opencc_config': section.get('opencc_config') or 'off',
        'opencc_keep': config_models.list_items(section.get('opencc_keep')),
        'replacements': config_models.list_items(section.get('replacements')),
        'fullwidth_comma': bool(section.get('fullwidth_comma')),
        'numerals_to_digits': bool(section.get('numerals_to_digits')),
        'exclamation_to_period': bool(section.get('exclamation_to_period')),
        'collapse_punctuation': bool(section.get('collapse_punctuation')),
        'cjk_latin_spacing': bool(section.get('cjk_latin_spacing')),
    }, ensure_ascii=False)


def _timed_api_request(client, request, base_url=None, watch=None):
    """The transcription request to a self-hosted server, with a W3C `traceparent` (one trace
    id for this dictation, noted for decode.jsonl) and its time split into network / queue /
    decode from the reply's `Server-Timing` (api_timing, #47). Returns the parsed response; the
    split is left for the recorder in api_timing.note().

    The clock starts just before the request is sent and stops when the reply has arrived (the
    SDK's retries are inside it, the upload and download are in it), on the monotonic clock: the
    server's durations are its own, so no clock has to agree."""
    header, trace_id = api_timing.make_traceparent()
    decode_log.add_note(trace_id=trace_id)
    started = time.monotonic()
    raw = (watch or api_watch.Watch(base_url)).run(lambda: client.audio.transcriptions.with_raw_response.create(
        **request, extra_headers={'traceparent': header}))
    total = time.monotonic() - started
    timing = api_timing.split(
        total, api_timing.parse_server_timing(raw.headers.get('server-timing')), trace_id)
    if timing is not None:
        api_timing.note(timing)
        decode_log.add_note(**timing.as_dict())
        _say(api_timing_line(timing))
    key_health.report_sign_in_by(base_url, raw.headers.get('x-whispernib-sign-in-by'))
    return raw.parse()


def api_timing_line(timing):
    """The console line of one dictation's timing: the trace id to look it up by, and where the
    time went (a part the server did not report is left out)."""
    parts = [f'total {timing.total_s:.2f} s']
    for label, seconds in (('network', timing.network_s), ('queue', timing.queue_s),
                           ('decode', timing.decode_s)):
        if seconds is not None:
            parts.append(f'{label} {seconds:.2f} s')
    return f'API timing, trace {timing.trace_id}: ' + ', '.join(parts)


def transcribe_api(audio_data, context=None):
    """Text of int16 audio from an OpenAI-compatible transcription endpoint: raw, or a
    ServerProcessedText when the server ran the content steps.

    `context` (the text of the segment before, opt-in) is appended to the request's prompt, as
    far as the initial prompt leaves room for it (#283, _server_context).
    The file sent is the audio after `levelled` (#83).

    A server that listed `post_processing` among its /health capabilities (server_version,
    learned off the dictation path) is sent the content steps' settings and answers with the
    processed `text` and the unprocessed `raw_text`. Without that capability (the OpenAI API, a
    snapshot server, /health not answered yet or at all) nothing is sent and the raw text comes
    back, exactly as before. A reply without `raw_text` is raw whatever was asked.

    A new client per call, with a short timeout and a few retries, so a request stuck in a
    stalled tunnel is resent rather than waiting out the SDK's long default. The numbers are at
    API_TIMEOUT_SECONDS (#357). SDK errors propagate.
    Without a key (environment or credential store) (#129): the OpenAI API raises ApiKeyMissing
    before any request; any other server is sent the placeholder NO_KEY_PLACEHOLDER (a server of
    one's own may need no key), and a 401 from it is marked `server_needs_key` for error_log.
    An OPENAI_API_KEY of the environment is the key of the OpenAI API only (#132): another server
    gets its own stored key or none, and when the variable is set a 401 is also marked
    `env_key_withheld`, so the words can say why it was not sent.
    """
    model_options = ConfigManager.get_config_section('model_options')
    api = model_options['api']
    common = model_options['common']
    base_url = api.get('base_url')
    extension = _extension_fields(base_url, model_options)
    ask_server = (extension is not None
                  and 'post_processing' in server_version.capabilities(base_url))
    sent = _server_context(common.get('initial_prompt'), context)
    decode_log.note_decode(
        backend='api', model=api.get('model'), language=common.get('language'),
        temperature=common.get('temperature'),
        # only a self-hosted whisper-server gets the extension fields (OpenAI ignores them)
        condition_on_previous_text=(extension['condition_on_previous_text'] == 'true'
                                    if extension else None),
        vad=(extension['vad_filter'] == 'true' if extension else None),
        **_context_note(sent),
        _initial_prompt=common.get('initial_prompt'),
        _hotwords=(extension or {}).get('hotwords'))
    if ask_server:
        extension['post_processing'] = _post_processing_part(
            ConfigManager.get_config_section('post_processing'))
    # The key of the server in use: for the OpenAI API a real OPENAI_API_KEY first, else the
    # credential store's; for any other server only the store's, never the environment's (#132).
    # (#48; cached after the first read, so a dictation does not wait for the store).
    api_key, key_source = credentials.effective_key(base_url or OPENAI_DEFAULT_BASE_URL)
    if not api_key:
        # #129: OpenAI needs a key and the library's own text for its absence says nothing a user
        # can act on; any other server may need none (a whisper-server of one's own), so the
        # library gets a placeholder it is never asked to remember (key_source stays None).
        if server_version.is_openai(base_url):
            raise ApiKeyMissing(API_KEY_MISSING)
        api_key = NO_KEY_PLACEHOLDER
    timeout, timeout_waits = _answer_limits(len(audio_data) / SAMPLE_RATE)
    client_options = dict(api_key=api_key, base_url=base_url or OPENAI_DEFAULT_BASE_URL,
                          timeout=timeout, max_retries=API_MAX_RETRIES)
    if not server_version.is_openai(base_url):
        # #132: what the library would read from the environment is for OpenAI alone
        client_options['default_headers'] = _environment_headers_withheld(api_key)
    client = OpenAI(**client_options)
    client.timeout_waits = timeout_waits
    client.watch = watch = api_watch.Watch(base_url, len(audio_data) / SAMPLE_RATE)
    request = dict(
        model=api.get('model'),
        file=('audio.wav', _wav_bytes(levelled(audio_data)), 'audio/wav'),
        language=common.get('language'),
        prompt=prompt_with_context(common.get('initial_prompt'), sent),
        temperature=common.get('temperature'),
        extra_body=extension,
    )
    try:
        if extension is None:   # OpenAI itself: no trace, no timing, the request as it always was
            response = watch.run(lambda: client.audio.transcriptions.create(**request))
        else:
            response = _timed_api_request(client, request, base_url, watch)
    except _authentication_error() as error:
        _hide_key(error, api_key)
        if key_source is None:
            # #129: no key was sent (the placeholder is not one), so the server did not refuse a
            # key: it wants one and none is set. Nothing to judge for key_health, and the words
            # must not say the key is wrong.
            error.server_needs_key = True
            # #132: someone who relied on OPENAI_API_KEY for a server of their own is told why
            # it is no longer sent (only the fact; the key is not read here)
            if credentials.env_key_withheld(base_url or OPENAI_DEFAULT_BASE_URL):
                error.env_key_withheld = True
        else:
            # #48: a 401 is told to key_health, which decides on a thread of its own whether the
            # key is really refused (a fresh /health, then one authenticated call); the error
            # goes on
            key_health.report_unauthorized(base_url or OPENAI_DEFAULT_BASE_URL, key_source)
        raise
    except Exception as error:
        _hide_key(error, api_key)
        # #357: "busy, come back later" (the gateway's queue has a limit of 60 s) at the last try too
        if getattr(error, 'status_code', None) == 503 and watch.was_long():
            error.server_too_slow = True
        raise
    raw_text = getattr(response, 'raw_text', None)
    if ask_server and isinstance(raw_text, str):
        return ServerProcessedText(response.text, raw_text)
    return response.text


# ---------------------------------------------------------------------------------------------
# Recordings folder and index.tsv
# ---------------------------------------------------------------------------------------------

INDEX_FILE = 'index.tsv'
# rc.5 item 26: one line per saved segment of a continuous session, next to index.tsv (whose
# format is unchanged): '<wav>\t<session id>\t<segment number>\t<context>'.
SESSIONS_FILE = 'sessions.tsv'
# Which segment of which continuous session an audio is: the session id is its start time
# ('YYYYMMDD-HHMMSS-mmm', sortable, unique per machine), the number counts from 1.
SessionSegment = namedtuple('SessionSegment', 'session_id number')


def recordings_dir():
    """Where recordings go: $WHISPER_RECORDINGS_DIR, else the configured folder, else default."""
    from whisperwriter import app_paths
    return app_paths.recordings_dir()


# #247: a FLAC is ours only by its whole name, so a FLAC the user put into the folder is never
# pruned; '.part' is a recording being written, renamed when it is complete.
_OWN_FLAC = re.compile(r'\d{8}-\d{6}-\d{3}\.flac')
PART_SUFFIX = '.part'
_OWN_PART = re.compile(r'\d{8}-\d{6}-\d{3}\.(wav|flac)' + re.escape(PART_SUFFIX))
STALE_PART_S = 60               # an older one was left by a run that was killed


class _RecordingWriter:
    """The one thread that writes recordings (#247), so that neither the engine nor the paste waits
    for the disk. An executor's thread is joined when the interpreter exits, after its queue is
    empty; `finish()` waits earlier, for an exit that skips that (an update)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._executor = None
        self._names = set()         # (folder, stem) handed out and not written yet
        self._after = None          # the Future of a task behind everything `writing` asked about
        self._new = False           # something was handed in since

    def reserve(self, folder, suffix):
        """A name from the time now that nothing in the folder has, whatever its suffix."""
        stamp = datetime.now()
        with self._lock:
            while True:
                stem = stamp.strftime('%Y%m%d-%H%M%S-') + f'{stamp.microsecond // 1000:03d}'
                if (folder, stem) not in self._names and not any(
                        os.path.exists(os.path.join(folder, stem + s)) for s in audio_clip.SUFFIXES):
                    self._names.add((folder, stem))
                    return stem + suffix
                stamp += timedelta(milliseconds=1)      # two segments cut in one millisecond

    def release(self, folder, name):
        with self._lock:
            self._names.discard((folder, os.path.splitext(name)[0]))

    def submit(self, work, *args):
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='recordings')
            self._new = True
            try:
                return self._executor.submit(work, *args)
            except RuntimeError:        # the interpreter is exiting: no thread takes it any more
                pass
        done = Future()
        try:
            done.set_result(work(*args))
        except Exception as error:
            done.set_exception(error)
        return done

    def finish(self, timeout=None):
        """Wait for everything handed in so far, the rows its callbacks write included. False when
        that takes longer than `timeout` seconds."""
        with self._lock:
            if self._executor is None:
                return True
            try:
                after = self._after = self._executor.submit(int)    # one thread: it runs after the others
            except RuntimeError:        # it takes nothing more (main._finish_pools, #318), and ends when it
                after = None            # has written what it has
            self._new = False
        if after is None:
            # Its own thread only: that of another writer may have nothing to do, and never end. Python has
            # no public name for it.
            threads = list(self._executor._threads)
            for thread in threads:
                thread.join(timeout)
            return not any(thread.is_alive() for thread in threads)
        try:
            after.result(timeout)
        except TimeoutError:
            return False
        return True

    def writing(self):
        """Whether something handed in so far, or a row of it, is not on the disk yet. Never waits.
        The first question after a recording may say yes a moment too long, never no too early."""
        with self._lock:
            if self._new:
                self._new = False
                try:
                    self._after = self._executor.submit(int)
                except RuntimeError:        # the interpreter is exiting, and joins the thread
                    self._after = None
            return self._after is not None and not self._after.done()


_writer = _RecordingWriter()
_swept = set()                  # folders whose left-over .part files were looked for
_not_removed = set()            # old recordings that cannot be removed: the log says each once
_rows_left = {}                 # folder -> old recordings that are gone, but not their decode rows (#358)


def finish_recordings(timeout=None):
    """Wait until the recordings handed in so far are on the disk (main.cleanup, tests)."""
    return _writer.finish(timeout)


def writing_recordings():
    """Whether a recording is still being written, without waiting (update_blockers.find, #250)."""
    return _writer.writing()


def _sweep_parts(folder):
    """Once per run: remove what a killed run left half written."""
    if folder in _swept:
        return
    _swept.add(folder)
    for entry in os.listdir(folder):
        path = os.path.join(folder, entry)
        if _OWN_PART.fullmatch(entry):
            try:
                if datetime.now().timestamp() - os.path.getmtime(path) > STALE_PART_S:
                    os.remove(path)
            except OSError:
                pass


def _write_whole(path, samples, rate):
    """Write a clip so that `path` only ever is a complete file."""
    part = path + PART_SUFFIX
    try:
        sf.write(part, samples, rate, format=os.path.splitext(path)[1][1:].upper())
        os.replace(part, path)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def save_recording(audio_data, keep, original=None, folder=None, name=None, waits=False, session=None):
    """Write a recording, prune to the last `keep`, return the name. `waits`: it has no text yet, so it gets
    the sign of unfinished.py, with its place in the `session` (#296).

    The samples as a timestamped 16 kHz WAV, or `original` (capture.Original, #247) as a FLAC at
    the microphone's own rate. transcribe() runs this on the writer's thread, with the folder and
    the name of the moment the recording was handed in.

    (spec quirk, kept) Pruning sorts every lower-case '*.wav' in the folder by name (and our own
    '*.flac'), so a name sorting after the timestamps outlives newer recordings, and with a small
    `keep` the file just written can be deleted at once; its name is returned all the same.
    """
    folder = folder or recordings_dir()
    os.makedirs(folder, exist_ok=True)
    name = name or _writer.reserve(folder, '.wav' if original is None else '.flac')
    try:
        _sweep_parts(folder)
        samples, rate = (audio_data, SAMPLE_RATE) if original is None else original
        if waits:
            unfinished.write(folder, name, session)     # before the sound: no moment has one without it
        try:
            _write_whole(os.path.join(folder, name), samples, rate)
        except BaseException:
            unfinished.remove(folder, name)
            raise
    finally:
        _writer.release(folder, name)
    if keep >= 0:      # misc.save_recordings -1 (rc.6 item 9): keep all, nothing is pruned
        _prune(folder, keep)
    return name


def _prune(folder, keep):
    """Keep the latest `keep` recordings, and beside them the latest unfinished.PROTECTED of those that have
    no text yet (#296): the next dictation must not take away what the user has not even seen. That is a
    protection, not a limit: older ones without a text count for `keep` like all others."""
    names = os.listdir(folder)
    wavs = sorted(entry for entry in names if (entry.endswith('.wav') or _OWN_FLAC.fullmatch(entry))
                  and os.path.isfile(os.path.join(folder, entry)))
    signs = {name for name in names if name.startswith(unfinished.PREFIX)}
    waiting = [wav for wav in wavs if signs and unfinished.PREFIX + wav + unfinished.SUFFIX in signs]
    protected = set(waiting[-unfinished.PROTECTED:])
    counted = [wav for wav in wavs if wav not in protected]
    removed = []
    for stale in counted[:max(len(counted) - keep, 0)]:
        path = os.path.join(folder, stale)
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as error:    # #354: it is the first one again next time; the others go
            if path not in _not_removed:
                _not_removed.add(path)
                _say(f'could not remove the old recording {stale} ({error.strerror}); '
                     'trying again after each recording.')
            continue
        _not_removed.discard(path)
        if stale in waiting:
            unfinished.remove(folder, stale)
            unfinished.tell(folder, stale, None)
        removed.append(stale)
    removed += _rows_left.pop(folder, [])
    try:        # issue #46: a deleted WAV takes its decode.jsonl row with it
        decode_log.prune(folder, removed)
    except OSError as error:
        _rows_left[folder] = removed        # tried again after the next recording
        _say(f'could not update recordings/{decode_log.DECODE_FILE} ({error}).')


def keep_recording(audio_data, original=None, session=None):
    """hand_in_recording as the setting says at this moment, or None with misc.save_recordings 0: the one
    place that decides whether anything of a dictation gets to the disk."""
    keep = ConfigManager.get_config_value('misc', 'save_recordings') or 0
    if keep == 0:       # N > 0 keeps the latest N, -1 keeps all (save_recording prunes only N)
        return None
    return hand_in_recording(audio_data, keep, original, session)


def hand_in_recording(audio_data, keep, original=None, session=None):
    """Give a recording that has no text yet to the writer's thread; the Future of `save_recording`'s name.
    A failure is logged there: the dictation goes on without a kept recording. Never raises OSError."""
    folder = recordings_dir()
    name = _writer.reserve(folder, '.wav' if original is None else '.flac')

    def report(done):
        if done.exception() is not None:
            _say(f'could not save the recording ({done.exception()}); transcribing anyway.')
    saved = _writer.submit(lambda: save_recording(audio_data, keep, original, folder, name, True, session))
    saved.folder, saved.keep = folder, keep     # as they are now, for what is written when the text is there
    saved.add_done_callback(report)
    return saved


def _flat(text):
    return text.replace('\t', ' ').replace('\n', ' ')


def log_recording(name, seconds, text):
    """Append '<name>\\t<seconds>\\t<text>' to index.tsv, always with a bare '\\n' ending.

    Tabs and newlines in the text become spaces; a carriage return is left as it is.
    """
    flat = _flat(text)
    # #186: a record being deleted rewrites index.tsv under this lock; an append waits for it
    with record_delete.WRITE_LOCK:
        line_files.append(os.path.join(recordings_dir(), INDEX_FILE),
                          f'{name}\t{seconds:.2f}\t{flat}\n')


def log_session_segment(name, session_id, number, context):
    """Append '<name>\\t<session id>\\t<number>\\t<context>' to sessions.tsv, '\\n' ending.

    `context` is what the model was given before this segment ('' when none). Tabs and newlines
    become spaces, as in index.tsv, so a line is always one row. The text of a segment that was
    deleted meanwhile is not written (#354).
    """
    flat = (context or '').replace('\t', ' ').replace('\n', ' ')
    folder = recordings_dir()
    with record_delete.WRITE_LOCK:
        flat = record_delete.context_to_log(folder, session_id, number, flat)
        line_files.append(os.path.join(folder, SESSIONS_FILE),
                          f'{name}\t{session_id}\t{number}\t{flat}\n')


_APP_VERSION = []       # [version or None], looked up once: it may run git


def _app_version():
    if not _APP_VERSION:
        try:
            from whisperwriter import app_info
            _APP_VERSION.append(app_info.current_build().get('version') or None)
        except Exception:        # a missing build-info or git is not a reason to lose the row
            _APP_VERSION.append(None)
    return _APP_VERSION[0]


def log_decode(name, decoded_with):
    """Append the decode row of a saved recording (issue #46, src/whisperwriter/decode_log.py).

    `decoded_with` is what the engine noted: the options it passed to the decoder, with the
    hotwords and initial prompt as `_hotwords` / `_initial_prompt` (stored by hash). The
    profile and app version are added here. An OSError is logged and ignored.
    """
    fields = dict(decoded_with)
    initial_prompt = fields.pop('_initial_prompt', None)
    hotwords = fields.pop('_hotwords', None)
    fields.pop('_context_sent', None)      # sessions.tsv has the text
    manager = ConfigManager._instance
    fields['profile'] = getattr(manager, 'active_profile', '') or None
    fields['app_version'] = _app_version()
    try:
        decode_log.record(recordings_dir(), name, fields, initial_prompt, hotwords)
    except OSError as error:
        _say(f'could not update recordings/{decode_log.DECODE_FILE} ({error}).')


# ---------------------------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------------------------

def is_only_punctuation(text):
    """True when `text` has at least one character and every non-space character is punctuation
    (Unicode category P*: ASCII, full-width and CJK marks, quotation marks, brackets, dashes,
    the ellipsis). Symbols that are not punctuation (S*: an emoji, '$', '+') count as text, and
    so do digits and letters. An empty or blank text is False: it already is an empty result.

    r7 answers non-speech with a lone 「。」 (#231); `transcribe()` treats such a result as empty.
    """
    seen = False
    for char in text:
        if char.isspace():
            continue
        if not unicodedata.category(char).startswith('P'):
            return False
        seen = True
    return seen


def transcribe(audio_data, local_model=None, context=None, session=None, original=None, saved=None,
               window=None):
    """Recording in, post-processed text out; called on the ResultThread.

    `context`: the previous segment's text, given only by the continuous recorder when the
    user turned recording_options.use_previous_context on; None for everything else.
    `session`: a `SessionSegment`, given only by the continuous recorder; the saved WAV is then
    also named in sessions.tsv with the session id, the segment number and the context sent.
    `original`: the same sound as the microphone gave it (capture.Original), the one to keep
    (#247); None when it is the 16 kHz sound itself.
    `saved`: what `keep_recording` gave for it, when the caller has kept it already (#296).
    `window`: the one that was in front when the recording began, for a text that comes later (#296).

    Hands the recording to the writer's thread when misc.save_recordings is not 0 (a failure there
    is logged and the dictation goes on), times engine plus post-processing, and logs the final
    text to index.tsv: at once when the file is complete, which is the normal case, else by the
    writer as soon as it is, so a row never names a missing file and the text never waits for the
    disk. Engine errors propagate to the caller. A result that is only punctuation
    (`is_only_punctuation`, #231) is returned as '' and logged as an empty text.
    """
    if audio_data is None:
        return ''

    if saved is None:
        saved = keep_recording(audio_data, original, session)

    started = time.monotonic()
    extra = {'context': context} if context else {}
    decode_log.take_note()          # drop a note a failed earlier call on this thread left
    api_timing.take()               # likewise the API timing of a dictation nobody reported
    progress = transcribe_progress.current()
    try:
        # The whole engine call sits inside the gate: transcribe_local rewrites the shared
        # backend's options (hotwords, context) per call, so a transcript sentence must never
        # interleave with any part of it. An idle gate is entered without waiting.
        with engine_gate.GATE.dictation():
            if progress is not None:    # a long take's bar (0.3.0): its estimate runs from here
                progress.start(engine_key())
            raw = _engine_text(audio_data, local_model, **extra)
        result = _finished_text(raw)
    except Exception:
        if saved is not None:           # #296: it stands in the list, with a button
            saved.add_done_callback(lambda done: done.exception() is None
                                    and unfinished.mark_failed(saved.folder, done.result(), window))
        raise
    decoded_with = decode_log.take_note()

    if saved is not None:
        elapsed = time.monotonic() - started
        here = threading.get_ident()

        def write_rows(done):
            if done.exception() is not None:    # hand_in_recording has said so
                return
            if not _write_rows(done.result(), elapsed, result, context, session, decoded_with):
                return
            unfinished.remove(saved.folder, done.result())      # last: it has its text now (#296)
            if saved.keep > 0:                  # and counts for the limit from now on
                run = _writer.submit if threading.get_ident() == here else lambda work, *args: work(*args)
                run(_prune, saved.folder, saved.keep)
        # Here and now when the file is complete, else on the writer's thread once it is
        saved.add_done_callback(write_rows)
    return result


def _engine_text(audio_data, local_model, **extra):
    """What the engine or the server says, raw. Called with the gate held."""
    # #69: the dev switch's lost connection, in either mode, so the path can be shown
    # without an API server (a local engine has no connection to lose)
    simulate.fire('network')
    if ConfigManager.get_config_value('model_options', 'use_api'):
        return transcribe_api(audio_data, **extra)
    return transcribe_local(audio_data, local_model, **extra)


def _finished_text(raw):
    result = post_process_transcription(raw)
    if is_only_punctuation(result):
        # #231: an empty result from here on, whatever the engine: nothing is typed, counted or
        # offered in the correction history. The recording is still saved, as for any empty one.
        _say(f'Dropped a result that is only punctuation ({result.strip()}).')
        result = ''
    return result


# ---------------------------------------------------------------------------------------------
# A kept recording that has no text yet (#296, unfinished.py)
# ---------------------------------------------------------------------------------------------

ENGINE_POLL_S = 0.2


def _waits(folder, wav):
    """Whether the recording still waits for a text: not when it was deleted, not when a deletion of it is
    open, and not when it has its line."""
    return (unfinished.has(folder, wav) and os.path.exists(os.path.join(folder, wav))
            and not os.path.exists(os.path.join(folder, record_delete._note_name(wav))))


def transcribe_waiting(wav, engine, unavailable, cancelled):
    """The text of the kept recording `wav`, which is then written at the place of its time. None when it does
    not wait for one any more: a deletion wins, also one that came while the engine worked. On a worker
    thread; nothing is pasted, shown or counted. What the engine raises goes to the caller.

    `engine()` and `unavailable()` are asked with the gate held, so that the engine is not taken down under
    this (main._build_engine closes the old one behind the same gate). `unavailable()` is true while there is
    something to wait for; it raises what is not worth waiting for. It has the place of a transcript at the
    gate: every dictation goes first, but not into the middle of it. `cancelled()`: the program ends."""
    folder = recordings_dir()
    if not _waits(folder, wav):
        return None
    audio = audio_clip.read_model(os.path.join(folder, wav))
    raw = decoded_with = None
    while True:
        with engine_gate.GATE.transcript(cancelled) as entered:
            if not entered:
                return None
            if not unavailable():
                if not _waits(folder, wav):
                    return None
                decode_log.take_note()
                started = time.monotonic()
                try:
                    raw = _engine_text(audio, engine())
                finally:
                    decoded_with = decode_log.take_note()
                    api_timing.take()       # not a dictation's: nothing may show it as one
                break
        time.sleep(ENGINE_POLL_S)
    text = _finished_text(raw)
    elapsed = time.monotonic() - started
    with record_delete.WRITE_LOCK:
        if not _waits(folder, wav):
            return None
        place = unfinished.read(folder, wav)
        if 'session' in place:
            _insert_line(os.path.join(folder, SESSIONS_FILE),
                         f'{wav}\t{place["session"]}\t{place["number"]}\t', place['session'])
        _insert_line(os.path.join(folder, INDEX_FILE), f'{wav}\t{elapsed:.2f}\t{_flat(text)}')
        unfinished.remove(folder, wav)
    if decoded_with is not None:
        log_decode(wav, decoded_with)
    return text


_OWN_NAME = re.compile(rb'\d{8}-\d{6}-\d{3}\.(wav|flac)')


def _insert_line(path, line, session=None):
    """Put the line of an old recording into `path` before the first one of a later recording: the last line
    of index.tsv is the newest dictation for every reader. Nothing when it is there already.

    A segment's line in sessions.tsv goes behind all lines of its `session` that are there. So one that got
    its text late stands behind the segments that were spoken after it, and record_delete can see that its
    text was no context of theirs (_CarriedText)."""
    new = line.encode('utf-8')
    name = new.split(b'\t', 1)[0]

    def transform(lines):
        columns = [raw.split(b'\t', 2) for raw in lines]
        if any(row[0] == name for row in columns):
            return lines, 0
        at = next((i for i, row in enumerate(columns)
                   if _OWN_NAME.fullmatch(row[0]) and row[0] > name), len(lines))
        if session is not None:
            mine = [i for i, row in enumerate(columns) if row[1:2] == [session.encode('utf-8')]]
            at = mine[-1] + 1 if mine else at
        return lines[:at] + [new] + lines[at:], 1
    if os.path.exists(path):
        record_delete._rewrite(path, transform)
    else:
        line_files.append(path, line + '\n')


def _write_rows(name, seconds, text, context, session, decoded_with):
    """The rows of a kept recording: sessions.tsv, index.tsv, decode.jsonl. Whether index.tsv, the one that
    holds the text, has its row."""
    listed = True
    if session is not None:
        # Before the index row, so a reader that sees the row always finds the session too.
        try:
            # the context the model was really given, as the engine noted it (context_to_send);
            # an engine that notes nothing got at most the last CONTEXT_MAX_CHARS characters
            sent = (decoded_with or {}).get('_context_sent',
                                            (context or '')[-CONTEXT_MAX_CHARS:])
            log_session_segment(name, session.session_id, session.number, sent)
        except OSError as error:
            _say(f'could not update recordings/{SESSIONS_FILE} ({error}).')
    try:
        log_recording(name, seconds, text)
    except OSError as error:
        listed = False
        _say(f'could not update recordings/index.tsv ({error}).')
    if decoded_with is not None:
        log_decode(name, decoded_with)
    return listed
