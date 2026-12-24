# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How many seconds of sound the speech model hears in one request (#218, design 8.2).

The second pass collects sentences up to this length. The number belongs to the model, so it is
read from the model's own files and written nowhere in the program.
"""
import json
import math
import os
import struct

from whisperwriter.whispercpp_tokens import GGML_FILE_MAGIC

BACKEND_WHISPERCPP = 'whispercpp'       # the values of model_options.local.backend
BACKEND_CTRANSLATE2 = 'ctranslate2'

# One position of Whisper's encoder: two mel frames (the second convolution has a stride of 2)
# of WHISPER_HOP_LENGTH = 160 samples at 16 kHz.
AUDIO_CTX_S = 0.02

# The start of a ggml Whisper file, from whisper.cpp v1.9.6, src/whisper.cpp,
# whisper_model_load(): the magic, then 11 int32 values of which the first two are n_vocab and
# n_audio_ctx. whispercpp_tokens.read_vocabulary reads the part after them.
_GGML_HEAD = struct.Struct('<I11i')
_N_AUDIO_CTX = 2                        # its place in the unpacked header (0 is the magic)


class ContextWindowError(Exception):
    """Nothing says how long the window of this model is."""


def context_window_s(model_path, backend, catalogue_value=None) -> float:
    """
    The time window of a model in seconds.

    Args:
        model_path: the ggml file (whisper.cpp) or the model's folder (faster-whisper).
        backend (str): the value of ``model_options.local.backend``.
        catalogue_value (float | None): what the model catalogue says. It wins, and then no file
            is read: a model trained for a shorter window can still say the old one in its header.

    Raises:
        ContextWindowError: the file is missing, cut off or of another kind, or the engine is
            unknown and the catalogue says nothing.
    """
    if catalogue_value is not None:
        return _seconds(catalogue_value, 'the model catalogue')
    if not model_path:
        raise ContextWindowError('no model file')
    if backend == BACKEND_WHISPERCPP:
        return _from_ggml(model_path)
    if backend == BACKEND_CTRANSLATE2:
        return _from_preprocessor_config(model_path)
    raise ContextWindowError(f'no known window for the engine {backend!r}')


def _from_ggml(path):
    try:
        with open(path, 'rb') as f:
            head = f.read(_GGML_HEAD.size)
    except OSError as e:
        raise ContextWindowError(f'the model file cannot be read ({type(e).__name__})') from e
    if len(head) != _GGML_HEAD.size:
        raise ContextWindowError('the model file is cut off')
    values = _GGML_HEAD.unpack(head)
    if values[0] != GGML_FILE_MAGIC:
        raise ContextWindowError('not a ggml model file')
    return _seconds(values[_N_AUDIO_CTX] * AUDIO_CTX_S, 'the header of the model file')


def _from_preprocessor_config(folder):
    try:
        with open(os.path.join(folder, 'preprocessor_config.json'), encoding='utf-8') as f:
            config = json.load(f)
    except (OSError, ValueError) as e:      # ValueError: broken JSON or not UTF-8
        raise ContextWindowError(
            f'preprocessor_config.json cannot be read ({type(e).__name__})') from e
    if not isinstance(config, dict):
        raise ContextWindowError('preprocessor_config.json holds no settings')
    return _seconds(config.get('chunk_length'), 'preprocessor_config.json')


def _seconds(value, source):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ContextWindowError(f'{source} gives no usable window length')
    return float(value)
