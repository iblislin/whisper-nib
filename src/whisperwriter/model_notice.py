# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one-time notice that a newer round of the model is out (#78).

A user whose whisper.cpp model is a catalogue model of an OLDER round (r3.2, r4 or r6 once r7.1
is the newest, `models.ROUNDS`) is told once: 「有新的模型 whisper-turbo-zhtw r7.1［下載］［稍後］」 with a link
to the model card. This module decides WHO gets it and remembers that they did; the dialog is
update_ui.ask_new_model and the wiring main._offer_new_model.

- `pending(model_options)`: the ModelRound to offer, or None. Only for the local whisper.cpp
  engine with a model of an older round in use (the model in use is what
  `models.resolve_model` picks: the configured file, else the newest of the models folder);
  never for API mode, the CTranslate2 backend, a file the user named themselves, a user already
  on the newest round or on one that is offered beside it (`models.BESIDE`, #293), a user with no
  model at all, or one who already has the newest round's recommended file on this computer (they
  know it exists);
- once per round: `dismiss(round_key)` is called when the notice is SHOWN, so 「稍後」, 「下載」,
  Esc and closing the window all end it, and it never comes back for that round. A later round
  is a new notice. The state is a list of round keys under STATE_KEY in the per-user
  ui-state.json (`app_paths.ui_state_path`), next to the other remembered window choices:
  UI state, not a setting (no schema, not exported, no upgrade step). A file that cannot be read
  means "not dismissed"; a file that cannot be written is printed and ignored, so the notice
  may then come again rather than the app breaking.

Nothing here writes the configuration or switches the model: the user switches with 「使用」 in
the model list (ui/model_list.py).

Importing needs the standard library, app_paths and models.
"""
import json
import os

from whisperwriter import app_paths
from whisperwriter import models

STATE_KEY = 'model_notice_dismissed'


def load_state(environ=None, state_key=STATE_KEY):
    """The round keys already dismissed (a list of str); [] when there is no usable record: no
    file, unreadable, not a JSON object, or a value that is not a list. `state_key`: the list of
    another one-time notice (wayland_notice.py)."""
    try:
        with open(app_paths.ui_state_path(environ), encoding='utf-8') as f:
            value = json.load(f)[state_key]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def is_dismissed(round_key, state):
    return round_key in (state or ())


def dismiss(round_key, environ=None, state_key=STATE_KEY):
    """Record that the notice of `round_key` was shown, keeping the other keys of the file.
    Best effort: failing to write is printed, never raised."""
    path = app_paths.ui_state_path(environ)
    try:
        try:
            with open(path, encoding='utf-8') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        keys = state.get(state_key)
        keys = [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []
        if round_key not in keys:
            keys.append(round_key)
        state[state_key] = keys
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
    except OSError as e:
        print(f'model notice: could not remember that it was shown: {e}')


def recommended_asset(model_options=None, listing=None):
    """The catalogue entry the notice offers: the recommended file of the newest round for this
    computer (`models.recommended_asset`)."""
    return models.recommended_asset(model_options, listing)


def pending(model_options, state=None, environ=None, frozen=None, executable=None):
    """The ModelRound to tell the user about, or None (see the module docstring). `state` is
    the dismissed round keys (default: read from ui-state.json)."""
    rnd = newer_round(model_options, environ, frozen, executable)
    if rnd is None or is_dismissed(rnd.key, load_state(environ) if state is None else state):
        return None
    return rnd


def newer_round(model_options, environ=None, frozen=None, executable=None):
    """The newer ModelRound that is not on this computer, or None: `pending` without the
    once-per-round record. The 「模型」 tab's blue dot (#156) follows it on every start."""
    options = model_options if isinstance(model_options, dict) else {}
    if options.get('use_api'):
        return None
    local = options.get('local')
    if not isinstance(local, dict) or local.get('backend') != 'whispercpp':
        return None
    newest = models.NEWEST
    choice = models.resolve_model(models.configured_model_path(options), environ, frozen,
                                  executable)
    if choice.path is None:
        return None
    key = models.catalogue_key(choice.path, frozen, executable)
    in_use = next((a for a in models.MODEL_ASSETS if a.key == key), None)
    if in_use is None or models.is_newest(in_use) or models.is_beside(in_use):
        return None
    # the usual file or the one for this computer: somebody who has either knows of the round
    usual = next(a for a in models.assets_of(newest.key) if a.recommended)
    offered = {usual, recommended_asset(options)}
    if any(models.is_installed(models.RemoteModel(a, None, 0), environ) for a in offered):
        return None
    return newest
