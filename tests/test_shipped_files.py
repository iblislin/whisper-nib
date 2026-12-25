# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#252: a whisper.cpp path (server_path, vad_model_path: hidden settings) that points nowhere gives
way to the shipped file. It is written back only when it named a shipped file in an install folder
of this program; with no shipped file either, the user is told once; Diagnostics says which and
offers 「改用內附的檔案」. A share that does not answer is never waited for long.

Temporary install and configuration folders only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_shipped_files
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import inspect
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths, config_models, config_upgrade  # noqa: E402
from whisperwriter import diagnostics as dg  # noqa: E402
from whisperwriter import shipped_files  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

WINDOWS_SERVER = 'whisper.cpp/whisper-server.exe'
LINUX_SERVER = 'whisper.cpp/whisper-server'
VAD = 'models/ggml-silero-v6.0.0.bin'
EARLIER_VAD = 'models/ggml-silero-v6.2.0.bin'      # what the packages carried up to 0.4 (#306)


def forget_probes():
    for store in (shipped_files._probes, shipped_files._answers, shipped_files._silent):
        store.clear()


class Case(unittest.TestCase):
    """An install folder holding `SHIPS`, a configuration file, and no ConfigManager yet."""
    SHIPS = (WINDOWS_SERVER, VAD)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.install = os.path.join(self.tmp, 'Programs', 'WhisperNib')
        os.makedirs(self.install)
        for relative in self.SHIPS:
            self.touch(os.path.join(self.install, relative))
        # where the program was installed before it was renamed: nothing is there now
        self.old = os.path.join(self.tmp, 'Programs', 'WhisperWriter-zhTW')
        self.config_path = os.path.join(self.tmp, 'config.yaml')
        for target, value in (('install_dir', self.install), ('user_config_path', self.config_path),
                              ('ui_state_path', os.path.join(self.tmp, 'ui-state.json'))):
            patcher = mock.patch.object(app_paths, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        printing = mock.patch('builtins.print')
        self.printed = printing.start()
        self.addCleanup(printing.stop)
        self.addCleanup(setattr, ConfigManager, '_instance', ConfigManager._instance)
        for clear in (forget_probes, shipped_files.repaired.clear):
            clear()
            self.addCleanup(clear)

    def touch(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').close()

    def start(self, server=None, vad=None, vad_filter=True):
        """Write the configuration file and initialise ConfigManager from it."""
        section = dict(server_path=server or os.path.join(self.old, WINDOWS_SERVER),
                       vad_model_path=vad or os.path.join(self.old, VAD),
                       model_path='/m/q8.bin', threads=7)
        data = {config_upgrade.VERSION_KEY: config_models.SCHEMA_VERSION,
                'model_options': {'use_api': False, 'whispercpp': section,
                                  'local': {'backend': 'whispercpp', 'vad_filter': vad_filter}},
                'misc': {'print_to_terminal': False}}
        with open(self.config_path, 'w', encoding='utf-8') as handle:
            yaml.safe_dump(data, handle)
        ConfigManager._instance = None
        ConfigManager.initialize()

    def saved(self):
        with open(self.config_path, encoding='utf-8') as handle:
            return yaml.safe_load(handle)

    def raw(self):
        with open(self.config_path, 'rb') as handle:
            return handle.read()

    def value(self, key):
        return ConfigManager.get_config_value('model_options', 'whispercpp', key)

    def lines(self):
        return [str(c.args[0]) for c in self.printed.call_args_list
                if 'using the shipped file' in str(c.args[0])]

    def options(self):
        return ConfigManager.get_config_section('model_options')

    def rows(self):
        return dict(dg.whispercpp_file_rows(ConfigManager.get_config_section()))

    def assert_stood_in_for_only(self):
        """repair() leaves the file and the value alone; this run uses the shipped files."""
        before, value = self.raw(), self.value('vad_model_path')
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), value)
        self.assertEqual(wcpp.parse_options(self.options())['vad_model_path'],
                         os.path.join(self.install, VAD))
        self.assertIn('找不到設定的檔案，改用內附的檔案', self.rows()['VAD 模型'])


class OldInstallFolder(Case):
    def test_the_defaults_are_written_back_once_and_the_rest_is_kept(self):
        self.start()
        shipped_files.repair()
        section = self.saved()['model_options']['whispercpp']
        self.assertEqual((section['server_path'], section['vad_model_path']), (WINDOWS_SERVER, VAD))
        self.assertEqual((section['model_path'], section['threads']), ('/m/q8.bin', 7))
        self.assertEqual(len(self.lines()), 2)
        self.assertNotIn(self.old, ''.join(self.lines()))       # the file's name, not its folder
        with mock.patch.object(ConfigManager, 'save_config') as save:
            shipped_files.repair()
        save.assert_not_called()
        self.assertEqual(len(self.lines()), 2)

    def test_the_backend_uses_the_shipped_files_even_without_the_write_back(self):
        self.start()
        opts = wcpp.parse_options(self.options())
        self.assertEqual(opts['vad_model_path'], os.path.join(self.install, VAD))
        self.assertEqual(opts['server_path'], os.path.join(self.install, WINDOWS_SERVER))
        self.assertTrue(opts['vad'])

    def test_a_file_that_cannot_be_written(self):
        self.start()
        before = self.raw()
        with mock.patch.object(ConfigManager, 'save_config', side_effect=PermissionError):
            shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_no_configuration_file_is_created(self):
        self.start()
        os.remove(self.config_path)
        shipped_files.repair()
        self.assertFalse(os.path.exists(self.config_path))
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_upgrade_questions_are_not_answered_by_the_write_back(self):
        self.start()
        ConfigManager._require().pending_questions = ['a question']
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_a_profiles_value_is_not_written_to_the_file(self):
        self.start()
        ConfigManager._require()._profile_undo = {
            ('model_options', 'whispercpp', key): None for key in shipped_files.SHIPPED}
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)

    def test_nothing_to_say_and_diagnostics_names_what_happened(self):
        self.start()
        self.assertIn(os.path.join(self.install, VAD), self.rows()['VAD 模型'])
        self.assertEqual(dg.whispercpp_problems(ConfigManager.get_config_section()), [])
        shipped_files.repair()
        self.assertIn('已改用內附的檔案', self.rows()['VAD 模型'])
        self.assertIn('已改用內附的檔案', self.rows()['whisper-server'])
        self.assertEqual(shipped_files.notice_due(self.options()), [])


class WhichPathsAreOurs(Case):
    def ours(self, path, key='vad_model_path'):
        return shipped_files.in_our_folder(key, path)

    def test_every_name_an_install_folder_has_had(self):
        for name in ('WhisperNib', 'WhisperWriter', 'WhisperWriter zh-TW', 'WhisperWriter-zhTW',
                     'whispernib'):
            with self.subTest(name):
                folder = os.path.join(self.tmp, name)
                self.assertTrue(self.ours(os.path.join(folder, VAD)))
                self.assertTrue(self.ours(os.path.join(folder, WINDOWS_SERVER), 'server_path'))

    def test_the_present_install_folder_under_any_name(self):
        with mock.patch.object(app_paths, 'install_dir', return_value=os.path.join(self.tmp, 'x')):
            self.assertTrue(self.ours(os.path.join(self.tmp, 'x', VAD)))
        self.assertTrue(self.ours('models/ggml-silero-v5.1.2.bin'))     # relative

    def test_a_share_that_answers_is_still_not_ours(self):
        with mock.patch.object(shipped_files, 'is_there', return_value=True):
            self.assertFalse(self.ours('\\\\nas\\tools\\WhisperNib\\models\\ggml-silero-v6.2.0.bin'))
            self.assertTrue(self.ours('Q:\\WhisperNib\\models\\ggml-silero-v6.2.0.bin'))

    def test_anything_else_is_the_users_own(self):
        for path in (os.path.join(self.tmp, 'mine', VAD),
                     os.path.join(self.tmp, 'WhisperNib', 'models', 'my-vad.bin'),
                     os.path.join(self.tmp, 'WhisperNib', 'other', 'ggml-silero-v6.2.0.bin'),
                     os.path.join(self.tmp, 'WhisperNib', 'sub', VAD),
                     '\\\\nas\\tools\\WhisperNib\\models\\ggml-silero-v6.2.0.bin',
                     '//nas/tools/WhisperNib/models/ggml-silero-v6.2.0.bin'):
            with self.subTest(path):
                self.assertFalse(self.ours(path))


class EarlierVadFile(Case):
    """#306: the packages carry Silero v6.0 where they carried v6.2, and the configuration of an
    installed copy names the old file."""
    def saved_vad(self):
        return self.saved()['model_options']['whispercpp']['vad_model_path']

    def engine_vad(self):
        return wcpp.parse_options(self.options())['vad_model_path']

    def test_the_msi_took_the_old_file_away(self):
        for configured in (EARLIER_VAD, os.path.join(self.install, EARLIER_VAD),
                           os.path.join(self.old, EARLIER_VAD)):
            with self.subTest(configured):
                forget_probes()
                self.start(server=WINDOWS_SERVER, vad=configured)
                self.assertEqual(self.engine_vad(), os.path.join(self.install, VAD))
                shipped_files.repair()
                self.assertEqual(self.saved_vad(), VAD)
                self.assertEqual(self.engine_vad(), os.path.join(self.install, VAD))

    def test_the_old_file_still_lies_beside_the_new_one(self):
        # a portable zip unpacked over an older one
        self.touch(os.path.join(self.install, EARLIER_VAD))
        for configured in (EARLIER_VAD, os.path.join(self.install, EARLIER_VAD)):
            with self.subTest(configured):
                self.start(server=WINDOWS_SERVER, vad=configured)
                shipped_files.repair()
                self.assertEqual(self.saved_vad(), VAD)
                self.assertEqual(self.engine_vad(), os.path.join(self.install, VAD))
                self.assertNotIn('找不到', self.rows()['VAD 模型'])
        self.assertEqual(len(self.lines()), 2)
        shipped_files.repair()                              # and once is enough
        self.assertEqual(len(self.lines()), 2)
        self.assertTrue(os.path.exists(os.path.join(self.install, EARLIER_VAD)))

    def test_the_old_file_anywhere_else_was_chosen_by_somebody(self):
        for folder in (os.path.join(self.tmp, 'mine'), self.old, self.install):
            own = os.path.join(folder, 'models' if folder != self.install else 'other',
                               os.path.basename(EARLIER_VAD))
            with self.subTest(own):
                self.touch(own)
                self.start(server=WINDOWS_SERVER, vad=own)
                before = self.raw()
                shipped_files.repair()
                self.assertEqual(self.raw(), before)
                self.assertEqual(self.engine_vad(), own)
        self.assertEqual(self.lines(), [])

    def test_a_package_without_the_new_file_keeps_the_old_one(self):
        os.remove(os.path.join(self.install, VAD))
        self.touch(os.path.join(self.install, EARLIER_VAD))
        self.start(server=WINDOWS_SERVER, vad=EARLIER_VAD)
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.engine_vad(), os.path.join(self.install, EARLIER_VAD))


class OwnPaths(Case):
    def test_a_path_that_exists_is_never_changed(self):
        server, vad = os.path.join(self.tmp, 'mine', 'ws'), os.path.join(self.tmp, 'mine', 'v.bin')
        self.touch(server)
        self.touch(vad)
        self.start(server=server, vad=vad)
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        opts = wcpp.parse_options(self.options())
        self.assertEqual((opts['server_path'], opts['vad_model_path']), (server, vad))
        self.assertEqual(self.lines(), [])

    def test_a_missing_path_of_ones_own_stays_in_the_configuration(self):
        self.start(server=WINDOWS_SERVER, vad=os.path.join(self.tmp, 'mine', 'silero.bin'))
        self.assert_stood_in_for_only()

    def test_an_unmapped_drive_letter(self):
        path = 'Q:\\Tools\\WhisperNib\\models\\ggml-silero-v6.2.0.bin'
        self.start(server=WINDOWS_SERVER, vad=path)
        self.assert_stood_in_for_only()
        # control: the same path on a drive that is there is an old install folder
        with mock.patch.object(shipped_files, 'is_there',
                               side_effect=lambda p, *_: p == 'Q:\\'):
            shipped_files.repair()
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_an_unset_vad_model_stays_unset(self):
        self.start()
        ConfigManager.set_config_value(None, 'model_options', 'whispercpp', 'vad_model_path')
        shipped_files.repair()
        self.assertIsNone(self.value('vad_model_path'))


class HeldLook(Case):
    """A file that is there, whose first look does not come back while the test runs: a sleeping
    disk, a busy computer. No answer is not "missing" anywhere."""
    SHIPS = ()

    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.mine = os.path.join(self.tmp, 'slow', 'silero.bin')
        self.touch(self.mine)
        self.hold(self.mine)

    def hold(self, held):
        for name in ('exists', 'isfile'):
            real = getattr(os.path, name)

            def look(path, real=real):
                if path == held:
                    self.release.wait(10)
                return real(path)
            look.__name__ = name
            patcher = mock.patch(f'os.path.{name}', look)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(shipped_files, 'PROBE_WAIT_S', 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.let_go)

    def let_go(self):
        self.release.set()
        for thread in list(shipped_files._probes.values()):
            thread.join(10)

    def server(self):
        path = os.path.join(self.tmp, 'mine', 'whisper-server')
        self.touch(path)
        return path

    def test_the_engine_keeps_the_configured_vad_model(self):
        self.start(server=self.server(), vad=self.mine)
        opts = wcpp.parse_options(self.options())
        self.assertEqual((opts['vad_model_path'], opts['vad']), (self.mine, True))

    def test_nobody_is_told_that_it_is_missing(self):
        self.start(server=self.server(), vad=self.mine)
        self.assertEqual(shipped_files.missing(self.options()), [])
        self.assertEqual(shipped_files.notice_due(self.options()), [])

    def test_diagnostics_and_the_status_page_say_no_answer(self):
        self.start(server=self.server(), vad=self.mine)
        row = self.rows()['VAD 模型']
        self.assertIn('沒有回應', row)
        self.assertNotIn('存在：否', row)
        self.assertNotIn('VAD 已停用', row)
        self.assertEqual(dg.whispercpp_problems(ConfigManager.get_config_section()), [])

    def test_the_shipped_file_stands_in_without_saying_not_found(self):
        self.touch(os.path.join(self.install, VAD))
        self.start(server=self.server(), vad=self.mine)
        self.assertEqual(wcpp.parse_options(self.options())['vad_model_path'],
                         os.path.join(self.install, VAD))
        row = self.rows()['VAD 模型']
        self.assertIn('沒有回應', row)
        self.assertNotIn('找不到', row)


class OwnInstallFolderIsSlow(Case):
    def test_a_file_of_this_install_is_looked_at_however_long_it_takes(self):
        older = os.path.join(self.install, 'models', 'ggml-silero-v5.1.2.bin')
        self.touch(older)
        real = os.path.exists

        def exists(path):
            if path == older:
                threading.Event().wait(0.3)     # the time under test: longer than the limit
            return real(path)
        for patcher in (mock.patch('os.path.exists', exists),
                        mock.patch.object(shipped_files, 'PROBE_WAIT_S', 0.05)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.assertIsNone(shipped_files.fallback('vad_model_path', older))
        self.assertEqual(shipped_files.used('vad_model_path', older), older)


class ShareThatDoesNotAnswer(Case):
    UNC = '//nas/share/WhisperNib/models/ggml-silero-v6.2.0.bin'

    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.asked_on = []
        real_exists, real_isfile = os.path.exists, os.path.isfile

        def stuck(real):
            def look(path):
                if 'nas' not in str(path):
                    return real(path)
                self.asked_on.append(threading.current_thread())
                if not self.release.wait(12):
                    self.release.set()      # a regression fails on the clock, it does not hang
                return False
            look.__name__ = real.__name__
            return look

        for target, value in (('os.path.exists', stuck(real_exists)),
                              ('os.path.isfile', stuck(real_isfile)),
                              ('whisperwriter.shipped_files.PROBE_WAIT_S', 0.2)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.let_go)        # before the patches are undone

    def let_go(self):
        self.release.set()
        for thread in list(shipped_files._probes.values()):
            thread.join(10)

    def test_nothing_waits_long_and_the_configuration_keeps_the_path(self):
        self.start(server=WINDOWS_SERVER, vad=self.UNC)
        before = self.raw()
        started = time.monotonic()
        for _ in range(3):      # start-up, the engine, the Status and Diagnostics pages
            shipped_files.repair()
            self.assertEqual(wcpp.parse_options(self.options())['vad_model_path'],
                             os.path.join(self.install, VAD))
            self.assertEqual(dg.whispercpp_problems(ConfigManager.get_config_section()), [])
            self.rows()
            self.assertEqual(shipped_files.notice_due(self.options()), [])
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.raw(), before)
        self.assertTrue(self.asked_on)
        self.assertNotIn(threading.main_thread(), self.asked_on)


class NoShippedFile(Case):
    """A development checkout, or a system whisper-server: nothing is shipped."""
    SHIPS = ()

    def test_nothing_is_written(self):
        self.start()
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), os.path.join(self.old, VAD))
        self.assertIsNone(wcpp.parse_options(self.options())['vad_model_path'])

    def test_diagnostics_says_why(self):
        self.start()
        self.assertIn('VAD 已停用', self.rows()['VAD 模型'])
        config = ConfigManager.get_config_section()
        self.assertEqual(len(dg.whispercpp_problems(config)), 2)
        self.assertEqual(dg.shipped_offers(config), [])

    def server(self):
        path = os.path.join(self.tmp, 'mine', 'whisper-server')
        self.touch(path)
        return path

    def test_a_missing_vad_model_is_said_once_per_path(self):
        server = self.server()
        self.start(server=server)
        self.assertEqual(shipped_files.notice_due(self.options()), ['vad_model_path'])
        self.assertEqual(shipped_files.notice_due(self.options()), [])
        self.start(server=server, vad=os.path.join(self.tmp, 'elsewhere.bin'))
        self.assertEqual(shipped_files.notice_due(self.options()), ['vad_model_path'])

    def test_a_vad_model_nothing_needs_is_not_announced(self):
        self.start(server=self.server(), vad_filter=False)
        self.assertEqual(shipped_files.notice_due(self.options()), [])

    def host(self):
        return SimpleNamespace(notify=mock.Mock(), _shutting_down=False)

    def test_a_missing_server_gives_one_notification(self):
        from whisperwriter import main
        self.start()
        host = self.host()
        main._notify_engine_failure(host, OSError('cannot start'))
        main._show_missing_files_notice(host)       # runs after a failed load too
        host.notify.assert_called_once()
        _title, message, on_click = host.notify.call_args.args
        self.assertIn('找不到 whisper-server', message)
        self.assertIn('找不到 VAD 模型', message)
        self.assertTrue(callable(on_click))

    def test_another_engine_failure_keeps_its_own_words(self):
        from whisperwriter import main
        self.start(server=self.server())
        host = self.host()
        main._notify_engine_failure(host, OSError('boom'))
        self.assertIn('boom', host.notify.call_args.args[1])


class BuiltFromSource(Case):
    """#272: a source install ships nothing. What tools/build-whispercpp-fork.sh left in its default
    place stands in, so nobody has to write a path into the configuration file."""
    SHIPS = ()

    def setUp(self):
        super().setUp()
        self.data_home = os.path.join(self.tmp, 'data')
        patcher = mock.patch.dict(os.environ, {'XDG_DATA_HOME': self.data_home})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.build = os.path.join(self.data_home, 'whispernib', 'whisper.cpp-fork')

    def built(self):
        for relative in (LINUX_SERVER, VAD):
            self.touch(os.path.join(self.build, relative))
        os.chmod(os.path.join(self.build, LINUX_SERVER), 0o755)

    def test_the_build_stands_in_for_paths_that_are_not_there(self):
        self.built()
        self.start(server=LINUX_SERVER, vad=VAD)
        before = self.raw()
        shipped_files.repair()
        opts = wcpp.parse_options(self.options())
        self.assertEqual(opts['server_path'], os.path.join(self.build, LINUX_SERVER))
        self.assertEqual(opts['vad_model_path'], os.path.join(self.build, VAD))
        self.assertTrue(opts['vad'])
        self.assertEqual(shipped_files.missing(self.options()), [])
        self.assertEqual(dg.whispercpp_problems(ConfigManager.get_config_section()), [])
        self.assertEqual(self.raw(), before, 'the configuration keeps its paths')

    def script(self, sha256=None):
        """The real build script in a repository of its own, with a build step that only leaves a server
        and a VAD model that is fetched from a file."""
        repo, tools = os.path.join(self.tmp, 'repo'), os.path.join(self.tmp, 'bin')
        for relative in ('tools', 'packaging/linux'):
            os.makedirs(os.path.join(repo, relative), exist_ok=True)
        os.makedirs(tools, exist_ok=True)
        shutil.copy(os.path.join(REPO, 'tools', 'build-whispercpp-fork.sh'), os.path.join(repo, 'tools'))
        source = os.path.join(self.tmp, os.path.basename(VAD))
        with open(source, 'wb') as handle:
            handle.write(b'vad')
        for path, text in (
                (os.path.join(tools, 'docker'), '#!/bin/sh\n'),
                (os.path.join(repo, 'packaging/linux/build.sh'),
                 '#!/bin/sh\n[ "$1 $2" = "--whispercpp-only --out" ] || exit 9\nmkdir -p "$3/whisper.cpp"\n'
                 'printf "a\\nb\\npatch: x\\n" > "$3/whisper.cpp/fork.txt"\n'
                 'cp "$0" "$3/whisper.cpp/whisper-server"\n'),
                (os.path.join(repo, 'packaging/linux/pins.env'),
                 f'VAD_MODEL_URL=file://{source}\n'
                 f'VAD_MODEL_SHA256={sha256 or hashlib.sha256(b"vad").hexdigest()}\n')):
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(text)
            os.chmod(path, 0o755)
        return subprocess.run(
            ['bash', os.path.join(repo, 'tools', 'build-whispercpp-fork.sh')], capture_output=True, text=True,
            env=dict(os.environ, PATH=tools + os.pathsep + os.environ['PATH']), timeout=60)

    def test_the_build_script_leaves_both_files_where_the_program_looks(self):
        done = self.script()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(shipped_files.built('server_path'), os.path.join(self.build, LINUX_SERVER))
        self.assertEqual(shipped_files.built('vad_model_path'), os.path.join(self.build, VAD))

    def test_the_build_script_refuses_another_vad_model(self):
        done = self.script(sha256='0' * 64)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('pinned SHA-256', done.stderr)
        self.assertIsNone(shipped_files.built('vad_model_path'))

    def test_a_server_path_that_was_never_set_finds_it_too(self):
        self.built()
        self.start()
        ConfigManager.set_config_value(None, 'model_options', 'whispercpp', 'server_path')
        ConfigManager.set_config_value(None, 'model_options', 'whispercpp', 'vad_model_path')
        opts = wcpp.parse_options(self.options())
        self.assertEqual(opts['server_path'], os.path.join(self.build, LINUX_SERVER))
        self.assertIsNone(opts['vad_model_path'], 'no VAD model set means no VAD (#59)')
        self.assertEqual(dg.whispercpp_problems(ConfigManager.get_config_section())[:1],
                         [dg.tr(dg.VAD_MISSING)])

    def test_a_server_of_ones_own_wins(self):
        self.built()
        mine = os.path.join(self.tmp, 'mine', 'whisper-server')
        self.touch(mine)
        self.start(server=mine)
        self.assertEqual(wcpp.parse_options(self.options())['server_path'], mine)

    def test_a_file_that_cannot_be_run_is_no_server(self):
        self.built()
        os.chmod(os.path.join(self.build, LINUX_SERVER), 0o644)
        self.start(server=LINUX_SERVER, vad=VAD)
        self.assertEqual(shipped_files.missing(self.options()), ['server_path'])

    def test_not_on_windows(self):
        self.built()
        with mock.patch.object(sys, 'platform', 'win32'):
            self.assertIsNone(shipped_files.built('server_path'))

    def test_without_a_build_the_two_ways_are_told(self):
        from whisperwriter import main
        for server in (LINUX_SERVER, None):
            with self.subTest(server=server):
                self.start(server=LINUX_SERVER, vad=VAD)
                ConfigManager.set_config_value(server, 'model_options', 'whispercpp', 'server_path')
                host = SimpleNamespace(notify=mock.Mock(), _shutting_down=False)
                main._notify_engine_failure(host, OSError('cannot start'))
                host.notify.assert_called_once()
                message = host.notify.call_args.args[1]
                for part in ('AppImage', 'tools/build-whispercpp-fork.sh'):
                    self.assertIn(part, message)
                self.assertIn('AppImage', dg.whispercpp_problems(ConfigManager.get_config_section())[0])

    def test_an_installed_program_is_not_told_to_build_anything(self):
        with mock.patch.object(app_paths, 'is_frozen', return_value=True):
            self.assertEqual(dg.server_missing(), dg.tr(dg.SERVER_MISSING))


class AppImage(Case):
    SHIPS = (LINUX_SERVER, VAD)

    def test_a_path_into_an_earlier_mount(self):
        mount = os.path.join(self.tmp, '.mount_WhisXyz', 'usr', 'lib', 'whispernib')
        self.start(server=os.path.join(mount, LINUX_SERVER), vad=os.path.join(mount, VAD))
        shipped_files.repair()
        section = self.saved()['model_options']['whispercpp']
        self.assertEqual((section['server_path'], section['vad_model_path']), (LINUX_SERVER, VAD))


class Button(Case):
    def page(self):
        from whisperwriter.ui import app_window
        page = app_window.DiagnosticsPage(
            error_log_source=lambda: mock.MagicMock(entries=lambda: []), dev_mode=False,
            cursor_tracer=mock.MagicMock(active=False))
        self.addCleanup(page.deleteLater)
        return page

    def test_shown_only_when_it_has_something_to_do(self):
        self.start(server=WINDOWS_SERVER, vad=VAD)
        page = self.page()
        page.refresh()
        self.assertEqual([b.isHidden() for b in page.shipped_buttons.values()], [True, True])

    def test_it_sets_the_shipped_file_saves_and_says_so(self):
        mine = os.path.join(self.tmp, 'mine.bin')
        self.touch(mine)
        self.start(server=WINDOWS_SERVER, vad=mine)
        page = self.page()
        page.refresh()
        button = page.shipped_buttons['vad_model_path']
        self.assertTrue(page.shipped_buttons['server_path'].isHidden())
        self.assertFalse(button.isHidden())
        self.assertEqual(button.text(), '改用內附的 VAD 模型')
        told = []
        page.shippedFileChosen.connect(lambda: told.append(True))
        button.click()
        self.assertEqual(self.saved()['model_options']['whispercpp']['vad_model_path'], VAD)
        self.assertEqual(told, [True])
        self.assertTrue(button.isHidden())

    def test_the_window_forwards_the_pages_signal(self):
        from whisperwriter.ui import app_window
        self.start()
        window = app_window.AppWindow()
        self.addCleanup(window.deleteLater)
        told = []
        window.shippedFileChosen.connect(lambda: told.append(True))
        window.diagnostics_page.shippedFileChosen.emit()
        self.assertEqual(told, [True])


class Wiring(unittest.TestCase):
    def test_main_repairs_before_the_engine_and_rebuilds_after_the_button(self):
        from whisperwriter import main
        from whisperwriter.ui import app_window
        init = inspect.getsource(main.WhisperWriterApp.__init__)
        self.assertLess(init.index('shipped_files.repair'), init.index('initialize_components'))
        whole = inspect.getsource(main.WhisperWriterApp)
        self.assertIn('_show_missing_files_notice(self)', whole)
        self.assertEqual(whole.count('_notify_engine_failure(self, error)'), 2)  # load, rebuild
        self.assertIn('shipped_file.connect(self.reload_backend)',
                      inspect.getsource(main.WhisperWriterApp.connect_window))
        self.assertIn('shippedFileChosen.connect(self.shippedFileChosen)',
                      inspect.getsource(app_window))


if __name__ == '__main__':
    unittest.main()
