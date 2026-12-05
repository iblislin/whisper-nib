"""
GPL-3.0 only (no Apache-2.0 header on purpose): the field descriptions are carried over verbatim
from upstream's src/config_schema.yaml (savbell/whisper-writer, GPL-3.0). See LICENSING.md.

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
from urllib.parse import urlsplit

from pydantic import (
    BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator,
)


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
# Modes (decision 2): every section stays stored, the mode only decides which ones apply.
API_MODE = when('model_options.use_api', [True], '只在使用 API 時有作用（Use api 開啟）。', hide=True)
LOCAL_MODE = when('model_options.use_api', [False], '只在使用本機模型時有作用（Use api 關閉）。',
                  hide=True)
WHISPERCPP_BACKEND = when('model_options.local.backend', ['whispercpp'],
                          '只在 Backend 為 whispercpp 時有作用。', hide=True)
# faster-whisper / CTranslate2 settings: the whisper.cpp backend ignores them.
CTRANSLATE2_BACKEND = when('model_options.local.backend', ['ctranslate2'],
                           '只在 Backend 為 ctranslate2 時有作用。', hide=True)
# result_thread.py runs the voice activity detector only in these recording modes.
VAD_RECORDING_MODES = when(
    'recording_options.recording_mode', ['continuous', 'voice_activity_detection'],
    '只在偵測停頓的錄音模式有作用：Recording mode 為 continuous 或 voice_activity_detection 時才會套用。')
# input_simulation.py passes the key-press interval only to the methods that type.
TYPING_INPUT_METHODS = when(
    'post_processing.input_method', ['pynput', 'ydotool', 'dotool'],
    '只在逐鍵輸入時有作用：Input method 為 clipboard 時文字是一次貼上的。')
# whispercpp_backend.py: VAD runs only when a VAD model is set AND local.vad_filter is on.
VAD_FILTER_ON = when('model_options.local.vad_filter', [True],
                     '只在打開 Vad filter（Local 區）時有作用。')
USES_GPU = when(
    'model_options.whispercpp.use_gpu', [True],
    'Flash attention 只在 GPU 上執行時有作用：請先打開 Use gpu。')


def url_error(text):
    """The zh-TW reason `text` is not an http(s) URL, or None. Shared with the settings window."""
    text = (text or '').strip()
    if not text:
        return '請輸入網址，例如 https://api.openai.com/v1'
    parts = urlsplit(text)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        return '網址要以 http:// 或 https:// 開頭，例如 https://api.openai.com/v1'
    return None


def replacements_error(spec):
    """The zh-TW reason a replacements spec has items the DSL ignores, or None.

    The check is the DSL's own parser (transcription.parse_replacement_rules, see
    docs/replacements-dsl.md), never a second grammar. Imported lazily: transcription pulls in
    numpy, soundfile and the OpenAI client. An empty item (a trailing comma) carries nothing
    and is not a problem, as in the settings window's list editor.
    """
    if not spec:
        return None
    import transcription
    _rules, problems = transcription.parse_replacement_rules(spec)
    for item, reason in problems:
        if not item:
            continue
        if reason == transcription.REPLACEMENT_LOOSE_NON_ASCII:
            return f'「{item}」：寬鬆比對（~）只能用於英數字的詞'
        return f'「{item}」：格式不正確，每條規則是「錯的 => 正確」'
    return None


def comma_items(text):
    """'a, b,,c' -> ['a', 'b', 'c']: the items of a comma-separated list setting."""
    return [part.strip() for part in (text or '').split(',') if part.strip()]


def activation_keys_error(spec):
    """The zh-TW reason an activation_key value is invalid, or None.

    Names are checked by the key listener's own parser (key_listener.parse_key_names, via
    key_capture), so every name it produces is accepted. Imported lazily: key_listener
    imports utils.
    """
    from key_capture import unknown_key_names
    chords = comma_items(spec)
    if not chords:
        return '至少需要一組快捷鍵，請按「錄製」'
    seen = set()
    for chord in chords:
        unknown = unknown_key_names(chord)
        if unknown:
            return '無法辨識的按鍵：' + '、'.join(u.lower() for u in unknown)
        keys = chord_keys(chord)   # the same chord in any key order
        if keys in seen:
            return f'這組按鍵重複了：{chord}'
        seen.add(keys)
    return None


def win_hotkey_error(spec):
    """The zh-TW reason a Windows RegisterHotKey spec ('win+q') is invalid, or None."""
    from win_hotkey import parse_hotkey    # lazily: it imports PySide6
    if not spec:
        return '請按「錄製」設定快捷鍵'
    try:
        parse_hotkey(spec)
    except ValueError:
        return '需要 Ctrl / Alt / Shift / Win 其中至少一個，加上一個字母、數字或 F1～F24（例如 Win+Q）'
    return None


def language_error(code):
    """The zh-TW reason `code` is not a language Whisper knows (None = auto-detect), or None."""
    from whisper_languages import language_options
    if code in {value for value, _label in language_options()}:
        return None
    return f'不是可用的選項：{code}，請改選清單中的一項'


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
    reason: str      # zh-TW, for the tooltip of a greyed-out setting ('' when it applies)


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


def applicability(keys, values):
    """Whether the setting at `keys` has an effect, given the other settings' values.

    The one function both the loader and the settings window use. `values` is a plain nested
    config dict, or a callable dotted-path -> value (the window passes its widgets' values).
    """
    get = values if callable(values) else (lambda path: lookup(values, path.split('.')))
    failing = [c for c in conditions_of(keys) if get(c['setting']) not in c['in']]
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
    from key_listener import parse_key_names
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


def conflicts(config):
    """[{dotted path: message}]: settings that are valid one by one but clash together.

    Each conflict names every setting involved, so it is reported on each of them.
    """
    out = []
    activation = lookup(config, ACTIVATION_KEY)
    popup = lookup(config, POPUP_HOTKEY)
    if field_error(ACTIVATION_KEY, activation) or field_error(POPUP_HOTKEY, popup):
        return out
    popup_keys = win_hotkey_keys(popup)
    for chord in comma_items(activation):
        if chord_keys(chord) == popup_keys:
            out.append({'.'.join(ACTIVATION_KEY): f'和修正視窗的快捷鍵（{popup}）相同：{chord}',
                        '.'.join(POPUP_HOTKEY): f'和開始錄音的快捷鍵相同：{chord}'})
            break
    return out


def findings(config):
    """[(dotted path, message, applies)] for every setting of a config dict the models reject.

    `applies` is the setting's applicability in that config: a finding in a setting that has
    no effect is a warning, not an error (decision 2: errors in an inactive section never
    block, and disabling never clears a value).
    """
    out = []
    missing = object()
    for keys in setting_paths():
        value = lookup(config, keys, missing)
        if value is missing:
            continue
        error = field_error(keys, value)
        if error:
            out.append(('.'.join(keys), error, applicability(keys, config).applies))
    for conflict in conflicts(config):
        applies = all(applicability(p.split('.'), config).applies for p in conflict)
        out += [(path, message, applies) for path, message in conflict.items()]
    return out


def problems(config):
    """[(dotted path, message)]: the errors, i.e. rejected values of applicable settings."""
    return [(path, message) for path, message, applies in findings(config) if applies]


def warnings(config):
    """[(dotted path, message)]: rejected values of settings that do not apply."""
    return [(path, message) for path, message, applies in findings(config) if not applies]


class Common(Section):
    language: Optional[str] = Field(None, json_schema_extra=ui(options_from='whisper_languages'),
        description=(
            'The language Whisper transcribes (its ISO-639-1 code is what is stored); 自動偵測 lets '
            'Whisper detect it. Whisper has no zh-TW: for Traditional Chinese pick 中文（zh）, which '
            'the zh-TW fine-tune (r3.2) and OpenCC (s2tw / s2twp, Post processing tab) turn into '
            'Traditional.'))
    temperature: float = Field(0.0, ge=0.0, le=1.0, json_schema_extra=ui(step=0.1, decimals=1),
        description=(
            'Controls the randomness of the transcription output. Lower values make the output '
            'more focused and deterministic.'))
    initial_prompt: Optional[str] = Field(None, json_schema_extra=ui(rows=4),
        description=(
            'A string used as an initial prompt to condition the transcription. More info: '
            'https://platform.openai.com/docs/guides/speech-to-text/prompting'))
    hotwords: Optional[str] = Field(None, json_schema_extra=ui(list='ordered'),
        description=(
            'Local model only: vocabulary to bias the transcription towards, re-injected into '
            'every 30s window. Unlike initial_prompt it survives a prompt reset and cannot be '
            'evicted by accumulated text, so put terms the model mis-hears here. Order matters: '
            "when the list is longer than the model's prompt allows, the terms at the top are the "
            'ones kept. Ignored when use_api is true.'))


class Api(Section):
    applies_when = [API_MODE]
    # Optional: the settings window stores an emptied editable dropdown as null.
    model: Optional[str] = Field('whisper-1', json_schema_extra=ui(
        suggestions=['whisper-1', 'gpt-4o-transcribe', 'gpt-4o-mini-transcribe']),
        description=(
            'The model to use for transcription: one of the suggestions for the OpenAI API, or any'
            ' name your API endpoint serves.'))
    base_url: str = Field('https://api.openai.com/v1', json_schema_extra=ui(format='url'),
        description=(
            'The base URL for the API. Can be changed to use a local API endpoint.'))
    api_key: Optional[str] = Field(None, json_schema_extra=ui(secret=True),
        description=(
            'Your API key for the OpenAI API. Required for non-local API usage.'))


class Local(Section):
    applies_when = [LOCAL_MODE]
    model: Literal['base', 'base.en', 'tiny', 'tiny.en', 'small', 'small.en', 'medium',
                   'medium.en', 'large', 'large-v1', 'large-v2', 'large-v3', 'large-v3-turbo',
                   'turbo'] = Field(
        'base', json_schema_extra=ui(applies_when=[CTRANSLATE2_BACKEND]), description=(
            'The model to use for transcription. The larger models provide better accuracy but are'
            ' slower.'))
    device: Literal['auto', 'cuda', 'cpu'] = Field(
        'auto', json_schema_extra=ui(applies_when=[CTRANSLATE2_BACKEND]), description=(
            "The device to run the local Whisper model on. Use 'cuda' for NVIDIA GPUs, 'cpu' for "
            "CPU-only processing, or 'auto' to let the system automatically choose the best "
            'available device.'))
    compute_type: Literal['default', 'float32', 'float16', 'int8'] = Field(
        'default', json_schema_extra=ui(applies_when=[CTRANSLATE2_BACKEND]), description=(
            'The compute type to use for the local Whisper model.'))
    condition_on_previous_text: bool = Field(
        True, json_schema_extra=ui(applies_when=[CTRANSLATE2_BACKEND]), description=(
            'Set to true to use the previously transcribed text as a prompt for the next '
            'transcription request.'))
    vad_filter: bool = Field(
        False, description=(
            'Set to true to use a voice activity detection (VAD) filter to remove silence from the'
            ' recording.'))
    without_timestamps: bool = Field(
        False, json_schema_extra=ui(applies_when=[CTRANSLATE2_BACKEND]), description=(
            'Decode without timestamp tokens. Needed for a fine-tune trained only on '
            "<|notimestamps|> labels, which can otherwise split a character's bytes across "
            'segments and emit U+FFFD.'))
    model_path: Optional[str] = Field(None, json_schema_extra=ui(
        path='file', applies_when=[CTRANSLATE2_BACKEND]),
        description=(
            'The path to the local Whisper model. If not specified, the default model will be '
            'downloaded.'))
    backend: Literal['ctranslate2', 'whispercpp'] = Field(
        'ctranslate2', description=(
            "Local inference engine. 'ctranslate2' runs faster-whisper in-process (NVIDIA CUDA or "
            "CPU) with the options above. 'whispercpp' starts a resident whisper.cpp "
            'whisper-server (any GPU its build supports, e.g. Vulkan for AMD) with the options in '
            'the whispercpp section; of this section it then only honours vad_filter.'))


class WhisperCpp(Section):
    applies_when = [LOCAL_MODE, WHISPERCPP_BACKEND]
    server_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'),
        description=(
            'Path to the whisper.cpp whisper-server executable (whisper-server.exe on Windows). '
            'Started by the app on 127.0.0.1 with a random free port, kept running with the model '
            'loaded, and stopped when the app exits.'))
    model_path: Optional[str] = Field(None, json_schema_extra=ui(path='file'),
        description=(
            'Path to the ggml model file, e.g. ggml-breeze-turbo-r32-q8_0.bin.'))
    vad_model_path: Optional[str] = Field(None, json_schema_extra=ui(
        path='file', applies_when=[VAD_FILTER_ON]),
        description=(
            'Path to the ggml Silero VAD model (ggml-silero-v6.2.0.bin). VAD runs only when this '
            "is set AND local.vad_filter is true, with faster-whisper's VAD parameters (min speech"
            ' 0 ms, min silence 2000 ms, padding 400 ms).'))
    use_gpu: bool = Field(
        True, description=(
            'Run on the GPU backend the server was built with (CUDA, Vulkan, Metal). Off passes '
            '-ng and runs on the CPU.'))
    flash_attn: Literal['auto', 'on', 'off'] = Field(
        'auto', json_schema_extra=ui(applies_when=[USES_GPU]), description=(
            "Flash attention in whisper-server. 'auto' turns it off on Intel GPUs (on Iris Xe it "
            'is linked to vk::DeviceLostError crashes and is slower) and leaves the server default'
            " (on) elsewhere; 'on' passes -fa, 'off' passes -nfa. Needs a restart of "
            'whisper-server, which saving the settings does.'))
    threads: int = Field(4, ge=1, le=64, json_schema_extra=ui(step=1),
        description=(
            'CPU threads for whisper-server (-t). With use_gpu on the model runs on the GPU, and '
            'these threads mainly serve the parts that stay on the CPU: the VAD (whisper.cpp '
            'v1.9.6 always runs it on the CPU) and the mel-spectrogram preprocessing. With use_gpu'
            ' off they run the whole model.'))
    suppress_nst: bool = Field(
        True, description=(
            'Suppress non-speech tokens (whisper-cli -sns). Measured on q8_0 with VAD: -0.32 pp '
            'CER; no effect on f16 or q5_0.'))
    extra_args: Optional[str] = Field(
        None, description=(
            "Extra whisper-server command-line flags, split like a shell command line (e.g. '-nfa'"
            " to disable flash attention, or '-dev 1' to pick a GPU). Server-start flags only; "
            'per-request decoding options are set by the app.'))

    @field_validator('flash_attn', mode='before')
    @classmethod
    def _yaml11_on_off(cls, value):
        # YAML 1.1 reads a bare on / off as a boolean; the file keeps it, the meaning is the
        # option of that name (rc.3's settings window read it the same way).
        if isinstance(value, bool):
            return 'on' if value else 'off'
        return value


class ModelOptions(Section):
    use_api: bool = Field(False, json_schema_extra=ui(display_after='common.hotwords'),
        description=(
            'Toggle to choose whether to use the OpenAI API or a local Whisper model for '
            'transcription.'))
    # default_factory, not an instance: validating a default at import time would import the
    # key listener, which imports utils, which is still importing this module.
    common: Common = Field(default_factory=Common)
    api: Api = Field(default_factory=Api)
    local: Local = Field(default_factory=Local)
    whispercpp: WhisperCpp = Field(default_factory=WhisperCpp)


class RecordingOptions(Section):
    activation_key: str = Field('ctrl+shift+space', json_schema_extra=ui(list='hotkeys'),
        description=(
            'The keyboard shortcuts that start (and, depending on the recording mode, stop) a '
            'recording. Press 錄製 and then the key or key combination; several alternatives may be '
            "listed, e.g. a foot pedal's F13 and Ctrl+Shift+Space. Stored as keys joined by '+' "
            "and alternatives separated by ','."))
    input_backend: Literal['auto', 'evdev', 'pynput'] = Field(
        'auto', description=(
            "The input backend to use for detecting key presses. 'auto' will try to use the best "
            'available backend.'))
    recording_mode: Literal['continuous', 'voice_activity_detection', 'press_to_toggle',
                            'hold_to_record'] = Field(
        'continuous', description=(
            'The recording mode to use. Options include continuous (auto-restart recording after '
            'pause in speech until activation key is pressed again), voice_activity_detection '
            '(stop recording after pause in speech), press_to_toggle (stop recording when '
            'activation key is pressed again), hold_to_record (stop recording when activation key '
            'is released).'))
    # A device name; an int is the numeric index older releases stored, still accepted.
    sound_device: Optional[Union[str, int]] = Field(
        None, json_schema_extra=ui(options_from='sound_devices'),
        description=(
            "The microphone to record from. 系統預設 follows the system's default input device. The "
            "device's name is stored, so it is found again after USB devices are plugged in or out"
            ' (an old numeric device index is still accepted). A device that is not present when '
            'recording starts falls back to the system default.'))
    sample_rate: int = Field(16000, ge=8000, le=48000, json_schema_extra=ui(step=1000, suffix=' Hz'),
        description=(
            'The sample rate in Hz to use for recording.'))
    silence_duration: int = Field(900, ge=100, le=10000, json_schema_extra=ui(
        step=100, suffix=' ms', applies_when=[VAD_RECORDING_MODES]),
        description=(
            'The duration in milliseconds to wait for silence before stopping the recording.'))
    min_duration: int = Field(100, ge=0, le=10000, json_schema_extra=ui(step=50, suffix=' ms'),
        description=(
            'The minimum duration in milliseconds for a recording to be processed. Recordings '
            'shorter than this will be discarded.'))


class PostProcessing(Section):
    writing_key_press_delay: float = Field(0.005, ge=0.0, le=1.0, json_schema_extra=ui(
        step=0.001, decimals=3, suffix=' s', applies_when=[TYPING_INPUT_METHODS]),
        description=(
            'The delay in seconds between each key press when writing the transcribed text.'))
    remove_trailing_period: bool = Field(
        False, description=(
            'Set to true to remove the trailing period from the transcribed text.'))
    add_trailing_space: bool = Field(
        True, description=(
            'Set to true to add a space to the end of the transcribed text.'))
    replacements: Optional[str] = Field(None, json_schema_extra=ui(list='replacements'),
        description=(
            "Deterministic fixes for words the model reliably mis-hears, as 'wrong=>right' pairs "
            'separated by commas. Use only for forms observed in the log: a rule built from a '
            'guessed mis-hearing rewrites text that was never wrong. ASCII patterns match whole '
            "words only and are case-sensitive; a '~' prefix (~cloud code=>Claude Code) makes an "
            'ASCII pattern case-insensitive and lets each space match zero or more whitespace. The'
            ' right-hand side is literal. Full spec: docs/replacements-dsl.md.'))
    collapse_punctuation: bool = Field(
        False, description=(
            'Reduce any run of adjacent punctuation marks (，，  ：：  ：！) to one; a mixed run keeps '
            'its last mark. Ellipses (…… / ...) are untouched. For models that repeat punctuation.'))
    exclamation_to_period: bool = Field(
        False, description=(
            "Replace ！ with 。 (and ! with .). For models that add exclamation marks the speaker's "
            'tone did not call for; it also removes real ones.'))
    cjk_latin_spacing: bool = Field(False, json_schema_extra=ui(applies_when=[HAN_LANGUAGES]),
        description=(
            'Insert one space where a Han character meets a Latin letter or digit (固定式IP -> 固定式 '
            'IP, 第3輪 -> 第 3 輪), and remove any space beside full-width punctuation (IP ， -> IP，).'))
    remove_capitalization: bool = Field(
        False, description=(
            'Set to true to convert the transcribed text to lowercase.'))
    input_method: Literal['pynput', 'ydotool', 'dotool', 'clipboard'] = Field(
        'pynput', description=(
            'The method to use for simulating keyboard input.'))
    opencc_keep: Optional[str] = Field(None, json_schema_extra=ui(
        list='set', applies_when=[OPENCC_LANGUAGES]),
        description=(
            "Comma-separated words OpenCC must leave alone, written in Traditional, e.g. '文件, 參數' "
            '(s2twp turns them into 檔案 and 引數). Both the word and its Simplified form are '
            'shielded, so it works whichever script Whisper emits.'))
    opencc_config: Literal['off', 's2twp', 's2tw', 'tw2sp', 'tw2s'] = Field(
        'off', json_schema_extra=ui(applies_when=[OPENCC_LANGUAGES]),
        description=(
            "Convert the transcription between Chinese variants using OpenCC. Use 's2twp' for "
            "Traditional Chinese with Taiwanese vocabulary, 's2tw' to convert characters only, or "
            "'off' to disable."))


class Misc(Section):
    print_to_terminal: bool = Field(
        True, description=(
            'Set to true to print the script status and transcribed text to the terminal.'))
    hide_status_window: bool = Field(
        False, description=(
            'Set to true to hide the status window during operation.'))
    recording_indicator: bool = Field(
        False, description=(
            'Show a small REC badge at the top centre of the screen while recording. It ignores '
            'all input, so it never takes focus, even under focus-follows-mouse.'))
    noise_on_completion: bool = Field(
        False, description=(
            'Set to true to play a noise after the transcription has been typed out.'))
    save_recordings: int = Field(0, ge=0, le=2147483647, json_schema_extra=ui(step=1),
        description=(
            'Keep the last N recordings as timestamped WAV files under recordings/, with the '
            'transcription time and text in recordings/index.tsv, so a slow or wrong transcription'
            ' can be replayed. 0 disables it.'))


class CorrectionPopup(Section):
    hotkey: str = Field('win+q', json_schema_extra=ui(hotkey='windows'),
        description=(
            'Windows only: global hotkey that opens or closes the correction popup. Press 錄製 and '
            'then the combination, e.g. Win+Q or Ctrl+Alt+Q (modifiers Ctrl/Alt/Shift/Win plus one'
            ' letter, digit or F1-F24). If it cannot be registered (Explorer owns Win+Q until '
            'DisabledHotkeys contains Q), Ctrl+Alt+Q is used instead and a tray notification says '
            'so; the tray action 「啟用 Win+Q」 frees Win+Q. On Linux the window manager binds '
            'bin/whisper-correct instead.'))


class Updates(Section):
    auto_check: bool = Field(
        True, description=(
            'Windows MSI build only: check for a new version shortly after start and every 24 '
            'hours. A new version is only announced (tray notification and the menu item 「更新到 '
            'X.Y.Z…」); nothing is downloaded until you click it and confirm. The tray item 「檢查更新」 '
            'checks on demand either way.'))
    channel: Literal['stable', 'beta'] = Field(
        'stable', description=(
            '穩定版只會收到正式版本；測試版也會收到 -rc.N 版本（例如 0.2.0-rc.1，之後仍會收到正式的 0.2.0）。stable = 穩定版，beta = 測試版；僅'
            ' Windows MSI 版的更新程式使用，儲存設定後（程式會重新啟動）生效。'))


class Config(Section):
    model_options: ModelOptions = Field(default_factory=ModelOptions)
    recording_options: RecordingOptions = Field(default_factory=RecordingOptions)
    post_processing: PostProcessing = Field(default_factory=PostProcessing)
    misc: Misc = Field(default_factory=Misc)
    correction_popup: CorrectionPopup = Field(default_factory=CorrectionPopup)
    updates: Updates = Field(default_factory=Updates)
