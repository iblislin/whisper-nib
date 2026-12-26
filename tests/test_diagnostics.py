# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
diagnostics: what the 「診斷」 section shows and copies (rc.4 wave E).

SECRETS: these tests put sentinel values into fake environments and (once) into the real
os.environ. Never assert on an environment mapping with assertIn / assertNotIn / assertEqual:
their failure message formats the whole mapping, and the real process environment holds real
secrets (it happened in wave D). Use assertFalse(x in y, '<fixed message>') on the TEXT only.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_diagnostics
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation

from unittest import mock  # noqa: E402

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import diagnostics as dg  # noqa: E402
from whisperwriter.credentials import Backend  # noqa: E402
from whisperwriter.config_models import Environment  # noqa: E402

SENTINEL = 'sk-SENTINEL-7f3a9c-do-not-print'
OUTSIDER = 'OUTSIDER-VALUE-91b2'


def config(**misc):
    return {'misc': {'recordings_dir': None, 'log_dir': None, **misc},
            'model_options': {'use_api': False, 'api': {'api_key': None},
                              'local': {'backend': 'whispercpp'},
                              'whispercpp': {'extra_args': []}},
            'recording_options': {'activation_key': 'ctrl+shift+space', 'sound_device': None,
                                  'input_backend': 'auto'},
            'correction_popup': {'hotkey': 'win+q'}}


def environ(**extra):
    base = {'OPENAI_API_KEY': SENTINEL, 'LANG': 'zh_TW.UTF-8', 'LC_TIME': 'C',
            'QT_SCALE_FACTOR': '1.5', 'WW_UNLISTED_TOKEN': OUTSIDER, 'HOME': '/home/someone'}
    base.update(extra)
    return base


RUNTIME = {'key_listener_backend': 'PynputBackend', 'activation_keys': 'ctrl+shift+space',
           'correction_hotkey': 'ctrl+alt+q', 'input_devices': ['Mic A', 'Mic B'],
           'default_input': 'Mic A', 'gpu': 'NVIDIA GeForce (vendor nvidia)'}


def sections(env=None, cfg=None, runtime=RUNTIME):
    return dg.collect(cfg or config(), env if env is not None else environ(),
                      Environment('linux', frozenset({'ydotool'})), runtime, frozen=False)


def rows(secs, title):
    return dict(next(r for t, r in secs if t == title))


class Redaction(unittest.TestCase):
    def test_secret_shown_as_length_only(self):
        env_rows = rows(sections(), dg.ENV_SECTION)
        self.assertEqual(env_rows['OPENAI_API_KEY'], f'已設定（長度 {len(SENTINEL)}）')
        text = dg.as_text(sections())
        self.assertFalse(SENTINEL in text, 'the secret value reached the diagnostics text')

    def test_unset_secret_and_unset_plain(self):
        env_rows = rows(sections(env={}), dg.ENV_SECTION)
        self.assertEqual(env_rows['OPENAI_API_KEY'], '未設定')
        self.assertEqual(env_rows['WHISPER_RECORDINGS_DIR'], '未設定')

    def test_secret_like_names_are_redacted_by_rule(self):
        self.assertTrue(dg.is_secret('OPENAI_API_KEY'))
        self.assertTrue(dg.is_secret('SOME_TOKEN'))
        self.assertTrue(dg.is_secret('DB_PASSWORD'))
        self.assertFalse(dg.is_secret('LANG'))

    def test_only_allow_listed_variables_appear(self):
        text = dg.as_text(sections())
        self.assertFalse(OUTSIDER in text, 'a variable outside the allow-list was shown')
        self.assertFalse('WW_UNLISTED_TOKEN' in text, 'a variable outside the allow-list was named')
        self.assertFalse('/home/someone' in text, 'HOME is not on the allow-list')
        env_rows = rows(sections(), dg.ENV_SECTION)
        self.assertEqual(env_rows['LANG'], 'zh_TW.UTF-8')
        self.assertEqual(env_rows['LC_TIME'], 'C')          # LC_* by prefix
        self.assertEqual(env_rows['QT_SCALE_FACTOR'], '1.5')

    def test_config_api_key_is_redacted_too(self):
        cfg = config()
        cfg['model_options']['api']['api_key'] = SENTINEL
        text = dg.as_text(sections(env={}, cfg=cfg))
        self.assertFalse(SENTINEL in text, 'the config api key value reached the text')


class Precedence(unittest.TestCase):
    def setUp(self):
        # The credential cache is per process: a key an earlier module stored (test_window_
        # lifecycle, test_mode_segments) would otherwise win over this test's config (#48).
        from whisperwriter import credentials
        credentials.reset_cache()
        self.addCleanup(credentials.reset_cache)

    def test_recordings_dir_env_over_config_over_default(self):
        secs = sections(env=environ(WHISPER_RECORDINGS_DIR='/env/rec'),
                        cfg=config(recordings_dir='/cfg/rec'))
        value, source = dg.precedence(secs, '錄音資料夾')
        self.assertEqual((value, source), ('/env/rec', '環境變數 WHISPER_RECORDINGS_DIR'))
        value, source = dg.precedence(sections(cfg=config(recordings_dir='/cfg/rec')), '錄音資料夾')
        self.assertEqual((value, source), ('/cfg/rec', '設定檔 misc.recordings_dir'))
        _value, source = dg.precedence(sections(), '錄音資料夾')
        self.assertEqual(source, '預設')

    def test_log_dir_config_or_default(self):
        self.assertEqual(dg.precedence(sections(cfg=config(log_dir='/cfg/logs')), 'log 資料夾'),
                         ('/cfg/logs', '設定檔 misc.log_dir'))
        self.assertEqual(dg.precedence(sections(env={}), 'log 資料夾')[1], '預設')

    def test_api_key_source_without_value(self):
        value, source = dg.precedence(sections(), 'API key')
        self.assertEqual((value, source), (f'已設定（長度 {len(SENTINEL)}）', '環境變數 OPENAI_API_KEY'))
        cfg = config()
        cfg['model_options']['api']['api_key'] = 'abc'
        self.assertEqual(dg.precedence(sections(env={}, cfg=cfg), 'API key'),
                         ('已設定（長度 3）', '設定檔 model_options.api.api_key'))
        self.assertEqual(dg.precedence(sections(env={}), 'API key'), ('未設定', '—'))

    def test_the_environment_variable_is_not_the_source_for_a_server_it_is_not_sent_to(self):
        # #132: OPENAI_API_KEY goes to api.openai.com only, so for a server of one's own the
        # page says that, instead of naming the variable as the key's source
        cfg = config()
        cfg['model_options']['api']['base_url'] = 'https://whisper.example.com/v1'
        secs = sections(cfg=cfg)                        # the variable is set (SENTINEL)
        value, source = dg.precedence(secs, 'API key')
        self.assertEqual(value, '未設定')
        self.assertIn('只會送給 api.openai.com', source)
        self.assertNotEqual(source, '環境變數 OPENAI_API_KEY')
        self.assertNotIn(SENTINEL, dg.as_text(secs))
        with mock.patch.object(dg.credentials, 'peek',
                               return_value=(OUTSIDER, Backend('windows', None))):
            value, source = dg.precedence(sections(cfg=cfg), 'API key')
        self.assertEqual(source, 'Windows 認證管理員')     # its own stored key, not the variable's
        # and for OpenAI itself (an empty base URL, or its address) the variable is the source
        for base_url in ('', 'https://api.openai.com/v1'):
            cfg['model_options']['api']['base_url'] = base_url
            self.assertEqual(dg.precedence(sections(cfg=cfg), 'API key')[1], '環境變數 OPENAI_API_KEY')

    def test_api_key_in_the_credential_store_names_where_it_is_and_never_the_value(self):
        # #48: environment > the credential store > a leftover config value
        cfg = config()
        cfg['model_options']['api']['base_url'] = 'https://whisper.example.com/v1'
        for name, words in (('windows', 'Windows 認證管理員'), ('secret_service', 'Secret Service'),
                            ('file', '檔案')):
            with mock.patch.object(dg.credentials, 'peek',
                                   return_value=(SENTINEL, Backend(name, None))) as peek:
                secs = sections(env={}, cfg=cfg)
                value, source = dg.precedence(secs, 'API key')
            peek.assert_called_with('https://whisper.example.com/v1')
            self.assertEqual((value, source), (f'已設定（長度 {len(SENTINEL)}）', words))
            self.assertNotIn(SENTINEL, dg.as_text(secs))

    def test_the_environment_variable_still_wins_over_the_store(self):
        with mock.patch.object(dg.credentials, 'peek',
                               return_value=(SENTINEL, Backend('windows', None))):
            self.assertEqual(dg.precedence(sections(), 'API key')[1], '環境變數 OPENAI_API_KEY')

    def test_the_store_wins_over_a_leftover_config_value(self):
        cfg = config()
        cfg['model_options']['api']['api_key'] = 'abc'
        with mock.patch.object(dg.credentials, 'peek',
                               return_value=(SENTINEL, Backend('secret_service', None))):
            self.assertEqual(dg.precedence(sections(env={}, cfg=cfg), 'API key')[1], 'Secret Service')

    def test_a_key_that_is_not_cached_yet_is_not_waited_for(self):
        with mock.patch.object(dg.credentials, 'peek', return_value=None), \
                mock.patch.object(dg.credentials, 'get', side_effect=AssertionError('read the store')):
            self.assertEqual(dg.precedence(sections(env={}), 'API key'), ('未設定', '—'))

    def test_the_threads_in_use_and_where_they_come_from(self):
        label = 'whisper.cpp 執行緒數'
        cfg = config()
        with mock.patch('whisperwriter.cpu_threads.automatic', return_value=6):
            self.assertEqual(dg.precedence(sections(cfg=cfg), label), ('6', '自動'))
        # (#435: over what the computer has, the page says what whisper-server gets)
        for stored, used in ((4, '4'), (32, '20')):
            cfg['model_options']['whispercpp']['threads'] = stored
            with mock.patch('whisperwriter.cpu_threads.known_limit', return_value=20):
                self.assertEqual(dg.precedence(sections(cfg=cfg), label),
                                 (used, '設定檔 model_options.whispercpp.threads'))
        cfg['model_options']['whispercpp']['extra_args'] = '-t 2'
        self.assertEqual(dg.precedence(sections(cfg=cfg), label),
                         ('2', '設定檔 model_options.whispercpp.extra_args'))

    def test_gpu_device_extra_args_over_env_over_default(self):
        cfg = config()
        # one string, as the settings store it
        for extra, device in (('-dev 2', '2'), ('-nfa --device 3', '3'),
                              ('-dev 2 --device 4', '4')):
            with self.subTest(extra):
                cfg['model_options']['whispercpp']['extra_args'] = extra
                self.assertEqual(
                    dg.precedence(sections(env=environ(WHISPER_ARG_DEVICE='1'), cfg=cfg),
                                  'whisper.cpp GPU 編號'),
                    (device, '設定檔 model_options.whispercpp.extra_args'))
        cfg['model_options']['whispercpp']['extra_args'] = '-dev 2 "open'     # no server runs
        self.assertEqual(dg.precedence(sections(env=environ(WHISPER_ARG_DEVICE='1'), cfg=cfg),
                                       'whisper.cpp GPU 編號'),
                         ('1', '環境變數 WHISPER_ARG_DEVICE'))
        self.assertEqual(dg.precedence(sections(env=environ(WHISPER_ARG_DEVICE='1')),
                                       'whisper.cpp GPU 編號'),
                         ('1', '環境變數 WHISPER_ARG_DEVICE'))
        self.assertEqual(dg.precedence(sections(env={}), 'whisper.cpp GPU 編號'), ('0', '預設'))


class OtherSections(unittest.TestCase):
    def test_paths(self):
        paths = rows(sections(), dg.PATHS_SECTION)
        for key in ('設定檔', 'log 資料夾', '錄音資料夾', '程式資源（bundle）'):
            self.assertTrue(paths[key], key)

    def test_environment_and_runtime(self):
        env = rows(sections(), dg.ENVIRONMENT_SECTION)
        self.assertEqual(env['平台'], 'linux')
        self.assertIn('ydotool', env['偵測到的功能'])
        self.assertEqual(env['鍵盤監聽後端'], 'PynputBackend')
        self.assertEqual(env['錄音快捷鍵'], 'ctrl+shift+space')
        self.assertEqual(env['修正視窗快捷鍵（已註冊）'], 'ctrl+alt+q')
        self.assertIn('Mic B', env['錄音裝置'])
        self.assertEqual(env['GPU'], 'NVIDIA GeForce (vendor nvidia)')

    def test_runtime_missing_says_unknown(self):
        env = rows(sections(runtime={}), dg.ENVIRONMENT_SECTION)
        self.assertEqual(env['鍵盤監聽後端'], '未知')

    def test_text_has_every_section(self):
        text = dg.as_text(sections())
        for title in (dg.PRECEDENCE_SECTION, dg.ENV_SECTION, dg.PATHS_SECTION, dg.ENVIRONMENT_SECTION):
            self.assertIn(f'[{dg.section_title(title)}]', text)   # the shown (translated) title


def schema_sections(file_version, read_only=False, pending=(), program=3):
    from whisperwriter.utils import UpgradeState
    state = UpgradeState(file_version, program, read_only, list(pending))
    return dg.collect(config(), environ(), Environment('linux', frozenset()), RUNTIME,
                      frozen=False, schema=state)


class ConfigurationSchema(unittest.TestCase):
    """rc.7 item 1: the schema version of the configuration file, and the read-only state of one
    that is newer than the program."""

    def rows(self, *args, **kw):
        return rows(schema_sections(*args, **kw), dg.SCHEMA_SECTION)

    def test_a_newer_file_says_it_is_read_only(self):
        shown = self.rows(99, read_only=True)
        self.assertEqual((shown['檔案內的版本'], shown['本程式的版本']), ('99', '3'))
        self.assertEqual(shown['狀態'], '唯讀：由較新的版本寫成，不會被覆寫')

    def test_a_current_file(self):
        self.assertEqual(self.rows(3)['狀態'], '最新')

    def test_an_older_file_names_the_backup_the_next_save_keeps(self):
        self.assertEqual(self.rows(1)['狀態'],
                         '版本較舊；儲存時會升級，舊檔保留為 config.yaml.v1.bak')

    def test_an_older_file_names_the_backup_that_will_hold_it_as_it_is_now(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'config.yaml')
            for name, text in ((path, 'now\n'), (path + '.v1.bak', 'before\n')):
                with open(name, 'w', encoding='utf-8') as handle:
                    handle.write(text)
            with mock.patch.object(app_paths, 'user_config_path', return_value=path):
                beside = self.rows(1)['狀態']
                with open(path + '.v1.2001-12-31.bak', 'w', encoding='utf-8') as handle:
                    handle.write('now\n')
                there = self.rows(1)['狀態']
        self.assertRegex(beside, r'config\.yaml\.v1\.\d{4}-\d\d-\d\d\.bak$')
        self.assertTrue(there.endswith('config.yaml.v1.2001-12-31.bak'), there)

    def test_pending_choices_say_where_to_review_them(self):
        from whisperwriter.config_upgrade import Option, Question
        question = Question('v4.x', 't', 'e', (Option('a', 'A'), Option('b', 'B')), 'a')
        self.assertEqual(self.rows(1, pending=[question])['狀態'],
                         '已用建議的答案升級；請開啟設定檢視這些選擇')

    def test_no_file(self):
        shown = self.rows(None)
        self.assertEqual(shown['檔案內的版本'], '—')
        self.assertEqual(shown['狀態'], '尚無設定檔（使用預設值）')

    def test_it_is_in_the_copied_text(self):
        text = dg.as_text(schema_sections(99, read_only=True))
        self.assertIn(f'[{dg.section_title(dg.SCHEMA_SECTION)}]', text)
        self.assertIn('唯讀', text)

    def test_callers_that_pass_no_state_get_no_section(self):
        self.assertNotIn(dg.SCHEMA_SECTION, [title for title, _ in sections()])

    def test_the_live_collector_reads_the_config_manager(self):
        from whisperwriter.utils import ConfigManager, UpgradeState
        state = UpgradeState(99, 3, True, [])
        with mock.patch.object(ConfigManager, 'get_upgrade_state', return_value=state):
            found = dg.collect_current(config(), RUNTIME)
        self.assertEqual(rows(found, dg.SCHEMA_SECTION)['檔案內的版本'], '99')


class RealProcessSentinel(unittest.TestCase):
    """The live collector over the real os.environ with a sentinel secret set."""

    def test_sentinel_in_the_real_environment_never_reaches_the_text(self):
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL, 'WW_UNLISTED_TOKEN': OUTSIDER}):
            text = dg.as_text(dg.collect_current(config(), RUNTIME))
        self.assertFalse(SENTINEL in text, 'the sentinel secret reached the diagnostics text')
        self.assertFalse(OUTSIDER in text, 'an unlisted variable reached the diagnostics text')
        self.assertTrue(f'已設定（長度 {len(SENTINEL)}）' in text, 'control: the key row is there')


if __name__ == '__main__':
    unittest.main()
