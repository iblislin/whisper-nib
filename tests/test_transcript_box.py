# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#89: continuous mode shows what the session has said in a transcript box of its own, next to the
REC label (it used to pile up inside the label).

- placement: above the label when REC sits at the bottom of the screen, below it when REC is at
  the top (and at the sides); up to the whole width of the ONE screen REC is on; the text flows,
  five lines at most, the newest shown;
- look: the label's grey text, the label's rounded fill at the opacity setting;
- inert like the label: never focusable, never activated, always on top, input-transparent;
- life: the box stays while the last segment transcribes (REC says Transcribing), the last
  segment's text is appended, and it closes only when told (after the one paste);
- font: `misc.transcript_font` (the label font by default, or the interface font), applied
  before the very first show -- of the box and of the label;
- typing: `misc.transcript_typing_ms` (20 ms per character by default; 0 shows the text at once),
  handed to the box with each placement; the dev env override is gone.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_box
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402


def setUpModule():  # noqa: N802
    """The sizes are the reference ones; how they follow the screen is test_label_scale.py's (#253)."""
    from label_scale_support import reference_label_size
    reference_label_size()


zh_tw_module(globals())

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo, QFontMetrics, QFontMetricsF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import shiboken6  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui import transcript_box  # noqa: E402
from whisperwriter.ui.transcript_box import TranscriptBox  # noqa: E402
from whisperwriter.ui.theme import LABEL_BACKGROUND, LABEL_TEXT, RED, SESSION_TEXT_MAX_LINES  # noqa: E402
from whisperwriter.ui.tokens import TYPING_CATCH_UP_MS, TYPING_CHAR_MS  # noqa: E402
from whisperwriter.ui.water_edge import Geometry  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402

HAN = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 12
SHORT = '今天天氣很好'
LABEL_FAMILY = 'WhisperNib Label'


class FakeScreen:
    """Only what the label asks of the screen it chose: the available area."""

    def __init__(self, rect):
        self.rect = rect

    def availableGeometry(self):    # noqa: N802
        return self.rect

    def geometry(self):
        return self.rect

    def refreshRate(self):    # noqa: N802
        return 60.0


class FirstShown(QObject):
    """Records the family each watched window has at the moment it is first shown."""

    def __init__(self):
        super().__init__()
        self.families = {}

    def eventFilter(self, watched, event):      # noqa: N802
        if event.type() == QEvent.Show:
            self.families.setdefault(id(watched), QFontInfo(watched.font()).family())
        return False


class Case(unittest.TestCase):
    position = 'top'
    font_choice = 'label'
    opacity = 80
    masked = False          # True: X11 without a compositor, the window cut to its shape
    # The existing tests assert the whole text at once: typing is off for them (the typing effect has
    # its own tests, K_Typing and N_TypingSetting).
    typing_ms = 0

    def setUp(self):
        self.screen = QRect(0, 0, 1600, 900)
        self.choice = self.font_choice
        self.badge = RecIndicator(platform_name='xcb' if self.masked else None,
                                  compositor_probe=lambda: False,
                                  position_source=lambda: self.position,
                                  playful_source=lambda: True,
                                  transcript_font_source=lambda: self.choice,
                                  transcript_typing_source=lambda: self.typing_ms,
                                  opacity_source=lambda: self.opacity)
        self.badge._screen_for_label = lambda: FakeScreen(self.screen)
        self.box = self.badge.transcript_box()
        self.box._reduced_motion = lambda: False    # #234: less motion types at once; not here
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.box.hide)

    def recording(self):
        self.badge.updateStatus('recording')


class A_Placement(Case):
    def test_rec_at_the_top_puts_the_box_below_it(self):
        self.recording()
        self.badge.set_session_text(HAN)
        self.assertTrue(self.box.isVisible())
        self.assertGreaterEqual(self.box.geometry().top(), self.badge.geometry().bottom())

    def test_rec_at_the_bottom_puts_the_box_above_it(self):
        self.position = 'bottom'
        self.recording()
        self.badge.set_session_text(HAN)
        self.assertLessEqual(self.box.geometry().bottom(), self.badge.geometry().top())

    def test_rec_at_a_side_puts_the_box_below_it(self):
        for side in ('left', 'right'):
            self.position = side
            self.recording()
            self.badge.set_session_text(HAN)
            self.assertGreaterEqual(self.box.geometry().top(), self.badge.geometry().bottom(), side)
            self.badge.set_session_text('')

    def test_the_box_stays_beside_the_label_as_it_grows_and_the_label_does_not_move(self):
        self.position = 'bottom'
        self.recording()
        label = self.badge.geometry()
        self.badge.set_session_text(SHORT)
        one = self.box.geometry()
        self.badge.set_session_text(HAN)
        many = self.box.geometry()
        self.assertEqual(self.badge.geometry(), label)
        self.assertGreater(many.height(), one.height())
        self.assertEqual(one.bottom(), many.bottom())       # above REC it grows upwards

    def test_the_label_no_longer_holds_the_text(self):
        self.recording()
        before = self.badge.sizeHint()
        self.badge.set_session_text(HAN)
        self.assertEqual(self.badge.sizeHint(), before)
        self.assertEqual((self.badge.width(), self.badge.height()), (before.width(), before.height()))

    def test_a_long_text_uses_the_whole_width_of_the_one_screen(self):
        self.recording()
        self.badge.set_session_text(HAN)
        margin = self.box.screen_margin()
        self.assertEqual(self.box.width(), self.screen.width() - 2 * margin)
        self.assertEqual(self.box.geometry().left(), self.screen.left() + margin)

    def test_a_short_text_is_no_narrower_than_the_label_and_starts_at_its_left_edge(self):
        self.recording()
        self.badge.set_session_text(SHORT)
        self.assertGreaterEqual(self.box.width(), self.badge.width())
        self.assertLess(self.box.width(), self.screen.width() // 2)
        self.assertEqual(self.box.geometry().left(), self.badge.geometry().left())

    def test_on_a_second_screen_it_uses_that_screens_width_only(self):
        self.screen = QRect(1600, 0, 1000, 800)
        self.recording()
        self.badge.set_session_text(HAN)
        margin = self.box.screen_margin()
        self.assertEqual(self.box.geometry().left(), 1600 + margin)
        self.assertEqual(self.box.width(), 1000 - 2 * margin)
        self.assertTrue(self.screen.contains(self.box.geometry()))

    def test_only_the_newest_five_lines_show(self):
        self.recording()
        self.badge.set_session_text(HAN)
        self.assertEqual(len(self.box.lines()), SESSION_TEXT_MAX_LINES)
        wrapped = rec_indicator.wrap_lines(HAN, self.box.font(), self.box.wrap_width())
        self.assertGreater(len(wrapped), SESSION_TEXT_MAX_LINES)
        self.assertEqual(self.box.lines(), wrapped[-SESSION_TEXT_MAX_LINES:])
        metrics = QFontMetrics(self.box.font())
        for line in self.box.lines():
            self.assertLessEqual(metrics.horizontalAdvance(line), self.box.wrap_width())

    def test_the_height_is_the_lines_and_their_padding(self):
        self.recording()
        self.badge.set_session_text(SHORT)
        one = self.box.height()
        self.badge.set_session_text(HAN)
        line = QFontMetrics(self.box.font()).height()
        self.assertEqual(self.box.height() - one, (SESSION_TEXT_MAX_LINES - 1) * line)

    def test_whitespace_is_collapsed(self):
        self.recording()
        self.badge.set_session_text('  one \n two   three ')
        self.assertEqual(self.badge.session_text(), 'one two three')
        self.assertEqual(self.box.lines(), ['one two three'])


class B_Inert(Case):
    def test_flags_are_the_labels(self):
        want = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.X11BypassWindowManagerHint
                | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.Tool)
        self.assertEqual(self.box.windowFlags() & want, want)
        self.assertEqual(self.box.windowFlags() & want, self.badge.windowFlags() & want)
        self.assertTrue(self.box.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(self.box.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(self.box.focusPolicy(), Qt.NoFocus)

    def test_showing_it_activates_nothing(self):
        focused = APP.focusWidget()     # another test module may leave a widget focused in this process
        self.recording()
        self.badge.set_session_text(SHORT)
        self.assertTrue(self.box.isVisible())
        self.assertFalse(self.box.isActiveWindow())
        self.assertIs(APP.focusWidget(), focused)


class C_Look(Case):
    def test_the_text_is_the_label_grey(self):
        self.assertEqual(self.box.text_color(), qcolor(LABEL_TEXT))

    def test_the_text_is_painted_in_it_over_the_label_fill(self):
        self.recording()
        self.badge.set_session_text(HAN)
        image = self.box.grab().toImage()
        fill = image.pixelColor(2, image.height() // 2)
        self.assertGreater(fill.alpha(), 150)       # the label's rounded fill, 80 % by the setting
        self.assertLess(fill.alpha(), 255)
        darker = sum(1 for x in range(image.width()) for y in range(image.height())
                     if image.pixelColor(x, y).alpha() > 200 and image.pixelColor(x, y).red() < 150)
        self.assertGreater(darker, 200)

    def test_nothing_is_painted_when_there_is_no_text(self):
        self.recording()
        self.badge.set_session_text(HAN)
        self.badge.set_session_text('')
        self.assertFalse(self.box.isVisible())


class D_Life(Case):
    def test_it_is_not_shown_before_there_is_text(self):
        self.assertFalse(self.box.isVisible())
        self.recording()
        self.assertFalse(self.box.isVisible())
        self.badge.set_session_text('')
        self.assertFalse(self.box.isVisible())

    def test_stopped_while_the_last_segment_transcribes_the_box_stays_unchanged(self):
        self.recording()
        self.badge.set_session_text(HAN)
        lines, geometry_height = self.box.lines(), self.box.height()
        self.badge.updateStatus('transcribing')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), lines)
        self.assertEqual(self.box.height(), geometry_height)
        self.assertGreaterEqual(self.box.geometry().top(), self.badge.geometry().bottom())

    def test_the_last_segments_text_is_appended(self):
        self.recording()
        self.badge.set_session_text('第一段')
        self.badge.updateStatus('transcribing')
        self.badge.set_session_text('第一段最後一段')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), ['第一段最後一段'])

    def test_it_stays_after_the_label_hides_until_it_is_told_to_close(self):
        self.recording()
        self.badge.set_session_text(SHORT)
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge.isVisible())
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.badge.session_text(), SHORT)
        self.badge.end_session_text()
        self.assertFalse(self.box.isVisible())
        self.assertEqual(self.badge.session_text(), '')

    def test_a_mid_session_error_does_not_lose_it(self):
        self.recording()
        self.badge.set_session_text('已經說的話')
        self.badge.updateStatus('error')
        self.badge.updateStatus('recording')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), ['已經說的話'])

    def test_a_new_session_starts_empty(self):
        self.recording()
        self.badge.set_session_text('舊的話')
        self.badge.set_session_text('')
        self.assertFalse(self.box.isVisible())
        self.badge.set_session_text('新的')
        self.assertEqual(self.box.lines(), ['新的'])

    def test_it_goes_with_the_label_when_that_is_deleted(self):
        badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: True,
                             transcript_font_source=lambda: 'label')
        box = badge.transcript_box()
        badge.updateStatus('recording')
        badge.set_session_text(SHORT)
        self.assertTrue(box.isVisible())
        badge.deleteLater()
        for _ in range(2):      # the label first; its destruction then queues the box's
            APP.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(shiboken6.isValid(box))

    def test_once_the_label_is_gone_qt_alone_owns_the_box(self):
        # #131, core 642844: an owning wrapper freed by a worker thread's collector pass between
        # the label's deletion and the box's deleted the box a second time
        badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: True,
                             transcript_font_source=lambda: 'label')
        box = badge.transcript_box()
        self.assertTrue(shiboken6.ownedByPython(box))       # control: it did own it
        badge.deleteLater()
        APP.sendPostedEvents(badge, QEvent.DeferredDelete)  # the label only
        self.assertTrue(shiboken6.isValid(box), 'control: not deleted yet')
        self.assertFalse(shiboken6.ownedByPython(box))

    def test_a_collector_pass_on_a_worker_never_deletes_the_box_twice(self):
        """Measured 2026-12-15 (PySide6 6.12.1, Python 3.14): connected straight to
        `box.deleteLater`, as before, 30 of 30 runs died; the app's code 0 of 90, and the control
        that keeps the box's wrapper 0 of 90."""
        probe = os.path.join(REPO, 'tests', 'fixtures', 'label_box_delete_probe.py')
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO, 'app'],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn('survived', done.stdout)


class E_Font(Case):
    def family(self):
        return QFontInfo(self.box.font()).family()

    def show_with(self, choice):
        self.choice = choice
        self.recording()
        self.badge.set_session_text(SHORT)

    def test_the_label_font_by_default_at_normal_weight_and_the_labels_size(self):
        self.show_with('label')
        self.assertEqual(self.family(), LABEL_FAMILY)
        self.assertFalse(self.box.font().bold())
        self.assertEqual(self.box.font().pointSize(), self.badge.font().pointSize())

    def test_the_interface_font_when_chosen(self):
        self.show_with('interface')
        self.assertNotEqual(self.family(), LABEL_FAMILY)
        self.assertFalse(self.box.font().bold())
        self.assertEqual(self.box.font().pointSize(), self.badge.font().pointSize())

    def test_the_choice_applies_live(self):
        self.show_with('label')
        self.choice = 'interface'
        self.badge.set_session_text(SHORT + '，續')
        self.assertNotEqual(self.family(), LABEL_FAMILY)
        self.choice = 'label'
        self.badge.set_session_text(SHORT)
        self.assertEqual(self.family(), LABEL_FAMILY)

    def test_an_unknown_value_is_the_label_font(self):
        self.show_with('nonsense')
        self.assertEqual(self.family(), LABEL_FAMILY)

    def test_the_default_source_is_the_setting(self):
        with mock.patch('whisperwriter.utils.ConfigManager.get_config_value',
                        side_effect=lambda section, key: 'interface' if key == 'transcript_font' else True):
            badge = RecIndicator(position_source=lambda: 'top')
            self.addCleanup(badge.deleteLater)
            self.addCleanup(badge.hide)
            self.addCleanup(badge.transcript_box().hide)
            badge.updateStatus('recording')
            badge.set_session_text(SHORT)
            self.assertNotEqual(QFontInfo(badge.transcript_box().font()).family(), LABEL_FAMILY)


class F_FirstUse(unittest.TestCase):
    """The first label and the first box ever shown already have the configured font (the font
    is registered and applied before the first show, not after it)."""

    def setUp(self):
        saved = dict(rec_indicator._label_font_state)
        self.addCleanup(rec_indicator._label_font_state.update, saved)
        rec_indicator._label_font_state.update(tried=False, family=None)    # nothing registered yet
        self.watch = FirstShown()
        self.addCleanup(self.watch.deleteLater)

    def make(self, **kwargs):
        badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: True,
                             transcript_font_source=lambda: 'label', **kwargs)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        self.addCleanup(badge.transcript_box().hide)
        badge.installEventFilter(self.watch)
        badge.transcript_box().installEventFilter(self.watch)
        return badge

    def test_the_first_label_shown_is_in_the_configured_font(self):
        badge = self.make()
        badge.updateStatus('recording')
        self.assertEqual(self.watch.families[id(badge)], LABEL_FAMILY)

    def test_the_first_box_shown_is_in_the_configured_font(self):
        badge = self.make()
        badge.updateStatus('recording')
        badge.set_session_text(SHORT)
        self.assertEqual(self.watch.families[id(badge.transcript_box())], LABEL_FAMILY)

    def test_the_font_is_registered_when_the_label_is_made_not_when_it_is_first_shown(self):
        self.assertFalse(rec_indicator._label_font_state['tried'])
        badge = self.make()
        self.assertTrue(rec_indicator._label_font_state['tried'])
        self.assertEqual(rec_indicator._label_font_state['family'], LABEL_FAMILY)
        self.assertEqual(QFontInfo(badge.font()).family(), LABEL_FAMILY)    # applied before any show
        self.assertEqual(QFontInfo(badge.transcript_box().font()).family(), LABEL_FAMILY)

    def test_a_notice_as_the_very_first_thing_shown_is_in_the_configured_font(self):
        badge = self.make()
        badge.show_notice('x', rec_indicator.RED)
        self.assertEqual(self.watch.families[id(badge)], LABEL_FAMILY)


class G_TheSetting(unittest.TestCase):
    PATH = ('misc', 'transcript_font')

    def meta(self):
        node = config_models.ui_schema()
        for key in self.PATH:
            node = node[key]
        return node

    def test_a_live_portable_choice_of_the_label_font_or_the_interface_font(self):
        meta = self.meta()
        self.assertEqual(meta['value'], 'label')
        self.assertEqual((meta['apply'], meta['portability']), ('live', 'portable'))
        self.assertEqual(sorted(meta['options']), ['interface', 'label'])
        self.assertEqual((meta['tab'], meta['section']), ('recording_options', 'Feedback'))
        self.assertEqual(config_models.Config().misc.transcript_font, 'label')
        with self.assertRaises(Exception):
            config_models.Config(misc={'transcript_font': 'serif'})

    def test_it_applies_only_while_the_status_window_is_on(self):
        conditions = config_models.conditions_of(self.PATH)
        self.assertEqual({c['setting'] for c in conditions}, {'misc.status_indicator'})

    def test_a_new_key_with_a_default_needs_no_schema_step(self):
        from whisperwriter import config_upgrade
        config = {'schema_version': config_models.SCHEMA_VERSION, 'misc': {}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'misc': {}})
        self.assertEqual(config_models.Config(**config).misc.transcript_font, 'label')

    def test_the_window_shows_a_button_group_in_both_languages(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        setting = w.settings['misc.transcript_font']
        self.assertEqual(setting.kind, 'button_group')
        self.assertEqual(setting.field.label_text(), '預覽框字型')         # #254: one name


class G_TypingSetting(unittest.TestCase):
    """misc.transcript_typing_ms (maintainer request, 2026-12-14): the milliseconds per character of the
    typing effect in the transcript box. 0 shows the text at once. A new key with a default needs no
    schema step, like transcript_font."""
    PATH = ('misc', 'transcript_typing_ms')

    def meta(self):
        node = config_models.ui_schema()
        for key in self.PATH:
            node = node[key]
        return node

    def test_a_live_portable_number_of_milliseconds_from_0_to_1000(self):
        meta = self.meta()
        self.assertEqual(meta['value'], 20)
        self.assertEqual((meta['apply'], meta['portability']), ('live', 'portable'))
        self.assertEqual((meta['tab'], meta['section']), ('recording_options', 'Feedback'))
        self.assertEqual((meta['step'], meta['suffix']), (10, ' ms'))
        self.assertEqual(config_models.Config().misc.transcript_typing_ms, 20)
        for valid in (0, 1000):
            self.assertEqual(config_models.Config(misc={'transcript_typing_ms': valid}).misc.transcript_typing_ms,
                             valid)
        for invalid in (-1, 1001):
            with self.assertRaises(Exception):
                config_models.Config(misc={'transcript_typing_ms': invalid})

    def test_it_applies_only_while_the_status_window_is_on(self):
        conditions = config_models.conditions_of(self.PATH)
        self.assertEqual({c['setting'] for c in conditions}, {'misc.status_indicator'})

    def test_a_new_key_with_a_default_needs_no_schema_step(self):
        from whisperwriter import config_upgrade
        config = {'schema_version': config_models.SCHEMA_VERSION, 'misc': {}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'misc': {}})
        self.assertEqual(config_models.Config(**config).misc.transcript_typing_ms, TYPING_CHAR_MS)

    def test_the_window_shows_a_number_input_from_0_to_1000_in_steps_of_10(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        from whisperwriter.ui.widgets.number_input import NumberInput
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        setting = w.settings['misc.transcript_typing_ms']
        self.assertIsInstance(setting.widget, NumberInput)
        control = setting.widget
        self.assertEqual((control.minimum(), control.maximum(), control.singleStep()), (0, 1000, 10))
        self.assertEqual(setting.field.label_text(), '預覽框打字速度')


class N_EnvOverrideRemoved(unittest.TestCase):
    """The dev override WHISPERNIB_TYPING_MS is gone (maintainer request, 2026-12-14): the setting is the
    only source of the step, and the environment no longer reaches the box."""

    def test_the_module_no_longer_reads_the_environment(self):
        self.assertFalse(hasattr(transcript_box, 'TYPING_STEP_MS'))
        self.assertFalse(hasattr(transcript_box, 'typing_ms_from_env'))
        self.assertFalse(hasattr(transcript_box, 'TYPING_ENV'))

    def test_the_variable_has_no_effect_on_the_step(self):
        with mock.patch.dict(os.environ, {'WHISPERNIB_TYPING_MS': '0'}):
            box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
            self.addCleanup(box.deleteLater)
            box.place('今天', QApplication.font(), QRect(300, 40, 160, 30), False, QRect(0, 0, 1600, 900))
        self.assertTrue(box.typing_pending())
        self.assertEqual(box.typing_step_ms(), TYPING_CHAR_MS)


class F_Joined(Case):
    """#93: the box touches the REC label with no gap, is never narrower than it and starts at its
    left edge; the corners on the shared edge are square where the two join; REC fades into the
    box in a gradient while the box is shown."""
    opacity = 100          # exact colours in the pixel checks

    def open(self, text):
        self.recording()
        self.badge.set_session_text(text)

    def finish_morph(self):
        self.badge.morph.setCurrentTime(self.badge.morph.duration())

    def test_no_gap_with_the_box_above_the_label(self):
        self.position = 'bottom'
        self.open(HAN)
        self.assertEqual(self.box.geometry().bottom() + 1, self.badge.geometry().top())

    def test_no_gap_with_the_box_below_the_label(self):
        self.open(HAN)
        self.assertEqual(self.badge.geometry().bottom() + 1, self.box.geometry().top())

    def test_a_short_text_gets_the_labels_width_and_left_edge(self):
        self.open(SHORT)
        self.assertGreaterEqual(self.box.width(), self.badge.width())
        self.assertEqual(self.box.geometry().left(), self.badge.geometry().left())

    def test_a_wider_one_line_box_is_centred_on_rec(self):
        self.open('今天天氣很好我們一起去公園散步順便')     # one line (the box font is 2x base), wider than REC
        self.assertGreater(self.box.width(), self.badge.width())     # the precondition
        self.assertEqual(len(self.box.lines()), 1)
        box_middle = self.box.geometry().left() + self.box.width() / 2
        label_middle = self.badge.geometry().left() + self.badge.width() / 2
        self.assertAlmostEqual(box_middle, label_middle, delta=1)

    def test_a_text_narrower_than_the_label_gives_the_box_the_labels_width(self):
        self.open('a')
        self.assertEqual(self.box.width(), self.badge.width())
        self.assertEqual(self.box.geometry().left(), self.badge.geometry().left())

    def test_equal_widths_square_the_shared_corners_on_both_windows_with_the_box_above(self):
        self.position = 'bottom'
        self.open('a')
        self.assertEqual(self.box.square_corners(), {'bl', 'br'})
        self.assertEqual(self.badge.square_corners(), {'tl', 'tr'})

    def test_equal_widths_square_the_shared_corners_on_both_windows_with_the_box_below(self):
        self.open('a')
        self.assertEqual(self.box.square_corners(), {'tl', 'tr'})
        self.assertEqual(self.badge.square_corners(), {'bl', 'br'})

    def test_a_wider_box_squares_only_its_corner_within_the_label_and_the_label_keeps_both(self):
        self.position = 'left'      # REC at the screen's left margin: the box grows to the right from its edge
        self.open(HAN)
        self.assertGreater(self.box.width(), self.badge.width())     # the precondition
        self.assertEqual(self.box.geometry().left(), self.badge.geometry().left())
        self.assertEqual(self.box.square_corners(), {'tl'})          # its right corner is beyond REC
        self.assertEqual(self.badge.square_corners(), {'bl', 'br'})

    def test_a_box_wider_than_a_centred_label_has_both_corners_rounded(self):
        self.position = 'bottom'
        self.open(HAN)
        self.assertGreater(self.box.width(), self.badge.width())
        self.assertEqual(self.box.square_corners(), set())           # screen-wide, clear of REC's span
        self.assertEqual(self.badge.square_corners(), {'tl', 'tr'})

    def test_with_no_box_the_label_has_four_rounded_corners_again(self):
        self.open(HAN)
        self.badge.end_session_text()
        self.assertEqual(self.badge.square_corners(), set())
        self.assertEqual(self.box.square_corners(), set())
        self.assertFalse(self.box.isVisible())

    def test_the_painted_corners_are_the_square_ones(self):
        self.position = 'bottom'
        self.open('a')
        label = self.badge.grab().toImage()
        self.assertEqual(label.pixelColor(0, 0).alpha(), 255)                      # REC top-left: square
        self.assertLess(label.pixelColor(0, label.height() - 1).alpha(), 128)      # REC bottom-left: rounded
        box = self.box.grab().toImage()
        self.assertEqual(box.pixelColor(0, box.height() - 1).alpha(), 255)         # box bottom-left: square
        self.assertLess(box.pixelColor(0, 0).alpha(), 128)                         # box top-left: rounded

    def test_the_joined_corners_hold_while_transcribing_and_end_when_the_box_closes(self):
        self.position = 'bottom'
        self.open('a')
        self.badge.updateStatus('transcribing')
        self.finish_morph()
        self.assertEqual(self.badge.square_corners(), {'tl', 'tr'})
        self.assertEqual(self.box.square_corners(), {'bl', 'br'})
        self.badge.end_session_text()
        self.assertEqual(self.badge.square_corners(), set())

    def test_the_join_edge_is_there_only_while_the_box_is_shown(self):
        self.position = 'bottom'
        self.recording()
        self.assertIsNone(self.badge.join_edge())
        self.badge.set_session_text(SHORT)
        self.assertIsNotNone(self.badge.join_edge())
        self.badge.end_session_text()
        self.assertIsNone(self.badge.join_edge())

    def test_the_join_edge_runs_from_the_box_colour_to_red(self):
        self.position = 'bottom'
        self.open(HAN)
        join = self.badge.join_edge()
        self.assertEqual(join.edge, 'top')
        self.assertTrue(near(join.box, qcolor(LABEL_BACKGROUND)))
        self.assertTrue(near(join.label, qcolor(RED)))

    def test_the_fade_is_drawn_into_rec_from_the_box_edge(self):
        # still at t = 0 (the drifting edge itself is tests/test_water_edge.py)
        self.position = 'bottom'
        self.open(HAN)
        image = self.badge.grab().toImage()
        reach = Geometry(self.badge.height(), self.badge.devicePixelRatioF()).rows
        middle = image.width() // 2
        self.assertTrue(near(image.pixelColor(middle, 0), qcolor(LABEL_BACKGROUND)))
        self.assertTrue(near(image.pixelColor(middle, reach + 2), qcolor(RED)))

    def test_without_the_box_rec_is_plain_red_at_its_edge(self):
        self.position = 'bottom'
        self.recording()
        image = self.badge.grab().toImage()
        self.assertTrue(near(image.pixelColor(image.width() // 2, 0), qcolor(RED)))

    def test_in_transcribing_the_join_edge_runs_from_the_labels_own_grey_to_the_box(self):
        self.position = 'bottom'
        self.open('a')
        self.badge.updateStatus('transcribing')
        self.finish_morph()
        join = self.badge.join_edge()
        self.assertIsNotNone(join)
        self.assertTrue(near(join.label, qcolor(LABEL_BACKGROUND)))
        self.assertTrue(near(join.box, qcolor(LABEL_BACKGROUND)))
        self.badge.end_session_text()
        self.assertIsNone(self.badge.join_edge())


class H_Masked(Case):
    """Without a compositor the window is cut to its shape: the cut follows the joined corners."""
    masked = True

    def test_the_mask_leaves_the_shared_corners_square_on_both_windows(self):
        self.position = 'bottom'
        self.recording()
        self.badge.set_session_text('a')
        label, box = self.badge, self.box
        self.assertTrue(label.mask().contains(QPoint(0, 0)))
        self.assertFalse(label.mask().contains(QPoint(0, label.height() - 1)))
        self.assertTrue(box.mask().contains(QPoint(0, box.height() - 1)))
        self.assertFalse(box.mask().contains(QPoint(0, 0)))

    def test_the_mask_rounds_the_label_again_when_the_box_closes(self):
        self.position = 'bottom'
        self.recording()
        self.badge.set_session_text('a')
        self.badge.end_session_text()
        self.assertFalse(self.box.isVisible())      # nothing left to animate: closed at once
        self.assertFalse(self.badge.mask().contains(QPoint(0, 0)))


class I_FontSample(unittest.TestCase):
    """#93: a sample line beside 逐字稿框字型 drawn in the chosen font, updated as the choice changes."""

    def test_a_sample_line_in_the_chosen_font_follows_the_choice_live(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        setting = w.settings['misc.transcript_font']
        sample = [c for c in setting.field.companions if c.objectName() == 'misc_transcript_font_sample']
        self.assertEqual(len(sample), 1)
        sample = sample[0]
        self.assertTrue(any('\u4e00' <= c <= '\u9fff' for c in sample.text()))
        self.assertTrue(any(c.isascii() and c.isalpha() for c in sample.text()))
        self.assertEqual(QFontInfo(sample.font()).family(), LABEL_FAMILY)
        setting.widget.set_value('interface')
        self.assertNotEqual(QFontInfo(sample.font()).family(), LABEL_FAMILY)
        setting.widget.set_value('label')
        self.assertEqual(QFontInfo(sample.font()).family(), LABEL_FAMILY)


class J_Centred(unittest.TestCase):
    """The box is centred on REC: its middle is REC's middle, a box of REC's width starts exactly on
    REC's left edge, and the screen's edge moves it. A single line is centred inside the box; wrapped
    text stays left-aligned."""

    def setUp(self):
        self.box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
        self.addCleanup(self.box.deleteLater)
        self.font = QApplication.font()
        self.screen = QRect(0, 0, 1600, 900)

    def place(self, text, label):
        # typing off: the layout of the whole text
        self.box.place(text, self.font, label, False, self.screen, typing_ms=0)

    def test_a_box_of_the_labels_width_starts_on_the_labels_left_edge_for_odd_and_even_widths(self):
        for width in (100, 101):
            label = QRect(300, 40, width, 30)
            self.place('a', label)
            self.assertEqual(self.box.width(), width)
            self.assertEqual(self.box.geometry().left(), label.left(), width)

    def test_a_wider_box_is_centred_on_the_label_to_within_one_pixel(self):
        for width in (100, 101):
            label = QRect(500, 40, width, 30)
            self.place('今天天氣很好我們', label)
            self.assertGreater(self.box.width(), label.width())     # the precondition
            box_middle = self.box.geometry().left() + self.box.width() / 2
            label_middle = label.left() + label.width() / 2
            self.assertLessEqual(abs(box_middle - label_middle), 1, width)

    def test_a_wider_box_on_a_centred_label_has_no_square_corner(self):
        self.place('今天天氣很好我們', QRect(500, 40, 101, 30))
        self.assertEqual(self.box.square_corners(), set())      # it overhangs REC on both sides

    def test_a_centred_box_is_moved_back_inside_the_screen_margin(self):
        self.place('今天天氣很好我們', QRect(0, 40, 101, 30))    # REC at the screen's left edge
        self.assertEqual(self.box.geometry().left(), self.screen.left() + self.box.screen_margin())

    def test_a_single_line_is_centred_in_a_box_of_the_labels_width(self):
        self.place('今天', QRect(300, 40, 160, 30))
        self.assertEqual(self.box.width(), 160)
        pad_h = self.box._padding()[1]
        advance = QFontMetricsF(self.font).horizontalAdvance('今天')
        expected = pad_h + (self.box.width() - 2 * pad_h - advance) / 2
        self.assertAlmostEqual(self.box.line_x(0), expected, delta=1)

    def test_a_single_line_as_wide_as_its_box_has_no_offset(self):
        # (#108) the box is as wide as the text PLUS the spinner's reserved width, so the text is
        # offset by half of it, and by nothing while the spinner is there to fill the room
        self.place('今天天氣很好我們', QRect(300, 40, 100, 30))
        self.assertGreater(self.box.width(), 100)
        pad_h = self.box._padding()[1]
        self.assertAlmostEqual(self.box.line_x(0), pad_h + self.box.spinner_reserve() / 2, delta=1)
        self.box.place('今天天氣很好我們', self.font, QRect(300, 40, 100, 30), False, self.screen,
                       typing_ms=0, recognising=True)
        self.assertAlmostEqual(self.box.line_x(0), pad_h, delta=1)

    def test_wrapped_text_stays_left_aligned(self):
        self.place(HAN, QRect(300, 40, 100, 30))
        self.assertGreater(len(self.box.lines()), 1)
        for index in range(len(self.box.lines())):
            self.assertEqual(self.box.line_x(index), self.box._padding()[1])


class K_Typing(unittest.TestCase):
    """New text types in one user-perceived character per step, driven by advance_typing() (the timer
    calls it; the tests call it directly, so no wall-clock time is involved). The box is laid out from
    the shown part, so it grows as it types; a corrected text is overtyped in place, then the rest
    typed (#234, tests/test_preview_settling.py)."""

    def setUp(self):
        self.box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
        self.box._reduced_motion = lambda: False    # the desktop's setting must not decide the test
        self.addCleanup(self.box.deleteLater)
        self.font = QApplication.font()
        self.screen = QRect(0, 0, 1600, 900)
        self.label = QRect(300, 40, 160, 30)

    def place(self, text, typing_ms=TYPING_CHAR_MS):
        self.box.place(text, self.font, self.label, False, self.screen, typing_ms=typing_ms)

    def type_all(self):
        for _ in range(10000):
            if not self.box.advance_typing():
                return
        self.fail('typing did not finish')

    def test_one_character_is_shown_per_step(self):
        self.place('今天好')
        self.assertEqual(self.box.shown_text(), '')
        self.assertTrue(self.box.advance_typing())
        self.assertEqual(self.box.shown_text(), '今')
        self.assertTrue(self.box.advance_typing())
        self.assertEqual(self.box.shown_text(), '今天')
        self.assertTrue(self.box.advance_typing())
        self.assertEqual(self.box.shown_text(), '今天好')
        self.assertFalse(self.box.advance_typing())
        self.assertEqual(self.box.text(), '今天好')

    def test_the_layout_follows_the_shown_text(self):
        self.place(HAN)
        self.box.advance_typing()
        self.assertEqual(self.box.lines(), [HAN[0]])
        self.assertEqual(self.box.width(), self.label.width())   # one character is narrower than REC
        self.type_all()
        self.assertEqual(self.box.lines(),
                         rec_indicator.wrap_lines(HAN, self.box.font(), self.box.wrap_width())[-SESSION_TEXT_MAX_LINES:])

    def test_the_timer_runs_while_characters_wait_and_stops_when_all_are_shown(self):
        self.place('今天')
        self.assertTrue(self.box.typing_pending())
        self.assertTrue(self.box._timer.isActive())
        self.assertEqual(self.box._timer.interval(), 20)
        self.type_all()
        self.assertFalse(self.box.typing_pending())
        self.assertFalse(self.box._timer.isActive())

    def test_a_short_backlog_types_at_the_normal_speed(self):
        self.place('今天好')                  # 3 characters: 3 x 20 ms is well within the catch-up time
        self.assertEqual(self.box.typing_step_ms(), 20)

    def test_a_long_backlog_shortens_the_step_so_it_finishes_in_the_catch_up_time(self):
        self.place(HAN)
        waiting = len(HAN)
        self.assertEqual(self.box.typing_step_ms(), TYPING_CATCH_UP_MS // waiting)
        self.assertLessEqual(self.box.typing_step_ms() * waiting, TYPING_CATCH_UP_MS)

    def test_a_text_that_extends_the_shown_one_keeps_typing_on(self):
        self.place('今天')
        self.type_all()
        self.place('今天好嗎')
        self.assertEqual(self.box.shown_text(), '今天')
        self.assertTrue(self.box.typing_pending())
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '今天好')

    def test_a_replaced_text_is_overtyped_where_the_old_one_was_then_the_rest_typed(self):
        # #234: replace mode for the characters shown, then insert mode for the rest
        self.place('今天好')
        self.box.advance_typing()             # shows '今'
        self.place('明天')                    # does not start with '今': no retyping
        self.assertEqual(self.box.shown_text(), '今')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '明')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '明天')
        self.assertFalse(self.box.typing_pending())
        self.assertFalse(self.box._timer.isActive())

    def test_a_corrected_text_is_overtyped_where_it_differs(self):
        self.place('今天')
        self.type_all()
        self.place('明天')
        self.assertEqual(self.box.shown_text(), '今天')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '明天')       # '天' stayed: only '今' changed
        self.assertFalse(self.box.typing_pending())

    def test_with_less_motion_a_text_shows_at_once(self):
        self.box._reduced_motion = lambda: True
        self.place('今天好')
        self.assertEqual(self.box.shown_text(), '今天好')
        self.assertFalse(self.box.typing_pending())

    def test_a_character_is_never_split_a_surrogate_pair_or_a_combining_sequence(self):
        text = 'a\U0001F44D\U0001F3FD\U00020000éb'   # a, thumbs up + skin tone, CJK ext. B, e + accent, b
        self.assertEqual(transcript_box.grapheme_ends(text), [1, 3, 4, 6, 7])
        self.place(text)
        shown = []
        for _ in range(len(transcript_box.grapheme_ends(text))):
            self.box.advance_typing()
            shown.append(self.box.shown_text())
        self.assertEqual(shown, [text[:end] for end in [1, 3, 4, 6, 7]])

    def test_with_the_effect_off_the_whole_text_shows_at_once(self):
        self.place('今天好', typing_ms=0)
        self.assertEqual(self.box.shown_text(), '今天好')
        self.assertFalse(self.box.typing_pending())
        self.assertFalse(self.box._timer.isActive())

    def test_an_empty_text_closes_the_box_and_the_next_text_types_from_the_start(self):
        self.place('今天')
        self.type_all()
        self.place('')
        self.assertFalse(self.box.isVisible())
        self.assertEqual(self.box.text(), '')
        self.place('明')
        self.assertEqual(self.box.shown_text(), '')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '明')


class N_TypingSetting(Case):
    """The step comes from misc.transcript_typing_ms: RecIndicator hands it to the box with each
    placement, as it hands the font. 0 shows the text at once; a change applies to the next text the
    box receives, without a restart."""
    typing_ms = 75

    def test_the_box_types_at_the_configured_step(self):
        self.recording()
        self.badge.set_session_text('今天好')
        self.assertEqual(self.box.typing_step_ms(), 75)
        self.assertEqual(self.box.shown_text(), '')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '今')
        self.assertEqual(self.box._timer.interval(), 75)

    def test_zero_shows_the_text_at_once(self):
        self.typing_ms = 0
        self.recording()
        self.badge.set_session_text('今天好')
        self.assertEqual(self.box.shown_text(), '今天好')
        self.assertFalse(self.box._timer.isActive())

    def test_a_change_applies_to_the_next_text_without_a_restart(self):
        self.recording()
        self.badge.set_session_text('今天')
        self.assertEqual(self.box.typing_step_ms(), 75)
        self.typing_ms = 20
        self.badge.set_session_text('今天好嗎')
        self.assertEqual(self.box.typing_step_ms(), 20)
        self.assertEqual(self.box._timer.interval(), 20)


class M_TypingBesideRec(Case):
    """The session text reaches the box as the whole text; the box types it beside REC."""
    typing_ms = 50          # the effect on, for this class

    def test_the_session_text_types_in_the_box_beside_rec(self):
        self.recording()
        self.badge.set_session_text('今天好')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.shown_text(), '')
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '今')
        self.assertEqual(self.badge.session_text(), '今天好')     # the label's copy is whole


class L_TypingSettings(unittest.TestCase):
    """The tokens: the default step (the setting's default) and the catch-up time."""

    def test_the_tokens_are_the_agreed_values(self):
        self.assertEqual(TYPING_CHAR_MS, 20)
        self.assertEqual(TYPING_CATCH_UP_MS, 600)


def near(a, b, tolerance=12):
    """Two colours within `tolerance` in each channel (a pixel is drawn, not exact)."""
    return all(abs(x - y) <= tolerance for x, y in
               ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue())))


if __name__ == '__main__':
    unittest.main(verbosity=2)
