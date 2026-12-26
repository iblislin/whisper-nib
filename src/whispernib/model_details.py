# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What a speech model can do, in one form for every backend (#383): `model_details` of GET /v1/capabilities
(docs/api/openapi.yaml), read from a server's answer or, for a ggml file of Whisper, from its header.

Each member of a ModelDetails has three states:

    None    not said: the caller does what the program did before the member existed
    False   the model cannot do it
    a value the model can, up to the limit given

"Not said" never means "cannot". A member that cannot be read, or that has a word nobody knows here, is not
said; the others still count. So ask `is False` or `is None`, never `if not details.word_list`.

The standard library only, and no Qt: our server is to describe its model with the same file (#305).
"""
import math
import os
import struct
from typing import NamedTuple, Optional, Union

WHISPER_TOKENS = 'whisper_tokens'       # of the multilingual tokenizer, of the text as it is sent
CHARACTERS = 'characters'
UNITS = (WHISPER_TOKENS, CHARACTERS)
KEEPS = ('start', 'end')                # the end of a word list that is too long which is kept
SEGMENT = 'segment'
TIMESTAMPS = (SEGMENT,)
CORRECTIONS_FORMATS = ('whispernib-corrections.v1',)
REQUEST_FIELDS = ('temperature', 'temperature_fallback', 'vad_filter', 'condition_on_previous_text')

OPENAI_NAME = 'whisper-1'       # the name of OpenAI's clients: a server's default model

_LARGEST = 1e9                  # no limit and no length is larger; keeps a huge integer out of a float


class WordList(NamedTuple):
    limit: int
    unit: str
    keeps: Optional[str] = None


class Prompt(NamedTuple):
    limit: int
    unit: str
    shared_with_word_list: Optional[bool] = None    # one limit for both, the word list first


class Corrections(NamedTuple):
    format: str
    limit: int


class ModelDetails(NamedTuple):
    id: str
    aliases: tuple = ()
    languages: Optional[tuple] = None
    punctuation: Optional[bool] = None
    word_list: Union[WordList, bool, None] = None
    prompt: Union[Prompt, bool, None] = None
    request_fields: Optional[frozenset] = None
    window_s: Union[float, bool, None] = None
    max_audio_s: Optional[float] = None
    timestamps: Union[str, bool, None] = None
    corrections: Union[Corrections, bool, None] = None


# -- one reader for each member: None for what cannot be read -------------------------------------------

def _names(value):
    """A tuple of the names in a list of them, or None."""
    if isinstance(value, list) and all(isinstance(item, str) and item for item in value):
        return tuple(value)
    return None


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if 0 < value < _LARGEST else None      # False for NaN


def _count(value):
    value = _seconds(value)
    return int(value) if value is not None and value >= 1 and value == math.floor(value) else None


def _known(value, words):
    return value if isinstance(value, str) and value in words else None


def _limit(value):
    """(limit, unit) of a `word_list` or `prompt` object, or None."""
    if not isinstance(value, dict):
        return None
    limit, unit = _count(value.get('limit')), _known(value.get('unit'), UNITS)
    return None if limit is None or unit is None else (limit, unit)


def _word_list(value):
    limit = _limit(value)
    return None if limit is None else WordList(*limit, _known(value.get('keeps'), KEEPS))


def _prompt(value):
    limit = _limit(value)
    if limit is None:
        return None
    shared = value.get('shared_with_word_list')
    return Prompt(*limit, shared if isinstance(shared, bool) else None)


def _corrections(value):
    if not isinstance(value, dict):
        return None
    form, limit = _known(value.get('format'), CORRECTIONS_FORMATS), _count(value.get('limit'))
    return None if form is None or limit is None else Corrections(form, limit)


def _request_fields(value):
    names = _names(value)
    return None if names is None else frozenset(names).intersection(REQUEST_FIELDS)


def _or_false(read):
    return lambda value: False if value is False else read(value)


_READERS = {
    'aliases': lambda value: _names(value) or (),
    'languages': lambda value: _names(value) or None,
    'punctuation': lambda value: value if isinstance(value, bool) else None,
    'word_list': _or_false(_word_list),
    'prompt': _or_false(_prompt),
    'request_fields': _request_fields,
    'window_s': _or_false(_seconds),
    'max_audio_s': _seconds,
    'timestamps': _or_false(lambda value: _known(value, TIMESTAMPS)),
    'corrections': _or_false(_corrections),
}


# -- where the details come from ------------------------------------------------------------------------

def unknown(model):
    """The details of a model about which nothing is said."""
    return ModelDetails(model or '')


def openai(model):
    """OpenAI's API, which is never asked: it takes no word list and none of our fields, and files of up
    to 25 MB (its guide, 2026-12-25; 781 s as the program sends them). The rest is not said."""
    return ModelDetails(model or OPENAI_NAME, word_list=False, request_fields=frozenset({'temperature'}),
                        max_audio_s=780, corrections=False)


def from_answer(body, model, default=None):
    """The details of `model` in `body`, the parsed answer of GET /v1/capabilities. Never raises.

    `model` is the name that the settings hold: an id, else an alias of one. `whisper-1` and no name
    mean `default`, the server's default model (`model` of its /health), unless a model has that name.
    Without an entry for it nothing is said."""
    listed = body.get('model_details') if isinstance(body, dict) else None
    entries = [entry for entry in (listed if isinstance(listed, list) else [])
               if isinstance(entry, dict) and isinstance(entry.get('id'), str)]

    def find(name):
        for entry in entries:
            if entry['id'] == name:
                return entry
        for entry in entries:
            if name in (_names(entry.get('aliases')) or ()):
                return entry
        return None
    entry = find(model) if model else None
    if entry is None and model in (None, '', OPENAI_NAME) and isinstance(default, str):
        entry = find(default)
    if entry is None:
        return unknown(model)
    return ModelDetails(entry['id'], **{name: read(entry[name]) for name, read in _READERS.items()
                                        if name in entry})


def to_entry(details):
    """The entry of `model_details` that from_answer reads as `details`: what is not said is left out."""
    def plain(value):
        if isinstance(value, tuple) and hasattr(value, '_asdict'):
            return {name: item for name, item in value._asdict().items() if item is not None}
        return sorted(value) if isinstance(value, frozenset) else list(value) if isinstance(value, tuple) else value
    return {name: plain(value) for name, value in details._asdict().items() if value is not None and value != ()}


# The start of the file names of our own models, now and before their new name: they write punctuation.
_WITH_PUNCTUATION = ('ggml-whisper-turbo-zhtw', 'ggml-breeze-turbo-r32')

# The start of a ggml file of Whisper (whisper.cpp v1.9.6, whisper_model_load): the magic, then n_vocab,
# n_audio_ctx, n_audio_state, n_audio_head, n_audio_layer, n_text_ctx and five more.
_HEAD = struct.Struct('<I11i')
_MAGIC = 0x67676d6c
_MULTILINGUAL_FROM = 51865      # whisper_vocab::is_multilingual
_AUDIO_CTX_S = 0.02             # one position of the encoder: two mel frames of 10 ms


def of_whisper_file(path):
    """The details of a ggml file of Whisper, run by whisper.cpp as whispercpp_backend asks it to: the
    word list and the text before are one prompt, of which the engine keeps the end. Reads the first 48
    bytes; a file that cannot be read says nothing. Never raises."""
    name = os.path.basename(path)
    try:
        with open(path, 'rb') as f:
            magic, n_vocab, n_audio_ctx, _, _, _, n_text_ctx, *_ = _HEAD.unpack(f.read(_HEAD.size))
    except (OSError, struct.error):
        return unknown(name)
    limit = n_text_ctx // 2 - 1
    if magic != _MAGIC or n_vocab <= 0 or n_audio_ctx <= 0 or limit < 1:
        return unknown(name)
    details = ModelDetails(
        name, request_fields=frozenset({'temperature', 'vad_filter', 'condition_on_previous_text'}),
        punctuation=True if name.startswith(_WITH_PUNCTUATION) else None,
        window_s=n_audio_ctx * _AUDIO_CTX_S, timestamps=SEGMENT, corrections=False)
    if n_vocab < _MULTILINGUAL_FROM:
        return details._replace(languages=('en',))      # its tokenizer is another one: no unit fits
    return details._replace(word_list=WordList(limit, WHISPER_TOKENS, 'end'),
                            prompt=Prompt(limit, WHISPER_TOKENS, True))
