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
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths, ct2_controller, ct2_models  # noqa: E402
from whisperwriter import error_log, model_delete, models, simulate, update_ui  # noqa: E402
from whisperwriter.ui import model_list  # noqa: E402
from whisperwriter.ui.widgets.modal import Modal  # noqa: E402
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
                ('whisperwriter.models.model_dirs', lambda environ=None: [self.dir, self.second]),
                ('whisperwriter.app_paths.install_dir',
                 lambda frozen=None, executable=None: self.install),
                ('whisperwriter.utils.profile_dirs', lambda: [self.profiles])):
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

    def test_a_ct2_folder_loses_its_known_files_and_keeps_the_users(self):
        spec = ct2_models.own_models()[0]
        folder = os.path.join(self.dir, 'ct2', spec.key)
        for name in ('model.bin', 'config.json', 'vocabulary.json'):
            self.put(name, folder)
        note = self.put('notes.txt', folder)
        model_delete.delete(spec)
        self.assertEqual(os.listdir(folder), ['notes.txt'])
        os.remove(note)
        self.put('model.bin', folder)
        model_delete.delete(spec)
        self.assertFalse(os.path.exists(folder))

    def test_a_linked_ct2_folder_is_left_alone(self):
        spec = ct2_models.own_models()[0]
        target = os.path.dirname(self.put('model.bin', os.path.join(self.root, 'hf')))
        os.makedirs(os.path.join(self.dir, 'ct2'))
        os.symlink(target, os.path.join(self.dir, 'ct2', spec.key))
        self.assertEqual(model_delete.files_of(spec), [])
        model_delete.delete(spec)
        self.assertEqual(os.listdir(target), ['model.bin'])

    def test_the_known_ct2_files_cover_the_catalogue(self):
        listed = {f.path for spec in ct2_models.stock_models() for f in spec.files}
        self.assertTrue(listed)
        self.assertLessEqual(listed, set(model_delete.CT2_FILES))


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
            f.write(f'model_options:\n  whispercpp:\n    model_path: {path!r}\n'
                    '  local:\n    model: small\n')
        with open(os.path.join(self.profiles, 'broken.yaml'), 'w', encoding='utf-8') as f:
            f.write('model_options: [')
        held = model_delete.profile_selections()
        self.assertEqual(self.why(R6_Q8, held), ('profile', 'old'))
        self.assertEqual(self.why(ct2_models.spec_of('small'), held), ('profile', 'old'))
        self.assertIsNone(self.why(R6_F16, held))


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

    def test_a_list_without_preview_files_is_not_read_again(self):
        panel = model_list.Ct2ModelList()
        self.addCleanup(panel.deleteLater)
        with mock.patch.object(panel, 'refresh') as refresh:
            panel.engine_changed()
        refresh.assert_not_called()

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

    def test_a_check_that_starts_while_it_is_in_use_is_shown(self):
        panel = self.list()
        with mock.patch.object(self.ctl, 'check', return_value='verifying'):
            self.ctl.rowChanged.emit('r6-preview')
            self.assertEqual(panel.row_state('r6-preview'), 'verifying')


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


class Ct2(Folders):
    def test_the_ct2_list_deletes_its_folder(self):
        spec = ct2_models.spec_of('small')
        folder = os.path.join(self.dir, 'ct2', 'small')
        self.put('model.bin', folder, size=100)
        ctl = ct2_controller.Ct2ModelController(
            lambda: (None, 'no token'), lambda t, m: None, lambda p: None,
            models_dir=lambda: self.dir, digests=models.DigestCache())
        self.addCleanup(ctl.shutdown)
        ctl.held = lambda: {}
        panel = model_list.Ct2ModelList(name_value=lambda: 'base')
        self.addCleanup(panel.deleteLater)
        panel.set_controller(ctl)
        assert_within(self, lambda: ctl.check(spec.key) not in ('verifying', 'queued'),
                      'the folder is checked')
        panel.refresh()
        with mock.patch.object(panel, 'ask_delete', return_value=(True, False)):
            panel.delete_button('small').click()
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(panel.row_state('small'), 'absent')


class Wiring(unittest.TestCase):
    def test_main_tells_both_lists_what_it_holds(self):
        import inspect
        from whisperwriter import main
        source = inspect.getsource(main.WhisperWriterApp.setup_model_download)
        self.assertIn('self.model_controller.held = self.ct2_model_controller.held', source)


if __name__ == '__main__':
    unittest.main()
