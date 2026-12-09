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
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import namedtuple
from datetime import datetime

import numpy as np
import soundfile as sf
from openai import OpenAI

from whisperwriter import config_models
from whisperwriter import decode_log
from whisperwriter import engine_gate
from whisperwriter import transcribe_progress
from whisperwriter.config_models import SAMPLE_RATE
from whisperwriter.utils import ConfigManager

TEMPERATURE_FALLBACK_STEP = 0.2
TEMPERATURE_FALLBACK_MAX = 1.0

REPLACEMENT_MALFORMED = 'malformed'
REPLACEMENT_LOOSE_NON_ASCII = 'loose_non_ascii'

RECORDINGS_DIR_ENV = 'WHISPER_RECORDINGS_DIR'

OPENAI_DEFAULT_BASE_URL = 'https://api.openai.com/v1'
API_TIMEOUT_SECONDS = 15.0
API_MAX_RETRIES = 3
OPENCC_CLI_TIMEOUT_SECONDS = 10
# How much of the previous segment's text goes into the next prompt: Whisper reads at most
# about 224 prompt tokens and keeps the END of a longer one, so the tail is what matters.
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
# Punctuation and spacing passes
# ---------------------------------------------------------------------------------------------

_COLLAPSIBLE = '，。：；！？、,:;!?'
_COLLAPSIBLE_RUN = re.compile('[' + re.escape(_COLLAPSIBLE) + ']{2,}')

_HAN = '㐀-䶿一-鿿豈-﫿'
_LATIN_OR_DIGIT = 'A-Za-z0-9'
_FULLWIDTH_MARKS = '，。、；：？！（）「」『』【】〈〉《》…'
_HAN_THEN_LATIN = re.compile(f'([{_HAN}])([{_LATIN_OR_DIGIT}])')
_LATIN_THEN_HAN = re.compile(f'([{_LATIN_OR_DIGIT}])([{_HAN}])')
_SPACES_BEFORE_MARK = re.compile(' +(?=[' + re.escape(_FULLWIDTH_MARKS) + '])')
_SPACES_AFTER_MARK = re.compile('(?<=[' + re.escape(_FULLWIDTH_MARKS) + ']) +')


def drop_unmatched_close_paren(text):
    """Remove every full-width '）' that closes nothing; unclosed '（' and ASCII parens stay."""
    depth = 0
    kept = []
    for ch in text:
        if ch == '（':
            depth += 1
        elif ch == '）':
            if depth == 0:
                continue
            depth -= 1
        kept.append(ch)
    return ''.join(kept)


def collapse_punctuation(text):
    """Reduce each run of two or more marks from _COLLAPSIBLE to its last mark.

    Ellipses are not collapsible and a space breaks a run. Unmatched full-width closing
    parentheses are dropped afterwards.
    """
    collapsed = _COLLAPSIBLE_RUN.sub(lambda m: m.group(0)[-1], text)
    return drop_unmatched_close_paren(collapsed)


# What counts as CJK context for a half-width '!' (rc.6 item 7): Han, kana, and full-width
# punctuation (the marks above, CJK Symbols and Punctuation, the full-width forms of ASCII
# punctuation; full-width letters and digits are not punctuation).
_CJK_CONTEXT = re.compile(
    f'[{_HAN}぀-ヿㇰ-ㇿｦ-ﾟ　-〿'
    '＀-／：-＠［-｀｛-･'
    + re.escape(_FULLWIDTH_MARKS) + ']')


def exclamation_to_period(text):
    """Turn every exclamation mark into the period that fits its context.

    '！' -> '。'. A half-width '!' is '。' when the nearest non-space character before it (in
    the text as converted so far, so '好!!' is '好。。') is CJK (_CJK_CONTEXT), and '.' after
    anything else or at the start. Other exclamation forms (﹗ ︕ ‼) are not touched.
    """
    out = []
    for ch in text:
        if ch == '！':
            out.append('。')
        elif ch == '!':
            before = next((c for c in reversed(out) if not c.isspace()), '')
            out.append('。' if before and _CJK_CONTEXT.match(before) else '.')
        else:
            out.append(ch)
    return ''.join(out)


def cjk_latin_spacing(text):
    """Space Han characters from adjacent ASCII letters/digits, unspace full-width marks.

    Only U+0020 spaces are removed around the marks. Spaces that already separate Han and
    Latin text are left alone.
    """
    text = _HAN_THEN_LATIN.sub(r'\1 \2', text)
    text = _LATIN_THEN_HAN.sub(r'\1 \2', text)
    text = _SPACES_BEFORE_MARK.sub('', text)
    return _SPACES_AFTER_MARK.sub('', text)


# ---------------------------------------------------------------------------------------------
# OpenCC script conversion
# ---------------------------------------------------------------------------------------------

# One opencc.OpenCC per config name (rc.8 item 2). Building one loads its dictionaries inside
# C++ while holding the GIL (about 90 ms cold, 6 ms warm for s2tw), which freezes any thread
# that needs the GIL meanwhile, the GUI animation included. So each converter is built once,
# under this lock, and reused. A failed build raises and is not stored, so the next call retries.
_OPENCC_CONVERTERS = {}
_OPENCC_LOCK = threading.Lock()


def _opencc_converter(opencc_config):
    """The shared converter for opencc_config, built on first use. Raises if it cannot be built."""
    with _OPENCC_LOCK:
        converter = _OPENCC_CONVERTERS.get(opencc_config)
        if converter is None:
            import opencc
            converter = opencc.OpenCC(opencc_config)
            _OPENCC_CONVERTERS[opencc_config] = converter
        return converter


def _clear_opencc_converters():
    """Forget every built converter so the next conversion builds again (the tests use this)."""
    with _OPENCC_LOCK:
        _OPENCC_CONVERTERS.clear()


def _convert_with_opencc_package(text, opencc_config):
    """Convert through the PyPI opencc package; on any failure log and return text."""
    try:
        return _opencc_converter(opencc_config).convert(text)
    except Exception as error:   # missing package, unknown config, broken dictionaries
        _say(f"opencc_config is '{opencc_config}' but neither the opencc binary nor the opencc "
             f'Python package is usable ({error}); leaving the transcription unconverted.')
        return text


def opencc_uses_package():
    """True when OpenCC conversions go through the Python package, not the command line.

    That is the case in frozen builds and on machines without an `opencc` executable on PATH.
    """
    return bool(getattr(sys, 'frozen', False) or not shutil.which('opencc'))


def warm_opencc(opencc_config):
    """Build the converters the current settings need, so the first transcription finds them.

    Builds opencc_config, and t2s too when opencc_keep is set (the kept-word check converts
    with it). Meant for a background thread at engine load. Never raises: a converter that
    cannot be built is left to the first real conversion, which logs the failure as before.
    """
    try:
        if not opencc_config or opencc_config == 'off':
            return
        _opencc_converter(opencc_config)
        if ConfigManager.get_config_value('post_processing', 'opencc_keep'):
            _opencc_converter('t2s')
    except Exception:   # warm-up is an optimisation; the conversion reports any failure
        pass


def convert_with_opencc(text, opencc_config):
    """Convert text between Chinese scripts with OpenCC. Never raises, never loses the text.

    Frozen builds, and machines without an `opencc` executable on PATH, use the Python
    package; otherwise the command line tool is run with explicit UTF-8 (the Windows console
    code page cannot carry Chinese).
    (spec quirk, kept) The command line result is stripped, the package result is not.
    """
    if opencc_uses_package():
        return _convert_with_opencc_package(text, opencc_config)
    try:
        completed = subprocess.run(
            ['opencc', '-c', opencc_config], input=text, capture_output=True, text=True,
            encoding='utf-8', timeout=OPENCC_CLI_TIMEOUT_SECONDS, check=True)
    except (subprocess.SubprocessError, OSError, UnicodeError) as error:
        _say(f'OpenCC conversion failed ({error}); using the raw transcription.')
        return text
    return completed.stdout.strip()


@functools.lru_cache(maxsize=256)
def _simplified_form(word):
    """The Simplified spelling of a kept word, converted once per process."""
    return convert_with_opencc(word, 't2s')


_PLACEHOLDER_BASE = 0xE000   # start of the Unicode private use area


def convert_keeping(text, opencc_config, keep_spec):
    """OpenCC conversion that leaves the words listed in keep_spec exactly as written.

    keep_spec is the list of words (or None; a legacy comma-separated string is split first).
    Every occurrence of a kept word, in its
    listed spelling or its Simplified spelling, is swapped for a private-use placeholder
    before the conversion and swapped back for the listed spelling afterwards. Longer forms
    are shielded first; a form shared by two words belongs to the first one listed.
    (spec quirk, kept) Private-use characters already present in the text are taken for
    placeholders and come back as kept words.
    """
    words = config_models.list_items(keep_spec)
    owner = {}
    for index, word in enumerate(words):
        for form in (word, _simplified_form(word)):
            owner.setdefault(form, index)
    for form in sorted(owner, key=len, reverse=True):
        text = text.replace(form, chr(_PLACEHOLDER_BASE + owner[form]))
    text = convert_with_opencc(text, opencc_config)
    for index, word in enumerate(words):
        text = text.replace(chr(_PLACEHOLDER_BASE + index), word)
    return text


# ---------------------------------------------------------------------------------------------
# Replacements DSL (docs/replacements-dsl.md, v2)
# ---------------------------------------------------------------------------------------------

_RULE_ARROW = '=>'
_LOOSE_MARK = '~'
_LATIN_EDGE_BEFORE = '(?<![A-Za-z0-9_])'
_LATIN_EDGE_AFTER = '(?![A-Za-z0-9_])'


def replacement_items(spec):
    """The items of a replacements spec, one DSL rule each.

    A list (rc.8, the stored form) is its items as they are: a comma inside an item is part of
    the rule, and a blank item carries nothing. A string is the exchange form of docs/
    replacements-dsl.md (the iOS file, a legacy value): split on every comma.
    """
    if not spec:
        return []
    if isinstance(spec, str):
        return spec.split(',')
    return [item for item in spec if isinstance(item, str) and item.strip()]


def parse_replacement_rules(spec):
    """Parse a replacements spec (a list of items, or the comma-separated string) into
    (rules, problems).

    rules: [(wrong, right, loose), ...] in spec order. problems: [(item, code), ...] for
    items the DSL ignores, code being REPLACEMENT_MALFORMED or REPLACEMENT_LOOSE_NON_ASCII.
    Never raises.
    """
    rules, problems = [], []
    for item in replacement_items(spec):
        if _RULE_ARROW not in item:
            problems.append((item.strip(), REPLACEMENT_MALFORMED))
            continue
        left, right = item.split(_RULE_ARROW, 1)
        left, right = left.strip(), right.strip()
        loose = left.startswith(_LOOSE_MARK)
        if loose:
            left = left[len(_LOOSE_MARK):].lstrip()
        if not left:
            problems.append((item.strip(), REPLACEMENT_MALFORMED))
        elif loose and not left.isascii():
            problems.append((item.strip(), REPLACEMENT_LOOSE_NON_ASCII))
        else:
            rules.append((left, right, loose))
    return rules, problems


def _ascii_case_class(ch):
    """A regex fragment matching ch in either ASCII case, and nothing else.

    Built by hand instead of re.IGNORECASE, which would also fold the Kelvin sign into 'k'
    and the long s into 's'.
    """
    if ch.isascii() and ch.isalpha():
        return f'[{ch.lower()}{ch.upper()}]'
    return re.escape(ch)


def _rule_pattern(wrong, loose):
    """Compiled matcher for an ASCII rule (plain or loose), or None for a plain non-ASCII one."""
    if not wrong.isascii():
        return None
    if loose:
        words = wrong.split()
        body = r'\s*'.join(''.join(_ascii_case_class(ch) for ch in word) for word in words)
    else:
        body = re.escape(wrong)
    return re.compile(_LATIN_EDGE_BEFORE + body + _LATIN_EDGE_AFTER)


def apply_replacements(text, spec):
    """Apply the replacements spec (a list of items, or the comma-separated string) to text,
    rule after rule, and log what happened.

    The right-hand side is inserted literally. Ignored items are logged before any rule
    runs; every rule that substituted something is logged with its match count. A match
    whose text already equals the replacement is not a substitution (rc.6 item 15): it is
    left as it is, not counted and not logged, so one loose rule such as ~glab=>glab fixes
    every other casing without logging glab -> glab on each correct use. (The output is
    the same either way; the shared cases do not change.)
    """
    if not spec:
        return text
    rules, problems = parse_replacement_rules(spec)
    for item, code in problems:
        if code == REPLACEMENT_LOOSE_NON_ASCII:
            _say(f"ignoring invalid loose replacement {item!r}: '~' needs an ASCII pattern")
        else:
            _say(f'ignoring malformed replacement {item!r}')
    for wrong, right, loose in rules:
        pattern = _rule_pattern(wrong, loose)
        if pattern is None:
            count = 0 if wrong == right else text.count(wrong)
            if count:
                text = text.replace(wrong, right)
        else:
            changed = []

            def substitute(match, right=right, changed=changed):
                if match.group(0) == right:
                    return right                # already the replacement: not a substitution
                changed.append(match)
                return right
            text = pattern.sub(substitute, text)
            count = len(changed)
        if count:
            _say(f'replaced {wrong!r} -> {right!r} x{count}')
    return text


# ---------------------------------------------------------------------------------------------
# Post-processing pipeline
# ---------------------------------------------------------------------------------------------

def _content_steps(transcription, options):
    """The content steps of the pipeline, given the post_processing section."""
    text = transcription.replace('�', '').strip()

    opencc_config = options.get('opencc_config', 'off')
    if opencc_config and opencc_config != 'off':
        text = convert_keeping(text, opencc_config, options.get('opencc_keep'))
    text = apply_replacements(text, options.get('replacements'))
    if options.get('exclamation_to_period'):
        text = exclamation_to_period(text)
    if options.get('collapse_punctuation'):
        text = collapse_punctuation(text)
    if options.get('cjk_latin_spacing'):
        text = cjk_latin_spacing(text)
    return text


def post_process_content(text):
    """The content steps of the post_processing pipeline, without the typing steps.

    Drop U+FFFD and strip, OpenCC with the keep list, replacements, exclamation-to-period,
    collapse, CJK-Latin spacing. What a transcript (a file, not typed text) wants: it never
    gets the trailing period removed, a trailing space added or the case lowered.
    """
    return _content_steps(text, ConfigManager.get_config_section('post_processing'))


def post_process_transcription(transcription):
    """Run the post_processing pipeline over a raw transcription.

    Order: drop U+FFFD and strip (the only strip), OpenCC with the keep list, replacements,
    exclamation-to-period, collapse, CJK-Latin spacing (post_process_content), then trailing
    period, trailing space, lower case. remove_trailing_period, add_trailing_space and
    remove_capitalization are required keys (KeyError when missing); the rest default to off.
    (spec quirk, kept) Spacing runs after collapse and can recreate a run collapse already
    passed; '.' is not collapsible, so 'Wow!!' with steps 4 and 5 ends as 'Wow..'; whitespace
    produced by a replacement survives because the strip came first.
    """
    options = ConfigManager.get_config_section('post_processing')
    text = _content_steps(transcription, options)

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


def whispercpp_options(model_options=None, running_path=None):
    """whispercpp_backend.parse_options() with the model resolved the way rc.5 item 22 says:
    the configured path, else the models directory, else the model the full MSI bundles
    (models.resolve_model). Raises models.NoModel when there is none -- a normal state of an
    app-only install, not a configuration error. `running_path` is the model an engine that is
    already running uses: when nothing resolves any more (the file was deleted under it) that
    path stays, so a running engine is never torn down for want of a file."""
    from whisperwriter import models
    from whisperwriter import whispercpp_backend
    if model_options is None:
        model_options = ConfigManager.get_config_section('model_options')
    section = dict(model_options.get('whispercpp') or {})
    choice = models.resolve_model(section.get('model_path'))
    path = choice.path or running_path
    if path is None:
        raise models.NoModel(models.no_model_notice())
    section['model_path'] = path
    return whispercpp_backend.parse_options(dict(model_options, whispercpp=section))


def _start_whispercpp_server():
    from whisperwriter import whispercpp_backend
    _say('Starting whisper.cpp server...')
    opts = whispercpp_options()
    # The first load only (a reporter is set): read the model into the OS cache before the
    # server opens it, showing the percentage (#51). It never stops the engine being built.
    from whisperwriter import load_progress
    load_progress.preread(opts.get('model_path'))
    return whispercpp_backend.WhisperCppBackend(opts, log=ConfigManager.console_print)


def _load_faster_whisper_model():
    from faster_whisper import WhisperModel
    local = ConfigManager.get_config_section('model_options', 'local')
    _say('Creating local model...')
    compute_type = local.get('compute_type')
    if compute_type == 'int8':
        device = 'cpu'
        _say('Using int8 quantization, forcing CPU usage.')
    else:
        device = local.get('device')
    model_path = local.get('model_path')
    # The first load only (a reporter is set): read the model into the OS cache first (#51).
    from whisperwriter import load_progress
    load_progress.preread(model_path)
    load_progress.report(load_progress.STAGE_START)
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
        model = WhisperModel(model_path or local.get('model'), device='cpu',
                             compute_type=compute_type, download_root=None)
    _say('Local model created.')
    return model


def create_local_model():
    """Create the resident local engine for the configured backend.

    whisper.cpp: a WhisperCppBackend (it starts and supervises the server itself), or None when
    there is no model to load (an app-only install before the first download, rc.5 item 22):
    no server is started and nothing is raised.
    faster-whisper: a WhisperModel; if building it fails it is retried once on the CPU and
    an error from that second attempt propagates.
    """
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

    Without a context the configured prompt is returned untouched (None stays None).
    """
    if not context:
        return prompt
    context = context[-CONTEXT_MAX_CHARS:]
    return f'{prompt} {context}' if prompt else context


def _context_note(context):
    """The decode-log fields for the previous-segment context an engine call really got."""
    sent = (context or '')[-CONTEXT_MAX_CHARS:]
    return {'previous_context': bool(sent), 'previous_context_chars': len(sent)}


def transcribe_local(audio_data, local_model=None, context=None):
    """Raw text of int16 audio from the local engine (a new one when none is given).

    `context` is the text of the segment before (continuous mode, opt-in): it is appended to
    the prompt of this one request. For whisper.cpp the prompt is the hotwords string, so the
    backend adopts the changed hotwords (its token count is recomputed locally) and the next call without a context
    adopts the configured ones again.
    """
    if local_model is None:
        local_model = create_local_model()
        if local_model is None:      # whisper.cpp with no model on disk
            from whisperwriter import models
            raise models.NoModel(models.no_model_notice())
    model_options = ConfigManager.get_config_section('model_options')

    if local_backend() == BACKEND_WHISPERCPP:
        _adopt_whispercpp_options(local_model, model_options, context)
        return local_model.transcribe(audio_data, SAMPLE_RATE)

    segments = _faster_whisper_segments(
        audio_data, local_model, model_options, context,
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


def _adopt_whispercpp_options(local_model, model_options, context, drop_costly_context=False):
    """Give the running whisper.cpp backend the options of this request (shared by dictation and
    transcripts).

    The decode note is set from the configured options, then `context` is appended to the
    hotwords string, the engine's only prompt. `drop_costly_context` (transcripts): leave the
    context out when the backend cannot count the prompt tokens itself, because every distinct
    prompt would then cost one extra full-window server request per sentence.
    """
    running = getattr(local_model, 'opts', None)
    opts = whispercpp_options(
        model_options, running.get('model_path') if isinstance(running, dict) else None)
    if context and drop_costly_context and _prompt_needs_the_server(local_model, opts):
        context = None
    # whisper.cpp has one prompt, the hotwords string: no separate initial_prompt, and no
    # condition_on_previous_text switch (its max_context follows the prompt instead)
    decode_log.note_decode(
        backend=BACKEND_WHISPERCPP, model=opts.get('model_path'),
        language=opts.get('language'), temperature=opts.get('temperature'),
        condition_on_previous_text=None, vad=opts.get('vad'), **_context_note(context),
        _initial_prompt=None, _hotwords=opts.get('hotwords') or None)
    if context:
        opts['hotwords'] = prompt_with_context(opts['hotwords'], context)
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
    decode_log.note_decode(
        backend=BACKEND_CTRANSLATE2, model=local.get('model_path') or local.get('model'),
        language=common.get('language'),
        temperature=list(temperature_ladder(common.get('temperature'))),
        condition_on_previous_text=local.get('condition_on_previous_text'),
        vad=bool(local.get('vad_filter')), **_context_note(context),
        _initial_prompt=common.get('initial_prompt'), _hotwords=hotwords)
    segments, _info = local_model.transcribe(
        audio=samples,
        language=common.get('language'),
        initial_prompt=prompt_with_context(common.get('initial_prompt'), context),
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
        context (str | None): the text before, as a prompt. whisper.cpp drops it when the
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

    (spec quirk, kept) OpenAI is recognised by a case-sensitive substring test on the URL.
    """
    if not base_url or 'api.openai.com' in base_url:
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


def transcribe_api(audio_data, context=None):
    """Raw text of int16 audio from an OpenAI-compatible transcription endpoint.

    `context` (the text of the segment before, opt-in) is appended to the request's prompt.

    A new client per call, with a short timeout and a few retries, so a request stuck in a
    stalled tunnel is resent rather than waiting out the SDK's long default. SDK errors
    propagate.
    (spec quirk, kept) Without OPENAI_API_KEY the client gets api_key=None.
    """
    model_options = ConfigManager.get_config_section('model_options')
    api = model_options['api']
    common = model_options['common']
    base_url = api.get('base_url')
    extension = _extension_fields(base_url, model_options)
    decode_log.note_decode(
        backend='api', model=api.get('model'), language=common.get('language'),
        temperature=common.get('temperature'),
        # only a self-hosted whisper-server gets the extension fields (OpenAI ignores them)
        condition_on_previous_text=(extension['condition_on_previous_text'] == 'true'
                                    if extension else None),
        vad=(extension['vad_filter'] == 'true' if extension else None),
        **_context_note(context),
        _initial_prompt=common.get('initial_prompt'),
        _hotwords=(extension or {}).get('hotwords'))
    client = OpenAI(api_key=os.environ.get('OPENAI_API_KEY') or None,
                    base_url=base_url or OPENAI_DEFAULT_BASE_URL,
                    timeout=API_TIMEOUT_SECONDS, max_retries=API_MAX_RETRIES)
    response = client.audio.transcriptions.create(
        model=api.get('model'),
        file=('audio.wav', _wav_bytes(audio_data), 'audio/wav'),
        language=common.get('language'),
        prompt=prompt_with_context(common.get('initial_prompt'), context),
        temperature=common.get('temperature'),
        extra_body=extension,
    )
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


def save_recording(audio_data, keep):
    """Write the samples as a timestamped 16 kHz WAV, prune to the last `keep`, return the name.

    (spec quirk, kept) Pruning sorts every lower-case '*.wav' in the folder by name, so a name
    sorting after the timestamps outlives newer recordings, and with a small `keep` the file
    just written can be deleted at once; its name is returned all the same.
    """
    folder = recordings_dir()
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now()
    name = stamp.strftime('%Y%m%d-%H%M%S-') + f'{stamp.microsecond // 1000:03d}.wav'
    sf.write(os.path.join(folder, name), audio_data, SAMPLE_RATE)
    if keep < 0:       # misc.save_recordings -1 (rc.6 item 9): keep all, nothing is pruned
        return name
    wavs = sorted(entry for entry in os.listdir(folder)
                  if entry.endswith('.wav') and os.path.isfile(os.path.join(folder, entry)))
    stale_wavs = wavs[:max(len(wavs) - keep, 0)]
    for stale in stale_wavs:
        os.remove(os.path.join(folder, stale))
    try:        # issue #46: a deleted WAV takes its decode.jsonl row with it
        decode_log.prune(folder, stale_wavs)
    except OSError as error:
        _say(f'could not update recordings/{decode_log.DECODE_FILE} ({error}).')
    return name


def log_recording(name, seconds, text):
    """Append '<name>\\t<seconds>\\t<text>' to index.tsv, always with a bare '\\n' ending.

    Tabs and newlines in the text become spaces; a carriage return is left as it is.
    """
    flat = text.replace('\t', ' ').replace('\n', ' ')
    with open(os.path.join(recordings_dir(), INDEX_FILE), 'a', encoding='utf-8',
              newline='\n') as index:
        index.write(f'{name}\t{seconds:.2f}\t{flat}\n')


def log_session_segment(name, session_id, number, context):
    """Append '<name>\\t<session id>\\t<number>\\t<context>' to sessions.tsv, '\\n' ending.

    `context` is what the model was given before this segment ('' when none). Tabs and newlines
    become spaces, as in index.tsv, so a line is always one row.
    """
    flat = (context or '').replace('\t', ' ').replace('\n', ' ')
    with open(os.path.join(recordings_dir(), SESSIONS_FILE), 'a', encoding='utf-8',
              newline='\n') as sidecar:
        sidecar.write(f'{name}\t{session_id}\t{number}\t{flat}\n')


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

def transcribe(audio_data, local_model=None, context=None, session=None):
    """Recording in, post-processed text out; called on the ResultThread.

    `context`: the previous segment's text, given only by the continuous recorder when the
    user turned recording_options.use_previous_context on; None for everything else.
    `session`: a `SessionSegment`, given only by the continuous recorder; the saved WAV is then
    also named in sessions.tsv with the session id, the segment number and the context sent.

    Saves the recording first when misc.save_recordings > 0 (an OSError there is logged and
    the dictation goes on), times engine plus post-processing, and logs the final text to
    index.tsv. Engine errors propagate to the caller.
    """
    if audio_data is None:
        return ''

    keep = ConfigManager.get_config_value('misc', 'save_recordings') or 0
    saved_name = None
    if keep != 0:      # N > 0 keeps the latest N, -1 keeps all (save_recording prunes only N)
        try:
            saved_name = save_recording(audio_data, keep)
        except OSError as error:
            _say(f'could not save the recording ({error}); transcribing anyway.')

    started = time.monotonic()
    extra = {'context': context} if context else {}
    decode_log.take_note()          # drop a note a failed earlier call on this thread left
    progress = transcribe_progress.current()
    # The whole engine call sits inside the gate: transcribe_local rewrites the shared
    # backend's options (hotwords, context) per call, so a transcript sentence must never
    # interleave with any part of it. An idle gate is entered without waiting.
    with engine_gate.GATE.dictation():
        if progress is not None:    # a long take's bar (0.3.0): its estimate runs from here
            progress.start(engine_key())
        if ConfigManager.get_config_value('model_options', 'use_api'):
            raw = transcribe_api(audio_data, **extra)
        else:
            raw = transcribe_local(audio_data, local_model, **extra)
    result = post_process_transcription(raw)
    decoded_with = decode_log.take_note()

    if saved_name is not None:
        if session is not None:
            # Before the index row, so a reader that sees the row always finds the session too.
            try:
                # the context the model was really given: prompt_with_context sends its end only
                sent = (context or '')[-CONTEXT_MAX_CHARS:]
                log_session_segment(saved_name, session.session_id, session.number, sent)
            except OSError as error:
                _say(f'could not update recordings/{SESSIONS_FILE} ({error}).')
        try:
            log_recording(saved_name, time.monotonic() - started, result)
        except OSError as error:
            _say(f'could not update recordings/index.tsv ({error}).')
        if decoded_with is not None:
            log_decode(saved_name, decoded_with)
    return result
