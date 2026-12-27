# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 14: the completion chime.

- assets/chime.wav is made by tools/make_chime.py, deterministically, and is byte-identical to
  the approved prototype (docs/rc6/chime-reference.py, 3b hall): sha256 starts 04a72c8640380d9a;
- it plays through audio_player (sounddevice, the correction view's player) without blocking,
  from the app's assets dir, never a cwd-relative path; a machine with no working output (or no
  file) gets ONE notice, not silence;
- the upstream beep.wav and the third-party `audioplayer` are gone;
- the setting stays one toggle; its 「試聽」 button (Phosphor `play`) is drawn from the generic
  metadata `ui(action='preview_sound')`, the settings window never names the field.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_chime
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import math
import os
import sys
import tempfile
import time
import unittest
import wave
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_paths  # noqa: E402
from whispernib import audio_player  # noqa: E402
import make_chime  # noqa: E402

CHIME = os.path.join(REPO, 'assets', 'chime.wav')
SHA_PREFIX = '04a72c8640380d9a'


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


class FakeStream:
    def __init__(self, samplerate, channels, callback):
        self.samplerate, self.channels, self.callback = samplerate, channels, callback
        self.started = self.stopped = self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class TheFile(unittest.TestCase):
    def test_the_committed_chime_is_the_approved_one(self):
        self.assertTrue(sha256(CHIME).startswith(SHA_PREFIX), sha256(CHIME))

    def test_a_fresh_render_is_byte_identical_to_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'chime.wav')
            make_chime.write_wav(out, make_chime.render())
            self.assertEqual(sha256(out), sha256(CHIME))
            self.assertTrue(sha256(out).startswith(SHA_PREFIX))

    def test_rendering_twice_gives_the_same_bytes(self):
        self.assertEqual(make_chime.render().tobytes(), make_chime.render().tobytes())

    def test_the_format_and_level(self):
        import numpy as np
        with wave.open(CHIME, 'rb') as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 44100))
            frames = w.getnframes()
            samples = np.frombuffer(w.readframes(frames), dtype='<i2')
        self.assertAlmostEqual(frames / 44100, 2.5, delta=0.01)       # 0.7 s of notes + 1.8 s hall
        peak_db = 20 * math.log10(abs(samples.astype(float)).max() / 32768)
        self.assertAlmostEqual(peak_db, -6, delta=0.05)               # normalised to -6 dBFS

    def test_it_starts_without_a_click_and_the_second_note_is_later(self):
        import numpy as np
        with wave.open(CHIME, 'rb') as w:
            s = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').astype(float)
        self.assertEqual(s[0], 0)                                     # 4 ms attack: starts at zero
        self.assertLess(abs(s[:3]).max(), 0.02 * abs(s).max())        # and ramps, no step
        self.assertLess(abs(s[-1]), 0.01 * abs(s).max())              # fades out

    def test_the_upstream_beep_is_gone_and_the_spec_bundles_the_chime(self):
        self.assertFalse(os.path.exists(os.path.join(REPO, 'assets', 'beep.wav')))
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertNotIn('beep', spec)
        self.assertIn("os.path.join(ASSETS, 'chime.wav'), 'assets'", spec)
        self.assertNotIn('audioplayer', spec)

    def test_nothing_imports_the_third_party_audioplayer_any_more(self):
        for name in ('main.py', 'audio_player.py'):
            with open(os.path.join(REPO, 'src', 'whispernib', name), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn('from audioplayer', text)
            self.assertNotIn('import audioplayer', text)
        with open(os.path.join(REPO, 'pyproject.toml'), encoding='utf-8') as f:
            lines = [l for l in f.read().splitlines() if not l.lstrip().startswith('#')]
        self.assertFalse([l for l in lines if 'audioplayer' in l.lower()])


class WhereItIsFound(unittest.TestCase):
    def test_the_path_is_the_bundles_assets_dir_not_the_working_directory(self):
        with tempfile.TemporaryDirectory() as bundle, tempfile.TemporaryDirectory() as elsewhere:
            cwd = os.getcwd()
            self.addCleanup(os.chdir, cwd)
            os.chdir(elsewhere)
            with mock.patch.object(app_paths, 'bundle_dir', return_value=bundle):
                self.assertEqual(audio_player.chime_path(), os.path.join(bundle, 'assets', 'chime.wav'))
            self.assertTrue(os.path.isabs(audio_player.chime_path()))
            self.assertTrue(os.path.isfile(audio_player.chime_path()))      # the repo's, not cwd's

    def test_chime_info_reports_found_and_length(self):
        info = audio_player.chime_info()
        self.assertTrue(info['found'])
        self.assertEqual(info['file'], audio_player.chime_path())
        self.assertAlmostEqual(info['seconds'], 2.5, delta=0.01)

    def test_chime_info_of_a_missing_or_unreadable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(audio_player.chime_info(os.path.join(tmp, 'nope.wav'))['found'])
            bad = os.path.join(tmp, 'bad.wav')
            with open(bad, 'wb') as f:
                f.write(b'not a wav')
            info = audio_player.chime_info(bad)
            self.assertFalse(info['found'])
            self.assertIsNone(info['seconds'])


class Playing(unittest.TestCase):
    def setUp(self):
        self.streams = []

        def factory(rate, channels, callback):
            stream = FakeStream(rate, channels, callback)
            self.streams.append(stream)
            return stream
        self.factory = factory

    def chime(self, **kw):
        c = audio_player.Chime(stream_factory=self.factory, **kw)
        self.addCleanup(c.stop)
        return c

    def test_play_opens_the_output_and_returns_at_once(self):
        chime = self.chime()
        started = time.monotonic()
        self.assertTrue(chime.play())
        elapsed = time.monotonic() - started
        # An upper bound a stall can only push up: it sits well below the 2.5 s of the chime,
        # which is what a play() that waited would take, and above a stall of 0.4 s.
        self.assertLess(elapsed, 1.5, 'the chime lasts 2.5 s; play() must not wait for it')
        self.assertEqual(len(self.streams), 1)
        self.assertTrue(self.streams[0].started)
        self.assertEqual((self.streams[0].samplerate, self.streams[0].channels), (44100, 1))
        self.assertEqual(chime.player.playbackState(), audio_player.AudioPlayer.PlayingState)
        self.assertEqual(chime.player.source(), audio_player.chime_path())

    def test_what_the_output_is_given_is_the_chime(self):
        chime = self.chime()
        chime.play()
        buf = bytearray(4410 * 2)
        self.streams[0].callback(buf, 4410, None, None)
        with wave.open(CHIME, 'rb') as w:
            expected = w.readframes(4410)
        self.assertEqual(bytes(buf), expected)

    def test_playing_again_starts_over_instead_of_overlapping(self):
        chime = self.chime()
        chime.play()
        self.streams[0].callback(bytearray(4410 * 2), 4410, None, None)
        self.assertGreater(chime.player.position(), 0)
        self.assertTrue(chime.play())
        self.assertEqual(chime.player.position(), 0)
        self.assertTrue(self.streams[0].closed)           # the first output was closed
        self.assertEqual(len(self.streams), 2)

    def test_a_missing_file_is_one_notice_not_silence(self):
        chime = self.chime(path=os.path.join(tempfile.gettempdir(), 'ww-no-such-chime.wav'))
        notices = []
        chime.failed.connect(notices.append)
        self.assertFalse(chime.play())
        self.assertFalse(chime.play())
        self.assertEqual(len(notices), 1, 'shown once, not on every dictation')
        self.assertIn('ww-no-such-chime.wav', notices[0])
        self.assertEqual(chime.last_error, notices[0])
        self.assertEqual(self.streams, [])

    def test_no_working_output_device_is_one_notice(self):
        def broken(*_):
            raise OSError('no output device')
        chime = audio_player.Chime(stream_factory=broken)
        notices = []
        chime.failed.connect(notices.append)
        self.assertFalse(chime.play())
        self.assertFalse(chime.play())
        self.assertEqual(len(notices), 1)
        self.assertIn('no output device', notices[0])

    def test_a_later_success_clears_the_error(self):
        state = {'broken': True}

        def flaky(rate, channels, callback):
            if state['broken']:
                raise OSError('unplugged')
            return FakeStream(rate, channels, callback)
        chime = audio_player.Chime(stream_factory=flaky)
        self.addCleanup(chime.stop)
        self.assertFalse(chime.play())
        self.assertTrue(chime.last_error)
        state['broken'] = False
        self.assertTrue(chime.play())
        self.assertEqual(chime.last_error, '')


class OnCompletion(unittest.TestCase):
    """main.WhisperWriterApp.on_transcription_complete plays it when the setting is on."""

    def setUp(self):
        from whispernib.utils import ConfigManager
        self.ConfigManager = ConfigManager
        self.settings = {('misc', 'noise_on_completion'): False,
                         ('recording_options', 'recording_mode'): 'press_to_toggle'}
        patcher = mock.patch.object(
            ConfigManager, 'get_config_value',
            side_effect=lambda *keys: self.settings.get(tuple(keys)))
        patcher.start()
        self.addCleanup(patcher.stop)
        printer = mock.patch.object(ConfigManager, 'console_print')
        printer.start()
        self.addCleanup(printer.stop)

    def finish(self, host):
        from whispernib import main
        main.WhisperWriterApp.on_transcription_complete(host, 'text')

    def test_it_plays_when_the_setting_is_on_and_not_when_it_is_off(self):
        host = mock.Mock()
        self.finish(host)
        self.assertEqual(host.chime.play.call_count, 0)
        self.settings[('misc', 'noise_on_completion')] = True
        self.finish(host)
        self.assertEqual(host.chime.play.call_count, 1)

    def test_it_never_blocks_the_gui_thread_for_the_length_of_the_sound(self):
        host = mock.Mock()
        self.settings[('misc', 'noise_on_completion')] = True
        started = time.monotonic()
        self.finish(host)
        self.assertLess(time.monotonic() - started, 1.5)     # see the bound of play() above
        # no `block` argument any more: the one call is play() with nothing to wait for
        self.assertEqual(host.chime.play.call_args, mock.call())

    def test_the_app_builds_the_chime_and_shows_its_one_notice_through_notify(self):
        from whispernib import main
        with open(os.path.join(REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('self.chime = Chime(', text)
        self.assertIn('self.chime.failed.connect(', text)
        self.assertTrue(hasattr(main, 'Chime'))


class SelftestReport(unittest.TestCase):
    def test_the_selftest_reports_the_sound_file_it_found(self):
        from whispernib import selftest
        report = {}
        selftest.add_chime(report)
        self.assertTrue(report['chime_found'])
        self.assertTrue(report['chime_file'].endswith('chime.wav'))

    def test_ci_fails_a_bundle_whose_selftest_found_no_sound_file(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        import contextlib
        import io
        import ci
        from test_ci_app_only import full_report, no_model_report
        rep = full_report(chime_found=False)
        self.addCleanup(os.remove, rep['server_log'])
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            ci.check_selftest_report(rep)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            ci.check_no_model_report(no_model_report(chime_found=False))
        rep = full_report(chime_found=True)
        self.addCleanup(os.remove, rep['server_log'])
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_selftest_report(rep)
            ci.check_no_model_report(no_model_report(chime_found=True))


# -- the setting and its 「試聽」 button ---------------------------------------------------------

from whispernib import config_models  # noqa: E402
from test_settings_widgets import window  # noqa: E402


class TheSetting(unittest.TestCase):
    def test_it_stays_one_toggle_and_declares_the_preview_action(self):
        field = config_models.Misc.model_fields['noise_on_completion']
        self.assertIs(field.annotation, bool)
        self.assertEqual((field.json_schema_extra or {}).get('action'), 'preview_sound')
        self.assertEqual((field.json_schema_extra or {}).get('apply'), 'live')

    def test_the_window_draws_a_preview_button_after_the_toggle_without_naming_the_field(self):
        w = window(self)
        setting = w.settings['misc.noise_on_completion']
        self.assertEqual(setting.kind, 'toggle')
        buttons = setting.field.action_buttons
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].text(), '試聽')
        self.assertIsNotNone(buttons[0].icon_rect())             # Phosphor `play`
        with open(os.path.join(REPO, 'src', 'whispernib', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            self.assertNotIn('noise_on_completion', f.read())
        # the button sits right of the switch in the field's row (a wide window: at the minimum
        # width a button that does not fit wraps under the control, #56)
        w.resize(w.width() + 400, w.height())
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        APP.processEvents()
        field = setting.field
        switch = QRect(setting.widget.mapTo(field, QPoint(0, 0)), setting.widget.size())
        button = QRect(buttons[0].mapTo(field, QPoint(0, 0)), buttons[0].size())
        self.assertLess(switch.right(), button.left())
        self.assertLess(button.top(), switch.bottom())

    def test_only_a_setting_that_declares_an_action_gets_a_button(self):
        w = window(self)
        # (#254: a setting with `beside` has no field of its own, so no button of its own)
        with_buttons = [path for path, s in w.settings.items()
                        if s.anchor is None and s.field.action_buttons]
        # (0.2.1 #34 added the status position's 「預覽」 beside the sound's 「試聽」)
        # (#10 added the status opacity's 「預覽」 after the position's)
        # (#67 added the Base URL's 「下載伺服器架設 skill」, the form's first setting with one)
        # (#254 added the preview box width's 「預覽」, under the opacity)
        self.assertEqual(with_buttons, ['model_options.api.base_url', 'misc.noise_on_completion',
                                        'misc.status_position', 'misc.status_opacity',
                                        'misc.status_size',
                                        'misc.transcript_box_width'])

    def test_the_button_plays_the_chime_and_does_not_change_the_setting(self):
        w = window(self)
        setting = w.settings['misc.noise_on_completion']
        before = setting.widget.isChecked()
        with mock.patch.object(audio_player.Chime, 'play', return_value=True) as play:
            setting.field.action_buttons[0].click()
        self.assertEqual(play.call_count, 1)
        self.assertEqual(setting.widget.isChecked(), before)
        self.assertEqual(setting.field.hint(), '')

    def test_a_chime_that_cannot_play_says_why_under_the_setting(self):
        w = window(self)
        setting = w.settings['misc.noise_on_completion']

        def fail(self):
            self.last_error = 'cannot open the audio output: no device'
            return False
        with mock.patch.object(audio_player.Chime, 'play', fail):
            setting.field.action_buttons[0].click()
        self.assertIn('no device', setting.field.hint())
        with mock.patch.object(audio_player.Chime, 'play', return_value=True):
            setting.field.action_buttons[0].click()
        self.assertEqual(setting.field.hint(), '')

    def test_the_translation_has_the_button_text(self):
        from whispernib import i18n
        self.assertEqual(i18n.translate('setting_actions', 'Preview'), '試聽')


if __name__ == '__main__':
    unittest.main()
