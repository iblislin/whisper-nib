# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Said once to somebody whose configuration ran faster-whisper: the engine is whisper.cpp now (0.5.0
#272), and what is still missing for it, one step in a sentence.

The configuration knows it (`ConfigManager.replaced_engine`, from the file as it was before the
upgrade steps). The file keeps its old version until the next save, so that the notice was shown is
kept in ui-state.json, as for the new-model notice (model_notice.py). It is a balloon of the tray; on a
desktop that shows none it is a line on the 「狀態」 page, until it is closed there.
"""
import os

from whispernib import i18n
from whispernib import model_notice
from whispernib import models
from whispernib import shipped_files
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.utils import ConfigManager

STATE_KEY = 'engine_notice_shown'
WHAT = 'faster-whisper'
TEXT = QT_TRANSLATE_NOOP(
    'engine_notice', 'The recognition engine is now whisper.cpp. From 0.5.0 on, faster-whisper is no '
                     'longer available.')
MODEL_MISSING = QT_TRANSLATE_NOOP(
    'engine_notice', 'Download a model in the model settings.')
MODEL_NOW = QT_TRANSLATE_NOOP('engine_notice', 'The model in use now is {model}.')


def pending(environ=None):
    return (ConfigManager.replaced_engine()
            and WHAT not in model_notice.load_state(environ, STATE_KEY))


def dismiss(environ=None):
    model_notice.dismiss(WHAT, environ, STATE_KEY)


def text(model_options, environ=None):
    """The notice, with one sentence for each thing that keeps the engine from running, and the name of
    the model: it is not the one that the user had, and nobody chose it."""
    from whispernib import diagnostics
    parts = [translate('engine_notice', TEXT)]
    if 'server_path' in shipped_files.missing(model_options):
        parts.append(diagnostics.server_missing())
    model = models.resolve_model(models.configured_model_path(model_options), environ).path
    if model is None:
        parts.append(translate('engine_notice', MODEL_MISSING))
    else:
        parts.append(translate('engine_notice', MODEL_NOW).format(model=os.path.basename(model)))
    # no blank after a Chinese full stop, as in bopomofo_block.py
    return ('' if i18n.current_language() == 'zh_TW' else ' ').join(parts)
