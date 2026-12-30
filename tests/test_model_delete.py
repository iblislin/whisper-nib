# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#232: deleting a downloaded model or preview file.

- model_delete removes only files a catalogue row is known to have, in a models directory (every
  one of them, legacy names included); nothing else, not even beside them or behind a link;
- the model in use, the live preview's adapter and a profile's model are refused;
- the model lists show a red trash button, ask in a modal in which Enter cancels, look again
  after the answer, and say what was freed.

Temporary folders only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_delete
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import shutil
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import yaml  # noqa: E402
from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_paths  # noqa: E402
from whispernib import config_models, error_log, model_delete, models, simulate, update_ui  # noqa: E402
from whispernib import whispercpp_preview  # noqa: E402
from whispernib.ui import model_list  # noqa: E402
from whispernib.ui.widgets.modal import Modal  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from wait_support import assert_within  # noqa: E402

R6_Q8, R6_F16, R6_PREVIEW = (models.asset_by_key(k) for k in ('r6-q8_0', 'r6-f16', 'r6-preview'))
R7_Q8 = models.asset_by_key('r7.1-q8_0')
OLD_Q8 = models.asset_by_key('q8_0')            # r3.2, which had other names before


class Folders(unittest.TestCase):
    """Two models directories, an install folder, no profile."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, 'models')
        self.second = os.path.join(self.root, 'second')
        self.install = os.path.join(self.root, 'install')
        self.profiles = os.path.join(self.root, 'profiles')
        for target, value in (
                ('whispernib.models.model_dirs', lambda environ=None: [self.dir, self.second]),
                ('whispernib.app_paths.install_dir',
                 lambda frozen=None, executable=None: self.install),
                ('whispernib.utils.profile_dirs', lambda: [self.profiles])):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def put(self, name, folder=None, size=10):
        path = os.path.join(folder or self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(b'x' * size)
        return path


class Deleting(Folders):
    def test_every_copy_under_every_name_and_nothing_else(self):
        mine = [self.put(models.asset_names(OLD_Q8)[0]),
                self.put(models.asset_names(OLD_Q8)[1], size=20),
                self.put(OLD_Q8.file, self.second, size=30)]
        kept = [self.put(name) for name in (
            models.asset_by_key('f16').file, models.asset_by_key('f16').file + '.part',
            OLD_Q8.file + '.bak',
            'ggml-my-own.bin', models.VAD_FILE, R6_PREVIEW.file)]
        kept.append(self.put(OLD_Q8.file, os.path.join(self.root, 'elsewhere')))
        kept.append(self.put(OLD_Q8.file, os.path.join(self.install, 'models')))
        kept.append(self.put(OLD_Q8.file, os.path.join(self.dir, 'sub')))
        self.assertEqual(model_delete.delete(OLD_Q8), 60)
        self.assertEqual([os.path.exists(p) for p in mine], [False] * 3)
        self.assertEqual([os.path.exists(p) for p in kept], [True] * len(kept))

    def test_a_link_goes_and_its_target_stays(self):
        target = self.put('real.bin', os.path.join(self.root, 'elsewhere'), size=1000)
        os.makedirs(self.dir)
        link = os.path.join(self.dir, R6_Q8.file)
        os.symlink(target, link)
        self.assertLess(model_delete.delete(R6_Q8), 1000)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.exists(target))


class TheOldEngine(Folders):
    """What the program downloaded for faster-whisper (#272), and nothing beside it."""

    def ct2(self, *parts, folder=None):
        return os.path.join(folder or self.dir, 'ct2', *parts)

    def test_its_downloads_go_whole_and_broken_off_from_every_models_folder(self):
        self.put('model.bin', self.ct2('small'), size=100)
        self.put('config.json', self.ct2('small'))
        self.put('model.bin.part', self.ct2('whisper-turbo-zhtw-r7.1.part'), size=40)
        self.put('model.bin', self.ct2('large-v3', folder=self.second), size=200)
        ours = self.put(R7_Q8.file)
        self.assertEqual(model_delete.size_of(model_delete.old_engine_files()), 350)
        self.assertEqual(model_delete.delete_old_engine(), 350)
        self.assertEqual(model_delete.old_engine_files(), [])
        self.assertEqual(os.listdir(self.dir), [os.path.basename(ours)])    # and no empty folder
        self.assertEqual(os.listdir(self.second), [])

    def test_what_is_the_users_stays(self):
        self.put('model.bin', self.ct2('small'))
        kept = [self.put('notes.txt', self.ct2('small')),               # beside our file
                self.put('model.bin', self.ct2('my-own-model')),        # a name of their own
                self.put('model.bin', os.path.join(self.dir, 'small')),
                self.put('model.bin', os.path.join(self.root, 'hf', 'small'))]
        model_delete.delete_old_engine()
        self.assertFalse(os.path.exists(self.ct2('small', 'model.bin')))
        self.assertEqual([os.path.exists(p) for p in kept], [True] * len(kept))

    def test_nothing_behind_a_link(self):
        target = os.path.join(self.root, 'hf')
        model = self.put('model.bin', os.path.join(target, 'small'))
        os.makedirs(self.ct2())
        os.symlink(os.path.join(target, 'small'), self.ct2('small'))    # one linked model
        os.makedirs(self.second)
        os.symlink(target, self.ct2(folder=self.second))                # the whole folder linked
        self.assertEqual(model_delete.old_engine_files(), [])
        model_delete.delete_old_engine()
        self.assertTrue(os.path.exists(model))
        self.assertTrue(os.path.islink(self.ct2('small')))

    def test_nothing_behind_a_junction_of_windows(self):
        """It leads elsewhere as a link does, and os.path.islink says no."""
        path = self.put('model.bin', self.ct2('small'))
        for junction in (self.ct2('small'), self.ct2()):
            with self.subTest(junction), mock.patch.object(
                    os.path, 'isjunction', lambda p, junction=junction: os.fspath(p) == junction):
                self.assertEqual(model_delete.old_engine_files(), [])
                model_delete.delete_old_engine()
                self.assertTrue(os.path.exists(path))
        self.assertEqual(model_delete.old_engine_files(), [path])       # the control

    def test_a_file_that_cannot_be_removed_is_told(self):
        path = self.put('model.bin', self.ct2('small'))
        self.addCleanup(simulate.disarm)
        simulate.arm('model-delete')
        with self.assertRaises(OSError):
            model_delete.delete_old_engine()
        self.assertTrue(os.path.exists(path))

    def test_with_nothing_there(self):
        self.assertEqual(model_delete.old_engine_files(), [])
        self.assertEqual(model_delete.delete_old_engine(), 0)


class Held(Folders):
    def options(self, path=None, backend='whispercpp', **local):
        return {'use_api': False, 'local': dict(local, backend=backend),
                'whispercpp': {'model_path': path}, 'common': {}}

    def why(self, spec, held):
        return model_delete.why_not(spec, held)

    def test_the_model_of_the_settings_also_when_no_path_is_set(self):
        path = self.put(R6_Q8.file)
        self.put(R6_F16.file)
        for configured in (path, None):
            held = model_delete.in_use(self.options(configured), False)
            picked = [s for s in (R6_Q8, R6_F16) if self.why(s, held)]
            self.assertEqual(len(picked), 1)
            self.assertEqual(self.why(picked[0], held), model_delete.IN_USE)

    def test_what_the_running_engine_holds(self):
        q8, f16 = self.put(R6_Q8.file), self.put(R6_F16.file)
        other, adapter = self.put(R7_Q8.file), self.put(R6_PREVIEW.file)
        engine = SimpleNamespace(opts={'model_path': f16, 'selected_model': f16,
                                       'stream_fallback': q8, 'stream_adapter': adapter},
                                 running_model=q8)
        held = model_delete.in_use(self.options(other), True, engine)
        self.assertEqual([self.why(s, held) for s in (R6_Q8, R6_F16, R7_Q8, R6_PREVIEW)],
                         ['in_use', 'in_use', 'in_use', 'preview'])
        # #464: the second file of an f16 preview that fits is held, for its own reason
        engine = SimpleNamespace(opts={'model_path': f16, 'selected_model': f16,
                                       'stream_fallback': q8, 'stream_adapter': adapter},
                                 running_model=f16)
        held = model_delete.in_use(self.options(f16), True, engine)
        self.assertEqual([self.why(s, held) for s in (R6_Q8, R6_F16)], ['standby', 'in_use'])
        # the preview off: the engine has no adapter, so the file may go
        engine = SimpleNamespace(opts={'model_path': other}, running_model=None)
        held = model_delete.in_use(self.options(other), False, engine)
        self.assertIsNone(self.why(R6_PREVIEW, held))

    def test_while_the_engine_is_built_the_preview_files_of_the_next_one(self):
        path = self.put(R6_Q8.file)
        self.put(R6_PREVIEW.file)
        held = model_delete.in_use(self.options(path), True)
        self.assertEqual(self.why(R6_PREVIEW, held), model_delete.PREVIEW)
        held = model_delete.in_use(self.options(path), False)
        self.assertIsNone(self.why(R6_PREVIEW, held))

    def test_what_a_profile_selects(self):
        path = self.put(R6_Q8.file)
        os.makedirs(self.profiles)
        with open(os.path.join(self.profiles, 'old.yaml'), 'w', encoding='utf-8') as f:
            f.write(f'model_options:\n  whispercpp:\n    model_path: {path!r}\n')
        with open(os.path.join(self.profiles, 'broken.yaml'), 'w', encoding='utf-8') as f:
            f.write('model_options: [')
        held = model_delete.profile_selections()
        self.assertEqual(self.why(R6_Q8, held), ('profile', 'old'))
        self.assertIsNone(self.why(R6_F16, held))


class UnderAProfile(Folders):
    """#397: what the settings need when another profile, or none, is chosen. The real settings."""

    def config(self, profile='', profiles=(), **settings):
        os.makedirs(self.profiles, exist_ok=True)
        for name, options in dict(profiles).items():
            with open(os.path.join(self.profiles, name + '.yaml'), 'w', encoding='utf-8') as f:
                yaml.safe_dump({'schema_version': config_models.SCHEMA_VERSION, **options}, f)
        path = os.path.join(self.root, 'config.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'schema_version': config_models.SCHEMA_VERSION, **settings}, f)
        before = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', before)
        ConfigManager._instance = None
        with mock.patch.object(app_paths, 'user_config_path', lambda *a, **k: path), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': profile}):
            ConfigManager.initialize()

    def why(self, spec):
        """As the pages ask, without a running engine."""
        held = {**model_delete.profile_selections(), **model_delete.in_use(
            ConfigManager.get_config_section('model_options'),
            ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True)}
        return model_delete.why_not(spec, held)

    @staticmethod
    def model(path, **misc):
        return {'model_options': {'whispercpp': {'model_path': path}}, **({'misc': misc} if misc else {})}

    def test_the_model_of_the_settings_below_a_profile(self):
        below, above = self.put(R6_Q8.file), self.put(R7_Q8.file)
        self.config('mine', {'mine': self.model(above)}, **self.model(below))
        self.assertEqual((self.why(R7_Q8), self.why(R6_Q8)), (model_delete.IN_USE, model_delete.BELOW_PROFILE))

    def test_its_preview_file_too(self):
        below, above = self.put(R6_Q8.file), self.put(R7_Q8.file)
        self.put(R6_PREVIEW.file)
        for on, reason in ((True, model_delete.BELOW_PROFILE), (False, None)):
            with self.subTest(preview=on):
                self.config('mine', {'mine': self.model(above, whisper_stream_preview=False)},
                            **self.model(below, whisper_stream_preview=on))
                self.assertEqual(self.why(R6_PREVIEW), reason)

    def test_the_preview_file_of_a_profile(self):
        other, base = self.put(R6_Q8.file), self.put(R7_Q8.file)
        self.put(R6_PREVIEW.file)
        for below, own, reason in ((True, {}, (model_delete.PROFILE_PREVIEW, 'mine')), (False, {}, None),
                                   (False, {'whisper_stream_preview': True}, (model_delete.PROFILE_PREVIEW, 'mine')),
                                   (True, {'whisper_stream_preview': False}, None)):
            with self.subTest(below=below, own=own):
                self.config('', {'mine': self.model(other, **own)},
                            **self.model(base, whisper_stream_preview=below))
                self.assertEqual((self.why(R6_Q8), self.why(R6_PREVIEW)), ((model_delete.PROFILE, 'mine'), reason))

    def test_an_old_profile_counts_as_it_would_be_applied(self):
        # its "off" is the former default, which the upgrade takes out (#235)
        old = {'schema_version': 5, **self.model(self.put(R6_Q8.file), whisper_stream_preview=False)}
        self.put(R6_PREVIEW.file)
        self.config('', {'mine': old}, **self.model(self.put(R7_Q8.file), whisper_stream_preview=True))
        self.assertEqual(self.why(R6_PREVIEW), (model_delete.PROFILE_PREVIEW, 'mine'))

    def test_a_profile_that_only_switches_the_preview_on(self):
        self.config('', {'mine': {'misc': {'whisper_stream_preview': True}}},
                    **self.model(self.put(R6_Q8.file), whisper_stream_preview=False))
        self.put(R6_PREVIEW.file)
        self.assertEqual(self.why(R6_PREVIEW), (model_delete.PROFILE_PREVIEW, 'mine'))

    def test_without_a_profile_there_is_nothing_below(self):
        self.config('', **self.model(self.put(R7_Q8.file)))
        self.put(R6_Q8.file)
        self.assertEqual((self.why(R7_Q8), self.why(R6_Q8)), (model_delete.IN_USE, None))


class ListCase(Folders):
    """The whisper.cpp list over a controller with no network."""

    def setUp(self):
        super().setUp()
        self.ctl = update_ui.ModelController(
            lambda: (None, 'no token'), lambda t, m: None, lambda p: None,
            models_dir=lambda: self.dir, digests=models.DigestCache(),
            release_cache=models.ResponseCache())
        self.addCleanup(self.ctl.shutdown)
        self.configured = None
        self.holding = {}
        self.ctl.held = lambda: self.holding
        self.reported = []
        patcher = mock.patch.object(error_log, 'report',
                                    lambda e, stage=None, fallback=None:
                                    self.reported.append((type(e).__name__, stage)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def list(self):
        panel = model_list.ModelList(path_value=lambda: self.configured)
        self.addCleanup(panel.deleteLater)
        panel.set_controller(self.ctl)
        self.settle(panel)
        return panel

    def settle(self, panel):
        self.ctl.ensure_listing()       # no client: the files are compared with nothing
        assert_within(self, lambda: all(self.ctl.check(s.key) not in ('verifying', 'queued')
                                        for s in panel.specs), 'the files are checked')
        panel.refresh()

    def answer(self, panel, delete=True, also=False):
        asked = []

        def ask(spec, size, companion):
            asked.append((spec.key, size, companion.key if companion else None))
            return delete, delete and also
        patcher = mock.patch.object(panel, 'ask_delete', ask)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked


class Buttons(ListCase):
    def test_only_a_row_with_a_file_in_a_models_folder_has_one(self):
        self.put(R6_Q8.file)
        self.put(R6_PREVIEW.file, os.path.join(self.install, 'models'))     # shipped
        self.configured = self.put(R7_Q8.file)
        panel = self.list()
        shown = [key for key in panel.keys() if not panel.delete_button(key).isHidden()]
        self.assertEqual(shown, ['r7.1-q8_0', 'r6-q8_0'])
        trash = panel.delete_button('r6-q8_0')
        self.assertEqual((trash.kind, trash.text(), trash.toolTip()), ('red', '', '刪除'))
        self.assertTrue(trash.isEnabled())
        in_use = panel.delete_button('r7.1-q8_0')
        self.assertFalse(in_use.isEnabled())
        self.assertIn('正在使用這個模型', in_use.toolTip())

    def test_the_reasons(self):
        self.put(R6_Q8.file)
        self.configured = self.put(R7_Q8.file)
        adapter = self.put(R6_PREVIEW.file)
        self.holding = {model_delete._norm(adapter): model_delete.PREVIEW}
        panel = self.list()
        self.assertIn('即時預覽正在使用', panel.delete_button('r6-preview').toolTip())
        self.assertFalse(panel.delete_button('r6-preview').isEnabled())
        self.holding = {model_delete._norm(adapter): (model_delete.PROFILE, 'mine')}
        panel.refresh()
        self.assertIn('mine', panel.delete_button('r6-preview').toolTip())
        for reason, words in (((model_delete.PROFILE_PREVIEW, 'mine'), 'profile mine 的即時預覽使用這個檔案。'),
                              (model_delete.BELOW_PROFILE, '不用 profile 時，你的設定使用這個檔案。')):
            self.holding = {model_delete._norm(adapter): reason}
            panel.refresh()
            self.assertEqual(panel.delete_button('r6-preview').toolTip(), words)
            self.assertFalse(panel.delete_button('r6-preview').isEnabled())
        with mock.patch.object(self.ctl, 'check', return_value='queued'):
            panel.refresh()
            self.assertFalse(panel.delete_button('r6-q8_0').isEnabled())


class PreviewState(ListCase):
    """#427: the preview file's row says what its trash button says."""

    def setUp(self):
        super().setUp()
        self.configured = self.put(R6_Q8.file)
        self.adapter = self.put(R6_PREVIEW.file)
        self.preview_on = True
        self.ctl.held = lambda: model_delete.in_use(
            {'whispercpp': {'model_path': self.configured},
             'local': {'backend': 'whispercpp'}, 'common': {}}, self.preview_on)

    def assert_row(self, panel, state, text, deletable):
        self.assertEqual((panel.row_state('r6-preview'), panel.status_text('r6-preview'),
                          panel.delete_button('r6-preview').isEnabled()),
                         (state, text, deletable))
        self.assertTrue(panel.button('r6-preview').isHidden())

    def test_in_use_while_the_live_preview_uses_it(self):
        panel = self.list()
        self.assert_row(panel, 'in_use', '使用中', False)
        tip = panel.delete_button('r6-preview').toolTip()
        self.assertIn('即時預覽正在使用', tip)
        self.assertNotIn('正在使用這個模型', tip)

    def test_downloaded_with_the_preview_off_or_another_rounds_model(self):
        self.preview_on = False
        panel = self.list()
        self.assert_row(panel, 'downloaded', '已下載', True)
        self.preview_on = True
        self.configured = self.put(R7_Q8.file)
        panel.refresh()
        self.assert_row(panel, 'downloaded', '已下載', True)

    def test_it_follows_the_engine(self):
        panel = self.list()
        self.preview_on = False
        panel.engine_changed()
        self.assert_row(panel, 'downloaded', '已下載', True)
        self.preview_on = True
        panel.engine_changed()
        self.assert_row(panel, 'in_use', '使用中', False)

    def test_the_copy_in_the_package_is_in_use_too(self):
        os.remove(self.adapter)
        shipped = self.put(R6_PREVIEW.file, os.path.join(self.install, 'models'))
        self.ctl.held = lambda: ({model_delete._norm(shipped): model_delete.PREVIEW}
                                 if self.preview_on else {})
        panel = self.list()
        self.assertEqual(panel.status_text('r6-preview'), '使用中')
        self.assertTrue(panel.delete_button('r6-preview').isHidden())   # not ours to delete
        self.preview_on = False
        panel.engine_changed()
        self.assertEqual(panel.status_text('r6-preview'), '已下載')

    def test_what_the_program_holds_is_asked_once_a_refresh(self):
        panel = self.list()
        held = self.ctl.held
        with mock.patch.object(self.ctl, 'held', side_effect=held) as asked:
            panel.refresh()
        self.assertEqual(asked.call_count, 1)

    def test_the_states_before_it_stay(self):
        panel = self.list()
        with mock.patch.object(self.ctl, 'check', return_value='verifying'):
            panel.refresh()
            self.assertEqual(panel.row_state('r6-preview'), 'verifying')
        with mock.patch.object(self.ctl, 'check', return_value='queued'):
            panel.refresh()
            self.assertEqual(panel.row_state('r6-preview'), 'queued')
        with mock.patch.object(panel, '_outdated', return_value=True):
            panel.refresh()
            self.assertEqual(panel.row_state('r6-preview'), 'outdated')
        self.ctl.download_key = 'r6-preview'
        self.addCleanup(setattr, self.ctl, 'download_key', None)
        panel.refresh()
        self.assertEqual(panel.row_state('r6-preview'), 'downloading')
        self.ctl.download_key = None
        os.remove(self.adapter)
        panel.refresh()
        self.assertEqual(panel.row_state('r6-preview'), 'absent')

    def held_recheck(self, panel):
        """「重新檢查」 whose hashing waits for `gates[file name].set()`."""
        gates = {os.path.basename(p): threading.Event() for p in (self.configured, self.adapter)}

        def hasher(path, cancel=None):
            gates[os.path.basename(path)].wait(60)
            return '0' * 64
        self.ctl.digests = models.DigestCache(hasher=hasher)
        for gate in gates.values():
            self.addCleanup(gate.set)       # before ctl.shutdown
        panel.recheck_button.click()
        return gates[os.path.basename(self.configured)], gates[os.path.basename(self.adapter)]

    def test_a_recheck_shows_in_both_rows_in_use(self):
        panel = self.list()
        shown = []

        def note():
            shown.append((panel.status_text('r6-q8_0'), panel.status_text('r6-preview')))
        model, preview = self.held_recheck(panel)
        assert_within(self, lambda: self.ctl.check_percent('r6-q8_0') == 0, 'the model is read')
        note()
        model.set()
        assert_within(self, lambda: self.ctl.check_percent('r6-preview') == 0, 'the preview file is read')
        note()
        preview.set()
        assert_within(self, lambda: not self.ctl.checking(), 'the check ends')
        note()
        self.assertEqual(shown, [('檢查中… 0%', '等待檢查'), ('使用中', '檢查中… 0%'), ('使用中', '使用中')])

    def test_the_buttons_of_a_row_in_use_stay_while_it_is_checked(self):
        panel = self.list()

        def buttons():
            return [(panel.button(k).isHidden(), panel.delete_button(k).isEnabled(),
                     panel.delete_button(k).toolTip()) for k in ('r6-q8_0', 'r6-preview')]
        before = buttons()
        self.assertEqual([b[:2] for b in before], [(True, False), (True, False)])
        model, preview = self.held_recheck(panel)
        self.assertEqual((panel.row_state('r6-q8_0'), panel.row_state('r6-preview')), ('queued', 'queued'))
        self.assertEqual(buttons(), before)
        assert_within(self, lambda: panel.row_state('r6-q8_0') == 'verifying', 'the model is read')
        self.assertEqual(buttons(), before)
        model.set()
        preview.set()
        assert_within(self, lambda: not self.ctl.checking(), 'the check ends')
        self.assertEqual(buttons(), before)

    def test_a_check_that_ends_without_a_verdict_goes_back_to_in_use(self):
        panel = self.list()
        with mock.patch.object(self.ctl, 'check', return_value='verifying'):
            panel.refresh()
            self.assertEqual(panel.row_state('r6-q8_0'), 'verifying')
        with mock.patch.object(self.ctl, 'check', return_value=None):
            self.ctl.rowChanged.emit('r6-q8_0')
            self.assertEqual(panel.row_state('r6-q8_0'), 'in_use')

    def test_a_mismatch_shows_in_the_row_in_use(self):
        panel = self.list()
        wrong = models.LocalCheck('mismatch', self.configured)
        with mock.patch.object(self.ctl, 'check', return_value=wrong):
            self.ctl.rowChanged.emit('r6-q8_0')
            self.assertEqual(panel.status_text('r6-q8_0'), '檢查碼不符')
            self.assertFalse(panel.button('r6-q8_0').isHidden())
            self.assertFalse(panel.delete_button('r6-q8_0').isEnabled())

    def test_a_check_that_starts_while_it_is_in_use_is_shown(self):
        panel = self.list()
        with mock.patch.object(self.ctl, 'check', return_value='verifying'):
            self.ctl.rowChanged.emit('r6-preview')
            self.assertEqual(panel.row_state('r6-preview'), 'verifying')


class BesideQ6K(ListCase):
    """#464: what the live preview's second file is. The larger q8_0 is none beside q6_k."""

    def test_the_q8_0_that_is_not_chosen_can_be_deleted(self):
        r7_q6, preview = (models.asset_by_key(k) for k in ('r7.1-q6_k', 'r7.1-preview'))
        self.configured, q8 = self.put(r7_q6.file), self.put(R7_Q8.file)
        self.put(preview.file)
        plan = whispercpp_preview.plan(self.configured)
        self.assertEqual(plan.model, self.configured)                   # control: the preview runs
        self.assertIsNotNone(plan.adapter)
        engine = SimpleNamespace(
            opts={'model_path': plan.model, 'selected_model': self.configured,
                  'stream_adapter': plan.adapter, 'stream_fallback': plan.fallback},
            running_model=plan.model)
        self.ctl.held = lambda: model_delete.in_use(
            {'whispercpp': {'model_path': self.configured},
             'local': {'backend': 'whispercpp'}, 'common': {}}, True, engine)
        panel = self.list()
        self.answer(panel)
        self.assertFalse(panel.delete_button('r7.1-q6_k').isEnabled())  # control: in use
        trash = panel.delete_button('r7.1-q8_0')
        self.assertTrue(trash.isEnabled(), trash.toolTip())
        trash.click()
        self.assertFalse(os.path.exists(q8))

    def test_the_second_file_of_f16_is_held_and_says_why(self):
        self.configured = self.put(R6_F16.file)
        q8 = self.put(R6_Q8.file)
        self.put(R6_PREVIEW.file)
        self.ctl.held = lambda: model_delete.in_use(
            {'whispercpp': {'model_path': self.configured, 'stream_precision': 'f16'},
             'local': {'backend': 'whispercpp'}, 'common': {}}, True)
        trash = self.list().delete_button('r6-q8_0')
        self.assertFalse(trash.isEnabled())
        self.assertEqual(trash.toolTip(), '即時預覽無法啟動時，會改用這個檔案。要刪除它，請先關閉即時預覽並套用。')
        self.assertTrue(os.path.exists(q8))


class Flow(ListCase):
    def setUp(self):
        super().setUp()
        self.configured = self.put(R7_Q8.file)

    def test_cancel_keeps_the_file(self):
        path = self.put(R6_Q8.file)
        panel = self.list()
        asked = self.answer(panel, delete=False)
        panel.delete_button('r6-q8_0').click()
        self.assertEqual(asked, [('r6-q8_0', 10, None)])
        self.assertTrue(os.path.exists(path))
        self.assertTrue(panel.freed.isHidden())

    def test_confirm_deletes_and_the_row_returns_to_not_downloaded(self):
        path = self.put(R6_Q8.file, size=2_000_000)
        panel = self.list()
        self.answer(panel)
        panel.delete_button('r6-q8_0').click()
        self.assertFalse(os.path.exists(path))
        self.assertEqual(panel.row_state('r6-q8_0'), 'absent')
        self.assertTrue(panel.delete_button('r6-q8_0').isHidden())
        self.assertFalse(panel.freed.isHidden())
        self.assertEqual(panel.freed.text(), '已刪除 r6 q8_0，釋出 2.0 MB。')
        self.assertTrue(panel.freed_timer.isActive())

    def test_the_last_model_of_a_round_offers_its_preview_file(self):
        model, adapter = self.put(R6_Q8.file), self.put(R6_PREVIEW.file, size=5)
        panel = self.list()
        asked = self.answer(panel, also=True)
        panel.delete_button('r6-q8_0').click()
        self.assertEqual(asked, [('r6-q8_0', 10, 'r6-preview')])
        self.assertFalse(os.path.exists(model) or os.path.exists(adapter))

    def test_no_offer_while_the_round_keeps_a_model_or_the_file_is_held(self):
        self.put(R6_Q8.file)
        self.put(R6_F16.file)
        adapter = self.put(R6_PREVIEW.file)
        panel = self.list()
        asked = self.answer(panel)
        panel.delete_button('r6-q8_0').click()
        self.holding = {model_delete._norm(adapter): model_delete.PREVIEW}
        panel.delete_button('r6-f16').click()
        self.assertEqual([a[2] for a in asked], [None, None])
        self.assertTrue(os.path.exists(adapter))

    def test_what_came_into_use_while_the_question_was_open_stays(self):
        path = self.put(R6_Q8.file)
        panel = self.list()

        def ask(spec, size, companion):
            self.holding = {model_delete._norm(path): model_delete.IN_USE}
            return True, False
        with mock.patch.object(panel, 'ask_delete', ask):
            panel.delete_button('r6-q8_0').click()
        self.assertTrue(os.path.exists(path))
        self.assertTrue(panel.freed.isHidden())

    def test_a_file_that_cannot_be_removed_is_reported(self):
        path = self.put(R6_Q8.file)
        panel = self.list()
        self.answer(panel)
        simulate.arm('model-delete')
        self.addCleanup(simulate.disarm) if hasattr(simulate, 'disarm') else None
        panel.delete_button('r6-q8_0').click()
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.reported, [('SimulatedError', error_log.MODEL_DELETE)])
        self.assertEqual(panel.row_state('r6-q8_0'), 'downloaded')
        self.assertTrue(panel.freed.isHidden())

    def test_the_words_of_the_failure(self):
        self.assertEqual(error_log.classify(PermissionError(13, 'x'), error_log.MODEL_DELETE),
                         ('export', 'model-not-deleted'))
        self.assertEqual(error_log.code_title('model-not-deleted'), '模型沒有刪除')


class Dialog(ListCase):
    """The real modal: Enter cancels, the red button deletes."""
    REAL_MODALS = True          # tests/modal_guard.py

    def setUp(self):
        super().setUp()
        self.configured = self.put(R7_Q8.file)
        self.path = self.put(R6_Q8.file)
        self.put(R6_PREVIEW.file)

    def click_trash(self, act):
        panel = self.list()
        panel.resize(900, 700)
        panel.show()
        self.addCleanup(panel.hide)
        seen = {}

        def look():
            box = Modal.running()
            if box is None or box.phase() != 'shown':
                QTimer.singleShot(10, look)
                return
            seen['buttons'] = [(b.text(), b.variant) for b in box.actions()]
            seen['focus'] = QApplication.focusWidget().text()
            seen['text'] = (box.title(), box.text())
            act(box)
        QTimer.singleShot(0, look)
        panel.delete_button('r6-q8_0').click()
        return panel, seen

    def test_enter_cancels(self):
        after = {}

        def keys(box):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
            after['role'] = box.clicked_role()
            if box.phase() == 'shown':
                box.reject()
        _panel, seen = self.click_trash(keys)
        self.assertEqual(after['role'], 'reject')       # Enter is 「取消」
        self.assertEqual(seen['buttons'], [('取消', 'default'), ('刪除', 'red')])
        self.assertEqual(seen['focus'], '取消')
        self.assertEqual(seen['text'][0], '刪除 r6 q8_0？')
        self.assertIn('這個版本無法重新下載它', seen['text'][1])
        self.assertTrue(os.path.exists(self.path))

    def test_the_red_button_deletes_both(self):
        self.click_trash(lambda box: box.actions()[1].click())
        self.assertEqual([n for n in os.listdir(self.dir) if 'r6' in n], [])


class Wiring(unittest.TestCase):
    def test_main_tells_the_list_what_it_holds(self):
        import inspect
        from whispernib import main
        source = inspect.getsource(main.WhisperWriterApp.setup_model_download)
        self.assertIn('self.model_controller.held = self.held_model_files', source)


if __name__ == '__main__':
    unittest.main()
