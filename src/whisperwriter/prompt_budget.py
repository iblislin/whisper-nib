# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Whisper prompt budget (rc.6 item 5): how many tokens the initial prompt and the hotwords
take, against the cap the model puts on each.

Whisper decodes in a window of `MAX_LENGTH` (448) tokens. faster-whisper's `get_prompt()` keeps
at most `MAX_LENGTH // 2 - 1` (223) tokens of each of the two prompt fields: the LAST 223 of the
initial prompt (`previous_tokens[-223:]`) and the FIRST 223 of the hotwords
(`hotwords_tokens[:223]`). The prompt shares the 448 with the text the model writes, so the cap
is a ceiling, not a spending target: `RECOMMENDED_TOTAL` is the amount worth staying within.

`count_tokens` is the one counting function: the settings window and the vocabulary tool
(`whisper-vocab.py` of the reading-dictated-zh-input skill) both count with it, the way
faster-whisper encodes a prompt: ' ' + text.strip(), without special tokens; the local
whisper.cpp engine (patch 0016, #294) cuts the same way but adds no space. All multilingual
Whisper models (and whisper.cpp's embedded vocabulary) share the one tokenizer, so any
multilingual model's `tokenizer.json` gives the same count; an English-only (.en) model has its
own.

Importing this module costs nothing. A tokenizer file is read by our own code (FileTokenizer, #381); the
`tokenizers` package is imported only for a file of another kind, and a machine without it gets
`TokenizerUnavailable` with the reason in words, never a wrong number. The Windows MSI (rc.6) ships the
package and assets/whisper-tokenizer.json, the last place `find_tokenizer_file` looks, so its counters
work without a model cache.
"""
import functools
import glob
import os
import threading

from whisperwriter.i18n import QT_TRANSLATE_NOOP

MAX_LENGTH = 448
PROMPT_CAP = MAX_LENGTH // 2 - 1
# One standard for every display of a share of the cap (maintainer, 2026-12-23, #224), in percent:
# orange above the first, red from the second.
ORANGE_ABOVE = 75
RED_FROM = 90
RECOMMENDED_TOTAL = PROMPT_CAP * ORANGE_ABOVE // 100

# The settings that decide which tokenizer counts and whether the hotwords are sent at all.
CONTEXT_SETTINGS = {
    'use_api': 'model_options.use_api',
    'base_url': 'model_options.api.base_url',
    'backend': 'model_options.local.backend',
    'model': 'model_options.local.model',
    'model_path': 'model_options.local.model_path',
    'whispercpp_model_path': 'model_options.whispercpp.model_path',
}

LEVELS = ('normal', 'warning', 'error')
# `ui(token_budget=...)` says which end of an over-long text the model keeps: 'end' or 'start',
# or a mapping {backend: 'end' | 'start'} where the backends differ (#73: the hotwords).
KEPT_END = {'end': 'end', 'start': 'start'}
# What a mapping resolves to in API mode: the server's engine decides, so no end is named.
KEPT_BY_SERVER = 'server'


def kept_end(budget, backend, use_api):
    """The end of an over-long text the model keeps, from a field's `token_budget` metadata.

    A plain 'end' / 'start' holds for every backend. A mapping names the end per local backend;
    in API mode the engine behind the address is not known (speaches keeps the head, LocalAI
    ignores hotwords), so it resolves to `KEPT_BY_SERVER`."""
    if not isinstance(budget, dict):
        return KEPT_END[budget]
    if use_api:
        return KEPT_BY_SERVER
    return KEPT_END[budget[backend]]

REASON_NO_PACKAGE = QT_TRANSLATE_NOOP(
    'prompt_budget', 'The tokenizers package is not installed in this program')
REASON_NO_FILE = QT_TRANSLATE_NOOP(
    'prompt_budget',
    'No Whisper tokenizer file was found on this computer (download a model first)')
REASON_BAD_FILE = QT_TRANSLATE_NOOP(
    'prompt_budget', 'The Whisper tokenizer file could not be read')


class TokenizerUnavailable(Exception):
    """No tokenizer to count with; `reason` is English source text (context 'prompt_budget')."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def level(tokens, cap=PROMPT_CAP):
    """'normal' up to 75 % of the cap, 'warning' (orange) above it, 'error' (red) from 90 %."""
    if 100 * tokens >= RED_FROM * cap:
        return 'error'
    return 'warning' if 100 * tokens > ORANGE_ABOVE * cap else 'normal'


def hotwords_sent(use_api, base_url):
    """Whether the hotwords reach the model: always for the local one; in API mode for every
    server except OpenAI's own (transcription._extension_fields: an empty address is OpenAI's
    default), whose API has no such field."""
    if not use_api:
        return True
    return bool(base_url) and 'api.openai.com' not in base_url


def count_tokens(text, tokenizer, leading_space=True):
    """The number of tokens `text` takes as a prompt (0 for an empty one). `leading_space`
    is False for the local whisper.cpp engine, which is given the text as it is."""
    stripped = (text or '').strip()
    if not stripped:
        return 0
    return token_length((' ' if leading_space else '') + stripped, tokenizer)


def token_length(text, tokenizer):
    """The tokens of `text` as it is: a FileTokenizer's count, or that of a `tokenizers.Tokenizer` (an engine's
    own)."""
    if isinstance(tokenizer, FileTokenizer):
        return tokenizer.count(text)
    return len(tokenizer.encode(text, add_special_tokens=False).ids)


def leading_space(use_api, backend):
    """Whether the engine of these settings puts a space in front of a prompt: faster-whisper
    does, the local whisper.cpp does not (a server's engine is not known: counted with one)."""
    return bool(use_api) or backend != 'whispercpp'


# -- finding a tokenizer ---------------------------------------------------------------------

def default_cache_dirs():
    """The Hugging Face hub caches this machine may have models in."""
    found = []
    if os.environ.get('HF_HUB_CACHE'):
        found.append(os.environ['HF_HUB_CACHE'])
    if os.environ.get('HF_HOME'):
        found.append(os.path.join(os.environ['HF_HOME'], 'hub'))
    found.append(os.path.join(os.path.expanduser('~'), '.cache', 'huggingface', 'hub'))
    return found


def _whisper_snapshots(directories):
    """[(repository name, tokenizer.json path)] of the cached Whisper-family models, newest first."""
    out = []
    for directory in directories:
        pattern = os.path.join(glob.escape(directory), 'models--*', 'snapshots', '*', 'tokenizer.json')
        for path in glob.glob(pattern):
            repo = path.split(os.sep)[-4][len('models--'):].replace('--', '/')
            if 'whisper' in repo.lower() or 'breeze' in repo.lower():
                out.append((repo, path))
    out.sort(key=lambda item: os.path.getmtime(item[1]), reverse=True)
    return out


BUNDLED_TOKENIZER = 'whisper-tokenizer.json'


def bundled_tokenizer_file():
    """The multilingual Whisper tokenizer.json shipped in the app's assets dir (the bundle when
    frozen), or None when the file is not there. The Windows MSI has no Hugging Face cache and
    no CTranslate2 model folder, so this is what counts there (rc.6)."""
    from whisperwriter import app_paths
    path = os.path.join(app_paths.bundle_dir(), 'assets', BUNDLED_TOKENIZER)
    return path if os.path.isfile(path) else None


def ctranslate2_model_dir(model_path):
    """The folder a configured CTranslate2 `model_path` keeps its tokenizer in, or None.

    `model_path` is the model's folder, so that is where `tokenizer.json` is. A stale value
    that names a file inside it (an old config) still means that file's folder."""
    if not model_path:
        return None
    if os.path.isdir(model_path):
        return model_path
    return os.path.dirname(model_path)


_UNSET = object()


def find_tokenizer_file(model_dir=None, model_name=None, cache_dirs=None, bundled=_UNSET):
    """The `tokenizer.json` to count with, or None.

    In this order: the folder of the configured model (a CTranslate2 model keeps its tokenizer
    beside its weights); a cached model of the configured size (`model_name`, e.g. 'small');
    any cached multilingual Whisper model (an English-only one only when `model_name` is one);
    last the multilingual file bundled with the app (never for an English-only choice, whose
    vocabulary differs). A caller that names `cache_dirs` gets only those folders unless it
    also passes `bundled`.
    """
    if bundled is _UNSET:
        bundled = bundled_tokenizer_file() if cache_dirs is None else None
    if model_dir:
        own = os.path.join(model_dir, 'tokenizer.json')
        if os.path.isfile(own):
            return own
    snapshots = _whisper_snapshots(cache_dirs if cache_dirs is not None else default_cache_dirs())
    name = (model_name or '').lower()
    if name:
        for repo, path in snapshots:
            if repo.lower().endswith(name):
                return path
    english_only = name.endswith('.en')
    for repo, path in snapshots:
        if english_only or not repo.lower().endswith('.en'):
            return path
    return None if english_only else bundled


class FileTokenizer:
    """Counts as the `tokenizer.json` it was made of. Read and counted in Python (#381): `tokenizers` holds
    Python's lock while it reads such a file, and the window stood still for up to 0.16 s."""

    def __init__(self, vocabulary):
        self._vocabulary = vocabulary

    def count(self, text):
        """The tokens of `text` as it is; special ones that are written out (`<|zh|>`) are text."""
        from whisperwriter import whispercpp_tokens
        return whispercpp_tokens.count_tokens(self._vocabulary, text)


_loading = threading.Lock()


def load_tokenizer(path):
    """What counts as the `tokenizer.json` does (cached); TokenizerUnavailable when it cannot be had."""
    with _loading:          # two threads ask for it after the first dictation: the file is read once
        return _load(path)


@functools.lru_cache(maxsize=4)
def _load(path):
    from whisperwriter import whispercpp_tokens
    try:
        return FileTokenizer(whispercpp_tokens.read_merges(path))
    except (OSError, TypeError, ValueError):        # none of Whisper's kind, or damaged: the package decides
        return _from_package(path)


def _from_package(path):
    """Every other thread stands still meanwhile, the window's too (#381)."""
    try:
        from tokenizers import Tokenizer
    except ImportError:
        raise TokenizerUnavailable(REASON_NO_PACKAGE) from None
    try:
        return Tokenizer.from_file(path)
    except Exception:    # the package raises plain Exception for an unreadable file
        raise TokenizerUnavailable(REASON_BAD_FILE) from None


def forget_tokenizers():
    """(tests)"""
    _load.cache_clear()


def tokenizer_for(model_dir=None, model_name=None, cache_dirs=None):
    """The tokenizer for the configured model, or TokenizerUnavailable."""
    path = find_tokenizer_file(model_dir, model_name, cache_dirs)
    if path is None:
        raise TokenizerUnavailable(REASON_NO_FILE)
    return load_tokenizer(path)
