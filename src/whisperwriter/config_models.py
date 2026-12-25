# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The configuration schema as pydantic v2 models: the single typed source of truth for the
loader (utils.ConfigManager), the settings window and the tests.

Design (docs/config-pydantic-test-list.md):
- every section is always stored; a mode (use_api, local.backend) only decides which settings
  apply, so switching modes never drops a value;
- applicability is data (`applies_when` in a field's json_schema_extra), evaluated by one
  shared function;
- unknown keys are kept (extra='allow'), so a config written by a newer release survives.
"""
import copy
import functools
import sys
import types
import typing
from typing import Annotated, Literal, Optional, Union

import annotated_types
from urllib.parse import urlsplit

from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator,
    model_validator,
)

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate


def ui(**meta):
    """Settings-window metadata for a field's json_schema_extra.

    The keys are the ones the rc.3 YAML schema documented (the window picks each widget by
    rule from them, never by the setting's name):
      options_from   choices computed at run time (whisper_languages, sound_devices)
      suggestions    suggested values, free text allowed -> editable dropdown
      rows           long / multi-line text -> textarea of that many lines
      list           a list of strings (a YAML list since schema version 4; a comma-separated
                     string is still accepted and split) -> list editor:
                     ordered | set | replacements (pair list) | hotkeys (recorded chords)
      hotkey         'windows': one hotkey recorded with the key capture (RegisterHotKey format)
      step, decimals, suffix   number input; the range itself is the field's ge / le
      slider         True: an int percentage judged by eye between hard bounds (the field's ge /
                     le) -> a Fomantic slider with a live read-out followed by `suffix`
                     (#10, the status window's opacity; ui-design.md names the one exception)
      unlimited      an int setting's stored value that means "no limit" (-1 or 0; 0.2.1 #67): the
                     ONLY way to declare one. The window shows an 「不限」 toggle at the right end
                     of the field's title row (on: the number is disabled, keeps its width and
                     reads `unlimited_text`, the value stored is this one) and the number itself
                     starts above it
      unlimited_text what the disabled number reads while unlimited is on (English source,
                     marked with QT_TRANSLATE_NOOP('config:<dotted path>', ...))
      auto_text      an Optional int setting whose empty value means "automatic": what the
                     empty number input reads, with {value} for the number automatic gives here
                     (English source, marked like unlimited_text)
      auto_from      the name of that number's source (ui.settings_window.AUTO_VALUES)
      path           'file' | 'directory' | 'model_dir': a path field (read-only display + native
                     picker). 'model_dir' is a folder that is only read, never created, and
                     must hold model.bin (a CTranslate2 model; app_paths.model_dir_problem)
      env            the environment variable that overrides this setting when set
      default_from   app_paths default the null value resolves to (recordings_dir | log_dir)
      unset_text     what a null path means when there is no default folder / file
      browse_start   where a path setting's 「瀏覽」 opens when its value does not say (0.2.1
                     #63; ui.settings_window.BROWSE_STARTS): 'models_dir' (models.models_dir(),
                     created first), 'install_models' (<install dir>/models, the bundled VAD) or
                     'install_whispercpp' (<install dir>/whisper.cpp, whisper-server)
      secret         password echo
      format         'url': validated as an http(s) URL; empty is valid
      placeholder    a text line edit's grey hint while it is empty, shown as it is (not
                     translated: an address). A stored value equal to it is shown empty
                     (#86: the stored OpenAI address of an older file), and the next Apply
                     stores null
      display_after  show this setting right after another of the same tab: "sub.key" within
                     its own category, or the full dotted path ("category.sub.key") of one that
                     belongs to another category
      row            a name: consecutive settings of one tab (and one section) with the same
                     `row` are shown side by side in one row, an equal column each, the label
                     above its control as everywhere; where the columns would be narrower than
                     the widest field's size hint they stack as they would without it. For
                     short numeric fields that belong together, at most two per row
                     (.claude/rules/ui-design.md)
      prefix_icon    a Phosphor icon name: the control gets a Fomantic `ui labeled input` label
                     before it that holds only this icon (the sound-device dropdown's
                     `microphone`); only a widget with a prefix slot takes it (SoundDeviceInput
                     today), any other raises when the window is built
      tab            the category (config key) of the settings-window tab this setting shows on
                     when that is not its own (rc.6 items 12, 13): display placement only, the
                     setting stays where it is in the configuration file and keeps its keys,
                     migrations and apply level; it comes after the tab's own settings (or
                     after its `display_after`), under its `section` header
      section        the settings window's `ui dividing header` this setting sits under: the
                     settings of one section are shown together (in the order they are
                     declared), the header once before the first of them. English source
                     text marked with QT_TRANSLATE_NOOP('config_models', ...)
      option_labels  {option: label}: what an option of a fixed-option setting reads as, where
                     its stored value is not a label (short enough to fit one button row);
                     English source marked with QT_TRANSLATE_NOOP('config:<dotted path>', ...)
      option_help    {option: sentence}: one line under the setting saying what the selected
                     option does, updated as the choice changes (same marking as option_labels);
                     of a `mode_switch`, the first line in the segment under its buttons
      option_when    {option: [when(...), ...]}: the option is offered only while its
                     conditions hold (#51: compute_type's options follow Device); otherwise it
                     is not offered and does not count, like another platform's option, but
                     the option selected stays in view. All conditions of one setting name ONE
                     controlling setting; the window picks the widget kind that holds for
                     every value of it (option_states) and updates the options live
      option_same_as {option: (when(...), other)}: while the condition holds, a stored
                     `option` runs as `other`, so the window selects `other` for it; the stored
                     value is returned unchanged until another option is chosen (#51: an old
                     int8 on CUDA is int8_float16, CUDA_COMPUTE_TYPES)
      action         'preview_sound' | 'preview_status_position' | 'preview_status_opacity' |
                     'download_server_skill' (#67, on the Base URL) |
                     'install_server_skill' | 'import_connection' (#112, on the Base URL): a
                     button beside the control that
                     does something (ui/setting_actions.py names the actions); it never changes
                     the value, except that 'import_connection' fills the control in (the form
                     only, nothing is saved). A list of names gives several buttons: the first
                     beside the control, the rest on a line of their own under it
      font_sample    True: the value names a font (misc.transcript_font's label / interface); a
                     line of sample text beside the control is drawn in that font and redrawn as
                     the choice changes (#93)
      typing_sample  True: the value is a typing speed in ms (misc.transcript_typing_ms); a live
                     preview beside the number input types a sample sentence at the value in the
                     input, before Apply (ui/typing_preview.py; maintainer request 2026-12-14)
      style_cards    True: the options are styles of the status window (misc.status_style): a card
                     with a moving picture for each, its option_labels and option_help on it
                     (#255, ui/style_cards.py)
      panel          'model_list' | 'ct2_model_list' | 'api_account' | 'preview_needs' (#235, a
                     message there only while the setting is on and cannot work,
                     ui/preview_needs.py) | 'style_parts' (#255, the way back to the style as it
                     was, ui/style_parts.py): a block of its own right after the setting's
                     field (not inside it: the field's hover highlight stays on the control),
                     shown and hidden with the field (ui/model_list.py names the panels; 0.2.1
                     #65: the catalogue models with
                     下載／取消／使用, whose 「使用」 fills this path setting like a browse
                     does -- nothing is stored before 套用; 'ct2_model_list' (#54) is the same
                     for the CT2 model FOLDER, ct2_models; 'api_account' (#48,
                     ui/api_account.py) is the sign-in / sign-out / where-is-the-key block under
                     the API key)
      token_budget  'end' | 'start': a text the model reads as a Whisper prompt; the window
                     shows a live token counter under it (ui/token_budget.py), and the value
                     says which end of a text over the cap the model keeps ('end': the last
                     223 tokens; 'start': the first 223). A mapping {backend: 'end' | 'start'}
                     where the backends differ (#73, the hotwords); in API mode the counter
                     then names no end, the server's engine decides
      openai_unsupported  True: api.openai.com does not receive this text (the counter says so
                     in API mode to that address)
      edited_in      'words' | 'rules': a list that a tab of the 「詞庫」 page edits, each change stored
                     at once (#224). The form has no widget for it, only its title and a button that
                     opens that tab; it is loaded, saved, exported and imported like any other
      in_window      False: kept only so older files load; the settings window omits it
      hidden         True: a real setting the settings window does not show (0.2.1 #59: the
                     user almost never changes it and seeing it confuses more than it helps,
                     whispercpp.server_path and vad_model_path, which the Diagnostics page
                     lists instead); it is loaded, saved, exported and imported
                     like any other (by its portability)
      mode_switch    True: the setting chooses a mode (0.2.1 #59). The window shows it as a
                     Fomantic `top attached` button group (a bool as two buttons, False then
                     True, named by `option_labels`) with a `bottom attached segment` under
                     it; the settings whose mode conditions (when(..., hide=True)) name this
                     setting are shown in that segment, only those of the selected mode
      applies_when   [when(...), ...]: the conditions under which the setting has an effect
                     (rc.3's enabled_when); see when() and applicability()
      portability    REQUIRED (tests/test_config_upgrade.py): what may travel with an exported
                     configuration (rc.7 item 1): `portable` (an ordinary preference), `machine`
                     (a folder, model path, device or input backend tied to this computer) or
                     `secret` (the API key: never exported, never logged)
      model_scoped   True: the best value depends on the model (0.2.1 #13, docs/model-settings-
                     design.md section 4): the setting may have a per-model value in the file's
                     `model_overrides`, and a model may recommend a value for it. Only a
                     portable setting whose apply level is live or reload_backend may be
                     model-scoped (tests/test_model_scoped.py)
      apply          REQUIRED (tests/test_apply_metadata.py): when a changed value takes effect,
                     one of APPLY_LEVELS --
                       live            read every time it is used: saving needs nothing more;
                       reload_backend  read when the transcription backend is built: saving
                                       rebuilds the backend in place;
                       restart         read once at start-up: the program has to restart.
                     The save handler acts on the strongest level among the changed settings
                     (strongest_apply); a restart setting is marked 「需要重新啟動」.
    Fixed options are not metadata: they are the field's Literal type.
    """
    return meta


# `ui(apply=...)`, weakest to strongest.
APPLY_LEVELS = ('live', 'reload_backend', 'restart')


# The version of the configuration file's shape (rc.7 item 1, docs/config-schema.md). 1 is what
# 0.2.0 wrote before the key existed; every version above it is one upgrade step in
# config_upgrade.STEPS (a test pins the two together). Raise it only together with a new step.
SCHEMA_VERSION = 7

# `ui(portability=...)`, on every setting (a test fails for one without it): what may travel
# with an exported configuration.
PORTABLE = 'portable'    # an ordinary preference: exported, and imported
MACHINE = 'machine'      # tied to this computer (folders, model paths, devices, input backend)
SECRET = 'secret'        # never exported, never logged (the API key)
PORTABILITY_CLASSES = (PORTABLE, MACHINE, SECRET)


# Recording and transcription always run at 16 kHz, the rate Whisper models take
# (rc.4: recording_options.sample_rate is no longer a setting; the key still loads).
SAMPLE_RATE = 16000


def when(setting, values, reason='', hide=False):
    """One applicability condition: the field applies only while `setting` is one of `values`.

    `reason` (English source text marked with QT_TRANSLATE_NOOP('config_models', ...); the
    settings window translates it) is shown in the tooltip of a greyed-out field. `hide` marks a
    condition that belongs to another mode (api vs local, the local backend): the field is not
    greyed out but placed in the attached segment of `setting`'s mode switch
    (`ui(mode_switch=True)`, 0.2.1 #59), shown only while one of `values` is selected; where
    `setting` is no mode switch the window hides it instead. A field lists its conditions as
    `applies_when=[...]`; all must hold.
    """
    condition = {'setting': setting, 'in': list(values), 'reason': reason}
    if hide:
        condition['hide'] = True
    return condition


def unless(setting, values, reason=''):
    """The other way round: the field applies while `setting` is none of `values`. For a number,
    whose good values cannot be listed (#247)."""
    return {'setting': setting, 'in': [], 'not_in': list(values), 'reason': reason}


def condition_holds(condition, value):
    """Whether a condition made by when() or unless() holds for its setting's `value`."""
    if 'not_in' in condition:
        return value not in condition['not_in']
    return value in condition['in']


# Language = auto-detect (None) keeps these enabled: the condition is unknowable in advance.
OPENCC_LANGUAGES = when(
    'model_options.common.language', ['zh', 'yue', None],
    QT_TRANSLATE_NOOP(
        'config_models',
        'OpenCC conversion only affects Chinese: it applies when Language is Chinese (zh), '
        'Cantonese (yue) or auto-detect.'))
HAN_LANGUAGES = when(
    'model_options.common.language', ['zh', 'yue', 'ja', None],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Only affects Han characters: it applies when Language is Chinese (zh), Cantonese '
        '(yue), Japanese (ja) or auto-detect.'))
# Modes (decision 2): every section stays stored, the mode only decides which ones apply.
API_MODE = when('model_options.use_api', [True],
                QT_TRANSLATE_NOOP('config_models', 'Only has an effect with the API (Use API on).'),
                hide=True)
LOCAL_MODE = when('model_options.use_api', [False],
                  QT_TRANSLATE_NOOP('config_models',
                                    'Only has an effect with the local model (Use API off).'),
                  hide=True)
WHISPERCPP_BACKEND = when('model_options.local.backend', ['whispercpp'],
                          QT_TRANSLATE_NOOP('config_models',
                                            'Only has an effect when Backend is whispercpp.'),
                          hide=True)
# 0.2.1 #59: a setting of the local model that BOTH backends use (VAD filter): it holds for
# every backend, and places the setting in the backend switch's segment, shown with either one.
EVERY_LOCAL_BACKEND = when('model_options.local.backend', ['ctranslate2', 'whispercpp'],
                           QT_TRANSLATE_NOOP('config_models',
                                             'Only has an effect with the local model.'),
                           hide=True)
# faster-whisper / CTranslate2 settings: the whisper.cpp backend ignores them.
CTRANSLATE2_BACKEND = when('model_options.local.backend', ['ctranslate2'],
                           QT_TRANSLATE_NOOP('config_models',
                                             'Only has an effect when Backend is ctranslate2.'),
                           hide=True)
# result_thread.py runs the voice activity detector only in these recording modes.
VAD_RECORDING_MODES = when(
    'recording_options.recording_mode', ['continuous', 'voice_activity_detection'],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Only has an effect in the recording modes that detect pauses: it applies when '
        'Recording mode is continuous or voice_activity_detection.'))
# #247: with nothing kept there is no file whose quality could be chosen.
RECORDINGS_KEPT = unless(
    'misc.save_recordings', [0],
    QT_TRANSLATE_NOOP(
        'config_models', 'Only has an effect when recordings are kept: Save recordings is 0 now.'))
# Only the continuous recorder hands one segment's text to the next transcription.
CONTINUOUS_MODE = when(
    'recording_options.recording_mode', ['continuous'],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Only has an effect in the continuous recording mode, where one segment follows the '
        'other.'))
# input_simulation.py passes the key-press interval only to the methods that type.
TYPING_INPUT_METHODS = when(
    'post_processing.input_method', ['pynput', 'ydotool', 'dotool'],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Only has an effect when the text is typed key by key: with Input method clipboard '
        'the text is pasted in one go.'))
# whispercpp_backend.py: VAD runs only when a VAD model is set AND local.vad_filter is on.
VAD_FILTER_ON = when('model_options.local.vad_filter', [True],
                     QT_TRANSLATE_NOOP('config_models',
                                       'Only has an effect while VAD filter (Local) is on.'))
# rc.8 item 4: where the status window sits only matters while the window is shown.
STATUS_WINDOW_ON = when('misc.status_indicator', [True],
                        QT_TRANSLATE_NOOP('config_models',
                                          'Only has an effect while Show status window is on.'))
# #255: the styles of the status window. The playful texts belong to the bar, the ripples to the
# round styles; the parts are shown only while the user combines them, the playful texts only under
# the bar (hidden with a round style, which has no text to be playful: the maintainer, 2026-12-23).
BAR_STYLE = when('misc.status_style', ['bar'],
                 QT_TRANSLATE_NOOP('config_models',
                                   'Only has an effect with the Bar style: the round styles show no '
                                   'text while transcribing.'),
                 hide=True)
ROUND_STYLE = when('misc.status_style', ['ring', 'round', 'wavy'],
                   QT_TRANSLATE_NOOP('config_models',
                                     'The bar has no ripples: choose one of the round styles first.'))
STYLE_CUSTOM = when('misc.status_style_custom', [True],
                    QT_TRANSLATE_NOOP('config_models',
                                      'Only has an effect while Advanced: combine the parts yourself '
                                      'is on.'),
                    hide=True)
RIPPLES_ON = when('misc.status_ripples', [True],
                  QT_TRANSLATE_NOOP('config_models', 'Only has an effect while Ripples is on.'))
# #208: the model precision of the live preview says nothing while the preview is off; hidden then.
PREVIEW_ON = when('misc.whisper_stream_preview', [True],
                  QT_TRANSLATE_NOOP('config_models',
                                    'Only has an effect while Live Whisper preview is on.'),
                  hide=True)
# faster-whisper loads Model path when it is set and only otherwise downloads the size in Model;
# an empty string counts as unset, like None.
MODEL_PATH_UNSET = when(
    'model_options.local.model_path', [None, ''],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Not used while Model path is set: the model in Model path is loaded instead.'))
USES_GPU = when(
    'model_options.whispercpp.device', ['gpu'],
    QT_TRANSLATE_NOOP('config_models',
                      'Flash attention only has an effect on the GPU: set Device to GPU first.'))
# faster-whisper's compute types follow its Device (#51, `option_when`): offered on a device
# that can be CUDA (auto, cuda), or on the processor. NOT_OFFERED lists no value: a type that
# is accepted in the file but never offered.
CAN_BE_CUDA = when('model_options.local.device', ['auto', 'cuda'])
ON_CPU = when('model_options.local.device', ['cpu'])
NOT_OFFERED = when('model_options.local.device', [])
# On CUDA, a stored compute type that runs as another (#51, maintainer 2026-12-10): plain int8
# is int8_float16 there. The one home of the mapping: the loader
# (transcription.effective_compute_type) and the settings window (`option_same_as`) read it.
CUDA_COMPUTE_TYPES = {'int8': 'int8_float16'}


# input_simulation.py holds the paste keys only for the clipboard method (#184).
CLIPBOARD_INPUT_METHOD = when(
    'post_processing.input_method', ['clipboard'],
    QT_TRANSLATE_NOOP(
        'config_models',
        'Only has an effect when the text is pasted: with any other Input method the keys of '
        'the paste shortcut are not sent.'))


# Titles of the settings window's `ui dividing header` sections (`section` metadata).
TEXT_ADJUSTMENTS = QT_TRANSLATE_NOOP('config_models', 'Text adjustments')
OPENCC_SECTION = QT_TRANSLATE_NOOP('config_models', 'OpenCC conversion')
KEEPING_RECORDINGS = QT_TRANSLATE_NOOP('config_models', 'Keeping recordings')    # rc.6 item 12
FEEDBACK = QT_TRANSLATE_NOOP('config_models', 'Feedback')                          # rc.6 item 13
# #159, #184: the end of the Misc page (ui/run_as_admin_block.py follows its settings)
COMPATIBILITY = QT_TRANSLATE_NOOP('config_models', 'Compatibility')
# The local model's two backend segments (ctranslate2, whispercpp) use these four sections in
# this order (#53, maintainer 2026-12-10): the same function sits at the same position in both,
# and a setting one backend lacks is skipped. The order of first appearance in the models below
# is the order shown (tests/test_settings_local_sections.py pins it).
LOCAL_MODEL = QT_TRANSLATE_NOOP('config_models', 'Model')
LOCAL_RUN = QT_TRANSLATE_NOOP('config_models', 'Run')
LOCAL_DECODING = QT_TRANSLATE_NOOP('config_models', 'Decoding')
LOCAL_ADVANCED = QT_TRANSLATE_NOOP('config_models', 'Advanced')
LOCAL_SECTIONS = (LOCAL_MODEL, LOCAL_RUN, LOCAL_DECODING, LOCAL_ADVANCED)

# The settings window's tab titles where a tab is not named after its category (the title the
# window makes from the key is 'Correction popup' for `correction_popup`); English source text
# marked for lupdate in the context 'config:tabs'. rc.6 item 12 named the tab 'Correction and
# recordings' because it also holds the recordings' settings; rc.8 item 5 shortened it to
# 'Correction' again (the settings stay where rc.6 put them).
TAB_TITLES = {
    'correction_popup': QT_TRANSLATE_NOOP('config:tabs', 'Correction'),
}


def url_error(text):
    """Why `text` is not an http(s) URL (in the interface language), or None. Shared with the
    settings window. Empty (None or '') is valid: the setting's default says what it means."""
    if not text:
        return None
    text = text.strip()
    if not text:
        return translate('config_models', 'Enter an address, e.g. https://api.openai.com/v1')
    parts = urlsplit(text)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        return translate('config_models',
                         'The address must start with http:// or https://, '
                         'e.g. https://api.openai.com/v1')
    return None


def option_error(value):
    """The message for a stored value that is not one of a setting's options."""
    return translate('config_models',
                     'Not an available option: {value}; choose one from the list').format(
                         value=value)


def no_hotkey_error():
    return translate('config_models', 'At least one hotkey is needed; press "Record"')


def list_separator():
    """', ' joining a list inside a message (「、」 in Chinese)."""
    return translate('config_models', ', ', 'list separator')


def replacements_error(spec):
    """Why a replacements spec has items the DSL ignores (interface language), or None.

    The check is the DSL's own parser (transcription.parse_replacement_rules, see
    docs/replacements-dsl.md), never a second grammar. Imported lazily: transcription pulls in
    numpy, soundfile and the OpenAI client. `spec` is the list of rules (one item each, a comma
    inside an item is part of the rule); a legacy comma-separated string is split first. An
    empty item carries nothing and is not a problem, as in the settings window's list editor.
    """
    if not spec:
        return None
    from whisperwriter import transcription
    _rules, problems = transcription.parse_replacement_rules(spec)
    for item, reason in problems:
        if not item:
            continue
        if reason == transcription.REPLACEMENT_LOOSE_NON_ASCII:
            return translate('config_models',
                             '"{item}": loose matching only works for Latin letters and '
                             'digits').format(item=item)
        return translate('config_models',
                         '"{item}": wrong format; each rule is "wrong => right"').format(item=item)
    return None


def comma_items(text):
    """'a, b,,c' -> ['a', 'b', 'c']: the items of a comma-separated list setting (the legacy
    stored form, and the exchange format of the iOS app)."""
    return [part.strip() for part in (text or '').split(',') if part.strip()]


def list_items(value):
    """The items of a list setting, whatever form it is in: a list (rc.8: the stored form) gives
    its non-blank strings, trimmed; a legacy comma-separated string is split with
    `comma_items`; None or anything else is the empty list."""
    if isinstance(value, str):
        return comma_items(value)
    if isinstance(value, (list, tuple)):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def items_text(value, separator=', '):
    """The items of a list setting as one string ('a, b'): what the engines take as hotwords and
    what the iOS settings file carries."""
    return separator.join(list_items(value))


def _legacy_list(value):
    """BeforeValidator of a list setting: None is the empty list and a legacy comma-separated
    string is split into its items; a list goes on to the type check as it is."""
    if value is None:
        return []
    if isinstance(value, str):
        return comma_items(value)
    return value


# A list setting: a list of strings (the saved file always holds one); a model still accepts the
# old comma-separated string and null, so a hand-edited old-style value keeps working.
StringList = Annotated[list[str], BeforeValidator(_legacy_list)]


def activation_keys_error(spec):
    """Why an activation_key value is invalid (interface language), or None.

    Names are checked by the key listener's own parser (key_listener.parse_key_names, via
    key_capture), so every name it produces is accepted. Imported lazily: key_listener
    imports utils.
    """
    from whisperwriter.key_capture import unknown_key_names
    chords = list_items(spec)
    if not chords:
        return no_hotkey_error()
    seen = set()
    for chord in chords:
        unknown = unknown_key_names(chord)
        if unknown:
            return translate('config_models', 'Unknown keys: {keys}').format(
                keys=list_separator().join(u.lower() for u in unknown))
        keys = chord_keys(chord)   # the same chord in any key order
        if keys in seen:
            return translate('config_models', 'This key combination is repeated: {chord}').format(
                chord=chord)
        seen.add(keys)
    return None


def win_hotkey_error(spec):
    """Why a Windows RegisterHotKey spec ('win+q') is invalid (interface language), or None."""
    from whisperwriter.win_hotkey import parse_hotkey    # lazily: it imports PySide6
    if not spec:
        return translate('config_models', 'Press "Record" to set a hotkey')
    try:
        parse_hotkey(spec)
    except ValueError:
        return translate('config_models',
                         'Needs at least one of Ctrl / Alt / Shift / Win plus a letter, a digit '
                         'or F1-F24 (e.g. Win+Q)')
    return None


def language_error(code):
    """Why `code` is not a language Whisper knows (None = auto-detect), or None."""
    from whisperwriter.whisper_languages import language_options
    if code in {value for value, _label in language_options()}:
        return None
    return option_error(code)


# UI metadata (key, value) -> the value check it stands for: a rule driven by the metadata,
# never by a setting's name, so the loader and the settings window apply the same function.
VALUE_CHECKS = {
    ('format', 'url'): url_error,
    ('list', 'replacements'): replacements_error,
    ('list', 'hotkeys'): activation_keys_error,
    ('hotkey', 'windows'): win_hotkey_error,
    ('options_from', 'whisper_languages'): language_error,
}
FORMAT_CHECKS = {'url': url_error}   # the `format` subset, for the settings window


def value_check(meta):
    """The value check a field's UI metadata calls for, or None."""
    for (key, value), check in VALUE_CHECKS.items():
        if meta.get(key) == value:
            return check
    return None


class Section(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True, validate_default=True)

    # Conditions that hold for every setting of the section (see when()); a field's own
    # `applies_when` adds to them.
    applies_when: typing.ClassVar[list] = []

    @model_validator(mode='after')
    def _value_checks(self):
        for name, info in type(self).model_fields.items():
            check = value_check(info.json_schema_extra or {})
            message = check(getattr(self, name)) if check else None
            if message:
                raise ValueError(message)
        return self


def _ui_type(annotation):
    """The rc.3 schema's `type` for an annotation: bool / int / float, a list of strings 'list'
    (rc.8), anything else 'str'."""
    if typing.get_origin(annotation) is list:
        return 'list'
    args = [a for a in typing.get_args(annotation) if a is not type(None)]
    if typing.get_origin(annotation) in (Union, types.UnionType):
        if str in args or len(args) != 1:
            return 'str'
        return _ui_type(args[0])
    return {bool: 'bool', int: 'int', float: 'float'}.get(annotation, 'str')


def _options(annotation):
    """The Literal choices of an annotation (Optional[...] unwrapped), or None."""
    if typing.get_origin(annotation) is Literal:
        return list(typing.get_args(annotation))
    for arg in typing.get_args(annotation):
        if typing.get_origin(arg) is Literal:
            return list(typing.get_args(arg))
    return None


def field_entry(info):
    """One setting as an rc.3-schema entry: value, type, range, options and UI metadata."""
    entry = {'value': copy.deepcopy(info.default), 'type': _ui_type(info.annotation)}
    if info.title:
        entry['title'] = info.title
    if info.description:
        entry['description'] = info.description
    for constraint in info.metadata:
        if isinstance(constraint, annotated_types.Ge):
            entry['min'] = constraint.ge
        elif isinstance(constraint, annotated_types.Le):
            entry['max'] = constraint.le
    options = _options(info.annotation)
    if options is not None:
        entry['options'] = options
    entry.update(info.json_schema_extra or {})
    return entry


def _section_schema(model):
    out = {}
    for name, info in model.model_fields.items():
        if isinstance(info.annotation, type) and issubclass(info.annotation, Section):
            out[name] = _section_schema(info.annotation)
        else:
            out[name] = field_entry(info)
    return out


def ui_schema():
    """The whole schema in the shape of the rc.3 config_schema.yaml: {category: {...}}."""
    return _section_schema(Config)


def section_of(keys):
    """(section model, field name) for a setting's key path, or (None, None) if unknown."""
    model = Config
    for key in keys[:-1]:
        info = model.model_fields.get(key)
        if info is None or not (isinstance(info.annotation, type)
                                and issubclass(info.annotation, Section)):
            return None, None
        model = info.annotation
    if keys[-1] not in model.model_fields:
        return None, None
    return model, keys[-1]


def field_error(keys, value):
    """Why `value` is not valid for the setting at `keys` (an English message), or None.

    Unknown keys are not the models' business (they are kept as they are): always None.
    """
    model, name = section_of(tuple(keys))
    if model is None:
        return None
    try:
        model.model_validate({name: value})
    except ValidationError as e:
        # A ValueError raised by our own checks: its message alone, without pydantic's
        # "Value error, " prefix (it is shown to the user as it is).
        return '; '.join(str(err['ctx']['error']) if err['type'] == 'value_error' else err['msg']
                         for err in e.errors())
    return None


def setting_paths(model=None, trail=()):
    """The key path of every setting the models define, in schema order."""
    model = model or Config
    for name, info in model.model_fields.items():
        if isinstance(info.annotation, type) and issubclass(info.annotation, Section):
            yield from setting_paths(info.annotation, trail + (name,))
        else:
            yield trail + (name,)


def migrate_stored(config):
    """Bring a stored (file or profile) config dict to this program's schema, in place, taking
    the default of every question a step asks (rc.7 item 1: the steps are in config_upgrade).

    What used to be implicit here is now the first two steps of the chain: rc.5 merged
    misc.hide_status_window and misc.recording_indicator into misc.status_indicator; rc.6 item 6
    turned model_options.whispercpp.use_gpu into `device`. A dict without `schema_version` is
    version 1, so both run; they are harmless on a file already in the newer shape."""
    from whisperwriter import config_upgrade
    config_upgrade.upgrade(config)
    return config


def list_setting_paths():
    """The key path of every list setting (a list of strings: `ui(list=...)`), in schema order."""
    return [keys for keys in setting_paths() if field_meta_of(Config, keys).get('list')]


def normalise_lists(config):
    """Make every list setting present in a stored config dict a plain list of items, in place:
    a legacy comma-separated string is split, null becomes the empty list. What is saved to the
    file, and what the program reads, always has this form."""
    for keys in list_setting_paths():
        node = lookup(config, keys[:-1])
        if isinstance(node, dict) and keys[-1] in node:
            node[keys[-1]] = list_items(node[keys[-1]])
    return config


def settings_without_portability(model=None):
    """The key path of every setting whose `ui(portability=...)` is missing or not one of
    PORTABILITY_CLASSES (a test requires none)."""
    model = model or Config
    return [keys for keys in setting_paths(model)
            if field_meta_of(model, keys).get('portability') not in PORTABILITY_CLASSES]


def field_meta_of(model, keys):
    """The `ui(...)` metadata of the field at `keys` of `model`."""
    for key in keys[:-1]:
        model = model.model_fields[key].annotation
    return model.model_fields[keys[-1]].json_schema_extra or {}


def lookup(config, keys, default=None):
    """config[k1][k2]... for a plain nested dict, or `default` where a key is missing."""
    node = config
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


class Applicability(typing.NamedTuple):
    applies: bool    # the setting has an effect in this configuration
    hidden: bool     # it belongs to another mode: the settings window hides it
    reason: str      # English source text, for the tooltip of a greyed-out setting ('' when
                     # it applies); the settings window translates it (context config_models)


def conditions_of(keys):
    """The `applies_when` conditions of the setting at `keys` ([] when it always applies)."""
    model, name = section_of(tuple(keys))
    if model is None:
        return []
    conditions = []
    section = Config
    for key in keys[:-1]:               # the enclosing sections' conditions first
        section = section.model_fields[key].annotation
        conditions += section.applies_when
    return conditions + list(
        (model.model_fields[name].json_schema_extra or {}).get('applies_when', []))


# -- the environment: platform and capabilities ---------------------------------------------------
# A setting (or one option of it) may only exist on some platforms (`platforms`, compared with
# sys.platform) or need something this installation may lack (`requires`, capability names).
# Another platform's setting is HIDDEN; an unmet requirement GREYS it, with the reason.

PLATFORMS = {'linux': 'Linux', 'win32': 'Windows', 'darwin': 'macOS'}
CAPABILITIES = {
    # name: the reason shown while the capability is missing (English source, translated by
    # the settings window)
    'updater': QT_TRANSLATE_NOOP(
        'config_models',
        'Only a version installed with the Windows installer (MSI), and the AppImage, can '
        'update themselves.'),
    'ctranslate2': QT_TRANSLATE_NOOP(
        'config_models',
        'This version has no faster-whisper (CTranslate2); use whispercpp instead.'),
    'ydotool': QT_TRANSLATE_NOOP(
        'config_models',
        'The ydotool program was not found (install it first and make sure it is on PATH).'),
    'dotool': QT_TRANSLATE_NOOP(
        'config_models',
        'The dotool program was not found (install it first and make sure it is on PATH).'),
    'streaming_partials': QT_TRANSLATE_NOOP(
        'config_models',
        'Needs sherpa-onnx and a streaming model in the models folder.'),
    'app_capture': QT_TRANSLATE_NOOP(
        'config_models', "This computer cannot record a window's sound."),
}
# A missing capability normally greys its setting with the reason; these HIDE it instead
# (#66 M0: the streaming partials are an experiment that most installations cannot run). The live
# Whisper preview is neither hidden nor greyed (#235): it says what it needs (ui/preview_needs.py).
# #376: without a capture the 逐字稿 page has no block to record with, and no setting for it either.
HIDDEN_WITHOUT = frozenset({'streaming_partials', 'app_capture'})
# The same on one platform only: on Linux nothing but the AppImage updates itself, and a program
# run from source does not show the Updates settings (#314). On Windows they stay, greyed.
HIDDEN_WITHOUT_ON = {'linux': frozenset({'updater'})}


class Environment(typing.NamedTuple):
    platform: str                          # sys.platform: 'linux', 'win32', 'darwin'
    capabilities: frozenset = frozenset()  # names from CAPABILITIES that are present


def detect_capabilities():
    """The CAPABILITIES present in this process (cheap checks only: no import, no subprocess)."""
    import importlib.util
    import shutil
    from whisperwriter import app_paths
    found = set()
    if app_paths.is_frozen():
        from whisperwriter import updater
        if updater.can_update():
            found.add('updater')
    if importlib.util.find_spec('ctranslate2') is not None:
        found.add('ctranslate2')
    for tool in ('ydotool', 'dotool'):
        if shutil.which(tool):
            found.add(tool)
    from whisperwriter import app_capture, streaming_partials
    if streaming_partials.available():      # find_spec and a few stat calls, no import
        found.add('streaming_partials')
    if app_capture.available():
        found.add('app_capture')
    return frozenset(found)


@functools.lru_cache(maxsize=1)
def current_environment():
    """This process's Environment, detected once."""
    return Environment(sys.platform, detect_capabilities())


def platform_reason(platforms):
    names = list_separator().join(PLATFORMS.get(p, p) for p in platforms)
    return translate('config_models', 'Only has an effect on {platforms}.').format(platforms=names)


def _environment_verdict(meta_platforms, meta_requires, environment):
    """Applicability from platform / capability rules alone, or None when they hold."""
    if meta_platforms and environment.platform not in meta_platforms:
        return Applicability(False, True, platform_reason(meta_platforms))
    missing = [c for c in (meta_requires or []) if c not in environment.capabilities]
    if missing:
        hidden = HIDDEN_WITHOUT | HIDDEN_WITHOUT_ON.get(environment.platform, frozenset())
        return Applicability(False, missing[0] in hidden,
                             CAPABILITIES.get(missing[0], missing[0]))
    return None


def field_meta(keys):
    model, name = section_of(tuple(keys))
    if model is None:
        return {}
    return model.model_fields[name].json_schema_extra or {}


def model_scoped_paths():
    """The key path of every setting marked `ui(model_scoped=True)`, in schema order (#13)."""
    return [keys for keys in setting_paths() if field_meta_of(Config, keys).get('model_scoped')]


def is_model_scoped(path):
    """Whether the setting at `path` (dotted, or a tuple of keys) is model-scoped."""
    keys = tuple(path.split('.')) if isinstance(path, str) else tuple(path)
    return bool(field_meta(keys).get('model_scoped'))


def apply_level(keys):
    """When a change of the setting at `keys` takes effect (one of APPLY_LEVELS); None for a
    key the models do not know (kept as it is, it needs nothing)."""
    return field_meta(keys).get('apply')


def strongest_apply(paths):
    """The strongest apply level among the settings at these dotted paths, or None when none
    needs anything (an empty list, or keys the models do not know)."""
    levels = [apply_level(path.split('.')) for path in paths]
    known = [level for level in levels if level in APPLY_LEVELS]
    return max(known, key=APPLY_LEVELS.index) if known else None


def has_rules(keys):
    """True when applicability() can say anything but 'applies' for this setting."""
    meta = field_meta(keys)
    return bool(conditions_of(keys) or meta.get('platforms') or meta.get('requires'))


def option_availability(keys, environment=None, values=None):
    """{option: Applicability} for a setting's fixed options under `environment`: an option of
    another platform is hidden, one whose requirement is missing is greyed with the reason.

    With `values` (as applicability() takes them), an option whose `option_when` conditions
    fail is hidden as well; without, those conditions are not looked at."""
    environment = environment or current_environment()
    model, name = section_of(tuple(keys))
    if model is None:
        return {}
    info = model.model_fields[name]
    meta = info.json_schema_extra or {}
    get = _getter(values) if values is not None else None
    out = {}
    for option in _options(info.annotation) or []:
        verdict = _environment_verdict(meta.get('option_platforms', {}).get(option),
                                       meta.get('option_requires', {}).get(option), environment)
        if verdict is None and get is not None:
            failing = [c for c in meta.get('option_when', {}).get(option, [])
                       if not condition_holds(c, get(c['setting']))]
            if failing:
                verdict = Applicability(False, True, failing[0]['reason'])
        out[option] = verdict or Applicability(True, False, '')
    return out


def _getter(values):
    return values if callable(values) else (lambda path: lookup(values, path.split('.')))


def option_controller(keys):
    """The dotted path of the one setting a field's `option_when` conditions name, or None."""
    paths = {c['setting'] for conditions in field_meta(tuple(keys)).get('option_when', {}).values()
             for c in conditions}
    paths |= {condition['setting']
              for condition, _other in field_meta(tuple(keys)).get('option_same_as', {}).values()}
    if len(paths) > 1:
        raise ValueError(f'{".".join(keys)}: option_when names more than one setting: {paths}')
    return next(iter(paths), None)


def option_states(keys, environment=None):
    """[offered options] for each value the controlling setting of `option_when` can take (one
    list, the environment's, for a setting without it). The settings window picks one widget
    kind that holds in every state, so the kind never changes while the window is open."""
    controller = option_controller(keys)
    if controller is None:
        availability = option_availability(keys, environment)
        return [[o for o, verdict in availability.items() if not verdict.hidden]]
    controller_options = _options(section_of(tuple(controller.split('.')))[0]
                                  .model_fields[controller.split('.')[-1]].annotation) or []
    states = []
    for value in controller_options:
        availability = option_availability(keys, environment,
                                           lambda path, value=value: value
                                           if path == controller else None)
        states.append([o for o, verdict in availability.items() if not verdict.hidden])
    return states


def option_shown_as(keys, option, values):
    """The option the settings window selects for a stored `option`: another one while its
    `option_same_as` condition holds (an old int8 on CUDA is int8_float16), else itself."""
    same_as = field_meta(tuple(keys)).get('option_same_as', {}).get(option)
    if same_as is None:
        return option
    condition, other = same_as
    return other if condition_holds(condition, _getter(values)(condition['setting'])) else option


def applicability(keys, values, environment=None):
    """Whether the setting at `keys` has an effect, given the other settings' values and the
    environment (default: this process's).

    The one function both the loader and the settings window use. `values` is a plain nested
    config dict, or a callable dotted-path -> value (the window passes its widgets' values).
    """
    meta = field_meta(keys)
    verdict = _environment_verdict(meta.get('platforms'), meta.get('requires'),
                                   environment or current_environment())
    if verdict is not None:
        return verdict
    get = values if callable(values) else (lambda path: lookup(values, path.split('.')))
    failing = [c for c in conditions_of(keys) if not condition_holds(c, get(c['setting']))]
    if not failing:
        return Applicability(True, False, '')
    hidden = any(c.get('hide') for c in failing)
    reason = next((c['reason'] for c in failing if not c.get('hide')), failing[0]['reason'])
    return Applicability(False, hidden, reason)


_WIN_TO_LISTENER = {'win': 'meta', 'super': 'meta', 'windows': 'meta', 'cmd': 'meta',
                    'control': 'ctrl', '0': 'zero', '1': 'one', '2': 'two', '3': 'three',
                    '4': 'four', '5': 'five', '6': 'six', '7': 'seven', '8': 'eight',
                    '9': 'nine'}


def chord_keys(chord):
    """An activation-key chord as a comparable key set (key_listener's own parse)."""
    from whisperwriter.key_listener import parse_key_names
    return frozenset(parse_key_names(chord)[0])


def win_hotkey_keys(spec):
    """A valid correction_popup.hotkey ('win+q') as the key set of the same activation-key
    chord ('meta+q'), so the two formats can be compared; None when it is not valid."""
    if win_hotkey_error(spec):
        return None
    names = [_WIN_TO_LISTENER.get(p.strip().lower(), p.strip().lower()) for p in spec.split('+')]
    return chord_keys('+'.join(names))


ACTIVATION_KEY = ('recording_options', 'activation_key')
POPUP_HOTKEY = ('correction_popup', 'hotkey')
MIN_DURATION = ('recording_options', 'min_duration')
MAX_DURATION = ('recording_options', 'max_duration')


def _duration_conflict(config):
    """0.2.1 #60: a set maximum (0 = no limit) must be longer than the minimum; {} when fine
    or when either value is invalid on its own (that is reported by itself)."""
    low, high = lookup(config, MIN_DURATION), lookup(config, MAX_DURATION)
    if low is None or high is None or field_error(MIN_DURATION, low) \
            or field_error(MAX_DURATION, high):
        return {}
    if high == 0 or high > low:
        return {}
    return {
        '.'.join(MAX_DURATION): translate(
            'config_models', 'Must be over {low} ms').format(low=low),
        '.'.join(MIN_DURATION): translate(
            'config_models', 'Must be under {high} ms').format(high=high)}


def conflicts(config):
    """[{dotted path: message}]: settings that are valid one by one but clash together.

    Each conflict names every setting involved, so it is reported on each of them.
    """
    out = []
    durations = _duration_conflict(config)
    if durations:
        out.append(durations)
    activation = lookup(config, ACTIVATION_KEY)
    popup = lookup(config, POPUP_HOTKEY)
    if field_error(ACTIVATION_KEY, activation) or field_error(POPUP_HOTKEY, popup):
        return out
    popup_keys = win_hotkey_keys(popup)
    for chord in list_items(activation):
        if chord_keys(chord) == popup_keys:
            out.append({
                '.'.join(ACTIVATION_KEY): translate(
                    'config_models',
                    'Same as the correction popup hotkey ({popup}): {chord}').format(
                        popup=popup, chord=chord),
                '.'.join(POPUP_HOTKEY): translate(
                    'config_models', 'Same as the recording hotkey: {chord}').format(chord=chord)})
            break
    return out


def findings(config, environment=None):
    """[(dotted path, message, applies)] for every setting of a config dict the models reject.

    `applies` is the setting's applicability in that config and environment: a finding in a
    setting that has no effect is a warning, not an error (decision 2: errors in an inactive
    section never block, and disabling never clears a value).
    """
    out = []
    missing = object()
    for keys in setting_paths():
        value = lookup(config, keys, missing)
        if value is missing:
            continue
        error = field_error(keys, value)
        if error:
            out.append(('.'.join(keys), error, applicability(keys, config, environment).applies))
    for conflict in conflicts(config):
        applies = all(applicability(p.split('.'), config, environment).applies for p in conflict)
        out += [(path, message, applies) for path, message in conflict.items()]
    return out


def problems(config, environment=None):
    """[(dotted path, message)]: the errors, i.e. rejected values of applicable settings."""
    return [(path, message) for path, message, applies in findings(config, environment) if applies]


def warnings(config, environment=None):
    """[(dotted path, message)]: rejected values of settings that do not apply."""
    return [(path, message) for path, message, applies in findings(config, environment)
            if not applies]


class Common(Section):
    language: Optional[str] = Field(
        None, title='Language',
        json_schema_extra=ui(apply='live', portability=PORTABLE, options_from='whisper_languages'),
        description=(
            'What the speech is in, as Whisper names languages (the ISO-639-1 code is stored). '
            'Auto-detect leaves the choice to Whisper for every recording.\n\n'
            'Without a graphics card, choose the language you speak: Auto-detect computes the '
            'sound a second time, so a short recording takes nearly twice as long.\n\n'
            'There is no separate Traditional Chinese entry: choose 中文（zh）; the zh-TW model '
            'and the OpenCC conversion on the Post processing tab then produce Traditional '
            'characters.'))
    temperature: float = Field(
        0.0, ge=0.0, le=1.0, title='Temperature',
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True, step=0.1,
                             decimals=1),
        description=(
            'Sampling temperature of the decoder. 0 always picks the most likely text; higher '
            'values allow less likely wording. The local model starts here and only raises it '
            'for a segment it could not decode cleanly.'))
    initial_prompt: Optional[str] = Field(
        None, title='Initial prompt',
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True, rows=4,
                             token_budget='end'),
        description=(
            'Text placed in front of every recording as if it had just been said, to steer '
            'spelling, punctuation and style. OpenAI explains how the model uses it: '
            'https://platform.openai.com/docs/guides/speech-to-text/prompting'))
    hotwords: StringList = Field(
        [], title='Hotwords',
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True, list='ordered',
                             token_budget={'ctranslate2': 'start', 'whispercpp': 'end'},
                             openai_unsupported=True, edited_in='words'),
        description=(
            'Words the model tends to mis-hear, given to it again for every 30-second window. '
            'Unlike the initial prompt, this list is never pushed out by text already '
            'transcribed.\n\n'
            'If the list is longer than the prompt can hold, which words are kept depends on '
            'the backend:\n'
            '• ctranslate2: the words at the start are kept, so put the important ones first.\n'
            '• whispercpp: the words at the end are kept, so put the important ones last.\n\n'
            'The local model always uses them; in API mode they are sent to any server except '
            'api.openai.com, whose API has no such field and does not receive them.'))


class Api(Section):
    applies_when = [API_MODE]
    # Optional: the settings window stores an emptied editable dropdown as null.
    model: Optional[str] = Field(
        'whisper-1', title='Model', json_schema_extra=ui(apply='live', portability=PORTABLE,
            suggestions=['whisper-1', 'gpt-4o-transcribe', 'gpt-4o-mini-transcribe']),
        description=(
            "The model name sent with each request. Pick one of OpenAI's names, or type the "
            'name your own server expects.'))
    base_url: Optional[str] = Field(
        None, title='Base URL',
        # empty (null) means OpenAI's own address; the window shows it as the placeholder (#86)
        json_schema_extra=ui(apply='live', portability=MACHINE, format='url',
                             placeholder='https://api.openai.com/v1',
                             action=['download_server_skill', 'install_server_skill',
                                     'import_connection']),
        description=(
            "Address of an OpenAI-compatible transcription API. Keep OpenAI's address, or "
            'point it at a server of your own (for example on your network).'))
    api_key: Optional[str] = Field(
        None, title='API key',
        # #48: the account block (sign in / out, where the key is stored) right under the field
        json_schema_extra=ui(apply='live', portability=SECRET, secret=True, panel='api_account'),
        description=(
            "The key the API asks for. It is kept in the system's credential store (Windows "
            'Credential Manager or the Secret Service), never in the configuration file and never '
            'shown again once saved. A server of your own without authentication needs none: leave '
            'it empty.'))


class Local(Section):
    applies_when = [LOCAL_MODE]
    model: Literal['base', 'base.en', 'tiny', 'tiny.en', 'small', 'small.en', 'medium',
                   'medium.en', 'large', 'large-v1', 'large-v2', 'large-v3', 'large-v3-turbo',
                   'turbo'] = Field(
        'base', title='Model',
        # #54: no dropdown any more -- the model list under Model path replaces it. Still read
        # (an older file names its size here, and the list marks that row in use) and saved.
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, in_window=False,
                             applies_when=[CTRANSLATE2_BACKEND, MODEL_PATH_UNSET]),
        description=(
            'Which Whisper size faster-whisper downloads and runs when Model path is empty. '
            'Bigger sizes recognise more accurately and take longer; the .en sizes know only '
            'English. The settings window no longer shows it: choose a model in the list under '
            'Model path instead.'))
    # declared right after `model`, so the Model section is the first of the segment (the
    # sections are shown in the order of their first setting, #53)
    model_path: Optional[str] = Field(
        None, title='Model path', json_schema_extra=ui(apply='reload_backend', portability=MACHINE,
            path='model_dir', browse_start='models_dir', section=LOCAL_MODEL,
            panel='ct2_model_list',     # #54: 「可用的模型」 right under the path, like whisper.cpp
            unset_text=QT_TRANSLATE_NOOP(
                'config_models', 'Not set: a stock Whisper model is downloaded when first used'),
            applies_when=[CTRANSLATE2_BACKEND]),
        description=(
            'The folder of a faster-whisper (CTranslate2) model on this computer, the one '
            'that holds model.bin. Choose a model in the list below, or browse for your own '
            'folder.\n\n'
            'Empty: faster-whisper downloads the stock Whisper size named in the settings '
            'file (base unless changed) the first time it is used.'))
    device: Literal['auto', 'cuda', 'cpu'] = Field(
        'auto', title='Device',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, section=LOCAL_RUN,
                             applies_when=[CTRANSLATE2_BACKEND]),
        description=(
            'Where faster-whisper runs.\n'
            '• cuda: on an NVIDIA graphics card.\n'
            '• cpu: on the processor.\n'
            '• auto: on the card when one is usable, otherwise on the processor.'))
    # #51 (maintainer, 2026-12-10): the options follow Device. Every compute type CTranslate2
    # 4.x accepts is a valid stored value (an older file keeps loading unchanged); only the
    # ones that suit the device are offered, and an old plain int8 on CUDA runs as
    # int8_float16 (CUDA_COMPUTE_TYPES; transcription.effective_compute_type).
    compute_type: Literal['default', 'float16', 'int8_float16', 'int8', 'float32',
                          'bfloat16', 'int8_bfloat16', 'int8_float32', 'int16',
                          'auto'] = Field(
        'default', title='Compute type',
        json_schema_extra=ui(
            apply='reload_backend', portability=MACHINE, section=LOCAL_RUN,
            applies_when=[CTRANSLATE2_BACKEND],
            option_when={
                'float16': [CAN_BE_CUDA], 'int8_float16': [CAN_BE_CUDA], 'int8': [ON_CPU],
                **{other: [NOT_OFFERED] for other in (
                    'bfloat16', 'int8_bfloat16', 'int8_float32', 'int16', 'auto')}},
            option_same_as={'int8': (CAN_BE_CUDA, CUDA_COMPUTE_TYPES['int8'])},
            option_labels={
                'default': QT_TRANSLATE_NOOP('config:model_options.local.compute_type',
                                             'Default'),
                'float16': QT_TRANSLATE_NOOP('config:model_options.local.compute_type', 'FP16'),
                'int8_float16': QT_TRANSLATE_NOOP('config:model_options.local.compute_type',
                                                  'INT8+FP16'),
                'int8': QT_TRANSLATE_NOOP('config:model_options.local.compute_type', 'INT8'),
                'float32': QT_TRANSLATE_NOOP('config:model_options.local.compute_type',
                                             'FP32')},
            option_help={
                'default': QT_TRANSLATE_NOOP(
                    'config:model_options.local.compute_type',
                    'The number format the model was saved in (converted when the device '
                    'cannot run it).'),
                'float16': QT_TRANSLATE_NOOP(
                    'config:model_options.local.compute_type',
                    '16-bit floating point on the graphics card: the usual choice for an '
                    'NVIDIA card.'),
                'int8_float16': QT_TRANSLATE_NOOP(
                    'config:model_options.local.compute_type',
                    '8-bit integer weights, computed in 16-bit floating point on the '
                    'graphics card: less graphics memory than FP16.'),
                'int8': QT_TRANSLATE_NOOP(
                    'config:model_options.local.compute_type',
                    '8-bit integers on the processor: the fastest and smallest there.'),
                'float32': QT_TRANSLATE_NOOP(
                    'config:model_options.local.compute_type',
                    '32-bit floating point: the most memory and the slowest.')}),
        description=(
            'The number format faster-whisper computes in. The options offered follow Device: '
            'those for an NVIDIA card or those for the processor.'))
    condition_on_previous_text: bool = Field(
        True, title='Use previous text as context (in a take)',
        # both backends (whisper.cpp: max_context 224 on, the hotwords' N + 1 off)
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True,
                             section=LOCAL_DECODING, applies_when=[EVERY_LOCAL_BACKEND]),
        description=(
            'Within one recording, give the text of each 30-second window to the next one as '
            'context. Helps long dictations stay consistent; off stops a mistake from '
            'repeating into the following windows.\n\n'
            'With whispercpp the hotwords always come first and the previous text only fills '
            'the room they leave, so it never pushes them out; a hotword list near the limit '
            'leaves little or no room.\n\n'
            'The same idea from one segment to the next in continuous mode is "Use previous '
            'text as context (previous segment)" on the Recording options tab; the two work '
            'independently of each other.'))
    vad_filter: bool = Field(
        False, title='VAD filter',
        # 0.2.1 #59: in both backends' segments, in the same section and position (#53)
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=LOCAL_DECODING,
                             applies_when=[EVERY_LOCAL_BACKEND]),
        description=(
            'Cut out the parts of a recording in which nobody speaks, with a voice activity '
            'detector, before transcribing. Long pauses then cannot make the model invent '
            'text. With whispercpp it uses the VAD model listed on the Diagnostics page.'))
    without_timestamps: bool = Field(
        False, title='Without timestamps',
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True,
                             section=LOCAL_DECODING, applies_when=[CTRANSLATE2_BACKEND]),
        description=(
            'Decode with no timestamp tokens. Turn on for a fine-tuned model that was trained '
            "only without them; otherwise it may split one character's bytes between segments "
            'and print U+FFFD (�).'))
    backend: Literal['ctranslate2', 'whispercpp'] = Field(
        'ctranslate2', title='Backend',
        description=(
            'The engine that runs the local model. ctranslate2 is faster-whisper inside this '
            'program (NVIDIA CUDA or the processor). whispercpp starts a whisper.cpp '
            'whisper-server, which can use any graphics card its build supports, such as Vulkan '
            'on AMD.\n\n'
            'The settings under the buttons are those of the backend selected.'),
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, mode_switch=True,
                             option_requires={'ctranslate2': ['ctranslate2']},
                             # #272: only the engine that goes has a line, so the others see none
                             option_help={'ctranslate2': QT_TRANSLATE_NOOP(
                                 'config:model_options.local.backend',
                                 'Will be removed in 0.5.0; whispercpp takes its place. There is '
                                 'no need to change now. How to change earlier: '
                                 'docs/whispercpp-backend.md.')}))


WHISPERCPP_NEEDS_FILE = QT_TRANSLATE_NOOP('config_models', 'Not set (whispercpp needs this file)')


class WhisperCpp(Section):
    applies_when = [LOCAL_MODE, WHISPERCPP_BACKEND]
    server_path: Optional[str] = Field(
        None, title='Server path', json_schema_extra=ui(apply='reload_backend', portability=MACHINE,
            path='file', browse_start='install_whispercpp', unset_text=WHISPERCPP_NEEDS_FILE,
            hidden=True),     # 0.2.1 #59: kept out of the settings window
        description=(
            'The whisper-server program of whisper.cpp (whisper-server.exe on Windows). The '
            'program starts it on 127.0.0.1 at a free port, keeps it running with the model '
            'loaded, and stops it on exit.'))
    model_path: Optional[str] = Field(
        None, title='Model path', json_schema_extra=ui(apply='reload_backend', portability=MACHINE,
            path='file', browse_start='models_dir', unset_text=WHISPERCPP_NEEDS_FILE,
            section=LOCAL_MODEL, panel='model_list'),     # 0.2.1 #65: 「可用的模型」 right under the path
        description='The ggml model file whisper-server loads (such as ggml-whisper-turbo-zhtw-r3.2-q8_0.bin).')
    vad_model_path: Optional[str] = Field(
        None, title='VAD model path', json_schema_extra=ui(apply='reload_backend', portability=MACHINE,
            path='file', browse_start='install_models', hidden=True,   # 0.2.1 #59: Diagnostics
            unset_text=QT_TRANSLATE_NOOP('config_models', 'Not set: no VAD'),
            applies_when=[VAD_FILTER_ON]),
        description=(
            'The ggml Silero voice activity model (ggml-silero-v6.2.0.bin). Used only while '
            'VAD filter is on, with the same thresholds faster-whisper uses: speech kept from '
            '0 ms, a pause counts from 2000 ms, 400 ms of padding.'))
    # rc.6 item 6: was the bool `use_gpu` (migrate_stored carries an old file over). An
    # enumeration so that a further device (an NPU) can be added without another switch.
    device: Literal['gpu', 'cpu'] = Field(
        'gpu', title='Device',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, section=LOCAL_RUN,
                             option_labels={
            'gpu':QT_TRANSLATE_NOOP('config:model_options.whispercpp.device', 'GPU'),
            'cpu': QT_TRANSLATE_NOOP('config:model_options.whispercpp.device', 'CPU')}),
        description=(
            'Where whisper-server runs the model.\n'
            '• GPU: the graphics API it was built for (CUDA, Vulkan, Metal).\n'
            '• CPU: everything runs on the processor (-ng).'))
    flash_attn: Literal['auto', 'on', 'off'] = Field(
        'auto', title='Flash attention',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, section=LOCAL_RUN,
                             applies_when=[USES_GPU]),
        description=(
            "whisper-server's flash attention.\n"
            '• auto: off on Intel graphics, where it was slower and went with '
            "vk::DeviceLostError crashes on Iris Xe; the server's default (on) on other "
            'cards.\n'
            '• on: passes -fa.\n'
            '• off: passes -nfa.\n\n'
            'Applying the settings restarts the server, which applies it.'))
    threads: Optional[int] = Field(
        None, ge=1, le=64, title='Threads',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, step=1,
                             section=LOCAL_RUN, auto_from='cpu_threads',
                             auto_text=QT_TRANSLATE_NOOP(
                                 'config:model_options.whispercpp.threads', 'Automatic ({value})')),
        description=(
            "How many processor threads whisper-server uses (-t). Leave the field empty for "
            "automatic: it follows this computer's processor cores, at most 8.\n\n"
            '• Device GPU: the model runs on the graphics card, and these threads prepare the '
            'audio and choose the words.\n'
            '• Device CPU: they run the whole model.\n\n'
            'The voice activity detector always uses 4 threads of its own.'))
    # #208: the small file for everyone, f16 by hand (maintainer, 2026-12-20; no VRAM detection).
    # #308: the stored 'q8_0' means "the small file", q6_k when that one is selected. It chooses the
    # file of the selected model's round while the preview is on; whispercpp_preview.wanted_precision.
    stream_precision: Literal['q8_0', 'f16'] = Field(
        'q8_0', title='Model precision with the live preview',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, section=LOCAL_RUN,
                             applies_when=[PREVIEW_ON],
                             option_labels={
                                 'q8_0': QT_TRANSLATE_NOOP(
                                     'config:model_options.whispercpp.stream_precision',
                                     'Small file (q8_0 or q6_k)'),
                                 'f16': QT_TRANSLATE_NOOP(
                                     'config:model_options.whispercpp.stream_precision', 'f16')}),
        description=(
            'Which file of the selected model runs while the live preview is on. It also writes the '
            'final text.\n'
            '• Small file: q6_k when you selected the q6_k file, else the 8-bit one. Uses less GPU '
            'memory.\n'
            '• f16: needs about 0.7 GB more GPU memory.\n\n'
            'When f16 or q6_k cannot start, the program uses another small file that is here and '
            'says so on the Status page.\n\n'
            'Applying the settings restarts the server, which applies it.'))
    suppress_nst: bool = Field(
        True, title='Suppress NST',
        json_schema_extra=ui(apply='live', portability=PORTABLE, model_scoped=True,
                             section=LOCAL_DECODING),
        description=(
            'Stop the model from writing non-speech tokens (NST) such as sound descriptions '
            '(whisper-cli -sns). Measured on the q8_0 model with VAD: 0.32 percentage points '
            'lower character error rate; no change on f16 or q5_0.'))
    extra_args: Optional[str] = Field(
        None, title='Extra args',
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, section=LOCAL_ADVANCED),
        description=(
            "More whisper-server options, written as on a command line ('-dev 1' picks the "
            "second GPU). Only options read when the server starts belong here; the program "
            'sets the decoding options of each request itself.'))

    @field_validator('flash_attn', mode='before')
    @classmethod
    def _yaml11_on_off(cls, value):
        # YAML 1.1 reads a bare on / off as a boolean; the file keeps it, the meaning is the
        # option of that name (rc.3's settings window read it the same way).
        if isinstance(value, bool):
            return 'on' if value else 'off'
        return value


class ModelOptions(Section):
    use_api: bool = Field(
        False, title='Recognition',     # 0.2.1 #59: the status page's row reads the same
        # 0.2.1 #59: declared first, so the switch and its segment open the Model tab
        json_schema_extra=ui(apply='reload_backend', portability=MACHINE, mode_switch=True,
                             option_labels={
                                 False: QT_TRANSLATE_NOOP('config:model_options.use_api',
                                                          'Local model'),
                                 True: QT_TRANSLATE_NOOP('config:model_options.use_api', 'API')}),
        description=(
            'Where the recordings are transcribed.\n'
            '• Local model: a Whisper model runs on this computer.\n'
            '• API: recordings are sent to a transcription API (OpenAI API or a compatible '
            'server).'))
    # default_factory, not an instance: validating a default at import time would import the
    # key listener, which imports utils, which is still importing this module.
    common: Common = Field(default_factory=Common)
    api: Api = Field(default_factory=Api)
    local: Local = Field(default_factory=Local)
    whispercpp: WhisperCpp = Field(default_factory=WhisperCpp)


class RecordingOptions(Section):
    activation_key: StringList = Field(
        ['ctrl+shift+space'], title='Activation key',
        json_schema_extra=ui(apply='live', portability=PORTABLE, list='hotkeys'),
        description=(
            'The key or key combination that starts a recording, and in some recording modes '
            'also ends it. Press Record and then the keys. Several are allowed, for example a '
            "foot pedal's F13 next to Ctrl+Shift+Space; any of them works."))
    input_backend: Literal['auto', 'evdev', 'pynput'] = Field(
        'auto', title='Input backend', json_schema_extra=ui(apply='restart', portability=MACHINE, platforms=['linux']),
        description=(
            'How the program sees key presses.\n'
            '• evdev: reads the keyboard devices directly and works under Wayland too (the '
            'user needs read access to /dev/input).\n'
            '• pynput: goes through the X server.\n'
            '• auto: evdev when it can, pynput otherwise.'))
    recording_mode: Literal['continuous', 'voice_activity_detection', 'press_to_toggle',
                            'hold_to_record'] = Field(
        'continuous', title='Recording mode', json_schema_extra=ui(apply='live',
            portability=PORTABLE,
            option_labels={
                'continuous': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode', 'Continuous'),
                'voice_activity_detection': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode', 'Auto stop'),
                'press_to_toggle': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode', 'Toggle'),
                'hold_to_record': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode', 'Hold')},
            option_help={
                'continuous': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode',
                    'Records phrase after phrase until the key is pressed again.'),
                'voice_activity_detection': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode',
                    'The key starts a recording; a pause in speech ends it.'),
                'press_to_toggle': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode',
                    'The key starts a recording; pressing it again ends it.'),
                'hold_to_record': QT_TRANSLATE_NOOP(
                    'config:recording_options.recording_mode',
                    'Records while the key is held down; letting go ends it.')}),
        description=(
            'How the activation key starts a recording and when the recording ends.'))
    # A device name; an int is the numeric index older releases stored, still accepted.
    sound_device: Optional[Union[str, int]] = Field(
        None, title='Sound device',
        json_schema_extra=ui(apply='live', portability=MACHINE, options_from='sound_devices',
                             prefix_icon='microphone', display_after='input_backend'),
        description=(
            "The microphone to record from; System default uses whatever the system's default input "
            'is at the moment. If the device is missing when a recording starts, the system '
            'default is used.\n\n'
            'The name of the device is stored, so it is still found after USB devices come and '
            'go; a number stored by an older release is accepted too.'))
    # Not in the settings window since rc.4: recording always uses SAMPLE_RATE (16 kHz).
    sample_rate: int = Field(
        SAMPLE_RATE, ge=8000, le=48000, title='Sample rate',
        json_schema_extra=ui(apply='live', portability=PORTABLE, step=1000, suffix=' Hz', in_window=False),
        description=(
            'Kept only so older configuration files still load: recordings are always made at '
            '16000 Hz, the rate Whisper models work at.'))
    silence_duration: int = Field(
        900, ge=100, le=10000, title='Silence duration', json_schema_extra=ui(apply='live', portability=PORTABLE,
            step=100, suffix=' ms', applies_when=[VAD_RECORDING_MODES]),
        description='How long a pause in speech has to last before the recording ends.')
    # 0.2.1 #60: Min and Max duration side by side, Silence duration in a row of its own.
    min_duration: int = Field(
        100, ge=0, le=10000, title='Min duration',
        json_schema_extra=ui(apply='live', portability=PORTABLE, step=50, suffix=' ms',
                             row='recording_length'),
        description=(
            'Recordings shorter than this are thrown away instead of being transcribed, so '
            'an accidental tap of the key types nothing. In toggle and continuous modes, a '
            'second press within this time (at least half a second) is ignored.'))
    # 0.2.1 #60. A file without it gets the default (no schema step: the default is valid).
    # Default 300 s (user, 2026-12-08; was 120 s).
    max_duration: int = Field(
        300000, ge=0, le=3600000, title='Max duration',
        json_schema_extra=ui(apply='live', portability=PORTABLE, step=1000, suffix=' ms',
                             row='recording_length',
                             unlimited=0,
                             unlimited_text=QT_TRANSLATE_NOOP(
                                 'config:recording_options.max_duration', 'No limit')),
        description=(
            'The longest a recording may run. When it is reached:\n'
            '• Toggle, Hold and Auto stop: the recording ends there and is transcribed, as if '
            'the key had been pressed or let go.\n'
            '• Continuous: the segment is cut there and transcribed, and the recording '
            'goes on.\n\n'
            'Unlimited (0 in the configuration file): no limit. Must be longer than Min '
            'duration.'))
    # On by default (user, 2026-12-06): continuous mode then reads like one take recorded with
    # press_to_toggle / hold_to_record, where the model sees the whole utterance.
    use_previous_context: bool = Field(
        True, title='Use previous text as context (previous segment)',
        json_schema_extra=ui(apply='live', portability=PORTABLE, applies_when=[CONTINUOUS_MODE]),
        description=(
            'In continuous mode, give the model the text of the segment before as a hint while '
            'it transcribes the next one. It may make the wording more consistent from one '
            'segment to the next, but it can also repeat an error the model made before.\n\n'
            'This covers the step from one segment to the next only; the same idea inside one '
            'recording (one take), from one 30-second window to the next, is "Use previous text '
            'as context (in a take)" on the Model options tab. The two work independently of '
            'each other.'))
    # #83. A file without it gets the default (no schema step: the default is valid).
    normalise_audio: bool = Field(
        True, title='Normalise volume',
        json_schema_extra=ui(apply='live', portability=PORTABLE),
        description=(
            'Before a recording is transcribed, its whole volume is raised or lowered by one '
            'fixed amount so that its loudest moment sits just below the maximum (-1 dBFS).\n\n'
            'A quiet microphone is then heard as clearly as a loud one. The volume is never '
            'raised by more than 30 dB, so near silence is not turned into noise, and a silent '
            'recording is left alone.\n\n'
            'Each recording, and each segment in continuous mode, is set on its own. Saved '
            'recordings keep the original sound.'))


class PostProcessing(Section):
    # Declared in the order the settings window shows them (rc.5 item 7): how the text gets
    # in, then the "Text adjustments" section (every on/off adjustment, then the replacements),
    # then the "OpenCC conversion" section.
    input_method: Literal['pynput', 'ydotool', 'dotool', 'clipboard'] = Field(
        'pynput', title='Input method', json_schema_extra=ui(apply='restart', portability=MACHINE,
            option_platforms={'ydotool': ['linux'], 'dotool': ['linux']},
            option_requires={'ydotool': ['ydotool'], 'dotool': ['dotool']}),
        description=(
            'How the text gets into the other application.\n'
            '• pynput: types it key by key.\n'
            '• ydotool and dotool (Linux): type it through the kernel and also work under '
            'Wayland.\n'
            '• clipboard: pastes it in one go.'))
    writing_key_press_delay: float = Field(
        0.005, ge=0.0, le=1.0, title='Writing key press delay', json_schema_extra=ui(apply='live', portability=PORTABLE,
            step=0.001, decimals=3, suffix=' s', applies_when=[TYPING_INPUT_METHODS]),
        description=(
            'Pause between two simulated key presses while the text is typed. Raise it if '
            'an application drops or reorders characters.'))
    # #85. A file without it gets the default (no schema step: the default is valid).
    exact_replace: bool = Field(
        False, title='Find the pasted text and replace it',
        json_schema_extra=ui(apply='live', portability=PORTABLE, platforms=['win32'],
                             tab='correction_popup', display_after='correction_popup.hotkey',
                             applies_when=[CLIPBOARD_INPUT_METHOD]),
        description=(
            'Shift+Enter in the correction window finds the text that was pasted and replaces exactly '
            'that, also after you typed on or moved the cursor. Without this it presses Backspace once '
            'per character, and only while the cursor has not moved.\n\n'
            'It works in Notepad, WordPad, Word, Chrome and Edge. In other programs nothing changes.\n\n'
            'To find the text, WhisperNib asks the program for the content of the text field, in memory '
            'only: nothing is saved or sent, and password fields are not read.'))
    # #184. A file without it gets the default (no schema step: the default is valid).
    paste_key_hold_ms: int = Field(
        50, ge=0, le=200, title='Paste key hold time',
        json_schema_extra=ui(apply='live', portability=PORTABLE, platforms=['win32'], tab='misc',
                             section=COMPATIBILITY, step=10, suffix=' ms',
                             applies_when=[CLIPBOARD_INPUT_METHOD]),
        description=(
            'How long each key of the simulated paste shortcut (Ctrl+V) is held, in '
            'milliseconds. Ctrl goes down, then V, and each step waits this long before the '
            'next.\n\n'
            'Some programs, for example games, read the keyboard once per frame and miss very '
            'short key presses. If text does not reach such a program, raise this value.\n\n'
            'Every paste takes three times this long (50 ms: 0.15 s). 0 sends the keys as fast '
            'as possible.'))
    remove_trailing_period: bool = Field(
        False, title='Remove trailing period',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS),
        description='Drop the full stop at the very end of the text, if there is one.')
    add_trailing_space: bool = Field(
        True, title='Add trailing space',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS),
        description='End the text with a space, so the next dictation does not stick to it.')
    collapse_punctuation: bool = Field(
        False, title='Collapse punctuation',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS),
        description=(
            'Where several punctuation marks follow each other (，，  ：：  ：！), keep only the '
            'last one. Ellipses (…… and ...) stay. For models that repeat marks.'))
    fullwidth_comma: bool = Field(
        True, title='Full-width comma',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS,
                             applies_when=[HAN_LANGUAGES]),
        description=(
            'Write a comma next to Chinese or Japanese text as ，: Docker, 然後 becomes '
            'Docker，然後 and 然後,Docker becomes 然後，Docker. For models that write ASCII '
            'commas in Chinese text.\n\n'
            'A comma counts as next to such text when the character before it or the one '
            'after it (not counting spaces) is Chinese, Japanese or a full-width punctuation '
            'mark.\n\n'
            'Commas between Latin letters and digits stay (a, b and 1,000), also inside a '
            'Chinese sentence. The spaces around a changed comma are removed.'))
    numerals_to_digits: bool = Field(
        True, title='Numbers as digits',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS,
                             applies_when=[HAN_LANGUAGES]),
        description=(
            'Write Chinese numerals as Arabic digits where a number is meant, and leave words '
            'and counting in Chinese:\n'
            '• 10 and above with a measure word: 十九床 becomes 19床, 一百二十頁 becomes 120頁.\n'
            '• 2 to 9 with a unit of time or measure: 五分鐘 becomes 5分鐘, 兩頁 becomes 2頁; '
            'with other measure words they stay (兩個, 五條).\n'
            '• Dates and times: 十二月五號 becomes 12月5號, 早上十點 becomes 早上10點; weekdays '
            'stay (禮拜五, 週二).\n'
            '• Places in a document: 第六頁 becomes 第6頁; list ordinals stay (第一個, 第二點).\n'
            '• Digits read one by one: 六三七 becomes 637. 百分之五 becomes 5%.\n\n'
            'Stays: 一 with a measure word (一個, 一分鐘), set words (一下, 一些, 一樣, 這一段, '
            '四周), approximations and ranges (兩三秒, 十幾萬, 二到三個), '
            'decimals and fractions, and the words of the OpenCC keep list. Runs after the '
            'OpenCC conversion and before the replacements.'))
    exclamation_to_period: bool = Field(
        False, title='Exclamation to period',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS),
        description=(
            'Turn exclamation marks into periods, for models that add ones nobody said. '
            'Exclamation marks that were meant are changed too.\n'
            '• ！ becomes 。\n'
            '• A half-width ! becomes 。 when the character before it (not counting spaces) is '
            'Chinese or Japanese or a full-width punctuation mark, and . after anything else, '
            'such as Latin letters and digits.\n'
            '• Other exclamation forms (﹗ ︕ ‼) are left alone.'))
    cjk_latin_spacing: bool = Field(
        False, title='CJK–Latin spacing', json_schema_extra=ui(apply='live', portability=PORTABLE,
            section=TEXT_ADJUSTMENTS, applies_when=[HAN_LANGUAGES]),
        description=(
            'Put one space between Chinese or Japanese characters and Latin letters or digits '
            '(固定式IP becomes 固定式 IP, 第3輪 becomes 第 3 輪), and remove spaces next to '
            'full-width punctuation (IP ， becomes IP，).'))
    remove_capitalization: bool = Field(
        False, title='Remove capitalization',
        json_schema_extra=ui(apply='live', portability=PORTABLE, section=TEXT_ADJUSTMENTS),
        description='Write the whole text in lower case.')
    replacements: StringList = Field(
        [], title='Replacements', json_schema_extra=ui(apply='live', portability=PORTABLE,
            list='replacements', section=TEXT_ADJUSTMENTS, edited_in='rules'),
        description=(
            'Fixed corrections for words the model gets wrong the same way every time: each '
            "rule replaces the wrong form (left) with the right one. Add only forms you have "
            'actually seen in the log; a guessed rule also changes text that was right.\n\n'
            "Latin patterns match whole words, case and spacing exactly; with Loose match on "
            'for a rule, case is ignored and a space may be missing or doubled (for Latin '
            'letters and digits only, not for Chinese).\n\n'
            'The right side is inserted as written. All rules: docs/replacements-dsl.md.'))
    opencc_keep: StringList = Field(
        [], title='OpenCC keep', json_schema_extra=ui(apply='live', portability=PORTABLE,
            list='set', section=OPENCC_SECTION, applies_when=[OPENCC_LANGUAGES]),
        description=(
            "Words OpenCC must not change, written in Traditional characters, for example 文件 "
            'and 參數, which s2twp would turn into 檔案 and 引數. Both the word and its '
            'Simplified spelling are protected, whichever script the model writes.\n\n'
            'A built-in list of words OpenCC is known to damage even when they are right '
            '(是只有 becomes 是隻有, 說明了 becomes 說明瞭, 別名表 becomes 別名錶) is always '
            'kept as well, together with this list: it ships with the program, is not shown '
            'or saved here, and grows with updates.'))
    opencc_config: Literal['off', 's2twp', 's2tw', 'tw2sp', 'tw2s'] = Field(
        'off', title='OpenCC config', json_schema_extra=ui(apply='live', portability=PORTABLE,
            section=OPENCC_SECTION, applies_when=[OPENCC_LANGUAGES]),
        description=(
            'Convert the text between Simplified and Traditional Chinese with OpenCC.\n'
            '• s2twp: to Traditional with Taiwan wording (程序 becomes 程式).\n'
            '• s2tw: to Traditional, characters only.\n'
            '• tw2sp / tw2s: the other way round.\n'
            '• off: no conversion.'))


class Misc(Section):
    print_to_terminal: bool = Field(
        False, title='Print to terminal',
        json_schema_extra=ui(apply='live', portability=PORTABLE),
        description=(
            'Write what the program does and every transcription to the terminal. An installed '
            'program on Windows has no terminal: it writes to whisperwriter.log instead.'))
    status_indicator: bool = Field(
        True, title='Show status window',
        json_schema_extra=ui(apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
                             display_after='misc.noise_on_completion'),
        description=(
            'Show a small floating label on the screen:\n'
            '• Recording: while you speak.\n'
            '• Transcribing: while the text is being made.\n'
            '• Error: when it failed.\n\n'
            'Mouse and keyboard pass through it, so it never takes the focus. The tray icon '
            'shows the same states either way.'))
    # rc.8 item 4. Four short labels: they fit one button row in both languages at the window's
    # minimum width (tests/test_status_position.py measures it), so the window shows a button group.
    status_position: Literal['top', 'bottom', 'left', 'right'] = Field(
        'top', title='Status window position',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_indicator', applies_when=[STATUS_WINDOW_ON],
            action='preview_status_position',
            option_labels={
                'top': QT_TRANSLATE_NOOP('config:misc.status_position', 'Top'),
                'bottom': QT_TRANSLATE_NOOP('config:misc.status_position', 'Bottom'),
                'left': QT_TRANSLATE_NOOP('config:misc.status_position', 'Left'),
                'right': QT_TRANSLATE_NOOP('config:misc.status_position', 'Right')}),
        description=(
            'Which edge of the screen the status window sits at.\n'
            '• Top and Bottom: horizontally centred.\n'
            '• Left and Right: vertically centred.\n\n'
            'It stays on the screen the pointer is on and never covers the taskbar. The next '
            'label shown uses the new place.'))
    # #66 option B, milestone M0 (2026-12-11): an experiment, off by default and hidden unless
    # sherpa-onnx and a streaming model are present. A new key with a default needs no schema
    # step (like status_position).
    streaming_partials: bool = Field(
        False, title='Show text while recording',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_position', applies_when=[STATUS_WINDOW_ON],
            platforms=['linux', 'win32'], requires=['streaming_partials']),
        description=(
            'While you speak, the status window shows in grey what a small streaming model has '
            'heard so far. It is only a preview: the text that is typed still comes from the '
            'full transcription when the recording ends.\n\n'
            'Runs on the processor. The next recording uses the new choice.'))
    # #71 stage 1 (2026-12-18): the live preview of a block-wise Whisper: on whisper-server with the
    # model's adapter (#208, whispercpp_preview.py) or with PyTorch on an NVIDIA GPU
    # (whisper_stream.py). With it on it replaces the small model above for the take. MACHINE: it
    # depends on this computer's graphics card. Live, because only whisper-server has to be started
    # again for it: main._preview_changes_engine.
    # On by default since schema version 6 (#235, config_upgrade.upgrade_5_to_6), and always shown
    # and never greyed, so that people find it: when it is on and cannot run, `panel` says what it
    # needs and offers the fix. So the status window is no `applies_when` here but one such reason.
    whisper_stream_preview: bool = Field(
        True, title='Live Whisper preview while recording',
        json_schema_extra=ui(
            apply='live', portability=MACHINE, tab='recording_options', section=FEEDBACK,
            display_after='misc.streaming_partials', platforms=['linux', 'win32'],
            panel='preview_needs'),
        description=(
            'While you speak, the box beside the recording label shows what a streaming Whisper '
            'model has heard so far: settled text in the normal colour, text that may still change '
            'in grey.\n\nIt is only a preview: the text that is typed still comes from the full '
            'transcription when the recording ends.\n\n'
            'Runs on the graphics card and uses some of its memory. The next recording uses the new '
            'choice.'))
    # 0.2.2 #10 (user 2026-12-09): the label's BACKGROUND opacity, which was the constant .8 until
    # now, so the default keeps the look. Never 0: an invisible label is no label, hence the
    # slider's hard bounds. A new key with a default needs no schema step (like status_position).
    status_opacity: int = Field(
        80, ge=1, le=100, title='Opacity',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_position', applies_when=[STATUS_WINDOW_ON],
            slider=True, step=1, suffix='%', action='preview_status_opacity'),
        description=(
            'How opaque the status window is, as the background of its label. The text, the '
            'icon and the waveform always stay fully opaque. At 100% the desktop does not show '
            'through at all.'))
    # #255: the style of the status window and its parts. The values are the ones of
    # ui/label_style.py (`style_from`, `parts_of`). New keys with defaults need no schema step.
    status_style: Literal['bar', 'ring', 'round', 'wavy'] = Field(
        'bar', title='Status window style',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_position', applies_when=[STATUS_WINDOW_ON],
            style_cards=True,
            option_labels={
                'bar': QT_TRANSLATE_NOOP('config:misc.status_style', 'Bar'),
                'ring': QT_TRANSLATE_NOOP('config:misc.status_style', 'Ring spectrum'),
                'round': QT_TRANSLATE_NOOP('config:misc.status_style', 'Round ripples'),
                'wavy': QT_TRANSLATE_NOOP('config:misc.status_style', 'Wavy ripples')},
            option_help={
                'bar': QT_TRANSLATE_NOOP(
                    'config:misc.status_style',
                    'The word REC, and the waveform running from right to left.'),
                'ring': QT_TRANSLATE_NOOP(
                    'config:misc.status_style',
                    'How loud the low and the high sounds are, around the logo, with round '
                    'ripples.'),
                'round': QT_TRANSLATE_NOOP(
                    'config:misc.status_style',
                    'No waveform: a round ripple leaves the logo at each stressed syllable.'),
                'wavy': QT_TRANSLATE_NOOP(
                    'config:misc.status_style',
                    'Ripples that are nearly round when you speak softly and wavier the louder '
                    'you speak.')}),
        description=(
            'What the status window looks like. The pictures move with an invented voice, never '
            'with your microphone.\n\n'
            'The three styles with the logo have no text: a circle fills up while transcribing, and '
            'an error or a message stands in a box beside them.\n\n'
            'Without a compositor (some Linux desktops) the ripples cannot be drawn. A white circle '
            'around the logo then shows how loud you are. The next label shown uses the new style.'))
    status_style_custom: bool = Field(
        False, title='Advanced: combine the parts yourself',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_style', applies_when=[STATUS_WINDOW_ON],
            panel='style_parts'),
        description=(
            'Start from the chosen style and change its parts. The picture of the chosen style '
            'shows the result.'))
    # 0.2.2 #70: a new key with a default needs no schema-version step (like status_position).
    # Declared behind status_style_custom so that it is shown right under the style.
    playful_status_text: bool = Field(
        True, title='Playful status text',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_style', applies_when=[STATUS_WINDOW_ON, BAR_STYLE]),
        description=(
            'While the text is being made, the status window shows a different playful phrase '
            'each time (inking, listening, weighing words) instead of the plain Transcribing. '
            'Off: it always shows the plain Transcribing. The next label shown uses the new '
            'choice.'))
    status_waveform: Literal['none', 'time', 'spectrum'] = Field(
        'time', title='Waveform',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_style_custom',
            applies_when=[STATUS_WINDOW_ON, STYLE_CUSTOM],
            option_when={'none': [ROUND_STYLE]},        # the bar always has a waveform
            option_same_as={'none': (BAR_STYLE, 'time')},
            option_labels={
                'none': QT_TRANSLATE_NOOP('config:misc.status_waveform', 'None'),
                'time': QT_TRANSLATE_NOOP('config:misc.status_waveform', 'Time'),
                'spectrum': QT_TRANSLATE_NOOP('config:misc.status_waveform', 'Spectrum')},
            option_help={
                'none': QT_TRANSLATE_NOOP('config:misc.status_waveform', 'No waveform.'),
                'time': QT_TRANSLATE_NOOP('config:misc.status_waveform',
                                          'How loud the last 3 seconds were.'),
                'spectrum': QT_TRANSLATE_NOOP(
                    'config:misc.status_waveform',
                    'How loud the low and the high sounds are at this moment.')}),
        description=(
            'What the bars of the status window show while you speak. What they show is never '
            'stored or written to a log.\n\n'
            'The spectrum starts with the next recording.'))
    status_ripples: bool = Field(
        True, title='Ripples',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_waveform',
            applies_when=[STATUS_WINDOW_ON, STYLE_CUSTOM, ROUND_STYLE]),
        description=(
            'Ripples leave the round status window at the stressed syllables. In silence a weak one '
            'every few seconds shows that the recording still runs.'))
    status_ripple_waves: int = Field(
        0, ge=0, le=100, title='Irregularity of the ripples',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_ripples',
            applies_when=[STATUS_WINDOW_ON, STYLE_CUSTOM, ROUND_STYLE, RIPPLES_ON],
            slider=True, step=1, suffix='%'),
        description=(
            'How far the edge of a ripple departs from a circle; 0% is a perfect circle.\n\n'
            'While the irregularity follows the loudness, this is the irregularity at the '
            'loudest.'))
    status_ripples_follow_voice: bool = Field(
        False, title='The irregularity follows the loudness',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_ripple_waves',
            applies_when=[STATUS_WINDOW_ON, STYLE_CUSTOM, ROUND_STYLE, RIPPLES_ON]),
        description=(
            'A soft syllable sends out a ripple that is nearly round, a loud one a wavy ripple. '
            'Loud is measured against how you usually speak into this microphone.'))
    # #89: a new key with a default needs no schema step (like status_position).
    transcript_font: Literal['label', 'interface'] = Field(
        'label', title='Transcript box font',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.status_opacity', applies_when=[STATUS_WINDOW_ON], font_sample=True,
            option_labels={
                'label': QT_TRANSLATE_NOOP('config:misc.transcript_font', 'Label font'),
                'interface': QT_TRANSLATE_NOOP('config:misc.transcript_font', 'Interface font')}),
        description=(
            'The font of the box that shows, in continuous mode, what you have said so far.\n'
            '• Label font: the Iansui-based font of the status window; it has every character.\n'
            '• Interface font: the font the windows of the program use.\n\n'
            'A character the chosen font lacks is drawn from another font of the system. The next '
            'text shown uses the new choice.'))
    # 2026-12-14 (maintainer request): the typing effect's step per character; 0 shows the text at
    # once. The default is the UI's TYPING_CHAR_MS (20), not imported here: the model layer does not
    # import the UI. A new key with a default needs no schema step (like transcript_font).
    transcript_typing_ms: int = Field(
        20, ge=0, le=1000, title='Transcript typing speed',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
            display_after='misc.transcript_font', applies_when=[STATUS_WINDOW_ON], step=10, suffix=' ms',
            typing_sample=True),
        description=(
            'New text in the box that shows, in continuous mode, what you have said so far appears one '
            'character at a time, this many milliseconds per character.\n'
            '• 0: the text shows at once, without the typing.\n'
            '• Recommended: 20.\n\n'
            'A backlog of text is always typed out within 0.6 seconds, so the box never falls far behind '
            'your speech. The next text shown uses the new speed.'))
    noise_on_completion: bool = Field(
        False, title='Noise on completion',
        json_schema_extra=ui(apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
                             action='preview_sound'),
        description='Play a short chime once the text has been typed.')
    save_recordings: int = Field(
        0, ge=-1, le=2147483647, title='Save recordings',
        json_schema_extra=ui(apply='live', portability=PORTABLE, step=1, unlimited=-1, tab='correction_popup',
                             section=KEEPING_RECORDINGS,
                             display_after='correction_popup.history_length',
                             unlimited_text=QT_TRANSLATE_NOOP(
                                 'config:misc.save_recordings', 'Keep all')),
        description=(
            'Keep this many of the latest recordings in the recordings folder, '
            'listed with their text and timing in index.tsv, so a wrong or slow result can be '
            'played and transcribed again.\n'
            '• 0: keeps none.\n'
            '• Unlimited (-1 in the configuration file): keeps all and never deletes one.\n\n'
            'Only the sound of old recordings goes; their text stays in the list.\n\n'
            'How much space a recording takes depends on Recording quality.'))
    # #247 (maintainer, 2026-12-22). A new key with a default: no schema step. The sizes are
    # measured (docs/original-quality-recordings.md). `original` also decides the rate the
    # microphone is opened at (result_thread.capture_rate); a device that gives 16 kHz only is
    # recorded as `small` in both cases.
    recording_quality: Literal['original', 'small'] = Field(
        'original', title='Recording quality',
        json_schema_extra=ui(
            apply='live', portability=PORTABLE, tab='correction_popup', section=KEEPING_RECORDINGS,
            display_after='misc.save_recordings', applies_when=[RECORDINGS_KEPT],
            option_labels={
                'original': QT_TRANSLATE_NOOP('config:misc.recording_quality', 'Original quality'),
                'small': QT_TRANSLATE_NOOP('config:misc.recording_quality', 'Small files')},
            option_help={
                'original': QT_TRANSLATE_NOOP(
                    'config:misc.recording_quality',
                    'Keeps the sound as the microphone gives it, with the most detail when you '
                    'listen again: about 145 to 190 MB per hour of recording.'),
                'small': QT_TRANSLATE_NOOP(
                    'config:misc.recording_quality',
                    'Keeps only what the speech model needs (16 kHz): about 115 MB per hour of '
                    'recording.')}),
        description=(
            'How the kept recordings are stored. Recognition is as accurate either way.\n\n'
            'Recordings made before keep the quality they have. The next recording uses the new '
            'choice.'))
    recordings_dir: Optional[str] = Field(
        None, title='Recordings folder', json_schema_extra=ui(apply='restart', portability=MACHINE,
            path='directory', env='WHISPER_RECORDINGS_DIR', default_from='recordings_dir',
            tab='correction_popup', section=KEEPING_RECORDINGS),
        description=(
            'Where saved recordings, index.tsv and the correction files go. Empty: the '
            'default folder shown. Recordings already saved stay in the old folder; move them '
            'yourself if you want them in the new one.\n\n'
            'The environment variable WHISPER_RECORDINGS_DIR, when set, takes precedence over '
            'this setting.'))
    log_dir: Optional[str] = Field(
        None, title='Log folder',
        json_schema_extra=ui(apply='restart', portability=MACHINE, path='directory', default_from='log_dir'),
        description=(
            "Where whisper-server's log and the updater's logs are written; 'Open log folder' "
            'in the tray opens it. Empty: the default folder shown. Takes effect after the '
            'program restarts.'))
    ui_language: Literal['auto', 'zh_TW', 'en'] = Field(
        'auto', title='Interface language',
        json_schema_extra=ui(apply='restart', portability=PORTABLE),
        description=(
            "The language of the program's windows, menus and notifications.\n"
            "• auto: follows the system's display language: Traditional Chinese (Taiwan, Hong "
            'Kong) gives zh_TW, anything else English.\n'
            '• zh_TW: Traditional Chinese (Taiwan).\n'
            '• en: English.\n\n'
            'Takes effect after the program restarts.'))
    # #79. A file without it gets the default (no schema step: the default is valid).
    transcripts_low_priority: bool = Field(
        True, title='Transcribe files at low priority',
        json_schema_extra=ui(apply='live', portability=PORTABLE),
        description=(
            'Transcribing a recording file (the Transcripts window) runs at a lower priority '
            'than dictation, so dictating while a file is being transcribed stays responsive. '
            'Decoding the file with FFmpeg and the transcribing thread get a lower processor '
            'priority.\n\n'
            'This helps most when the processor does the transcribing. It does not change the '
            'graphics card: there the file waits between its sentences while you dictate, with '
            'this setting on or off. The next file uses the new choice.'))
    # #376. A file without it gets the default (no schema step: the default is valid).
    capture_max_hours: int = Field(
        4, ge=0, le=24, title="Longest recording of a window's sound",
        json_schema_extra=ui(apply='live', portability=PORTABLE, requires=['app_capture'], step=1, suffix=' h',
                             unlimited=0,
                             unlimited_text=QT_TRANSLATE_NOOP(
                                 'config:misc.capture_max_hours', 'No limit')),
        description=(
            "How long a recording of a window's sound (the Transcripts page) may run. It then stops by "
            'itself, so that a forgotten one does not fill the disk. What was recorded is kept, and its '
            'transcript is made.\n\n'
            'One hour takes about 0.7 GB while it is recorded, and about half of that afterwards.\n\n'
            'Unlimited (0 in the configuration file): it runs until you stop it or the disk is nearly '
            'full. The next recording uses the new choice.'))


class CorrectionPopup(Section):
    hotkey: str = Field(
        'win+q', title='Hotkey',
        json_schema_extra=ui(apply='live', portability=PORTABLE, hotkey='windows', platforms=['win32']),
        description=(
            'The key combination that opens and closes the correction popup from anywhere. '
            'Press Record and then the keys: Ctrl, Alt, Shift or Win with one letter, digit, '
            'punctuation key or F1-F24, such as Win+Q, Ctrl+Alt+Q or Ctrl+/.\n\n'
            'Left and right Ctrl, Alt, Shift and Win cannot be told apart: Windows takes either '
            'side, so Right Ctrl+/ and Left Ctrl+/ are the same hotkey.\n\n'
            'If another program already holds it, Ctrl+Alt+Q is used and the message below '
            'says why.'))
    # rc.5 item 25: was the constant MAX_ENTRIES (100) in ui/correction_panel.py.
    history_length: int = Field(
        100, ge=10, le=10000, title='Entries in the list',
        json_schema_extra=ui(apply='live', portability=PORTABLE, step=10),
        description=(
            'How many of the most recent dictations the correction list shows. This is '
            "separate from 'Save recordings', which is how many WAV files are kept: an entry "
            'older than that is still listed, with its text only and no audio.'))


class Updates(Section):
    auto_check: bool = Field(
        True, title='Auto check',
        json_schema_extra=ui(apply='live', portability=PORTABLE, platforms=['win32', 'linux'],
                               requires=['updater']),
        description=(
            'Look for a new version soon after start and then once a day.\n\n'
            'A new version is only announced (a notification and a tray menu item); nothing is '
            "downloaded until you choose it and confirm. The tray item 'Check for updates' "
            'checks at any time.'))
    channel: Literal['stable', 'beta'] = Field(
        'stable', title='Channel',
        json_schema_extra=ui(apply='live', portability=PORTABLE, platforms=['win32', 'linux'],
                               requires=['updater']),
        description=(
            'Which versions are offered.\n'
            '• stable: released versions only.\n'
            '• beta: also release candidates (-rc.N, e.g. 0.2.0-rc.1), and still the release '
            'that follows them.'))


class Config(Section):
    model_options: ModelOptions = Field(default_factory=ModelOptions)
    recording_options: RecordingOptions = Field(default_factory=RecordingOptions)
    post_processing: PostProcessing = Field(default_factory=PostProcessing)
    misc: Misc = Field(default_factory=Misc)
    correction_popup: CorrectionPopup = Field(default_factory=CorrectionPopup)
    updates: Updates = Field(default_factory=Updates)
