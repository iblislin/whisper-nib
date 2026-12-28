# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A restart and the engine (#505): the new program must find the graphics card free. So 「套用並重新啟動」 saves
the settings and starts no engine before the restart, and a restart waits for an engine that is being closed or
started by a reload. The settings window and the program's own methods are real; the engine is a stand-in that
holds the one card.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_restart_and_the_engine
"""
import contextlib
import io
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import time
from unittest import mock

from test_apply_bar import APP, RELOAD_KEY, Base # noqa: E402
from wait_support import assert_within  # noqa: E402

from whispernib import main  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402


class Card:
    """One graphics card. Who holds it, and what happened, in order."""

    def __init__(self):
        self.holders, self.events = set(), []


class Engine:
    def __init__(self, card, closing_takes=0.0):
        self.card, self.closing_takes = card, closing_takes
        card.holders.add(self)

    def close(self):
        time.sleep(self.closing_takes)
        self.card.holders.discard(self)


class StartingServer:
    """Stands in for WhisperCppServer: it has the card from the start of its process and never gets ready."""

    def __init__(self, card):
        self.card, self.begun = card, threading.Event()
        self.device_log = wcpp.DeviceLog()

    def __call__(self, opts, server_log=None):
        return self

    def start(self, abort_if=None):
        self.card.holders.add(self)
        self.begun.set()
        while not abort_if(self):
            time.sleep(0.01)
        self.stop()
        raise wcpp.EarlyRestart()

    def stop(self):
        self.card.holders.discard(self)


class RestartBase(Base):
    def setUp(self):
        super().setUp()
        self.card = Card()
        self.host = host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = self.w
        host.key_listener = host.input_simulator = host.result_thread = None
        host._backend_reloading = host._backend_reload_pending = False
        host._engine_lock = threading.Lock()
        host._confirm_transcripts_exit = lambda: True
        host._confirm_unsaved_exit = lambda _go_on: True
        for name in ('notify', '_show_reloading', 'attach_backend_notices', 'refresh_model_review'):
            setattr(host, name, mock.Mock())
        # (noted before the program hears of it, whose worker may have made an engine a moment later)
        self.w.settings_applied.connect(lambda level, _paths: self.card.events.append(f'applied: {level}'))
        self.w.settings_applied.connect(host.on_settings_applied)
        self.w.restart_requested.connect(host.restart_app)
        self.created = mock.Mock(side_effect=lambda: self.card.events.append('an engine is made') or Engine(self.card))
        sw.ConfigManager.save_config.side_effect = lambda *_: self.card.events.append('saved')
        for patch in (mock.patch.object(main, 'create_local_model', self.created),
                      mock.patch.object(main, '_warm_opencc_in_background'),
                      mock.patch.object(main.single_instance, 'release',
                                        lambda: self.card.events.append('the lock is free')),
                      mock.patch.object(main.QApplication, 'quit'),
                      mock.patch.object(main.QProcess, 'startDetached', self.starts)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.join)

    def join(self):
        for thread in threading.enumerate():
            if thread.name == 'engine-reload':
                thread.join(10)

    def starts(self, *_args):
        self.card.events.append(f'the new program starts, {len(self.card.holders)} hold the card')

    def quietly(self, call):
        with contextlib.redirect_stdout(io.StringIO()):
            call()

    ENDED = ['the lock is free', 'the new program starts, 0 hold the card']


class ApplyAndRestart(RestartBase):
    def test_nothing_but_the_save_comes_before_the_restart(self):
        self.host.local_model = Engine(self.card)
        self.choose_language()
        self.quietly(self.button('apply').click)        # a restart waits; now a setting that reloads the engine
        self.toggle(RELOAD_KEY)
        self.card.events.clear()
        self.quietly(self.w.restart_now_button.click)
        self.assertEqual(self.card.events, ['saved', *self.ENDED])
        self.created.assert_not_called()

    def test_whoever_stays_at_a_question_has_applied_nothing(self):
        self.host.local_model = Engine(self.card)
        self.host._confirm_transcripts_exit = lambda: False
        self.choose_language()
        self.quietly(self.w.restart_now_button.click)
        self.assertEqual(self.card.events, [])
        self.assertTrue(self.w.has_unsaved_changes())
        # and the next time the window asks as ever
        question = self.ask('keep')
        self.assertFalse(self.w.settle_unapplied(program_ends=True))
        question.assert_called_once()

    def test_apply_in_the_question_at_a_restart_from_the_tray_reloads_nothing_either(self):
        self.host.local_model = Engine(self.card)
        self.ask('apply')
        self.toggle(RELOAD_KEY)
        self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events, ['saved', *self.ENDED])

    def test_control_apply_alone_reloads(self):
        self.host.local_model = old = Engine(self.card)
        self.w.settings['model_options.whispercpp.device'].set_value('cpu')
        self.quietly(self.button('apply').click)
        assert_within(self, lambda: APP.processEvents() or not self.host._backend_reloading, 'the reload ends')
        self.assertIn('applied: reload_backend', self.card.events)
        self.assertEqual(self.card.events[-1], 'an engine is made')
        self.assertNotIn(old, self.card.holders)


class RestartWhileAReloadRuns(RestartBase):
    def test_the_old_engine_that_is_going_down_is_waited_for_and_no_new_one_is_made(self):
        self.host.local_model = Engine(self.card, closing_takes=0.3)
        self.quietly(self.host.rebuild_backend)
        self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events, self.ENDED)
        self.join()
        self.created.assert_not_called()

    def test_a_new_engine_that_is_starting_is_ended(self):
        server = StartingServer(self.card)
        self.created.side_effect = lambda: wcpp.WhisperCppBackend(
            {'model_path': 'a model', 'use_gpu': True, 'flash_attn': 'auto'}, server_factory=server,
            log=lambda _line: None, log_dir=False)
        self.host.local_model = Engine(self.card)
        self.quietly(self.host.rebuild_backend)
        self.assertTrue(server.begun.wait(10))
        self.assertEqual(len(self.card.holders), 1, 'control: the new one has the card')
        self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events, self.ENDED)

    def test_a_new_engine_that_nobody_took_over_yet_is_closed(self):
        self.host.local_model = Engine(self.card)
        self.quietly(self.host.rebuild_backend)
        self.join()                                     # (its report waits for the event loop)
        self.assertEqual((self.card.events, len(self.card.holders)), (['an engine is made'], 1))
        self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events[1:], self.ENDED)
        APP.processEvents()                             # the report comes too late
        self.assertIsNone(self.host.local_model)

    def test_an_engine_that_does_not_end_is_not_waited_for_for_ever(self):
        go = threading.Event()
        self.addCleanup(go.set)
        stuck = Engine(self.card)
        stuck.close = lambda: go.wait(10)
        self.host.local_model = stuck
        self.quietly(self.host.rebuild_backend)
        leaving = self.host._leaving_engine
        with mock.patch.object(main, 'ENGINE_EXIT_WAIT_S', 0.2), mock.patch.object(leaving, 'close', lambda: None):
            self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events, ['the lock is free', 'the new program starts, 1 hold the card'])
        go.set()

    def test_control_an_engine_at_rest(self):
        self.host.local_model = Engine(self.card)
        self.quietly(self.host.restart_app)
        self.assertEqual(self.card.events, self.ENDED)


if __name__ == '__main__':
    import unittest
    unittest.main()
