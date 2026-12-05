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
import types
import typing
from typing import Literal, Optional, Union

import annotated_types
from pydantic import BaseModel, ConfigDict, Field


def ui(**meta):
    """Settings-window metadata for a field's json_schema_extra.

    The keys are the ones the rc.3 YAML schema documented (the window picks each widget by
    rule from them, never by the setting's name):
      options_from   choices computed at run time (whisper_languages, sound_devices)
      suggestions    suggested values, free text allowed -> editable dropdown
      rows           long / multi-line text -> textarea of that many lines
      list           a list stored as a comma-separated string -> list editor:
                     ordered | set | replacements (pair list) | hotkeys (recorded chords)
      hotkey         'windows': one hotkey recorded with the key capture (RegisterHotKey format)
      step, decimals, suffix   number input; the range itself is the field's ge / le
      path           'file': line edit + Browse
      secret         password echo
      format         'url': validated as an http(s) URL
      display_after  show this setting right after another of the same tab ("sub.key")
      applies_when   [when(...), ...]: the conditions under which the setting has an effect
                     (rc.3's enabled_when); see when() and applicability()
    Fixed options are not metadata: they are the field's Literal type.
    """
    return meta


def when(setting, values, reason='', hide=False):
    """One applicability condition: the field applies only while `setting` is one of `values`.

    `reason` (zh-TW) is shown in the tooltip of a greyed-out field. `hide` marks a condition
    that belongs to another mode (api vs local, the local backend): the settings window hides
    such a field instead of greying it out (ui-design.md: hide only whole sections of another
    mode). A field lists its conditions as `applies_when=[...]`; all must hold.
    """
    condition = {'setting': setting, 'in': list(values), 'reason': reason}
    if hide:
        condition['hide'] = True
    return condition


# Language = auto-detect (None) keeps these enabled: the condition is unknowable in advance.
OPENCC_LANGUAGES = when(
    'model_options.common.language', ['zh', 'yue', None],
    'OpenCC 繁簡轉換只對中文有作用：Language 為中文（zh）、粵語（yue）或自動偵測時才會套用。')
HAN_LANGUAGES = when(
    'model_options.common.language', ['zh', 'yue', 'ja', None],
    '只對漢字有作用：Language 為中文（zh）、粵語（yue）、日本語（ja）或自動偵測時才會套用。')


class Section(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True, validate_default=True)


def _ui_type(annotation):
    """The rc.3 schema's `type` for an annotation: bool / int / float, anything else 'str'."""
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
    entry = {'value': info.default, 'type': _ui_type(info.annotation)}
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


class Common(Section):
    language: Optional[str] = Field(None, json_schema_extra=ui(options_from='whisper_languages'))
    temperature: float = Field(0.0, ge=0.0, le=1.0, json_schema_extra=ui(step=0.1, decimals=1))
    initial_prompt: Optional[str] = Field(None, json_schema_extra=ui(rows=4))
    hotwords: Optional[str] = Field(None, json_schema_extra=ui(list='ordered'))


class Api(Section):
    model: str = Field('whisper-1', json_schema_extra=ui(
        suggestions=['whisper-1', 'gpt-4o-transcribe', 'gpt-4o-mini-transcribe']))
    base_url: str = Field('https://api.openai.com/v1', json_schema_extra=ui(format='url'))
    api_key: Optional[str] = Field(None, json_schema_extra=ui(secret=True))


class Local(Section):
    model: Literal['base', 'base.en', 'tiny', 'tiny.en', 'small', 'small.en', 'medium',
                   'medium.en', 'large', 'large-v1', 'large-v2', 'large-v3', 'large-v3-turbo',
                   'turbo'] = 'base'
    device: Literal['auto', 'cuda', 'cpu'] = 'auto'
    compute_type: Literal['default', 'float32', 'float16', 'int8'] = 'default'
    condition_on_previous_text: bool = True
    vad_filter: bool = False
    without_timestamps: bool = False
    model_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'))
    backend: Literal['ctranslate2', 'whispercpp'] = 'ctranslate2'


class WhisperCpp(Section):
    server_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'))
    model_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'))
    vad_model_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'))
    use_gpu: bool = True
    flash_attn: Literal['auto', 'on', 'off'] = 'auto'
    threads: int = Field(4, ge=1, le=64, json_schema_extra=ui(step=1))
    suppress_nst: bool = True
    extra_args: Optional[str] = None


class ModelOptions(Section):
    use_api: bool = Field(False, json_schema_extra=ui(display_after='common.hotwords'))
    common: Common = Common()
    api: Api = Api()
    local: Local = Local()
    whispercpp: WhisperCpp = WhisperCpp()


class RecordingOptions(Section):
    activation_key: str = Field('ctrl+shift+space', json_schema_extra=ui(list='hotkeys'))
    input_backend: Literal['auto', 'evdev', 'pynput'] = 'auto'
    recording_mode: Literal['continuous', 'voice_activity_detection', 'press_to_toggle',
                            'hold_to_record'] = 'continuous'
    sound_device: Optional[str] = Field(None, json_schema_extra=ui(options_from='sound_devices'))
    sample_rate: int = Field(16000, ge=8000, le=48000, json_schema_extra=ui(step=1000, suffix=' Hz'))
    silence_duration: int = Field(900, ge=100, le=10000, json_schema_extra=ui(step=100, suffix=' ms'))
    min_duration: int = Field(100, ge=0, le=10000, json_schema_extra=ui(step=50, suffix=' ms'))


class PostProcessing(Section):
    writing_key_press_delay: float = Field(0.005, ge=0.0, le=1.0, json_schema_extra=ui(
        step=0.001, decimals=3, suffix=' s'))
    remove_trailing_period: bool = False
    add_trailing_space: bool = True
    replacements: Optional[str] = Field(None, json_schema_extra=ui(list='replacements'))
    collapse_punctuation: bool = False
    exclamation_to_period: bool = False
    cjk_latin_spacing: bool = Field(False, json_schema_extra=ui(applies_when=[HAN_LANGUAGES]))
    remove_capitalization: bool = False
    input_method: Literal['pynput', 'ydotool', 'dotool', 'clipboard'] = 'pynput'
    opencc_keep: Optional[str] = Field(None, json_schema_extra=ui(
        list='set', applies_when=[OPENCC_LANGUAGES]))
    opencc_config: Literal['off', 's2twp', 's2tw', 'tw2sp', 'tw2s'] = Field(
        'off', json_schema_extra=ui(applies_when=[OPENCC_LANGUAGES]))


class Misc(Section):
    print_to_terminal: bool = True
    hide_status_window: bool = False
    recording_indicator: bool = False
    noise_on_completion: bool = False
    save_recordings: int = Field(0, ge=0, le=2147483647, json_schema_extra=ui(step=1))


class CorrectionPopup(Section):
    hotkey: str = Field('win+q', json_schema_extra=ui(hotkey='windows'))


class Updates(Section):
    auto_check: bool = True
    channel: Literal['stable', 'beta'] = 'stable'


class Config(Section):
    model_options: ModelOptions = ModelOptions()
    recording_options: RecordingOptions = RecordingOptions()
    post_processing: PostProcessing = PostProcessing()
    misc: Misc = Misc()
    correction_popup: CorrectionPopup = CorrectionPopup()
    updates: Updates = Updates()
