# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 3, the live-apply audit: every setting says in its `ui(apply=...)` metadata when a
change takes effect --

  live            read every time it is used: nothing to do after saving;
  reload_backend  read when the transcription backend is built: saving rebuilds it in place;
  restart         read once at start-up: the program has to restart.

A setting without the key fails here; the pinned table below is the review of each setting
(read what consumes it, then decide). Every `live` setting is proven by a test that changes it
and sees the next use pick the change up with nothing rebuilt (the PROOFS map names the proof
of each, one proof per consumer where many settings share a read path).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_apply_metadata
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import config_models  # noqa: E402

LIVE, RELOAD, RESTART = 'live', 'reload_backend', 'restart'

# The review of every setting: path -> (apply, what reads it).
TABLE = {
    'model_options.use_api': (RELOAD, 'a local model exists only while it is off: rebuilt or dropped'),
    'model_options.common.language': (LIVE, 'transcription.transcribe_* per dictation'),
    'model_options.common.temperature': (LIVE, 'transcription.transcribe_* per dictation'),
    'model_options.common.initial_prompt': (LIVE, 'transcription.transcribe_* per dictation'),
    'model_options.common.hotwords': (LIVE, 'transcription.transcribe_* per dictation'),
    'model_options.api.model': (LIVE, 'transcribe_api builds a client per call'),
    'model_options.api.base_url': (LIVE, 'transcribe_api builds a client per call'),
    'model_options.api.api_key': (LIVE, 'OPENAI_API_KEY, read per call (set by saving)'),
    'model_options.local.model': (RELOAD, 'faster-whisper WhisperModel(...) at build'),
    'model_options.local.device': (RELOAD, 'faster-whisper WhisperModel(...) at build'),
    'model_options.local.compute_type': (RELOAD, 'faster-whisper WhisperModel(...) at build'),
    'model_options.local.condition_on_previous_text': (LIVE, 'transcribe_local per dictation'),
    'model_options.local.vad_filter': (LIVE, 'transcribe_local / whisper.cpp request field'),
    'model_options.local.without_timestamps': (LIVE, 'transcribe_local per dictation'),
    'model_options.local.model_path': (RELOAD, 'faster-whisper WhisperModel(...) at build'),
    'model_options.local.backend': (RELOAD, 'which engine create_local_model builds'),
    'model_options.whispercpp.server_path': (RELOAD, 'whisper-server command line'),
    'model_options.whispercpp.model_path': (RELOAD, 'whisper-server command line (-m)'),
    'model_options.whispercpp.vad_model_path': (RELOAD, 'whisper-server command line (-vm)'),
    'model_options.whispercpp.device': (RELOAD, 'whisper-server command line (-ng)'),
    'model_options.whispercpp.flash_attn': (RELOAD, 'whisper-server command line (-fa/-nfa)'),
    'model_options.whispercpp.threads': (RELOAD, 'whisper-server command line (-t)'),
    'model_options.whispercpp.stream_precision': (RELOAD, 'whisper-server command line (-m) (#208)'),
    'model_options.whispercpp.suppress_nst': (LIVE, 'whisper.cpp request field, per dictation'),
    'model_options.whispercpp.extra_args': (RELOAD, 'whisper-server command line'),
    'recording_options.activation_key': (LIVE, 'KeyListener.update_activation_keys'),
    'recording_options.input_backend': (RESTART, 'KeyListener picks its backend in __init__'),
    'recording_options.recording_mode': (LIVE, 'main activation + result thread, per recording'),
    'recording_options.sound_device': (LIVE, 'result thread resolves it per recording'),
    'recording_options.normalise_audio': (LIVE, 'transcription.levelled per engine call (#83)'),
    'recording_options.sample_rate': (LIVE, 'no consumer (fixed 16 kHz; not in the window)'),
    'recording_options.silence_duration': (LIVE, 'result thread, per recording'),
    'recording_options.min_duration': (LIVE, 'result thread, per recording'),
    'recording_options.max_duration': (LIVE, 'result thread, per recording (0.2.1 #60)'),
    'recording_options.use_previous_context': (LIVE, 'continuous recorder, per session'),
    'post_processing.input_method': (RESTART, 'InputSimulator.__init__'),
    'post_processing.writing_key_press_delay': (LIVE, 'InputSimulator.typewrite per paste'),
    'post_processing.paste_key_hold_ms': (LIVE, 'WindowsRoute.press_paste per paste (#184)'),
    'post_processing.exact_replace': (LIVE, 'InputSimulator._exact_replacer per paste (#85)'),
    'post_processing.remove_trailing_period': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.add_trailing_space': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.collapse_punctuation': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.exclamation_to_period': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.fullwidth_comma': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.numerals_to_digits': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.cjk_latin_spacing': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.remove_capitalization': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.replacements': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.opencc_keep': (LIVE, 'post_process_transcription per dictation'),
    'post_processing.opencc_config': (LIVE, 'post_process_transcription per dictation'),
    'misc.print_to_terminal': (LIVE, 'ConfigManager.console_print per message'),
    'misc.status_indicator': (LIVE, 'main.apply_status_indicator creates / removes the label'),
    'misc.status_position': (LIVE, 'RecIndicator reads it every time a label is shown'),
    'misc.playful_status_text': (LIVE, 'RecIndicator reads it every time Transcribing starts'),
    'misc.status_opacity': (LIVE, 'RecIndicator reads it at every paint'),
    'misc.status_style': (LIVE, 'RecIndicator reads it every time a label is shown'),       # #255
    'misc.status_style_custom': (LIVE, 'with misc.status_style (label_style.style_from)'),
    'misc.status_waveform': (LIVE, 'with misc.status_style (label_style.style_from)'),
    'misc.status_ripples': (LIVE, 'with misc.status_style (label_style.style_from)'),
    'misc.status_ripple_waves': (LIVE, 'with misc.status_style (label_style.style_from)'),
    'misc.status_ripples_follow_voice': (LIVE, 'with misc.status_style (label_style.style_from)'),
    'misc.transcript_font': (LIVE, 'RecIndicator reads it every time the transcript box is placed'),
    'misc.transcript_typing_ms': (LIVE, 'RecIndicator reads it every time the transcript box is placed'),
    'misc.streaming_partials': (LIVE, 'streaming_partials.start_for_take reads it per recording'),
    'misc.whisper_stream_preview': (LIVE, 'result_thread.start_preview reads it per recording; '
                                          'main._preview_changes_engine for whisper-server (#208)'),
    'misc.noise_on_completion': (LIVE, 'main.on_transcription_complete per dictation'),
    'misc.save_recordings': (LIVE, 'transcription.transcribe per dictation'),
    'misc.recording_quality': (LIVE, 'result_thread.capture_rate reads it per recording (#247)'),
    'misc.recordings_dir': (RESTART, 'app_paths.configure at start-up'),
    'misc.log_dir': (RESTART, 'app_paths.configure at start-up; the server log opens at build'),
    'misc.ui_language': (RESTART, 'i18n.apply before any window exists'),
    'misc.transcripts_low_priority': (LIVE, 'TranscriptQueue asks it when a job starts (#79)'),
    'misc.capture_max_hours': (LIVE, 'ProgramRecording asks it when a recording starts (#376)'),
    'correction_popup.hotkey': (LIVE, 'the hotkey controller re-registers it'),
    'correction_popup.history_length': (LIVE, 'CorrectionState.reload reads it per reload'),
    'updates.auto_check': (LIVE, 'UpdateController.apply_settings starts / stops its timers (#209)'),
    'updates.channel': (LIVE, 'UpdateController.apply_settings switches the updater (#209)'),
}


class EverySettingSaysWhenItApplies(unittest.TestCase):
    def paths(self):
        return ['.'.join(keys) for keys in config_models.setting_paths()]

    def test_every_setting_has_a_valid_apply(self):
        paths = self.paths()
        self.assertGreater(len(paths), 40, 'control: the settings were walked')
        missing = [p for p in paths
                   if config_models.field_meta(p.split('.')).get('apply') not in
                   ('live', 'reload_backend', 'restart')]
        self.assertEqual(missing, [])

    def test_the_review_table_is_the_models_and_covers_all_of_them(self):
        got = {p: config_models.field_meta(p.split('.')).get('apply') for p in self.paths()}
        self.assertEqual(len(TABLE), 77)     # control: the review covers all 77 (#376: +1, #85: +1, #255: +6, #247: +1, #208: +1,0.2.1 #60: +1, 0.2.2 #70: +1, #10: +1, fullwidth_comma: +1, #66: +1, #83: +1, #79: +1, #89: +1, 2026-12-14: +1, #71: +1, #5 numerals_to_digits: +1, #184 paste_key_hold_ms: +1)
        self.assertEqual(got, {p: level for p, (level, _why) in TABLE.items()})

    def test_the_levels_are_ordered_weakest_to_strongest(self):
        self.assertEqual(config_models.APPLY_LEVELS, (LIVE, RELOAD, RESTART))

    def test_strongest_apply_picks_the_strongest_changed_setting(self):
        f = config_models.strongest_apply
        self.assertIsNone(f([]))
        self.assertEqual(f(['misc.print_to_terminal']), LIVE)
        self.assertEqual(f(['misc.print_to_terminal', 'model_options.local.model']), RELOAD)
        self.assertEqual(f(['model_options.local.model', 'misc.ui_language',
                            'misc.print_to_terminal']), RESTART)

    def test_strongest_apply_ignores_an_unknown_key(self):
        # a key the models do not know (kept as it is) needs nothing
        self.assertIsNone(config_models.strongest_apply(['misc.some_future_key']))

    def test_the_ui_docstring_documents_the_key(self):
        self.assertIn('apply', config_models.ui.__doc__)
        for level in config_models.APPLY_LEVELS:
            self.assertIn(level, config_models.ui.__doc__)


# -- the proofs: a change is seen by the next use, with nothing rebuilt ------------------------

# live setting -> the proofs (test methods of this file, or 'module:Class.method' of another
# test file) that change it and watch the next use pick it up. One proof serves every setting
# that shares a consumer; the consumer is named in TABLE above.
API = 'test_apply_metadata:ApiRequest.test_each_call_reads_the_settings_again'
API_KEY = 'test_apply_metadata:ApiRequest.test_the_api_key_is_read_from_the_environment_per_call'
LOCAL = 'test_apply_metadata:LocalDecode.test_each_call_reads_the_settings_again'
WCPP = 'test_apply_metadata:WhisperCppRequest.test_request_options_are_adopted_without_a_restart'
POST = 'test_apply_metadata:PostProcessing.test_each_dictation_reads_the_option_again'
KEEP = 'test_apply_metadata:PostProcessing.test_the_keep_list_is_read_again_too'
RECORDING = 'test_apply_metadata:RecordingSettings.test_each_recording_reads_the_settings_again'
PROOFS = {
    'model_options.common.language': (API, LOCAL, WCPP),
    'model_options.common.temperature': (API, LOCAL, WCPP),
    'model_options.common.initial_prompt': (API, LOCAL),
    'model_options.common.hotwords': (API, LOCAL, WCPP),
    'model_options.api.model': (API,),
    'model_options.api.base_url': (API,),
    'model_options.api.api_key': (API_KEY,),
    'model_options.local.condition_on_previous_text': (LOCAL,),
    'model_options.local.vad_filter': (LOCAL, WCPP),
    'model_options.local.without_timestamps': (LOCAL,),
    'model_options.whispercpp.suppress_nst': (WCPP,),
    'recording_options.activation_key':
        ('test_apply_metadata:Listener.test_the_activation_chord_is_reloaded_in_place',),
    'recording_options.recording_mode':
        ('test_apply_metadata:Misc.test_the_recording_mode_picks_the_thread_per_recording',),
    'recording_options.sound_device': (RECORDING,),
    'recording_options.normalise_audio':
        ('test_audio_gain:Backends.test_the_setting_is_read_again_for_every_take',),
    'recording_options.sample_rate': ('test_apply_metadata:Misc.test_sample_rate_has_no_consumer',),
    'recording_options.silence_duration': (RECORDING,),
    'recording_options.min_duration': (RECORDING,),
    'recording_options.max_duration': (RECORDING,),
    'recording_options.use_previous_context':
        ('test_continuous_recording:E_Context_only_when_the_setting_is_on.'
         'test_with_the_setting_on_each_segment_gets_the_text_before_it',),
    'post_processing.writing_key_press_delay':
        ('test_apply_metadata:Typing.test_the_key_delay_is_read_per_paste',),
    'post_processing.paste_key_hold_ms':
        ('test_paste_hold:TheHeldChord.test_the_setting_is_read_for_each_paste',),
    'post_processing.exact_replace':
        ('test_exact_replace:TheSetting.test_it_is_read_for_each_paste',),
    **{f'post_processing.{name}': (POST,) for name in (
        'remove_trailing_period', 'add_trailing_space', 'collapse_punctuation',
        'exclamation_to_period', 'cjk_latin_spacing', 'remove_capitalization', 'replacements',
        'opencc_config', 'fullwidth_comma', 'numerals_to_digits')},
    'post_processing.opencc_keep': (KEEP,),
    'misc.print_to_terminal': ('test_apply_metadata:Misc.test_console_output_follows_the_setting',),
    'misc.status_indicator':
        ('test_apply_metadata:Misc.test_the_status_indicator_follows_the_setting',),
    'misc.status_position':
        ('test_status_position:TheLabel.test_the_default_reads_the_setting',),
    'misc.playful_status_text':
        ('test_status_phrases:TheLabel.test_the_default_reads_the_setting',),
    'misc.status_opacity':
        ('test_status_opacity:TheLabel.test_the_default_reads_the_setting',),
    **{f'misc.{key}': ('test_style_settings:TheLabel.test_the_default_reads_the_settings',)
       for key in ('status_style', 'status_style_custom', 'status_waveform', 'status_ripples',
                   'status_ripple_waves', 'status_ripples_follow_voice')},
    'misc.transcript_font':
        ('test_transcript_box:E_Font.test_the_default_source_is_the_setting',),
    'misc.transcript_typing_ms':
        ('test_transcript_box:N_TypingSetting.test_a_change_applies_to_the_next_text_without_a_restart',),
    'misc.streaming_partials':
        ('test_streaming_partials:StartForTake.test_each_take_reads_the_setting_again',),
    'misc.whisper_stream_preview':
        ('test_whisper_stream:StartForTake.test_each_take_reads_the_setting_again',
         'test_whisper_stream_wcpp:Choice.'
         'test_each_recording_reads_the_setting_and_the_language_again'),
    'misc.noise_on_completion': ('test_apply_metadata:Misc.test_the_beep_follows_the_setting',),
    'misc.save_recordings':
        ('test_apply_metadata:Misc.test_saving_recordings_follows_the_setting',),
    'misc.recording_quality':
        ('test_capture:Recorders.test_without_a_kept_original_the_microphone_is_opened_at_16k',),
    'misc.capture_max_hours':
        ('test_program_recording:TheRoom.test_the_longest_time_is_asked_at_each_start',),
    'misc.transcripts_low_priority':
        ('test_transcript_queue:LowPriority.test_the_setting_is_asked_when_a_job_starts',),
    'correction_popup.hotkey': ('test_winq_settings:Panel.test_a_hotkey_edit_re_registers_live',),
    'correction_popup.history_length':
        ('test_correction_history:LimitFromTheSetting.test_the_setting_is_read_again_on_every_reload',),
    'updates.auto_check':
        ('test_updates_tab:AppliedLive.test_turning_it_off_stops_both',
         'test_updates_tab:AppliedLive.test_turning_it_on_starts_the_first_check_and_the_daily_timer',
         'test_apply_dispatch:Dispatch.test_an_update_setting_reaches_the_update_controller'),
    'updates.channel':
        ('test_updates_tab:AppliedLive.test_an_rc_announced_on_beta_is_withdrawn_when_stable_is_chosen',
         'test_updates_tab:AppliedLive.test_the_next_check_uses_the_new_channel',
         'test_apply_dispatch:Dispatch.test_an_update_setting_reaches_the_update_controller'),
}


def resolve(proof):
    """The test method a PROOFS entry names, or None."""
    import importlib
    module_name, _, rest = proof.partition(':')
    try:
        node = importlib.import_module(module_name)
        for part in rest.split('.'):
            node = getattr(node, part)
    except (ImportError, AttributeError):
        return None
    return node


class EveryLiveSettingHasAProof(unittest.TestCase):
    def live_paths(self):
        return {p for p, (level, _why) in TABLE.items() if level == LIVE}

    def test_every_live_setting_names_a_proof_and_nothing_else_does(self):
        self.assertGreater(len(self.live_paths()), 30, 'control: the live settings were counted')
        self.assertEqual(set(PROOFS), self.live_paths())

    def test_every_named_proof_exists(self):
        names = {proof for proofs in PROOFS.values() for proof in proofs}
        self.assertGreater(len(names), 10, 'control: proofs were collected')
        self.assertEqual([n for n in names if not callable(resolve(n))], [])

    def test_the_resolver_finds_a_real_proof_and_refuses_a_made_up_one(self):
        self.assertTrue(
            callable(resolve('test_apply_metadata:Misc.test_the_beep_follows_the_setting')))
        self.assertIsNone(resolve('test_apply_metadata:Misc.test_nothing_of_the_kind'))


import numpy as np  # noqa: E402
from unittest import mock  # noqa: E402

import test_continuous_recording as tcr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(16000, dtype=np.int16)


class Configured(unittest.TestCase):
    """A ConfigManager holding the schema defaults; `change()` is what saving does to it."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)

    def change(self, path, value):
        *parents, leaf = path.split('.')
        node = self.cm.config
        for key in parents:
            node = node[key]
        node[leaf] = value


class ApiRequest(Configured):
    def request(self):
        from whisperwriter import transcription
        with mock.patch.object(transcription, 'OpenAI') as client_class, \
                mock.patch.object(transcription, '_wav_bytes', return_value=b'wav'):
            transcriptions = client_class.return_value.audio.transcriptions
            plain, raw = transcriptions.create, transcriptions.with_raw_response.create
            plain.return_value.text = 'ok'              # OpenAI itself
            raw.return_value.parse.return_value.text = 'ok'   # a self-hosted server (#47)
            raw.return_value.headers = {}
            transcription.transcribe_api(AUDIO)
        create = raw if raw.call_args else plain
        return client_class.call_args.kwargs, create.call_args.kwargs

    def seen(self):
        client, call = self.request()
        return (client['base_url'], call['model'], call['language'], call['temperature'],
                call['prompt'], (call['extra_body'] or {}).get('hotwords'))

    def test_each_call_reads_the_settings_again(self):
        self.change('model_options.api.base_url', 'http://10.0.0.5:8080/v1')
        before = self.seen()
        self.change('model_options.api.base_url', 'http://10.0.0.6:8080/v1')
        self.change('model_options.api.model', 'other-model')
        self.change('model_options.common.language', 'zh')
        self.change('model_options.common.temperature', 0.4)
        self.change('model_options.common.initial_prompt', 'a prompt')
        self.change('model_options.common.hotwords', 'Kafka, Docker')
        after = self.seen()                                  # no client kept in between
        self.assertEqual(before, ('http://10.0.0.5:8080/v1', 'whisper-1', None, 0.0, None, None))
        self.assertEqual(after, ('http://10.0.0.6:8080/v1', 'other-model', 'zh', 0.4, 'a prompt',
                                 'Kafka, Docker'))

    def test_the_api_key_is_read_from_the_environment_per_call(self):
        # Saving puts the key in OPENAI_API_KEY (settings_window.apply_settings); the client
        # built for the next call has it. Only these fake values are ever compared.
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-first'}):
            first = self.request()[0]['api_key']
            os.environ['OPENAI_API_KEY'] = 'sk-second'
            second = self.request()[0]['api_key']
        self.assertEqual((first, second), ('sk-first', 'sk-second'))


class FakeSegment:
    def __init__(self, text):
        self.text = text


class FakeModel:
    """A faster-whisper model that remembers how it was asked."""

    def __init__(self):
        self.calls = []

    def transcribe(self, **kwargs):
        self.calls.append(kwargs)
        return [FakeSegment('x')], None


class LocalDecode(Configured):
    def test_each_call_reads_the_settings_again(self):
        from whisperwriter import transcription
        model = FakeModel()
        transcription.transcribe_local(AUDIO, model)
        self.change('model_options.common.language', 'ja')
        self.change('model_options.common.temperature', 0.2)
        self.change('model_options.common.initial_prompt', 'prompt')
        self.change('model_options.common.hotwords', 'Kafka')
        self.change('model_options.local.condition_on_previous_text', False)
        self.change('model_options.local.vad_filter', True)
        self.change('model_options.local.without_timestamps', True)
        transcription.transcribe_local(AUDIO, model)         # the same model object
        first, second = model.calls
        for key, before, after in (
                ('language', None, 'ja'), ('initial_prompt', None, 'prompt'),
                ('hotwords', None, 'Kafka'), ('condition_on_previous_text', True, False),
                ('vad_filter', False, True), ('without_timestamps', False, True)):
            self.assertEqual((first[key], second[key]), (before, after), key)
        self.assertEqual((first['temperature'][0], second['temperature'][0]), (0.0, 0.2))


class FakeWhisperCpp:
    """What transcribe_local needs of the whisper.cpp backend: .opts, update_options, transcribe."""

    def __init__(self, opts):
        self.opts = opts
        self.adopted = []

    def update_options(self, opts):
        self.adopted.append(opts)
        self.opts = opts

    def transcribe(self, audio, rate):
        return 'x'


class WhisperCppRequest(Configured):
    def setUp(self):
        super().setUp()
        # real VAD model files: a VAD path that is not a file means no VAD (0.2.1 #59)
        import tempfile
        if not hasattr(self, 'vad_dir'):
            self.vad_dir = tempfile.TemporaryDirectory()
            self.addCleanup(self.vad_dir.cleanup)
            for name in ('vad.bin', 'other-vad.bin'):
                open(os.path.join(self.vad_dir.name, name), 'wb').close()
        self.change('model_options.local.backend', 'whispercpp')
        self.change('model_options.whispercpp.server_path', 'whisper-server')
        self.change('model_options.whispercpp.model_path', 'model.bin')
        self.change('model_options.whispercpp.vad_model_path',
                    os.path.join(self.vad_dir.name, 'vad.bin'))

    def opts(self):
        from whisperwriter import whispercpp_backend
        return whispercpp_backend.parse_options(ConfigManager.get_config_section('model_options'))

    def test_request_options_are_adopted_without_a_restart(self):
        from whisperwriter import transcription
        from whisperwriter import whispercpp_backend as wcpp
        backend = FakeWhisperCpp(self.opts())
        before = backend.opts
        self.change('model_options.common.language', 'zh')
        self.change('model_options.common.temperature', 0.4)
        self.change('model_options.common.hotwords', 'Kafka')
        self.change('model_options.local.vad_filter', True)
        self.change('model_options.whispercpp.suppress_nst', False)
        transcription.transcribe_local(AUDIO, backend)       # the same backend object
        after, = backend.adopted
        for key, was, now in (('language', 'auto', 'zh'), ('temperature', 0.0, 0.4),
                              ('hotwords', '', 'Kafka'), ('vad', False, True),
                              ('suppress_nst', True, False)):
            self.assertEqual((before[key], after[key]), (was, now), key)
        # none of them is a server flag, so adopting them restarts nothing
        self.assertEqual(wcpp.build_server_command(after, 0), wcpp.build_server_command(before, 0))

    def test_the_backend_settings_do_change_the_server_command(self):
        # the other half of the audit: these are read when the server starts
        from whisperwriter import whispercpp_backend as wcpp
        base = wcpp.build_server_command(self.opts(), 0)
        for path, value in (('server_path', 'other-server'), ('model_path', 'other.bin'),
                            ('vad_model_path', os.path.join(self.vad_dir.name, 'other-vad.bin')),
                            ('device', 'cpu'),
                            ('flash_attn', 'on'), ('threads', 32),     # over what automatic gives
                            ('extra_args', '-dev 1')):
            with self.subTest(path):
                self.setUp()
                self.change(f'model_options.whispercpp.{path}', value)
                self.assertNotEqual(wcpp.build_server_command(self.opts(), 0), base)


SAMPLES = {
    # option -> (value, text, result with the option off, result with it on)
    'remove_trailing_period': (True, 'ok.', 'ok. ', 'ok '),
    'add_trailing_space': (False, 'ok', 'ok ', 'ok'),
    'collapse_punctuation': (True, '好，，', '好，， ', '好， '),
    'exclamation_to_period': (True, 'ok!', 'ok! ', 'ok. '),
    # on by default: here the "off" column is the default and the changed value turns it off
    'fullwidth_comma': (False, 'Docker, 然後', 'Docker，然後 ', 'Docker, 然後 '),
    'numerals_to_digits': (False, '等五分鐘', '等5分鐘 ', '等五分鐘 '),     # on by default too
    'cjk_latin_spacing': (True, '固定式IP', '固定式IP ', '固定式 IP '),
    'remove_capitalization': (True, 'OK', 'OK ', 'ok '),
    'replacements': ('Darker=>Docker', 'Darker', 'Darker ', 'Docker '),
    'opencc_config': ('s2twp', '软件', '软件 ', '軟體 '),
}


class PostProcessing(Configured):
    def run_text(self, text):
        from whisperwriter import transcription
        with mock.patch.object(transcription, '_say'):
            return transcription.post_process_transcription(text)

    def test_each_dictation_reads_the_option_again(self):
        self.assertGreater(len(SAMPLES), 7, 'control: the options are exercised')
        for name, (value, text, off, on) in SAMPLES.items():
            with self.subTest(name):
                path = f'post_processing.{name}'
                was = self.cm.config['post_processing'][name]     # the default
                self.assertEqual(self.run_text(text), off)
                self.change(path, value)
                self.assertEqual(self.run_text(text), on)    # no rebuild in between
                self.change(path, was)
                self.assertEqual(self.run_text(text), off)

    def test_the_keep_list_is_read_again_too(self):
        self.change('post_processing.opencc_config', 's2twp')
        self.assertEqual(self.run_text('文件'), '檔案 ')
        self.change('post_processing.opencc_keep', '文件')
        self.assertEqual(self.run_text('文件'), '文件 ')


class Typing(Configured):
    def test_the_key_delay_is_read_per_paste(self):
        from whisperwriter import input_simulation
        typist = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
        typist.input_method = 'pynput'
        typist.last_paste = mock.Mock()
        with mock.patch.object(typist, '_type_with_pynput') as type_text, \
                mock.patch.object(input_simulation.session_lock, 'is_locked', lambda: None):
            typist.typewrite('hello')
            self.change('post_processing.writing_key_press_delay', 0.05)
            typist.typewrite('hello')
        self.assertEqual([call.args[1] for call in type_text.call_args_list], [0.005, 0.05])


class Listener(Configured):
    def test_the_activation_chord_is_reloaded_in_place(self):
        from whisperwriter import key_listener
        listener = key_listener.KeyListener.__new__(key_listener.KeyListener)
        listener.update_activation_keys()
        before = listener.key_chord.keys
        self.change('recording_options.activation_key', 'f13')
        listener.update_activation_keys()                    # the same listener object
        self.assertEqual(listener.key_chord.keys, {key_listener.KeyCode.F13})
        self.assertNotEqual(before, listener.key_chord.keys)


class RecordingSettings(tcr.Base):
    """Recorders built one after the other, the settings changed in between (no restart)."""

    def play(self, segments):
        s = tcr.Stream()
        script = []
        for _ in range(segments):
            script += s.segment()
        recorder = self.start(script)
        tcr.wait_until(lambda: self.audio.exhausted.is_set(), 'the script to play')
        recorder.stop_recording()
        self.finish(recorder)

    def test_each_recording_reads_the_settings_again(self):
        options = self.cm.config['recording_options']
        asked = []
        with mock.patch.object(tcr.rt_mod, 'resolve_input_device',
                               lambda value: asked.append(value)):
            self.play(2)
            self.assertEqual((len(self.results), asked), (2, [None]))   # 100 ms silence: 2 cuts
            options['silence_duration'] = 3000
            options['sound_device'] = 'USB Mic'
            self.play(2)
            self.assertEqual((len(self.results), asked), (1, [None, 'USB Mic']))   # one segment
            options['silence_duration'] = 100
            options['min_duration'] = 5000
            self.play(1)
            self.assertEqual(self.results, [])               # shorter than min_duration: dropped
            options['min_duration'] = 100
            options['max_duration'] = 0
            self.play(2)
            self.assertEqual(len(self.results), 2)
            options['max_duration'] = 210                    # 7 frames: a segment is cut short
            self.play(2)
            self.assertEqual(len(self.results), 3)           # 0.2.1 #60: one more cut


class Misc(Configured):
    def test_sample_rate_has_no_consumer(self):
        # Recording is always 16 kHz (config_models.SAMPLE_RATE) and the setting is not in the
        # window, so nothing can change it through a save; "live" is the honest label of a
        # value nothing reads.
        from whisperwriter import result_thread
        from whisperwriter import transcription
        for module in (result_thread, transcription):
            with open(module.__file__, encoding='utf-8') as f:
                self.assertNotIn("'sample_rate'", f.read(), module.__name__)

    def test_the_recording_mode_picks_the_thread_per_recording(self):
        from whisperwriter import main

        class FakeThread:
            def __init__(self, model):
                self.statusSignal = self.resultSignal = self.finished = mock.Mock()
                self.timingSignal = mock.Mock()
                self.sessionEndedSignal = mock.Mock()       # #75: the continuous recorder's

            def isRunning(self):
                return False

            def start(self):
                pass

        host = mock.Mock()
        host.result_thread = None
        host.rec_indicator = None
        host.local_model = 'MODEL'
        with mock.patch.object(main, 'ResultThread', type('One', (FakeThread,), {})), \
                mock.patch.object(main, 'ContinuousRecorder', type('Many', (FakeThread,), {})):
            main.WhisperWriterApp.start_result_thread(host)
            first = type(host.result_thread).__name__
            host.result_thread = None
            self.change('recording_options.recording_mode', 'press_to_toggle')
            main.WhisperWriterApp.start_result_thread(host)
            second = type(host.result_thread).__name__
        self.assertEqual((first, second), ('Many', 'One'))
        # #376: the small label of a recording hears of each dictation, also with the status label off
        self.assertIn(mock.call(host.capture_label.dictation),
                      host.result_thread.statusSignal.connect.call_args_list)

    def test_console_output_follows_the_setting(self):
        self.change('misc.print_to_terminal', True)
        with mock.patch('builtins.print') as printed:
            ConfigManager.console_print('one')
            self.change('misc.print_to_terminal', False)
            ConfigManager.console_print('two')
            self.change('misc.print_to_terminal', True)
            ConfigManager.console_print('three')
        self.assertEqual([c.args[0] for c in printed.call_args_list], ['one', 'three'])

    def test_the_status_indicator_follows_the_setting(self):
        from whisperwriter import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        host.rec_indicator = None
        with mock.patch.object(main, 'RecIndicator') as label:
            host.apply_status_indicator()
            shown = host.rec_indicator
            self.change('misc.status_indicator', False)
            host.apply_status_indicator()
            gone = host.rec_indicator
        self.assertEqual((shown is label.return_value, gone), (True, None))

    def test_the_beep_follows_the_setting(self):
        from whisperwriter import main
        host = mock.Mock()
        player = host.chime.play             # rc.6 item 14: the app's own chime, not audioplayer
        with mock.patch.object(ConfigManager, 'console_print'):
            main.WhisperWriterApp.on_transcription_complete(host, 'text')
            silent = player.call_count
            self.change('misc.noise_on_completion', True)
            main.WhisperWriterApp.on_transcription_complete(host, 'text')
        self.assertEqual((silent, player.call_count), (0, 1))

    def test_saving_recordings_follows_the_setting(self):
        from whisperwriter import transcription
        saved = []
        with mock.patch.object(transcription, 'save_recording',
                               side_effect=lambda audio, keep, *args: saved.append(keep) or 'a.wav'), \
                mock.patch.object(transcription, 'log_recording'), \
                mock.patch.object(transcription, 'transcribe_local', return_value='x'), \
                mock.patch.object(transcription, '_say'):
            transcription.transcribe(AUDIO)
            self.change('misc.save_recordings', 3)
            transcription.transcribe(AUDIO)
            self.change('misc.save_recordings', 0)
            transcription.transcribe(AUDIO)
            self.assertTrue(transcription.finish_recordings(20))    # written by its own thread (#247)
        self.assertEqual(saved, [3])


if __name__ == '__main__':
    unittest.main()
