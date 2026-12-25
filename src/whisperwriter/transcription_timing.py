# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The status page's 「最近一次轉寫」 per 30 s window (0.2.1 #8, docs/rc8-plan.md).

Whisper encodes every 30 s window in full: a recording shorter than 30 s is padded to one
window, so "seconds per second of audio" would call a 2 s clip fifteen times slower than a 30 s
one although both cost one encoder pass. The comparable figure across recording lengths,
engines and devices is the decode time of ONE started window, which is what this module
computes. Beside it the page shows the output token rate (#26): tokens of the transcribed text
per second of processing, counted on a worker of this module. Nothing here touches Qt.
"""
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor

WINDOW_S = 30.0


def window_count(audio_s):
    """How many 30 s windows a recording of `audio_s` seconds starts: 1 for anything up to 30 s
    (a 5 s clip counts as one), 2 from just above 30 s, and so on. None when the length is not
    a usable number (unknown, negative, NaN)."""
    if isinstance(audio_s, bool) or not isinstance(audio_s, (int, float)):
        return None
    if math.isnan(audio_s) or math.isinf(audio_s) or audio_s < 0:
        return None
    return max(1, math.ceil(audio_s / WINDOW_S))


def per_window(seconds, audio_s):
    """The decode time of one started window, or None when it cannot be told: no decode time,
    or no usable recording length."""
    windows = window_count(audio_s)
    if windows is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return None
    if math.isnan(seconds) or seconds < 0:
        return None
    return seconds / windows


def _usable_number(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and not math.isnan(value) and not math.isinf(value))


def token_rate(tokens, seconds):
    """Output tokens per second of processing time (#26), or None when either is unknown or
    unusable (no token count, a time that is not positive)."""
    if not _usable_number(tokens) or not _usable_number(seconds) or tokens < 0 or seconds <= 0:
        return None
    return tokens / seconds


def output_tokens(text, model_options):
    """How many tokens the transcribed `text` is in the active model's vocabulary (#26), or
    None when there is no tokenizer for it.

    The tokenizer is the one the app counts its prompts with: the whisper.cpp backend reads the
    vocabulary of its own model file (whispercpp_tokens), faster-whisper uses the model's
    tokenizer.json (prompt_budget.tokenizer_for, as the settings counter does). Text is counted
    the way Whisper writes it, ' ' + text.strip(). In API mode the server's model and its
    vocabulary are unknown, so nothing is counted rather than guessed. Both lookups are cached
    by their modules; the first one may take a few hundred ms, so this runs on a worker
    (`report_async`), never on the GUI thread.
    """
    options = model_options or {}
    if options.get('use_api'):
        return None
    stripped = (text or '').strip()
    local = options.get('local') or {}
    try:
        if local.get('backend') == 'whispercpp':
            from whisperwriter import whispercpp_tokens
            vocabulary = whispercpp_tokens.vocabulary_for(
                (options.get('whispercpp') or {}).get('model_path'), gently=True)
            if vocabulary is None:
                return None
            return whispercpp_tokens.count_tokens(vocabulary, ' ' + stripped) if stripped else 0
        from whisperwriter import prompt_budget
        model_path = local.get('model_path')
        tokenizer = prompt_budget.tokenizer_for(
            prompt_budget.ctranslate2_model_dir(model_path), local.get('model'))
        return prompt_budget.count_tokens(stripped, tokenizer)
    except Exception:       # TokenizerUnavailable, or a tokenizer that fails: no count
        return None


_executor = None
_executor_lock = threading.Lock()


def _worker():
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='transcription-timing')
        return _executor


def report_async(emit, seconds, audio_s, text, model_options, api=None):
    """Count the output tokens on this module's worker, then `emit` the timing of one
    transcription: {'seconds': processing time, 'audio_s': recording length or None,
    'tokens': output token count or None}, plus `'api'`: the plain-data split of an API-mode
    take into total / network / queue / decode (api_timing.ApiTiming.as_dict, #47) when `api`
    is one. The caller (the recorder that produced the text) is not held up, and a receiver
    deleted meanwhile is not an error."""
    _worker().submit(_report, emit, seconds, audio_s, text, model_options, api)


def _report(emit, seconds, audio_s, text, model_options, api=None):
    try:
        tokens = output_tokens(text, model_options)
    except Exception:
        tokens = None
    timing = {'seconds': seconds, 'audio_s': audio_s, 'tokens': tokens}
    if api is not None:
        timing['api'] = api.as_dict()
    try:
        emit(timing)
    except RuntimeError:
        pass        # the recorder object was deleted before its timing arrived


def wait():
    """Block until every queued report has been emitted (tests)."""
    _worker().submit(lambda: None).result()
