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
from typing import Optional

from pydantic import BaseModel, ConfigDict


class Section(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True, validate_default=True)


class Common(Section):
    language: Optional[str] = None
    temperature: float = 0.0
    initial_prompt: Optional[str] = None
    hotwords: Optional[str] = None


class Api(Section):
    model: str = 'whisper-1'
    base_url: str = 'https://api.openai.com/v1'
    api_key: Optional[str] = None


class Local(Section):
    model: str = 'base'
    device: str = 'auto'
    compute_type: str = 'default'
    condition_on_previous_text: bool = True
    vad_filter: bool = False
    without_timestamps: bool = False
    model_path: Optional[str] = None
    backend: str = 'ctranslate2'


class WhisperCpp(Section):
    server_path: Optional[str] = None
    model_path: Optional[str] = None
    vad_model_path: Optional[str] = None
    use_gpu: bool = True
    flash_attn: str = 'auto'
    threads: int = 4
    suppress_nst: bool = True
    extra_args: Optional[str] = None


class ModelOptions(Section):
    use_api: bool = False
    common: Common = Common()
    api: Api = Api()
    local: Local = Local()
    whispercpp: WhisperCpp = WhisperCpp()


class RecordingOptions(Section):
    activation_key: str = 'ctrl+shift+space'
    input_backend: str = 'auto'
    recording_mode: str = 'continuous'
    sound_device: Optional[str] = None
    sample_rate: int = 16000
    silence_duration: int = 900
    min_duration: int = 100


class PostProcessing(Section):
    writing_key_press_delay: float = 0.005
    remove_trailing_period: bool = False
    add_trailing_space: bool = True
    replacements: Optional[str] = None
    collapse_punctuation: bool = False
    exclamation_to_period: bool = False
    cjk_latin_spacing: bool = False
    remove_capitalization: bool = False
    input_method: str = 'pynput'
    opencc_keep: Optional[str] = None
    opencc_config: str = 'off'


class Misc(Section):
    print_to_terminal: bool = True
    hide_status_window: bool = False
    recording_indicator: bool = False
    noise_on_completion: bool = False
    save_recordings: int = 0


class CorrectionPopup(Section):
    hotkey: str = 'win+q'


class Updates(Section):
    auto_check: bool = True
    channel: str = 'stable'


class Config(Section):
    model_options: ModelOptions = ModelOptions()
    recording_options: RecordingOptions = RecordingOptions()
    post_processing: PostProcessing = PostProcessing()
    misc: Misc = Misc()
    correction_popup: CorrectionPopup = CorrectionPopup()
    updates: Updates = Updates()
