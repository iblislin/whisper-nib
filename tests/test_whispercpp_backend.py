# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the whisper.cpp backend (src/whispernib/whispercpp_backend.py) and its wiring in transcription.

Run:  QT_QPA_PLATFORM=offscreen \
          ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispercpp_backend

The lifecycle tests start tests/fake_whisper_server.py as the "whisper-server" binary, so
nothing here needs whisper.cpp, a model or a GPU, and no audio but synthetic silence is
sent. transcription.transcribe() is never called (it saves recordings).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import http.client
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import wave
from email.parser import BytesParser
from email.policy import HTTP
from unittest import mock

import numpy as np
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import api_watch  # noqa: E402
from whispernib import transcription  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402
from whispernib import whispercpp_tokens  # noqa: E402
from test_whispercpp_tokens import small_vocabulary_tokens, write_ggml  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

FAKE = os.path.join(REPO, 'tests', 'fake_whisper_server.py')
SILENCE = np.zeros(16000, dtype=np.int16)
# A real (empty) VAD model file: a configured VAD path that is not a file means no VAD
# (0.2.1 #59), so every test that expects -vm needs one that exists.
_VAD_DIR = tempfile.TemporaryDirectory()
SILERO = os.path.join(_VAD_DIR.name, 'ggml-silero.bin')
open(SILERO, 'wb').close()


def model_options(**whispercpp):
    # condition_on_previous_text off: these tests pin the prompt-only -mc (N + 1), which is
    # where the token count matters; the on case has tests of its own (MaxContext)
    section = {'server_path': '/opt/whisper-server', 'model_path': '/m/ggml-q8_0.bin'}
    section.update(whispercpp)
    return {'whispercpp': section,
            'local': {'vad_filter': True, 'backend': 'whispercpp',
                      'condition_on_previous_text': False},
            'common': {'language': 'zh', 'temperature': 0.0, 'hotwords': ' Kafka, Docker '}}


def quiet(_msg):
    pass


class ParseOptions(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.object(wcpp.cpu_threads, 'automatic', return_value=7):
            o = wcpp.parse_options(model_options())
        self.assertEqual(o['threads'], 7)
        self.assertTrue(o['use_gpu'])
        self.assertTrue(o['suppress_nst'])
        self.assertEqual(o['extra_args'], [])
        self.assertIsNone(o['vad_model_path'])
        self.assertFalse(o['vad'], 'no VAD model -> no VAD even with vad_filter on')
        self.assertEqual(o['language'], 'zh')
        self.assertEqual(o['hotwords'], 'Kafka, Docker', 'hotwords are stripped, as the iOS export does')

    def test_vad_needs_model_and_vad_filter(self):
        mo = model_options(vad_model_path=SILERO)
        self.assertTrue(wcpp.parse_options(mo)['vad'])
        mo['local']['vad_filter'] = False
        self.assertFalse(wcpp.parse_options(mo)['vad'])

    def test_a_vad_model_that_is_not_a_file_means_no_vad(self):
        # 0.2.1 #59: whisper-server never gets -vm <missing>; one log line names the file only
        import contextlib
        missing = os.path.join(_VAD_DIR.name, 'private-dir', 'ggml-silero-gone.bin')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            o = wcpp.parse_options(model_options(vad_model_path=missing))
        self.assertIsNone(o['vad_model_path'])
        self.assertFalse(o['vad'])
        self.assertNotIn('-vm', wcpp.build_server_command(o, 1))
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('ggml-silero-gone.bin', lines[0])
        self.assertNotIn('private-dir', lines[0])
        self.assertNotIn(_VAD_DIR.name, lines[0])

    def test_an_existing_vad_model_is_used_and_logs_nothing(self):
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            o = wcpp.parse_options(model_options(vad_model_path=SILERO))
        self.assertEqual(o['vad_model_path'], SILERO)
        self.assertTrue(o['vad'])
        self.assertEqual(out.getvalue(), '')

    def test_unset_language_is_auto_not_the_servers_english_default(self):
        mo = model_options()
        mo['common']['language'] = None
        self.assertEqual(wcpp.parse_options(mo)['language'], 'auto')

    def test_missing_hotwords_is_empty_prompt(self):
        mo = model_options()
        mo['common']['hotwords'] = None
        self.assertEqual(wcpp.parse_options(mo)['hotwords'], '')

    def test_required_paths(self):
        for key in ('server_path', 'model_path'):
            mo = model_options(**{key: None})
            with self.assertRaisesRegex(wcpp.WhisperCppError, key):
                wcpp.parse_options(mo)

    def test_automatic_threads_go_to_the_server_whatever_the_device(self):
        # a computer without a card keeps `device: gpu` (#272)
        with mock.patch.object(wcpp.cpu_threads, 'automatic', return_value=7):
            for device in ('gpu', 'cpu'):
                with self.subTest(device):
                    command = wcpp.build_server_command(
                        wcpp.parse_options(model_options(device=device)), 1)
                    self.assertEqual(command[command.index('-t') + 1], '7')

    def test_the_users_number_wins(self):
        with mock.patch.object(wcpp.cpu_threads, 'automatic', return_value=7):
            command = wcpp.build_server_command(
                wcpp.parse_options(model_options(threads=4, extra_args='-t 2')), 1)
        self.assertEqual(command[command.index('-t') + 1], '4')
        self.assertEqual(command[-2:], ['-t', '2'])     # whisper-server takes the last one

    def test_the_threads_in_use_and_their_origin(self):
        with mock.patch.object(wcpp.cpu_threads, 'automatic', return_value=7), \
                mock.patch.object(wcpp.cpu_threads, 'known_limit', return_value=20):
            for section, expected in (
                    ({}, (7, 'automatic')),
                    ({'threads': None, 'extra_args': '-nfa'}, (7, 'automatic')),
                    ({'threads': 4}, (4, 'setting')),
                    ({'threads': 4, 'extra_args': '-t 2 --threads 3'}, ('3', 'extra_args')),
                    ({'extra_args': ['-t', '2']}, ('2', 'extra_args')),
                    ({'threads': 4, 'extra_args': '"open'}, (4, 'setting'))):
                with self.subTest(section=section):
                    self.assertEqual(wcpp.threads_in_use(section), expected)

    def test_a_number_over_the_limit_is_cut_and_said_once(self):
        # #435: a configuration from a bigger computer is no error
        wcpp._say_limited.cache_clear()
        self.addCleanup(wcpp._say_limited.cache_clear)
        section = {'threads': 32}
        with mock.patch.object(wcpp.cpu_threads, 'known_limit', return_value=20), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            for _ in range(2):
                command = wcpp.build_server_command(
                    wcpp.parse_options(model_options(threads=32, extra_args='-t 24')), 1)
                self.assertEqual(command[command.index('-t') + 1], '20')
                self.assertEqual(command[-2:], ['-t', '24'])    # the extra arguments stay
            self.assertEqual(wcpp.threads_in_use(section), (20, 'setting'))
        self.assertEqual(section, {'threads': 32})
        self.assertEqual(out.getvalue().count('threads is 32'), 1, out.getvalue())

    def test_bad_threads(self):
        for bad in (0, -1, 'four', True, 2.5):
            with self.assertRaises(wcpp.WhisperCppError, msg=repr(bad)):
                wcpp.parse_options(model_options(threads=bad))

    def test_extra_args_are_shell_split(self):
        o = wcpp.parse_options(model_options(extra_args='-nfa -dev 1 --public "C:/a b"'))
        self.assertEqual(o['extra_args'], ['-nfa', '-dev', '1', '--public', 'C:/a b'])
        with self.assertRaises(wcpp.WhisperCppError):
            wcpp.parse_options(model_options(extra_args='"unterminated'))

    def test_gpu_and_sns_off(self):
        o = wcpp.parse_options(model_options(device='cpu', suppress_nst=False))
        self.assertFalse(o['use_gpu'])
        self.assertFalse(o['suppress_nst'])

    def test_flash_attn_setting(self):
        self.assertEqual(wcpp.parse_options(model_options())['flash_attn'], 'auto')
        for given, want in (('auto', 'auto'), ('on', 'on'), ('off', 'off'), (' OFF ', 'off'),
                            (None, 'auto'), (True, 'on'), (False, 'off')):
            self.assertEqual(wcpp.parse_options(model_options(flash_attn=given))['flash_attn'], want, given)
        for bad in ('maybe', 1, 0.5):
            with self.assertRaises(wcpp.WhisperCppError, msg=repr(bad)):
                wcpp.parse_options(model_options(flash_attn=bad))

    def test_flash_attn_off_survives_yaml(self):
        # A user writing `flash_attn: off` by hand gets YAML 1.1's False, which means off.
        section = yaml.safe_load('flash_attn: off\n')
        self.assertIs(section['flash_attn'], False)
        self.assertEqual(wcpp.parse_options(model_options(**section))['flash_attn'], 'off')

    def test_print_realtime_is_refused(self):
        # It would make whisper-server print the dictated text into its log.
        for flag in ('-pr', '--print-realtime'):
            with self.assertRaisesRegex(wcpp.WhisperCppError, 'print-realtime'):
                wcpp.parse_options(model_options(extra_args=f'-t 2 {flag}'))


class Schema(unittest.TestCase):
    def setUp(self):
        self.schema = ConfigManager.load_config_schema()

    def test_whispercpp_is_the_only_backend(self):      # #272
        backend = self.schema['model_options']['local']['backend']
        self.assertEqual(backend['value'], 'whispercpp')
        self.assertEqual(backend['options'], ['whispercpp'])

    def test_whispercpp_section_defaults_parse(self):
        section = self.schema['model_options']['whispercpp']
        self.assertEqual(set(section), {'server_path', 'model_path', 'vad_model_path', 'device',
                                        'flash_attn', 'threads', 'stream_precision',
                                        'suppress_nst', 'extra_args'})
        for meta in section.values():   # the settings window needs a flat value/type/description
            self.assertIn('value', meta)
            self.assertIn(meta['type'], ('str', 'int', 'bool'))
            self.assertTrue(meta['description'])


class RequestBuilding(unittest.TestCase):
    def test_server_command(self):
        # whatever this computer has (#435)
        with mock.patch.object(wcpp.cpu_threads, 'known_limit', return_value=64):
            o = wcpp.parse_options(model_options(vad_model_path=SILERO, threads=6,
                                                 extra_args='-nfa'))
        cmd = wcpp.build_server_command(o, 41234)
        self.assertEqual(cmd[:2], ['/opt/whisper-server', '-m'])
        self.assertEqual(cmd[cmd.index('--host') + 1], '127.0.0.1')
        self.assertEqual(cmd[cmd.index('--port') + 1], '41234')
        self.assertEqual(cmd[cmd.index('-t') + 1], '6')
        self.assertEqual(cmd[cmd.index('-vm') + 1], SILERO)
        self.assertNotIn('-ng', cmd)
        self.assertEqual(cmd[-1], '-nfa')
        o = wcpp.parse_options(model_options(device='cpu'))
        cmd = wcpp.build_server_command(o, 1)
        self.assertIn('-ng', cmd)
        self.assertNotIn('-vm', cmd)

    def test_flash_attn_flags(self):
        # server.cpp v1.9.6: -fa/--flash-attn, -nfa/--no-flash-attn; auto leaves its default
        for setting, present, absent in (('auto', (), ('-fa', '-nfa')),
                                         ('on', ('-fa',), ('-nfa',)),
                                         ('off', ('-nfa',), ('-fa',))):
            cmd = wcpp.build_server_command(wcpp.parse_options(model_options(flash_attn=setting)), 1)
            for flag in present:
                self.assertIn(flag, cmd, setting)
            for flag in absent:
                self.assertNotIn(flag, cmd, setting)

    def test_condition_on_previous_text_is_read_and_defaults_on(self):
        mo = model_options()
        self.assertIs(wcpp.parse_options(mo)['condition_on_previous_text'], False)
        mo['local']['condition_on_previous_text'] = True
        self.assertIs(wcpp.parse_options(mo)['condition_on_previous_text'], True)
        del mo['local']['condition_on_previous_text']      # the schema default is on
        self.assertIs(wcpp.parse_options(mo)['condition_on_previous_text'], True)

    def test_request_fields_follow_condition_on_previous_text(self):
        mo = model_options()
        self.assertEqual(dict(wcpp.build_request_fields(wcpp.parse_options(mo), 9))['max_context'], '10')
        mo['local']['condition_on_previous_text'] = True
        f = dict(wcpp.build_request_fields(wcpp.parse_options(mo), 9))
        self.assertEqual((f['max_context'], f['carry_initial_prompt'], f['prompt']),
                         ('224', 'true', 'Kafka, Docker'))

    def test_max_context_is_prompt_tokens_plus_one(self):
        self.assertEqual(wcpp.max_context_for('Kafka', 177), 178)
        self.assertEqual(wcpp.max_context_for('Kafka', 1), 2)
        # never 0 with a prompt (drops it) and never 1 (v1.9.6 throws)
        self.assertGreaterEqual(wcpp.max_context_for('x', 1), 2)

    def test_max_context_without_prompt_is_zero(self):
        self.assertEqual(wcpp.max_context_for('', None), 0)
        self.assertEqual(wcpp.max_context_for('', 0), 0)

    def test_max_context_caps_at_whispers_prompt_limit(self):
        self.assertEqual(wcpp.max_context_for('long', 300), 224)

    def test_max_context_refuses_unknown_count(self):
        with self.assertRaises(wcpp.WhisperCppError):
            wcpp.max_context_for('Kafka', None)

    def test_request_fields_match_step1_recommended_flags(self):
        o = wcpp.parse_options(model_options(vad_model_path=SILERO))
        f = dict(wcpp.build_request_fields(o, 9))
        self.assertEqual(f['language'], 'zh')
        self.assertEqual(f['beam_size'], '5')
        self.assertEqual(f['best_of'], '5')
        self.assertEqual(f['temperature'], '0.00')
        self.assertEqual(f['temperature_inc'], '0.20')
        self.assertEqual(f['prompt'], 'Kafka, Docker')
        self.assertEqual(f['carry_initial_prompt'], 'true')
        self.assertEqual(f['max_context'], '10')
        self.assertEqual(f['suppress_nst'], 'true')
        self.assertEqual(f['no_timestamps'], 'false')
        self.assertEqual(f['response_format'], 'text')
        self.assertEqual(f['vad'], 'true')
        self.assertEqual((f['vad_threshold'], f['vad_min_speech_duration_ms'],
                          f['vad_min_silence_duration_ms'], f['vad_speech_pad_ms']),
                         ('0.5', '0', '2000', '400'))

    def test_request_fields_without_prompt_or_vad(self):
        mo = model_options()
        mo['common']['hotwords'] = ''
        f = dict(wcpp.build_request_fields(wcpp.parse_options(mo), 0))
        self.assertNotIn('prompt', f)
        self.assertEqual(f['carry_initial_prompt'], 'false')
        self.assertEqual(f['max_context'], '0')
        self.assertEqual(f['vad'], 'false')
        self.assertNotIn('vad_min_silence_duration_ms', f)

    def test_the_initial_prompt_is_a_field_of_its_own(self):      # #315
        mo = model_options()
        mo['common']['initial_prompt'] = ' 會議紀錄。\n'
        for previous, words, context, carry in ((True, 'Kafka, Docker', '224', 'true'),
                                                (False, 'Kafka, Docker', '10', 'true'),
                                                (True, '', '224', 'false'), (False, '', '0', 'false')):
            mo['local']['condition_on_previous_text'] = previous
            mo['common']['hotwords'] = words
            f = dict(wcpp.build_request_fields(wcpp.parse_options(mo), 9 if words else 0))
            with self.subTest(previous=previous, words=words):
                # max_context and the hotwords are as without it: the engine gives it its room
                self.assertEqual((f['start_prompt'], f.get('prompt', ''), f['max_context'],
                                  f['carry_initial_prompt']), (' 會議紀錄。', words, context, carry))

    def test_without_an_initial_prompt_the_request_has_no_such_field(self):
        mo = model_options()
        for empty in (None, '', '  \n'):
            mo['common']['initial_prompt'] = empty
            fields = wcpp.build_request_fields(wcpp.parse_options(mo), 9)
            self.assertNotIn('start_prompt', dict(fields))

    def test_a_changed_initial_prompt_starts_no_new_server(self):
        mo = model_options()
        before = wcpp.build_server_command(wcpp.parse_options(mo), 0)
        mo['common']['initial_prompt'] = '會議紀錄。'
        self.assertEqual(wcpp.build_server_command(wcpp.parse_options(mo), 0), before)

    def test_multipart_round_trip(self):
        wav = wcpp.wav_bytes(SILENCE, 16000)
        body, ctype = wcpp.encode_multipart([('prompt', 'Kafka，繁體'), ('language', 'zh')], wav)
        msg = BytesParser(policy=HTTP).parsebytes(b'Content-Type: ' + ctype.encode() + b'\r\n\r\n' + body)
        parts = {p.get_param('name', header='content-disposition'): p.get_payload(decode=True)
                 for p in msg.iter_parts()}
        self.assertEqual(parts['prompt'].decode('utf-8'), 'Kafka，繁體')
        self.assertEqual(parts['language'], b'zh')
        self.assertEqual(parts['file'], wav)

    def test_wav_bytes_is_16bit_mono(self):
        for audio in (SILENCE, np.zeros(16000, dtype=np.float32)):
            with wave.open(io.BytesIO(wcpp.wav_bytes(audio, 16000))) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()),
                                 (1, 2, 16000, 16000))

    def test_text_from_response_joins_segments_unchanged(self):
        self.assertEqual(wcpp.text_from_response(' 第一段\n 第二段\n'), ' 第一段 第二段')
        self.assertEqual(wcpp.text_from_response('a\r\nb\r\n'), 'ab')
        self.assertEqual(wcpp.text_from_response(''), '')


def whispercpp_window_prompt(max_context, carry_initial_prompt, prompt_n, past_n,
                             n_text_ctx=448):
    """
    How many hotword and previous-text tokens whisper.cpp v1.9.6 puts in one window's prompt,
    transcribed from src/whisper.cpp whisper_full_with_state (tag v1.9.6):

      7114        max_prompt_ctx = min(n_max_text_ctx, n_text_ctx / 2)
      7135-7143   carry: prompt_past0 = the LAST min(prompt_n, max(1, max_prompt_ctx - 1))
                  prompt tokens, set once per request
      7298-7315   per window (t < 0.5): [prev] + all of prompt_past0
                  + the last min(max_prompt_ctx - n_take0 - 1, len(prompt_past1)) previous tokens
      7799-7807   with carry, prompt_past1 is only the previous window's decoded tokens

    Returns (hotword tokens, previous-text tokens) of a later window, or raises ValueError where
    v1.9.6 inserts a negative count (std::vector range insert with end() + 1: the 500 at -mc 1).
    """
    max_prompt_ctx = min(max_context, n_text_ctx // 2)
    if max_context <= 0 or max_prompt_ctx <= 0:
        return 0, 0
    n_take0 = min(prompt_n, max(1, max_prompt_ctx - 1)) if carry_initial_prompt and prompt_n else 0
    n_take1 = min(max_prompt_ctx - n_take0 - 1, past_n)
    if n_take1 < 0:
        raise ValueError(f'n_take1 = {n_take1}')
    return n_take0, n_take1


class MaxContext(unittest.TestCase):
    """max_context (-mc) with condition_on_previous_text on and off, checked against a transcript
    of whisper.cpp v1.9.6's own prompt assembly (whispercpp_window_prompt)."""

    def test_the_simulation_reproduces_the_measured_v1_9_6_behaviour(self):
        # control for the helper itself: the -mc 1 failure and the over-long warning
        with self.assertRaises(ValueError):
            whispercpp_window_prompt(1, True, 5, 0)
        self.assertEqual(whispercpp_window_prompt(224, True, 300, 0), (223, 0))
        self.assertEqual(whispercpp_window_prompt(1000, True, 300, 0), (223, 0))
        # carry off with a short -mc: the previous text alone (the hotwords are pushed out)
        self.assertEqual(whispercpp_window_prompt(8, False, 0, 400), (0, 7))

    def test_on_is_the_whole_prompt_budget(self):
        for n in (1, 7, 72, 178, 216, 222, 223, 224, 300):
            self.assertEqual(wcpp.max_context_for('Kafka', n, condition_on_previous_text=True), 224, n)

    def test_on_without_a_prompt_keeps_previous_text(self):
        self.assertEqual(wcpp.max_context_for('', None, condition_on_previous_text=True), 224)
        self.assertEqual(wcpp.max_context_for('', 0, condition_on_previous_text=True), 224)

    def test_off_is_unchanged(self):
        self.assertEqual(wcpp.max_context_for('Kafka', 177, condition_on_previous_text=False), 178)
        self.assertEqual(wcpp.max_context_for('', None, condition_on_previous_text=False), 0)
        self.assertEqual(wcpp.max_context_for('Kafka', 177), 178, 'off is the default argument')

    def test_hotwords_are_never_pushed_out_by_previous_text(self):
        # every hotword token whisper.cpp keeps at all (the last 223) is in every window's prompt,
        # however much text the previous window produced; previous text only fills what is left
        for on in (True, False):
            for n in list(range(1, 230)) + [300, 448]:
                mc = wcpp.max_context_for('x', n, condition_on_previous_text=on)
                for past in (0, 1, 50, 223, 224, 10000):
                    take0, take1 = whispercpp_window_prompt(mc, True, n, past)
                    self.assertEqual(take0, min(n, 223), (on, n, past))
                    room = 223 - min(n, 223) if on else 0
                    self.assertEqual(take1, min(room, past), (on, n, past))

    def test_never_the_crashing_value(self):
        for on in (True, False):
            for n in range(1, 500):
                mc = wcpp.max_context_for('x', n, condition_on_previous_text=on)
                self.assertNotEqual(mc, 1, (on, n))
                self.assertLessEqual(mc, 224, (on, n))
                whispercpp_window_prompt(mc, True, n, 10000)      # does not raise

    def test_a_long_list_near_the_cap_leaves_what_is_left(self):
        mc = wcpp.max_context_for('x', 216, condition_on_previous_text=True)
        self.assertEqual(whispercpp_window_prompt(mc, True, 216, 400), (216, 7))
        mc = wcpp.max_context_for('x', 223, condition_on_previous_text=True)
        self.assertEqual(whispercpp_window_prompt(mc, True, 223, 400), (223, 0))


class FakeServerCase(unittest.TestCase):
    """Runs tests/fake_whisper_server.py as the server binary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.binary = os.path.join(self.tmp.name, 'whisper-server')
        with open(self.binary, 'w', encoding='utf-8') as f:
            f.write(f'#!{sys.executable}\nimport runpy\nrunpy.run_path({FAKE!r}, run_name="__main__")\n')
        os.chmod(self.binary, os.stat(self.binary).st_mode | stat.S_IXUSR)
        self.record = os.path.join(self.tmp.name, 'record.jsonl')
        # whisper-server.log goes here, never to the developer's real log directory
        self.log_dir = os.path.join(self.tmp.name, 'logs')
        self.backends = []

    def tearDown(self):
        for b in self.backends:
            b.close()

    def opts(self, whispercpp=None, **control):
        control.setdefault('record', self.record)
        control.setdefault('state', os.path.join(self.tmp.name, 'state'))
        path = os.path.join(self.tmp.name, 'control.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(control, f)
        section = dict(server_path=self.binary, vad_model_path=SILERO,
                       extra_args=f'--fake-control {path}')
        section.update(whispercpp or {})
        return wcpp.parse_options(model_options(**section))

    def backend(self, whispercpp=None, log=quiet, **control):
        b = wcpp.WhisperCppBackend(self.opts(whispercpp, **control), log=log, log_dir=self.log_dir)
        self.backends.append(b)
        return b

    def argvs(self):
        return [e['argv'] for e in self.events() if 'argv' in e]

    def server_log_text(self):
        with open(os.path.join(self.log_dir, wcpp.SERVER_LOG_FILE), encoding='utf-8') as f:
            return f.read()

    def events(self):
        """What the servers recorded, without one that lost its port to another process: the program
        starts the same server again then (free_port), which can happen in any test."""
        with open(self.record, encoding='utf-8') as f:
            events = [json.loads(line) for line in f]
        lost = {e['pid'] for e in events if 'lost_port' in e}
        return [e for e in events if e.get('pid') not in lost]

    def requests(self):
        return [e for e in self.events() if 'fields' in e and not e['probe']]


class WithoutADiscreteCard(FakeServerCase):
    """#272: what the running server's start-up log says decides the recommended model file."""

    def test_no_gpu_or_an_integrated_one_is_without_a_card_and_anything_unknown_is_not(self):
        def said(*lines):
            log = wcpp.DeviceLog()
            for line in lines:
                log.feed(line)
            return log.without_discrete_card()

        integrated = 'ggml_vulkan: 0 = Some Chip (driver) | uma: 1 | fp16: 1'
        card = 'ggml_vulkan: 1 = Some Card (driver) | uma: 0 | fp16: 1'

        def using(name):
            return f'whisper_backend_init_gpu: using {name} backend'

        self.assertTrue(said('whisper_backend_init_gpu: no GPU found'))
        self.assertTrue(said(integrated, card, using('Vulkan0')))
        self.assertFalse(said(integrated, card, using('Vulkan1')))
        for unknown in ((), (integrated,), (using('CUDA0'),), (using('Metal0'),),
                        (using('Vulkan0'),)):
            self.assertFalse(said(*unknown), unknown)

    def test_a_started_server_says_it_and_a_closed_one_takes_it_back(self):
        from whispernib import models
        self.addCleanup(models.note_server_device, False)
        backend = self.backend(device_lines=[
            'ggml_vulkan: 0 = Some Chip (driver) | uma: 1 | fp16: 1',
            'whisper_backend_init_gpu: using Vulkan0 backend'])
        self.assertEqual(models.recommended_asset().key, 'r7.1-q6_k')
        backend.close()
        self.assertEqual(models.recommended_asset().key, 'r7.1-q8_0')


class Lifecycle(FakeServerCase):
    def test_start_transcribe_close(self):
        b = self.backend(prompt_tokens=7, loading_s=0.3)
        self.assertTrue(b.server.alive())
        self.assertEqual(b.prompt_tokens, 7)
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        argv = self.events()[0]['argv']
        self.assertEqual(argv[argv.index('--host') + 1], '127.0.0.1')
        self.assertEqual(int(argv[argv.index('--port') + 1]), b.server.port)
        sent = self.requests()[-1]
        self.assertEqual(sent['fields']['max_context'], '8')
        self.assertEqual(sent['fields']['prompt'], 'Kafka, Docker')
        self.assertGreater(sent['wav_bytes'], 32000)
        proc = b.server.proc
        b.close()
        self.assertIsNotNone(proc.poll(), 'close() must stop the server process')

    def test_condition_on_previous_text_switches_max_context_live(self):
        b = self.backend(prompt_tokens=7)
        port = b.server.port
        b.update_options(dict(b.opts, condition_on_previous_text=True))
        self.assertEqual(b.server.port, port, 'a per-request option must not restart the server')
        b.transcribe(SILENCE)
        sent = self.requests()[-1]['fields']
        self.assertEqual((sent['max_context'], sent['carry_initial_prompt'], sent['prompt']),
                         ('224', 'true', 'Kafka, Docker'))
        b.update_options(dict(b.opts, condition_on_previous_text=False))
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['max_context'], '8')

    def test_model_loaded_once_for_many_requests(self):
        b = self.backend(prompt_tokens=7)
        for _ in range(3):
            b.transcribe(SILENCE)
        self.assertEqual(sum(1 for e in self.events() if 'argv' in e), 1)
        self.assertEqual(len(self.requests()), 3)

    def test_exit_during_load_is_a_clear_error(self):
        with self.assertRaisesRegex(wcpp.WhisperCppError, r'exited with code 7.*failed to open model'):
            self.backend(exit_on_start=7)

    def test_missing_binary_is_a_clear_error(self):
        opts = wcpp.parse_options(model_options(server_path=os.path.join(self.tmp.name, 'nope')))
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'cannot start whisper-server'):
            wcpp.WhisperCppBackend(opts, log=quiet, log_dir=self.log_dir)

    def test_start_timeout(self):
        server = wcpp.WhisperCppServer(self.opts(loading_s=30), start_timeout=0.5)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'did not become ready'):
            server.start()
        self.assertIsNone(server.proc, 'a server that never became ready is stopped')


class LocalPromptCount(FakeServerCase):
    """#49: with a readable model file the prompt token count needs no server request."""

    # 'Kafka, Docker' (no leading space, as whisper.cpp tokenizes it) is K a f k a | , | ' Docker'
    # = 5 + 1 + 1 = 7 tokens here; ' Kafka' would be one, which the prompt does not use.
    # A byte pair vocabulary holds the steps that build a token (' D', ' Do', ...): without them the
    # fork's cutting (#294) could not make ' Docker', and the two counts would not agree.
    TOKENS = small_vocabulary_tokens(b' Kafka', b',', b' D', b' Do', b' Doc', b' Dock', b' Docke', b' Docker')

    def model(self, tokens=None):
        path = os.path.join(self.tmp.name, 'ggml-tiny.bin')
        write_ggml(path, self.TOKENS if tokens is None else tokens)
        return path

    def probes(self):
        return [e for e in self.events() if e.get('probe')]

    def test_start_sends_no_request_although_hotwords_are_set(self):
        # prompt_tokens=177 is what the fake's probe WOULD answer; the local count must win
        b = self.backend(whispercpp={'model_path': self.model()}, prompt_tokens=177)
        self.assertEqual(b.opts['hotwords'], 'Kafka, Docker')
        self.assertEqual(b.prompt_tokens, 7)
        self.assertEqual(b.prompt_source, 'local')
        self.assertEqual([e for e in self.events() if 'fields' in e], [], 'no request of any kind')
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['max_context'], '8')
        self.assertEqual(self.probes(), [])

    def test_changed_hotwords_are_counted_without_a_request_or_restart(self):
        b = self.backend(whispercpp={'model_path': self.model()})
        port = b.server.port
        b.update_options(dict(b.opts, hotwords='Kubernetes'))
        self.assertEqual(b.server.port, port)
        self.assertEqual(b.prompt_tokens, 10)
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['max_context'], '11')
        self.assertEqual(self.probes(), [])

    def test_no_hotwords_means_no_prompt_and_no_request(self):
        b = self.backend(whispercpp={'model_path': self.model()})
        b.update_options(dict(b.opts, hotwords=''))
        self.assertEqual((b.prompt_tokens, b.prompt_source), (0, 'none'))
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['max_context'], '0')
        self.assertEqual(self.probes(), [])

    def test_a_server_restart_after_a_flag_change_does_not_recount_on_the_server(self):
        b = self.backend(whispercpp={'model_path': self.model()})
        b.update_options(dict(b.opts, threads=2))
        self.assertEqual(b.prompt_tokens, 7)
        self.assertEqual(self.probes(), [])

    def test_an_unreadable_model_file_falls_back_to_one_probe(self):
        bad = os.path.join(self.tmp.name, 'ggml-bad.bin')
        with open(bad, 'wb') as f:
            f.write(b'not a ggml file')
        for model_path in (bad, os.path.join(self.tmp.name, 'missing.bin')):
            b = self.backend(whispercpp={'model_path': model_path}, prompt_tokens=9)
            self.assertEqual((b.prompt_tokens, b.prompt_source), (9, 'server probe'))
        self.assertEqual(len(self.probes()), 2)

    def test_the_count_is_of_the_cutting_the_running_server_has(self):
        # #294: the fork says at load time that it cuts by byte pair encoding; a server that says
        # nothing takes the longest entry. With ' Kaf' and no steps to it the two differ.
        from whispernib import transcription
        path = self.model(small_vocabulary_tokens(b'Kaf'))
        for lines, tokens in (([], 3), (['whisper_model_load: prompt tokenizer = bpe'], 5)):
            b = self.backend(whispercpp={'model_path': path}, device_lines=lines)
            b.update_options(dict(b.opts, hotwords='Kafka'))
            self.assertEqual((b.prompt_bpe, b.prompt_tokens), (bool(lines), tokens))
            # the text before is counted the same way
            self.assertEqual(transcription._whispercpp_token_counter(path, b.prompt_bpe)('Kafka'), tokens)

    def test_the_ready_event_says_where_the_count_came_from(self):
        lines = []
        self.backend(whispercpp={'model_path': self.model()}, log=lines.append)
        self.assertTrue(any('prompt 7 tokens (local)' in line for line in lines), lines)

    def test_the_vocabulary_is_read_once_for_many_backends(self):
        path = self.model()
        self.backend(whispercpp={'model_path': path})
        with mock.patch.object(whispercpp_tokens, 'read_vocabulary',
                               side_effect=AssertionError('read again')):
            self.backend(whispercpp={'model_path': path})


class PromptProbe(FakeServerCase):
    def test_count_read_from_server_log_and_cached(self):
        b = self.backend(prompt_tokens=177)
        self.assertEqual(b.prompt_tokens, 177)
        probes = [e for e in self.events() if e.get('probe')]
        self.assertEqual(len(probes), 1)
        f = probes[0]['fields']
        self.assertEqual((f['max_context'], f['carry_initial_prompt'], f['vad']), ('2', 'true', 'false'))
        self.assertEqual(b.probe.count('Kafka, Docker', 'zh'), 177)
        self.assertEqual(len([e for e in self.events() if e.get('probe')]), 1, 'second count is cached')

    def test_single_token_prompt_has_no_warning(self):
        with mock.patch.object(wcpp, 'PROBE_LOG_WAIT_S', 0.3):
            b = self.backend(prompt_tokens=1)
        self.assertEqual(b.prompt_tokens, 1)
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['max_context'], '2')

    def test_hotwords_change_reprobes_without_restart(self):
        b = self.backend(prompt_tokens=12)
        port = b.server.port
        opts = dict(b.opts, hotwords='Kubernetes')
        b.update_options(opts)
        self.assertEqual(b.server.port, port, 'per-request options must not restart the server')
        self.assertEqual(len([e for e in self.events() if e.get('probe')]), 2)
        b.transcribe(SILENCE)
        self.assertEqual(self.requests()[-1]['fields']['prompt'], 'Kubernetes')

    def test_server_flag_change_restarts(self):
        b = self.backend(prompt_tokens=12)
        old = b.server.proc
        b.update_options(dict(b.opts, threads=b.opts['threads'] + 1))    # automatic: 2 with two cores
        self.assertIsNotNone(old.poll())
        self.assertTrue(b.server.alive())


class ServerDeath(FakeServerCase):
    def test_killed_server_is_restarted_once(self):
        b = self.backend(prompt_tokens=7)
        b.server.proc.kill()
        b.server.proc.wait()
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        self.assertEqual(b.restarts, 1)

    def test_death_mid_request_is_retried_after_restart(self):
        b = self.backend(prompt_tokens=7, die_times=1)
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        self.assertEqual(b.restarts, 1)
        self.assertEqual(sum(1 for e in self.events() if 'argv' in e), 2)

    def test_second_death_is_a_clear_error(self):
        b = self.backend(prompt_tokens=7, die_times=2)
        with self.assertRaisesRegex(wcpp.ServerLost, 'failed again after a restart'):    # #271
            b.transcribe(SILENCE)
        self.assertEqual(b.restarts, 1, 'only one restart per transcription')
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段', 'the next request starts it again')

    def test_restart_that_cannot_start_is_a_clear_error(self):
        b = self.backend(prompt_tokens=7)
        b.server.proc.kill()
        b.server.proc.wait()
        b.opts = self.opts(exit_on_start=2)
        with self.assertRaisesRegex(wcpp.ServerLost, 'could not be restarted'):         # #271
            b.transcribe(SILENCE)

    def test_http_error_on_the_cpu_is_not_a_restart(self):
        b = self.backend({'device': 'cpu'}, prompt_tokens=7, http_500=True)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
            b.transcribe(SILENCE)
        self.assertEqual(b.restarts, 0)
        self.assertTrue(b.server.alive())


class ClosedUnderARequest(FakeServerCase):
    """The program ends, or starts again, while the engine works (#448): that is no fault of the GPU, and
    nothing starts any more."""
    CARD = {'device_lines': ['ggml_vulkan: 0 = Some Card (driver) | uma: 0 | fp16: 1'],
            'using': 'Vulkan0'}

    def take(self, b):
        """transcribe() on a thread of its own; its ending comes into `ended`."""
        self.seen, ended = [], []
        b.set_notifier(lambda title, message: self.seen.append(title))

        def run():
            try:
                ended.append(b.transcribe(SILENCE))
            except Exception as error:
                ended.append(error)
        thread = threading.Thread(target=run)
        self.addCleanup(thread.join, 30)
        thread.start()
        return thread, ended

    def nothing_came_after(self, b, thread, ended, starts):
        thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(ended[0], wcpp.WhisperCppError)
        self.assertIsInstance(ended[0], api_watch.WaitEnded, 'the recorder reports no failure')
        self.assertEqual(len(self.argvs()), starts)
        self.assertFalse(b.server.alive())
        self.assertEqual(self.seen, [])

    def test_the_request_ends_and_no_server_starts(self):
        busy = os.path.join(self.tmp.name, 'busy')
        open(busy, 'w').close()
        b = self.backend(prompt_tokens=7, infer_while=busy, **self.CARD)
        thread, ended = self.take(b)
        assert_within(self, self.requests, 'the request to be at the server', pump=sleep_pump)
        b.close()
        self.nothing_came_after(b, thread, ended, 1)
        self.assertFalse(b.cpu_fallback)
        self.assertNotIn('lost on the GPU', self.server_log_text())

    def test_a_server_that_is_just_starting_again_is_stopped(self):
        b = self.backend(prompt_tokens=7, die_times=1, **self.CARD)
        b.opts = self.opts(prompt_tokens=7, die_times=1, loading_s=60, **self.CARD)
        thread, ended = self.take(b)
        assert_within(self, lambda: len(self.argvs()) == 2, 'the start after the crash', pump=sleep_pump)
        b.close()
        self.nothing_came_after(b, thread, ended, 2)

    def test_a_request_after_the_end_starts_nothing(self):
        b = self.backend(prompt_tokens=7)
        b.close()
        thread, ended = self.take(b)
        self.nothing_came_after(b, thread, ended, 1)

    def test_control_a_server_that_really_dies_is_started_again(self):
        b = self.backend(prompt_tokens=7, die_times=1, **self.CARD)
        thread, ended = self.take(b)
        thread.join(30)
        self.assertEqual((ended, len(self.argvs()), b.cpu_fallback), ([' 第一段 第二段'], 2, True))


class AnAnswerCutShort(FakeServerCase):
    def test_a_server_that_dies_in_the_middle_of_its_answer_is_started_again(self):
        # http.client's own exceptions are no OSError (#448)
        b = self.backend(prompt_tokens=7)
        infer, cut = wcpp.WhisperCppServer.infer, [http.client.IncompleteRead(b'ab', 3)]

        def cut_once(server, fields, wav):
            if cut:
                server.proc.kill()
                raise cut.pop()
            return infer(server, fields, wav)
        with mock.patch.object(wcpp.WhisperCppServer, 'infer', cut_once):
            self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        self.assertEqual(len(self.argvs()), 2)


class Http500OnTheGpu(FakeServerCase):
    """whisper-server on a GPU stays alive and answers HTTP 500, as with patch 0014 when the beam
    search's cache does not fit into GPU memory (#208). The preview's part is in
    test_whispercpp_preview.InUse500."""
    CARD = {'device_lines': ['ggml_vulkan: 0 = Some Card (driver) | uma: 0 | fp16: 1'],
            'using': 'Vulkan0'}
    TEXT = ' 第一段 第二段'

    def start(self, **control):
        b = self.backend(prompt_tokens=7, **self.CARD, **control)
        self.assertNotEqual(b.vendor, 'cpu')
        self.seen = []
        b.set_notifier(lambda title, message: self.seen.append(title))
        return b

    def devices(self):
        return ['cpu' if '-ng' in argv else 'gpu' for argv in self.argvs()]

    def test_the_take_is_repeated_on_the_cpu_and_its_text_arrives(self):
        b = self.start(http_500=['gpu'])
        self.assertEqual(b.transcribe(SILENCE), self.TEXT)
        self.assertEqual(self.devices(), ['gpu', 'cpu'])
        sent = self.requests()
        self.assertEqual([r['wav_bytes'] for r in sent], [sent[0]['wav_bytes']] * 2)
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE])
        self.assertIn('server lost on the GPU (Some Card, vendor other): HTTP 500 '
                      '({"error":"failed to process audio"}); restarting it on the CPU',
                      self.server_log_text())
        # and the session stays there, without a word more
        self.assertEqual(b.transcribe_segments(SILENCE)[0][2], ' 第一段')
        self.assertEqual((self.devices(), self.seen), (['gpu', 'cpu'], [wcpp.NOTICE_TITLE]))

    def test_an_exception_in_the_server_counts_too(self):
        b = self.start(http_500=['gpu'],
                       http_error=[500, '500 Internal Server Error\nvk::Queue::submit: ErrorDeviceLost'])
        self.assertEqual(b.transcribe(SILENCE), self.TEXT)
        self.assertEqual(self.devices(), ['gpu', 'cpu'])

    def test_a_request_at_fault_leaves_the_gpu_in_use(self):
        b = self.start(http_500=True)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
            b.transcribe(SILENCE)
        self.assertEqual(self.devices(), ['gpu', 'cpu', 'gpu'])
        self.assertFalse(b.cpu_fallback)
        self.assertEqual((b.device_name, b.server.alive()), ('Some Card', True))
        self.assertEqual(self.seen, [], 'the GPU did not fail and nothing got slower')
        # a fault that stays (a damaged VAD file) costs the three model loads only once
        for _ in range(2):
            with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
                b.transcribe(SILENCE)
        self.assertEqual(len(self.devices()), 3)

    def test_after_a_take_that_worked_the_next_500_is_looked_into_again(self):
        bad = os.path.join(self.tmp.name, 'bad')
        b = self.start(http_500=True, http_500_while=bad)
        for _ in range(2):
            open(bad, 'w').close()
            with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
                b.transcribe(SILENCE)
            os.unlink(bad)
            self.assertEqual(b.transcribe(SILENCE), self.TEXT)
        self.assertEqual(self.devices(), ['gpu', 'cpu', 'gpu', 'cpu', 'gpu'])

    def test_only_500_counts(self):
        """400: the server refused the request; 499: its client went away; 404: no such route."""
        for status in (400, 404, 499):
            with self.subTest(status):
                before = len(self.devices()) if os.path.exists(self.record) else 0
                b = self.start(http_500=['gpu'], http_error=[status, '{"error":"client disconnected"}'])
                with self.assertRaisesRegex(wcpp.WhisperCppError, f'HTTP {status}'):
                    b.transcribe(SILENCE)
                self.assertEqual(len(self.devices()) - before, 1)
                self.assertFalse(b.cpu_fallback)

    def test_a_cpu_server_that_does_not_start_gives_the_gpu_back(self):
        b = self.start(http_500=['gpu'])
        launch = b._launch

        def no_cpu(model, adapter, use_gpu, *args):
            if not use_gpu:
                raise wcpp.ServerDied('no memory for the model')
            return launch(model, adapter, use_gpu, *args)
        with mock.patch.object(b, '_launch', no_cpu):
            with self.assertRaisesRegex(wcpp.ServerLost, 'could not be restarted'):
                b.transcribe(SILENCE)
        self.assertEqual(self.devices(), ['gpu', 'gpu'])
        self.assertEqual((b.cpu_fallback, b.server.alive()), (False, True))
        self.assertEqual(self.seen, [wcpp.failed_title()])

    def test_a_cpu_server_that_dies_says_both_things(self):
        b = self.start(http_500=['gpu'])
        infer = wcpp.WhisperCppServer.infer

        def dying(server, fields, wav):
            if not server.opts['use_gpu'] and ('beam_size', '5') in fields:     # not the probe
                raise ConnectionError('gone')
            return infer(server, fields, wav)
        with mock.patch.object(wcpp.WhisperCppServer, 'infer', dying):
            with self.assertRaisesRegex(wcpp.ServerLost, 'after a restart on the CPU'):
                b.transcribe(SILENCE)
        self.assertEqual(self.devices(), ['gpu', 'cpu'])
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE, wcpp.failed_title()])

    def test_a_gpu_that_does_not_come_back_ends_on_the_cpu(self):
        b = self.start(http_500=True)
        launch, gpu_starts = b._launch, []

        def no_gpu(model, adapter, use_gpu, *args):
            if use_gpu:
                gpu_starts.append(model)
                raise wcpp.ServerDied('no GPU memory')
            return launch(model, adapter, use_gpu, *args)
        with mock.patch.object(b, '_launch', no_gpu):
            with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
                b.transcribe(SILENCE)
        self.assertEqual(len(gpu_starts), 1)
        b.opts = self.opts(prompt_tokens=7, **self.CARD)
        self.assertEqual(b.transcribe(SILENCE), self.TEXT)
        self.assertEqual(self.devices(), ['gpu', 'cpu', 'cpu'])
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE])


# The body of whisper-server v1.9.6 for response_format=verbose_json (server.cpp lines 1074-1110),
# trimmed to the keys the app reads plus a few it must ignore. Times are centiseconds * 0.01.
VERBOSE_BODY = json.dumps({
    'task': 'transcribe', 'language': 'chinese', 'duration': 6.72, 'text': ' 今天開會。 好的',
    'segments': [
        {'id': 0, 'text': ' 今天開會。', 'start': 0.0, 'end': 3.12, 'tokens': [50364, 1],
         'temperature': 0.0, 'avg_logprob': -0.21, 'no_speech_prob': 0.02},
        {'id': 1, 'text': ' 好的', 'start': 3.12, 'end': 6.72, 'tokens': [2],
         'temperature': 0.0, 'avg_logprob': -0.4, 'no_speech_prob': 0.03},
    ]}, ensure_ascii=False)


class VerboseJson(unittest.TestCase):
    def fields(self, response_format):
        o = wcpp.parse_options(model_options(vad_model_path=SILERO))
        return dict(wcpp.build_request_fields(o, 9, response_format))

    def test_verbose_json_request_fields(self):
        verbose = self.fields('verbose_json')
        self.assertEqual(verbose['response_format'], 'verbose_json')
        self.assertEqual(verbose['no_language_probabilities'], 'true',
                         'otherwise the server runs a language auto-detect per request')
        text = self.fields('text')
        self.assertEqual(text['response_format'], 'text')
        self.assertNotIn('no_language_probabilities', text)
        self.assertEqual({k: v for k, v in verbose.items()
                          if k not in ('response_format', 'no_language_probabilities')},
                         {k: v for k, v in text.items() if k != 'response_format'})
        default = dict(wcpp.build_request_fields(
            wcpp.parse_options(model_options(vad_model_path=SILERO)), 9))
        self.assertEqual(default, text, 'the default format is still text')

    def test_segments_from_verbose_json(self):
        self.assertEqual(wcpp.segments_from_verbose_json(VERBOSE_BODY),
                         [(0.0, 3.12, ' 今天開會。'), (3.12, 6.72, ' 好的')])
        self.assertEqual(wcpp.segments_from_verbose_json(json.dumps({'segments': []})), [])

    def test_a_segment_without_times_is_refused(self):
        body = json.dumps({'segments': [{'id': 0, 'text': ' 沒有時間'}]}, ensure_ascii=False)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'timestamp'):
            wcpp.segments_from_verbose_json(body)

    def test_a_body_that_is_not_verbose_json_is_refused(self):
        for body in ('not json', '[]', json.dumps({'text': 'no segments key'})):
            with self.assertRaises(wcpp.WhisperCppError, msg=body):
                wcpp.segments_from_verbose_json(body)


class TimedRequests(FakeServerCase):
    def test_transcribe_segments_against_fake_server(self):
        b = self.backend(prompt_tokens=7, segments=[[0.0, 2.5, ' 甲'], [2.5, 4.0, ' 乙']])
        self.assertEqual(b.transcribe_segments(SILENCE), [(0.0, 2.5, ' 甲'), (2.5, 4.0, ' 乙')])
        sent = self.requests()[-1]['fields']
        self.assertEqual(sent['response_format'], 'verbose_json')
        self.assertEqual(sent['no_language_probabilities'], 'true')
        self.assertEqual(sent['prompt'], 'Kafka, Docker')
        self.assertEqual(sent['max_context'], '8')

    def test_transcribe_still_asks_for_text(self):
        b = self.backend(prompt_tokens=7)
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        sent = self.requests()[-1]['fields']
        self.assertEqual(sent['response_format'], 'text')
        self.assertNotIn('no_language_probabilities', sent)

    def test_transcribe_segments_restarts_once_on_dead_server(self):
        b = self.backend(prompt_tokens=7, die_times=1, segments=[[0.0, 1.0, ' 甲']])
        self.assertEqual(b.transcribe_segments(SILENCE), [(0.0, 1.0, ' 甲')])
        self.assertEqual(b.restarts, 1)
        self.assertEqual(sum(1 for e in self.events() if 'argv' in e), 2)

    def test_transcribe_segments_second_death_is_a_clear_error(self):
        b = self.backend(prompt_tokens=7, die_times=2)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'failed again after a restart'):
            b.transcribe_segments(SILENCE)
        self.assertEqual(b.restarts, 1)

    def test_transcribe_segments_http_error_on_the_cpu_is_not_a_restart(self):
        b = self.backend({'device': 'cpu'}, prompt_tokens=7, http_500=True)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
            b.transcribe_segments(SILENCE)
        self.assertEqual(b.restarts, 0)


class Certainty(FakeServerCase):
    """#568: transcribe_chars() asks for char_probs only of a server that names it (patch 0047)."""

    OURS = '{"status":"ok","features":["start_prompt","char_probs"]}'
    REPLY = ' 甲乙\n 丙\n'
    PROBS = [0.9, 0.8, None, None, 0.7, 0.6, None]

    def test_the_numbers_stand_beside_the_text_without_the_line_breaks(self):
        b = self.backend(prompt_tokens=7, health=self.OURS, reply=self.REPLY, char_probs=self.PROBS)
        self.assertEqual(b.transcribe_chars(SILENCE), (' 甲乙 丙', [0.9, 0.8, None, 0.7, 0.6]))
        sent = self.requests()[-1]['fields']
        self.assertEqual((sent['response_format'], sent['char_probs']), ('json', 'true'))

    def test_transcribe_does_not_ask(self):
        b = self.backend(prompt_tokens=7, health=self.OURS, reply=self.REPLY, char_probs=self.PROBS)
        self.assertEqual(b.transcribe(SILENCE), ' 甲乙 丙')
        sent = self.requests()[-1]['fields']
        self.assertEqual(sent['response_format'], 'text')
        self.assertNotIn('char_probs', sent)

    def test_a_server_that_does_not_name_the_field_gets_the_request_of_transcribe(self):
        b = self.backend(prompt_tokens=7, reply=self.REPLY, char_probs=self.PROBS)
        text = b.transcribe(SILENCE)
        self.assertEqual(b.transcribe_chars(SILENCE), (text, None))
        plain, asked = (r['fields'] for r in self.requests()[-2:])
        self.assertEqual(asked, plain)

    def test_a_list_that_does_not_fit_the_text_is_none(self):
        for probs in ([0.9], self.PROBS[:-1] + ['0.5'], None):
            with self.subTest(probs=probs):
                b = self.backend(prompt_tokens=7, health=self.OURS, reply=self.REPLY, char_probs=probs)
                self.assertEqual(b.transcribe_chars(SILENCE), (' 甲乙 丙', None))

    def test_an_answer_that_is_no_json_is_an_error(self):
        for body in ('甲乙', '[]', '{"text": 1}'):
            with self.subTest(body=body), self.assertRaises(wcpp.WhisperCppError):
                wcpp.text_and_probabilities_from_json(body)


class TranscriptionWiring(unittest.TestCase):
    """transcribe_local / create_local_model dispatch on model_options.local.backend."""

    def config(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['print_to_terminal'] = False
        mo = cm.config['model_options']
        # rc.5 item 22: the model must exist (a configured path that is missing falls through
        # to the models directory, and with none there is no engine)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        model = os.path.join(tmp.name, 'q8.bin')
        with open(model, 'wb') as f:
            f.write(b'model')
        mo['whispercpp'].update(server_path='/opt/whisper-server', model_path=model)
        mo['common'].update(language='zh', hotwords='Kafka')
        return mock.patch.object(ConfigManager, '_instance', cm)

    def test_whispercpp_backend_is_used(self):
        with self.config():
            fake = mock.Mock()
            fake.opts = wcpp.parse_options(ConfigManager.get_config_section('model_options'))
            fake.transcribe.return_value = ' 文字'
            self.assertEqual(transcription.transcribe_local(SILENCE, fake), ' 文字')
            fake.transcribe.assert_called_once()
            fake.update_options.assert_not_called()
            ConfigManager.set_config_value('Kubernetes', 'model_options', 'common', 'hotwords')
            transcription.transcribe_local(SILENCE, fake)
            fake.update_options.assert_called_once()
            self.assertEqual(fake.update_options.call_args.args[0]['hotwords'], 'Kubernetes')

    def test_create_local_model_starts_the_backend(self):
        with self.config(), \
                mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            transcription.create_local_model()
        backend.assert_called_once()


if __name__ == '__main__':
    unittest.main()
