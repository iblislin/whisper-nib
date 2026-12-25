# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#78: the one-time notice 「有新的模型 whisper-turbo-zhtw r7.1［下載］［稍後］」 for a user whose model
is an older round of the catalogue (src/whisperwriter/model_notice.py, update_ui.ask_new_model,
main._offer_new_model).

- who gets it: the whisper.cpp model in use is a catalogue model of an older round, the newest
  round's recommended file is not on this computer yet; never an API user, a CT2 user, a model
  of the user's own, a newest-round user or a user with no model;
- once: shown a single time per round; 「稍後」, 「下載」 and closing the window all end it; the
  state lives in the per-user ui-state.json beside the other remembered choices, never in
  config.yaml; a later round is a new notice;
- the dialog: names the round, links the model card, has 「稍後」 and a primary 「下載」;
- 「下載」 opens the model list and starts the newest round's recommended download through the
  existing ModelController (verified against that release's SHA256SUMS.txt).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_notice
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import model_notice  # noqa: E402
from whisperwriter import models  # noqa: E402

R32_Q8 = 'ggml-whisper-turbo-zhtw-r3.2-q8_0.bin'
R32_F16 = 'ggml-whisper-turbo-zhtw-r3.2-f16.bin'
R4_Q8 = 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'
R6_Q8 = 'ggml-whisper-turbo-zhtw-r6-q8_0.bin'
R6_F16 = 'ggml-whisper-turbo-zhtw-r6-f16.bin'
R71_Q8 = 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin'     # #177: the newest round
R71_F16 = 'ggml-whisper-turbo-zhtw-r7.1-f16.bin'
OLD_Q8 = 'ggml-breeze-turbo-r32-q8_0.bin'


def options(backend='whispercpp', use_api=False, path=None):
    return {'use_api': use_api, 'local': {'backend': backend},
            'whispercpp': {'model_path': path} if path is not None else {}}


class Machine(unittest.TestCase):
    """A fake LOCALAPPDATA with a models folder and a ui-state.json, the install dir elsewhere."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.environ = {'LOCALAPPDATA': os.path.join(self.root, 'Local'),
                        'APPDATA': os.path.join(self.root, 'Roaming')}
        self.dir = models.models_dir(self.environ)
        self.executable = os.path.join(self.root, 'Programs', 'WhisperNib', 'WhisperNib.exe')

    def put(self, name, data=b'm', mtime=None):
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def pending(self, opts='default', state=None):
        opts = options() if opts == 'default' else opts
        return model_notice.pending(opts, state=state, environ=self.environ, frozen=True,
                                    executable=self.executable)

    def state_path(self):
        return app_paths.ui_state_path(self.environ)


class WhoGetsIt(Machine):
    def test_a_user_on_the_r3_2_model_is_offered_the_newest_round(self):
        self.put(R32_Q8)
        rnd = self.pending()
        self.assertIsNotNone(rnd)
        self.assertEqual((rnd.key, rnd.name), ('r7.1', 'whisper-turbo-zhtw r7.1'))
        self.assertIs(rnd, models.NEWEST)

    def test_the_model_under_its_0_2_0_name_is_still_the_r3_2_model(self):
        self.put(OLD_Q8)
        self.assertIs(self.pending(), models.NEWEST)

    def test_the_f16_of_r3_2_counts_too(self):
        self.put(R32_F16)
        self.assertIs(self.pending(), models.NEWEST)

    def test_the_configured_r3_2_file_counts_even_when_a_newer_one_sits_in_the_folder(self):
        # the model in use is the CONFIGURED file, not the newest in the folder
        mine = os.path.join(self.root, 'elsewhere', R32_Q8)
        os.makedirs(os.path.dirname(mine))
        with open(mine, 'wb') as f:
            f.write(b'm')
        self.put('ggml-mine.bin')
        self.assertIs(self.pending(options(path=mine)), models.NEWEST)

    def test_a_user_on_r4_is_offered_the_newest_round_as_r3_2_users_were(self):
        # #152: r4 was the newest; now it is an older round, so its user hears about the newest
        self.put(R4_Q8)
        self.assertIs(self.pending(), models.NEWEST)
        self.assertEqual(models.NEWEST.key, 'r7.1')

    def test_a_user_on_r6_is_offered_r7_1(self):
        # #177: r6 was the newest; now it is an older round too
        self.put(R6_Q8)
        self.assertIs(self.pending(), models.NEWEST)
        self.assertEqual(models.NEWEST.key, 'r7.1')

    def test_the_f16_of_r6_counts_too(self):
        self.put(R6_F16)
        self.assertIs(self.pending(), models.NEWEST)

    def test_the_f16_of_r4_counts_too(self):
        self.put('ggml-whisper-turbo-zhtw-r4-f16.bin')
        self.assertIs(self.pending(), models.NEWEST)

    def test_without_a_discrete_card_either_file_of_the_newest_round_is_enough(self):
        # #272: nobody who has q8_0 or q6_k of the newest round is told to change
        old = self.put(R6_Q8)
        opts = options(path=old)
        opts['whispercpp']['device'] = 'cpu'
        self.assertIs(self.pending(opts), models.NEWEST)        # control: neither is here
        for name in (R71_Q8, models.asset_by_key('r7.1-q6_k').file):
            path = self.put(name)
            self.assertIsNone(self.pending(opts), name)
            os.remove(path)

    def test_having_been_told_about_an_older_round_does_not_hide_the_newest(self):
        # a later round is a new notice: the r6 notice a user dismissed earlier is no answer
        self.put(R4_Q8)
        self.assertIsNone(self.pending(state=['r7.1']))
        self.assertIs(self.pending(state=['r4']), models.NEWEST)
        self.assertIs(self.pending(state=['r6', 'r4']), models.NEWEST)

    def test_a_user_already_on_the_newest_round_is_not(self):
        self.put(R71_Q8)
        self.assertIsNone(self.pending())

    def test_a_user_on_the_newest_rounds_f16_is_not_either(self):
        # newest round, but not the recommended file: still nothing newer exists
        self.put(R71_F16)
        self.assertIsNone(self.pending())

    def test_a_user_who_chose_r8_1_is_not_sent_to_another_round(self):
        # #293: it is offered beside r7.1, so r7.1 is no "newer" model for its user
        for spec in models.assets_of('r8.1'):
            path = self.put(spec.file)
            self.assertIsNone(self.pending(options(path=path)), spec.file)
            os.remove(path)
        self.assertIs(self.pending(options(path=self.put(R6_Q8))), models.NEWEST, 'control')

    def test_a_user_with_no_model_is_not(self):
        self.assertIsNone(self.pending())

    def test_a_model_of_the_users_own_is_not(self):
        self.put('ggml-mine.bin')
        self.assertIsNone(self.pending())

    def test_api_mode_and_the_ct2_backend_are_not(self):
        self.put(R32_Q8)
        self.assertIsNone(self.pending(options(use_api=True)))
        self.assertIsNone(self.pending(options(backend='ctranslate2')))
        self.assertIs(self.pending(options()), models.NEWEST, 'control: the same files do get it')

    def test_an_empty_or_missing_options_section_is_not(self):
        self.put(R32_Q8)
        for bad in (None, {}, {'local': None}):
            with self.subTest(bad=bad):
                self.assertIsNone(self.pending(bad))

    def test_with_the_newest_recommended_file_already_here_there_is_nothing_to_offer(self):
        # the user downloaded r7.1 by hand and went back to r3.2 (or r4, r6): they know it exists
        self.put(R71_Q8, mtime=1)
        mine = self.put(R32_Q8, mtime=2)
        self.assertIsNone(self.pending(options(path=mine)))
        mine = self.put(R4_Q8, mtime=3)
        self.assertIsNone(self.pending(options(path=mine)))
        mine = self.put(R6_Q8, mtime=4)
        self.assertIsNone(self.pending(options(path=mine)))

    def test_the_f16_of_the_newest_round_does_not_end_the_offer_of_the_recommended_q8_0(self):
        self.put(R32_Q8, mtime=1)
        self.put(R71_F16, mtime=2)
        mine = os.path.join(self.dir, R32_Q8)
        self.assertIs(self.pending(options(path=mine)), models.NEWEST)


class Once(Machine):
    def setUp(self):
        super().setUp()
        self.put(R32_Q8)

    def test_a_dismissed_round_is_not_offered_again(self):
        self.assertIs(self.pending(), models.NEWEST)
        model_notice.dismiss(models.NEWEST.key, environ=self.environ)
        self.assertIsNone(self.pending())

    def test_the_dismissal_is_kept_in_ui_state_json_with_the_other_keys(self):
        os.makedirs(os.path.dirname(self.state_path()), exist_ok=True)
        with open(self.state_path(), 'w', encoding='utf-8') as f:
            json.dump({'heatmap_metric': 'words'}, f)
        model_notice.dismiss('r7.1', environ=self.environ)
        with open(self.state_path(), encoding='utf-8') as f:
            state = json.load(f)
        self.assertEqual(state['heatmap_metric'], 'words')
        self.assertEqual(state[model_notice.STATE_KEY], ['r7.1'])

    def test_dismissing_twice_records_it_once_and_another_round_stays_offered(self):
        model_notice.dismiss('r7.1', environ=self.environ)
        model_notice.dismiss('r7.1', environ=self.environ)
        model_notice.dismiss('r3.9', environ=self.environ)
        with open(self.state_path(), encoding='utf-8') as f:
            self.assertEqual(json.load(f)[model_notice.STATE_KEY], ['r7.1', 'r3.9'])
        # a dismissal of an OLDER round says nothing about the newest
        os.remove(self.state_path())
        model_notice.dismiss('r3.9', environ=self.environ)
        self.assertIs(self.pending(), models.NEWEST)

    def test_a_later_round_is_a_new_notice(self):
        newer = models.ModelRound('r5', 'whisper-turbo-zhtw r5', 'models-whisper-turbo-zhtw-r5', 'x')
        model_notice.dismiss('r7.1', environ=self.environ)
        state = model_notice.load_state(self.environ)
        self.assertTrue(model_notice.is_dismissed('r7.1', state))
        self.assertFalse(model_notice.is_dismissed(newer.key, state))

    def test_a_broken_state_file_means_not_dismissed_and_is_repaired_by_the_next_write(self):
        os.makedirs(os.path.dirname(self.state_path()), exist_ok=True)
        for broken in ('not json', '[]', '{"model_notice_dismissed": "r7.1"}', ''):
            with self.subTest(broken=broken):
                with open(self.state_path(), 'w', encoding='utf-8') as f:
                    f.write(broken)
                self.assertIs(self.pending(), models.NEWEST, 'control: the notice still comes')
                model_notice.dismiss('r7.1', environ=self.environ)
                self.assertIsNone(self.pending())

    def test_an_unwritable_state_never_raises(self):
        with mock.patch('builtins.open', side_effect=OSError('read-only')):
            model_notice.dismiss('r7.1', environ=self.environ)       # best effort, like the heatmap


class BlueDot(Machine):
    """#156: the 「模型」 tab's blue dot follows newer_round, which ignores the once-per-round
    record of the notice, so the dot comes back on every start while the round is still new."""

    def newer(self):
        return model_notice.newer_round(options(), environ=self.environ, frozen=True,
                                        executable=self.executable)

    def test_an_older_round_in_use_has_the_newer_round_after_the_notice_too(self):
        self.put(R4_Q8)
        model_notice.dismiss('r7.1', self.environ)
        self.assertIsNone(self.pending())       # the notice stays once per round
        self.assertIs(self.newer(), models.NEWEST)

    def test_none_once_the_newest_round_is_on_this_computer(self):
        self.put(R71_Q8)
        self.assertIsNone(self.newer())


class Dialog(unittest.TestCase):
    """update_ui.new_model_modal / ask_new_model: the question the notice asks."""

    def modal(self):
        from whisperwriter import update_ui
        modal = update_ui.new_model_modal(models.NEWEST)
        self.addCleanup(modal.deleteLater)
        return modal

    def test_it_names_the_round_links_the_model_card_and_offers_later_and_download(self):
        modal = self.modal()
        label = modal.findChildren(QLabel)[0]
        text = label.text()
        self.assertIn('whisper-turbo-zhtw r7.1', text)
        self.assertIn(f'href="{models.NEWEST.card}"', text)
        self.assertIn('模型說明', text)
        self.assertEqual([b.text() for b in modal.actions()], ['稍後', '下載'])
        self.assertEqual(modal.primary_button().text(), '下載')       # Enter downloads
        self.assertTrue(label.openExternalLinks())

    def test_the_download_answer_is_true_and_every_other_way_out_is_false(self):
        from whisperwriter import update_ui
        from whisperwriter.ui.widgets.modal import Modal
        for result, expected in ((Modal.Accepted, True), (Modal.Rejected, False)):
            with self.subTest(result=result), mock.patch.object(Modal, 'exec', return_value=result):
                self.assertIs(update_ui.ask_new_model(models.NEWEST), expected)


class Offer(unittest.TestCase):
    """main._offer_new_model: shown once, whatever the answer; 「下載」 opens the list and starts
    the recommended download; nothing is switched."""

    def setUp(self):
        from whisperwriter import main
        self.main = main
        self.window = mock.Mock(name='window')
        self.controller = mock.Mock(name='controller')
        self.controller.download.return_value = True
        self.notes = []
        self.host = self.make_host()
        self.calls = []
        patches = [
            mock.patch.object(main, '_model_options', lambda: {'use_api': False}),
            mock.patch.object(model_notice, 'pending', side_effect=self.fake_pending),
            mock.patch.object(model_notice, 'dismiss',
                              side_effect=lambda key, environ=None: self.calls.append(('dismiss', key))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.answer = True
        self.owed = models.NEWEST

    def make_host(self, **overrides):
        state = dict(guest=False, _shutting_down=False, _engine_error=None,
                     model_controller=self.controller)
        state.update(overrides)
        host = mock.Mock(name='host', **state)
        host._ensure_settings_window.return_value = self.window
        host.notify = lambda title, text: self.notes.append(text)
        return host

    def fake_pending(self, options, **kw):
        return self.owed

    def ask(self, rnd, parent=None):
        self.calls.append(('ask', rnd.key))
        return self.answer

    def offer(self, host=None):
        from whisperwriter import update_ui
        with mock.patch.object(update_ui, 'ask_new_model', self.ask):
            self.main._offer_new_model(host or self.host)

    def test_the_blue_dot_is_set_on_every_start_even_after_the_notice(self):
        # #156: the notice was shown for this round already (pending is None), the dot is not
        self.owed = None
        with mock.patch.object(model_notice, 'newer_round', return_value=models.NEWEST):
            self.offer()
        self.host.settings_window.show_model_news.assert_called_once_with(models.NEWEST)
        self.assertIs(self.host.model_news, models.NEWEST)
        self.assertEqual(self.calls, [])

    def test_download_opens_the_list_and_starts_the_recommended_download(self):
        self.offer()
        self.window.show_model_settings.assert_called_once_with()
        self.controller.download.assert_called_once_with('r7.1-q8_0')
        self.assertEqual(self.notes, [])

    def test_without_a_discrete_card_download_takes_q6_k(self):
        # #272
        self.addCleanup(models.note_server_device, False)
        models.note_server_device(True)
        self.controller.listing = None
        self.offer()
        self.controller.download.assert_called_once_with('r7.1-q6_k')

    def test_it_is_recorded_as_shown_before_the_question_so_any_answer_ends_it(self):
        self.answer = False
        self.offer()
        self.assertEqual(self.calls, [('dismiss', 'r7.1'), ('ask', 'r7.1')])
        self.controller.download.assert_not_called()
        self.window.show_model_settings.assert_not_called()

    def test_a_question_that_raises_was_still_recorded(self):
        def boom(rnd, parent=None):
            raise RuntimeError('dialog broke')
        from whisperwriter import update_ui
        with mock.patch.object(update_ui, 'ask_new_model', boom), self.assertRaises(RuntimeError):
            self.main._offer_new_model(self.host)
        self.assertEqual(self.calls, [('dismiss', 'r7.1')])

    def test_nothing_pending_asks_nothing_and_records_nothing(self):
        self.owed = None
        self.offer()
        self.assertEqual(self.calls, [])

    def test_a_guest_a_failed_engine_and_a_shutdown_never_ask(self):
        for overrides in ({'guest': True}, {'_shutting_down': True},
                          {'_engine_error': RuntimeError('x')}):
            with self.subTest(overrides=overrides):
                self.offer(self.make_host(**overrides))
                self.assertEqual(self.calls, [])
        self.offer()                                    # control: a plain host does ask
        self.assertEqual(self.calls, [('dismiss', 'r7.1'), ('ask', 'r7.1')])

    def test_a_download_that_cannot_start_says_so_and_points_at_the_list(self):
        self.controller.download.return_value = False
        self.offer()
        self.assertEqual(len(self.notes), 1)
        self.assertIn('模型', self.notes[0])
        self.window.show_model_settings.assert_called_once_with()

    def test_the_first_engine_registers_it_and_a_guest_does_not(self):
        import inspect
        source = inspect.getsource(self.main.WhisperWriterApp.initialize_components)
        self.assertIn('_offer_new_model(self)', source)
        self.assertIn('if not self.guest:', source)


if __name__ == '__main__':
    unittest.main()
