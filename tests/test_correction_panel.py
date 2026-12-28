# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 5: the correction view is one widget (ui.correction_panel.CorrectionPanel) that sits
both in the floating popup and in the main window, over ONE shared state (history, labels,
drafts): what one view shows, the other shows at once.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_panel
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSize, Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import training_exclusion  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from whispernib.ui import history_files, theme  # noqa: E402
from whispernib.ui.app_window import LEAST_ROWS, CorrectionPage  # noqa: E402
from whispernib.ui.correction_panel import VISIBLE_ROWS  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from label_writes import workers_done  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from test_correction_popup import (  # noqa: E402
    WAV_NAMES, FakeStream, make_recordings, read_jsonl, write_wav,
)
from widget_support import close_and_delete  # noqa: E402


def cp_wav(index):
    return WAV_NAMES[index]


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.tmp
        self._orig_appdata = os.environ.get('APPDATA')
        os.environ['APPDATA'] = os.path.join(self.tmp, 'appdata')
        make_recordings(self.tmp)
        self._orig_active = cp.active_window_id
        cp.active_window_id = lambda: '0xACTIVE'
        self.state = cpn.CorrectionState()
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.popup = cp.CorrectionPopup(player=AudioPlayer(stream_factory=factory), state=self.state)
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.pasted = []
        self.popup.paste_requested.connect(lambda text, target: self.pasted.append((text, target)))

    def tearDown(self):
        close_and_delete(self.popup, self.panel)
        workers_done()
        cp.active_window_id = self._orig_active
        os.environ.pop(cpn.RECORDINGS_DIR_ENV, None)
        if self._orig_appdata is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._orig_appdata
        self._tmp.cleanup()

    def open_both(self):
        self.panel.show()
        self.state.reload()
        self.popup.open_popup()
        APP.processEvents()


class Extraction(Case):
    def test_the_popup_is_built_around_a_panel_and_keeps_its_old_names(self):
        self.assertIsInstance(self.popup.panel, cpn.CorrectionPanel)
        for name in ('list', 'edit', 'committed', 'timeline', 'play_button', 'verify_button',
                     'shortcuts', 'empty_label', 'player'):
            self.assertIs(getattr(self.popup, name), getattr(self.popup.panel, name), name)
        self.assertIs(self.popup.state, self.state)

    def test_the_old_module_names_still_resolve_from_the_popup_module(self):
        for name in ('read_recent', 'record_edit', 'status_icon', 'Submission', 'tr',
                     'set_active_hotkey', 'popup_hotkey_keys', 'VISIBLE_ROWS', 'MAX_ENTRIES'):
            self.assertIs(getattr(cp, name), getattr(cpn, name), name)

    def test_a_popup_without_a_given_state_makes_its_own(self):
        popup = cp.CorrectionPopup(player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
        self.addCleanup(close_and_delete, popup)
        self.assertIsInstance(popup.state, cpn.CorrectionState)
        self.assertIsNot(popup.state, self.state)


class SharedHistory(Case):
    def test_a_reload_fills_both_views(self):
        self.open_both()
        self.assertEqual(self.panel.list.count(), 12)
        self.assertEqual(self.popup.list.count(), 12)

    def test_a_new_dictation_lands_in_both_views_and_keeps_the_selection(self):
        self.open_both()
        self.panel.list.setCurrentRow(3)
        selected = self.state.entries[3][0]
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('20261023-101599-123.wav\t1.50\tbrand new dictation \n')
        self.popup.refresh()
        APP.processEvents()
        self.assertEqual(self.panel.list.count(), 13)
        self.assertEqual(self.popup.list.count(), 13)
        self.assertEqual(self.state.entries[self.panel.list.currentRow()][0], selected)

    def test_a_hidden_view_catches_up_when_it_is_shown(self):
        self.popup.open_popup()
        self.assertEqual(self.panel.list.count(), 0, 'the embedded view is not shown yet')
        self.panel.show()
        APP.processEvents()
        self.assertEqual(self.panel.list.count(), 12)


class ReadWhenSeen(Case):
    """#337: what a dictation adds is read when a view shows it: at once in a view that is open, else
    when one opens."""

    def dictate(self, text):
        """What main.py does when a dictation has ended; returns the files read for it."""
        self.said = getattr(self, 'said', 0) + 1
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(f'20261024-1015{self.said:02d}-123.wav\t1.50\t{text} \n')
        read = []

        def opened(path, *args, **kwargs):
            read.append(os.path.basename(str(path)))
            return open(path, *args, **kwargs)
        with mock.patch.object(cpn, 'open', opened, create=True), \
                mock.patch.object(history_files, 'open', opened, create=True), \
                mock.patch.object(training_exclusion, 'open', opened, create=True):
            self.popup.refresh()
        return read

    def newest(self, panel):
        return panel.list.item(0).text() if panel.list.count() else ''

    def test_nothing_is_read_while_no_view_is_open(self):
        heard = []
        self.state.historyChanged.connect(lambda: heard.append(1))
        self.assertEqual((self.dictate('one'), heard), ([], []))

    def test_an_open_view_shows_it_at_once_and_reads_one_file_once(self):
        self.popup.open_popup()
        self.assertEqual(self.dictate('one'), ['index.tsv'], 'the others are as they were (#516)')
        self.assertTrue(self.newest(self.popup.panel).endswith('one'))

    def test_the_page_alone_is_enough(self):
        page = CorrectionPage(self.state)
        self.addCleanup(close_and_delete, page)
        page.show()
        self.assertTrue(self.dictate('one'))
        self.assertTrue(self.newest(page.panel).endswith('one'))

    def test_a_view_that_opens_later_shows_all_that_came_meanwhile(self):
        page = CorrectionPage(self.state)
        self.addCleanup(close_and_delete, page)
        page.show()
        page.hide()
        self.dictate('one')
        self.dictate('two')
        page.show()
        self.assertTrue(self.newest(page.panel).endswith('two'))
        self.assertEqual(page.panel.list.count(), 14)
        self.assertTrue(page.unlabelled_count.text().count('14'))
        page.hide()
        self.dictate('three')
        self.popup.open_popup()
        self.assertTrue(self.newest(self.popup.panel).endswith('three'))
        self.assertEqual(self.popup.list.currentRow(), 0)

    def test_an_exclusion_is_still_shown_after_a_reload(self):
        self.popup.open_popup()
        wav = self.state.entries[0][0]
        self.state.set_excluded(wav, True)
        self.dictate('one')
        self.assertTrue(self.state.is_excluded(wav))
        workers_done()
        self.assertEqual(self.popup.list.item(1).data(Qt.UserRole), 'exclude')


class SharedLabels(Case):
    def test_a_label_set_in_one_view_shows_in_the_other(self):
        self.open_both()
        wav = self.state.entries[0][0]
        self.popup.edit.setPlainText('corrected text')
        self.popup.verify_button.click()
        workers_done()
        icon_panel = self.panel.list.item(0).data(Qt.UserRole)
        icon_popup = self.popup.list.item(0).data(Qt.UserRole)
        self.assertEqual((icon_panel, icon_popup), ('edit', 'edit'))
        self.assertEqual(self.panel.committed.toPlainText(), '測試句子編號11 hello 11')   # the recognition
        rows = read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))
        self.assertEqual([r['wav'] for r in rows], [wav])

    def test_a_label_set_in_the_embedded_view_shows_in_the_popup(self):
        self.open_both()
        self.panel.edit.setPlainText('fixed in the main window')
        self.panel.verify_button.click()
        workers_done()
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'edit')
        self.assertEqual(self.popup.committed.toPlainText(), '測試句子編號11 hello 11')   # the recognition

    def test_enter_in_the_embedded_view_labels_and_does_not_paste(self):
        self.open_both()
        self.panel.edit.setPlainText('typed in the main window')
        self.panel.submit()
        # an absence: wait out a timer of the paste delay, so a paste the submit scheduled has run
        # (test_enter_in_the_popup_still_pastes is the positive control: the popup's own Enter
        # does arrive through the same timer)
        wait_out_timers(self, cp.PASTE_DELAY_MS, 'a scheduled paste')
        self.assertEqual(self.pasted, [])
        workers_done()
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')
        self.assertEqual(read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))[0]['corrected'],
                         'typed in the main window')

    def test_enter_in_the_popup_still_pastes(self):
        self.open_both()
        self.popup.edit.setPlainText('typed in the popup')
        self.popup.submit()
        assert_within(self, lambda: self.pasted, 'the delayed paste of the popup')
        self.assertEqual(self.pasted, [('typed in the popup', '0xACTIVE')])
        workers_done()
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')

    def test_a_weak_enter_never_downgrades_a_strong_label_in_either_view(self):
        self.open_both()
        self.panel.edit.setPlainText('strong')
        self.panel.verify_button.click()
        # The time itself: a submit within SUBMIT_DEBOUNCE_S of the last one is dropped, and the
        # weak Enter below must not be dropped. A stall only makes this longer, never too short.
        QTest.qWait(cpn.SUBMIT_DEBOUNCE_S * 1000 + 50)
        self.popup.edit.setPlainText(self.state.entries[0][1].rstrip())    # back to the transcript
        self.popup.submit()
        self.assertEqual(self.state.statuses[self.state.entries[0][0]], 'edit')
        workers_done()
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')


class SharedDrafts(Case):
    def test_typing_in_one_view_shows_live_in_the_other(self):
        self.open_both()
        self.popup.edit.setPlainText('half a corre')
        self.assertEqual(self.panel.edit.toPlainText(), 'half a corre')
        self.panel.edit.setPlainText('half a correction')
        self.assertEqual(self.popup.edit.toPlainText(), 'half a correction')

    def test_a_draft_follows_the_row_into_the_other_view(self):
        self.open_both()
        self.popup.edit.setPlainText('my draft')
        wav = self.state.entries[0][0]
        self.assertEqual(self.state.drafts[wav], 'my draft')
        self.panel.list.setCurrentRow(1)
        self.assertNotEqual(self.panel.edit.toPlainText(), 'my draft')
        self.panel.list.setCurrentRow(0)
        self.assertEqual(self.panel.edit.toPlainText(), 'my draft')

    def test_a_draft_that_is_changed_back_to_the_transcript_is_not_a_draft(self):
        self.open_both()
        original = self.panel.edit.toPlainText()
        self.panel.edit.setPlainText('x')
        self.panel.edit.setPlainText(original)
        self.assertNotIn(self.state.entries[0][0], self.state.drafts)

    def test_loading_a_row_does_not_look_like_typing(self):
        self.open_both()
        seen = []
        self.state.draftTyped.connect(lambda wav, text, source: seen.append(wav))
        self.panel.list.setCurrentRow(2)
        self.assertEqual(seen, [])

    def test_a_draft_survives_the_popup_closing(self):
        self.open_both()
        self.popup.edit.setPlainText('kept across a close')
        self.popup.close()
        self.popup.open_popup()
        self.assertEqual(self.popup.edit.toPlainText(), 'kept across a close')


class Embedded(Case):
    def test_the_embedded_view_has_no_shortcut_table(self):
        self.panel.show()
        self.state.reload()
        APP.processEvents()
        self.assertFalse(self.panel.shortcuts.isVisible())
        self.assertTrue(self.panel.list.isVisible())

    def test_an_empty_history_shows_the_message_in_the_embedded_view(self):
        os.remove(os.path.join(self.tmp, 'index.tsv'))
        self.panel.show()
        self.state.reload()
        APP.processEvents()
        self.assertTrue(self.panel.empty_label.isVisible())
        self.assertFalse(self.panel.list.isVisible())
        make_recordings(self.tmp)
        self.state.reload()
        APP.processEvents()
        self.assertFalse(self.panel.empty_label.isVisible())
        self.assertEqual(self.panel.list.count(), 12)

    def test_hiding_the_embedded_view_stops_its_playback_and_keeps_the_draft(self):
        self.panel.show()
        self.state.reload()
        APP.processEvents()
        self.panel.edit.setPlainText('half done')
        self.panel.hide()
        self.assertEqual(self.state.drafts[self.state.entries[0][0]], 'half done')


# rc.6 item 2. The list's font used to depend on the host: the popup built a font with only its
# size set, the embedded page copied the (unresolved) font of a parentless widget, and a
# platform that gives list views a font of its own (Windows; QApplication keeps it per class)
# then won on the page and drew its rows at that font while the row height stayed the same.
# The class font is process-global and cannot be removed, so the measurement runs in its own
# interpreter, with the application font set as theme.apply_theme does.
HOST_FONT_SCRIPT = r"""
import json, os, sys, tempfile
repo = sys.argv[1]
sys.path.insert(0, os.path.join(repo, 'src')); sys.path.insert(0, os.path.join(repo, 'tests'))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtGui import QColor, QFont, QFontInfo
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv[:1])
from whispernib.ui import theme
theme.apply_theme(app)
if sys.argv[2] == 'platform-list-font':
    app.setFont(QFont(app.font().family(), 9), 'QAbstractItemView')
from whispernib.ui import correction_panel as cpn, correction_popup as cp
from whispernib.audio_player import AudioPlayer
from test_correction_popup import FakeStream, make_recordings
tmp = tempfile.mkdtemp()
os.environ[cpn.RECORDINGS_DIR_ENV] = tmp
os.environ['APPDATA'] = os.path.join(tmp, 'appdata')
make_recordings(tmp)
player = lambda: AudioPlayer(stream_factory=lambda *a: FakeStream(*a))
state = cpn.CorrectionState()
popup = cp.CorrectionPopup(player=player(), state=state)
page = cpn.CorrectionPanel(state=state, pastes=False, shortcuts=False, player=player())
drawn = {}
paint = cpn._RowDelegate.paint
def spy(self, painter, option, index):
    drawn[id(self.parent())] = (QFontInfo(option.font).pixelSize(), option.rect.height())
    return paint(self, painter, option, index)
cpn._RowDelegate.paint = spy
page.show(); state.reload(); popup.open_popup(); app.processEvents()
out = {}
for name, panel in (('popup', popup.panel), ('page', page)):
    view = panel.list
    img = view.viewport().grab().toImage()
    rect = view.visualItemRect(view.item(1))
    left = rect.left() + panel._icon_px + 8
    rows = [y for y in range(rect.top(), rect.bottom() + 1) for x in range(left, rect.right())
            if QColor(img.pixel(x, y)).lightness() < 140]
    cols = [x for x in range(left, rect.right()) for y in range(rect.top(), rect.bottom() + 1)
            if QColor(img.pixel(x, y)).lightness() < 140]
    out[name] = {'drawn_px': drawn[id(view)][0], 'row_height': drawn[id(view)][1],
                 'list_px': QFontInfo(view.font()).pixelSize(),
                 'edit_px': QFontInfo(panel.edit.font()).pixelSize(),
                 'ink_height': max(rows) - min(rows) + 1, 'ink_width': max(cols) - min(cols) + 1}
print(json.dumps(out))
"""


class ListFontInBothHosts(unittest.TestCase):
    """The floating popup and the 修正 page draw the history rows at the same size."""

    def measure(self, mode):
        import subprocess
        done = subprocess.run([sys.executable, '-c', HOST_FONT_SCRIPT, REPO, mode],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        import json
        return json.loads(done.stdout.strip().splitlines()[-1])

    def assert_same_hosts(self, measured):
        popup, page = measured['popup'], measured['page']
        self.assertEqual(popup, page)
        self.assertEqual(popup['drawn_px'], popup['edit_px'], 'rows read at the box font')
        self.assertEqual(popup['drawn_px'], popup['list_px'])

    def test_plain_platform(self):
        self.assert_same_hosts(self.measure('plain'))

    def test_a_platform_that_gives_list_views_a_font_of_its_own(self):
        measured = self.measure('platform-list-font')
        self.assert_same_hosts(measured)
        self.assertEqual(measured['page']['drawn_px'], 17)    # BASE_FONT_PT at 96 dpi


class PanelFontIsDecidedByThePanel(Case):
    def test_without_a_given_font_the_panel_uses_the_theme_base_font_size(self):
        info = cpn.QFontInfo(self.panel.list.font())
        self.assertEqual(self.panel.list.font().pointSizeF(), cpn.theme.BASE_FONT_PT)
        self.assertEqual(self.panel._font.pointSizeF(), cpn.theme.BASE_FONT_PT)
        self.assertEqual(info.pixelSize(), cpn.QFontInfo(self.popup.panel.list.font()).pixelSize())

    def test_the_popup_hands_the_panel_no_font_of_its_own(self):
        self.assertEqual(self.popup.panel._font, cpn.panel_font())


class LabeledClipFallback(Case):
    """rc.6 item 11: a labelled clip whose top-level wav the 「儲存錄音」 cap removed still plays,
    from its hard link in <recordings>/labeled/."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        self.peaks_of = []
        real = cpn.waveform_peaks
        patcher = mock.patch.object(cpn, 'waveform_peaks',
                                    side_effect=lambda samples, *a: (self.peaks_of.append(len(samples)),
                                                                     real(samples, *a))[1])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.top, self.kept = cp_wav(10), cp_wav(11)    # the two entries with a top-level wav
        os.makedirs(os.path.join(self.tmp, 'labeled'))

    def select(self, wav):
        self.panel.show()
        self.state.reload()
        APP.processEvents()
        self.panel.list.setCurrentRow(self.panel._row_of_entry(
            [w for w, _ in self.state.entries].index(wav)))
        workers_done()

    def test_top_level_present_plays_it(self):
        write_wav(os.path.join(self.tmp, 'labeled', self.top), frames=100)   # also linked
        self.select(self.top)
        self.assertEqual(self.panel.player.source(), os.path.join(self.tmp, self.top))
        self.assertEqual(self.peaks_of[-1], 160)
        self.assertEqual(self.panel.timeline.message(), '')

    def test_only_labeled_plays_that(self):
        os.remove(os.path.join(self.tmp, self.top))
        write_wav(os.path.join(self.tmp, 'labeled', self.top), frames=100)
        self.select(self.top)
        self.assertEqual(self.panel.player.source(), os.path.join(self.tmp, 'labeled', self.top))
        self.assertEqual(self.peaks_of[-1], 100, 'the waveform is drawn from the resolved file')
        self.assertEqual(self.panel.timeline.message(), '')
        self.assertTrue(self.panel.play_button.isEnabled())

    def test_neither_shows_the_not_found_message(self):
        missing = cp_wav(5)
        self.select(missing)
        self.assertEqual(self.panel.timeline.message(), cpn.tr(cpn.MISSING_AUDIO))
        self.assertIsNone(self.panel.player.source())
        self.assertFalse(self.panel.play_button.isEnabled())

    def test_playback_follows_the_labeled_file(self):
        os.remove(os.path.join(self.tmp, self.top))
        write_wav(os.path.join(self.tmp, 'labeled', self.top), frames=100)
        self.select(self.top)
        self.panel.play_button.click()
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.PlayingState)
        self.assertEqual(self.panel.player.source(), os.path.join(self.tmp, 'labeled', self.top))


class StubSource(cpn.CorrectionSource):
    """A data source that is not the dictation history: six keyed rows, audio served on demand,
    every submission remembered. Used to pin that the panel talks to the interface only."""

    can_verify = True
    multi_select = False
    pastes = False

    def __init__(self, count=6, parent=None):
        super().__init__(parent)
        self.entries = [(f'k{i}', f'line {i}') for i in range(count)]
        self.records = []
        self.audio_requests = []        # (key, done): answered by the test, possibly late
        self.audio_now = {}             # key -> (data, message) answered at once

    def reload(self):
        self.historyChanged.emit()

    def row_label(self, key, text):
        return f'[{key}] {text}'

    def load_audio(self, key, done):
        if key in self.audio_now:
            data, message = self.audio_now[key]
            done(key, data, message)
        else:
            self.audio_requests.append((key, done))

    def record(self, key, original, new, verified, strong):
        self.records.append((key, original, new, verified, strong))
        return 'edit' if new != original.strip() else 'accept'


class DataSourceInterface(unittest.TestCase):
    """#14 plan Task 7: the panel reads and writes through CorrectionSource."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        os.environ[cpn.RECORDINGS_DIR_ENV] = self._tmp.name
        self.addCleanup(os.environ.pop, cpn.RECORDINGS_DIR_ENV, None)
        self.source = StubSource()
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.panel = cpn.CorrectionPanel(state=self.source, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.addCleanup(close_and_delete, self.panel)

    def show(self):
        self.panel.show()
        self.source.reload()
        APP.processEvents()

    def test_panel_with_custom_source_never_calls_record_functions(self):
        from unittest import mock
        boom = mock.Mock(side_effect=AssertionError('the panel wrote a corrections file'))
        with mock.patch.object(cpn, 'record_edit', boom), \
                mock.patch.object(cpn, 'record_verified', boom), \
                mock.patch.object(cpn, 'record_weak', boom), \
                mock.patch.object(cpn, '_label_pool', boom), \
                mock.patch.object(cpn, 'append_jsonl', boom):
            self.show()
            self.panel.edit.setPlainText('line 0, fixed')
            self.panel.submit()
        self.assertEqual(self.source.records, [('k0', 'line 0', 'line 0, fixed', False, False)])
        self.assertEqual(self.source.statuses['k0'], 'edit')
        self.assertEqual(self.source.committed['k0'], 'line 0, fixed')
        self.assertEqual(os.listdir(self._tmp.name), [], 'nothing was written to the recordings')

    def test_label_only_goes_through_the_source_as_a_strong_verified_label(self):
        self.show()
        self.panel.label_only()
        self.assertEqual(self.source.records, [('k0', 'line 0', 'line 0', True, True)])
        self.assertEqual(self.source.statuses['k0'], 'accept')

    def test_the_rows_are_labelled_by_the_source(self):
        self.show()
        self.assertEqual(self.panel.list.item(1).text(), '[k1] line 1')

    def test_panel_plays_pcm_from_source(self):
        pcm = struct.pack('<16000h', *([1000, -1000] * 8000))     # 1 s at 16 kHz
        self.source.audio_now['k0'] = (pcm, '')
        self.show()
        self.assertEqual(self.panel.player.source(), 'k0')
        self.assertEqual(self.panel.player.duration(), 1000)
        self.assertEqual(self.panel.timeline.message(), '')
        self.assertTrue(self.panel.play_button.isEnabled())

    def test_a_source_with_no_audio_shows_its_message(self):
        self.source.audio_now['k0'] = (None, 'no clip for this line')
        self.show()
        self.assertIsNone(self.panel.player.source())
        self.assertEqual(self.panel.timeline.message(), 'no clip for this line')

    def test_panel_ignores_stale_audio_callback(self):
        self.show()
        first_key, first_done = self.source.audio_requests[-1]
        self.assertEqual(first_key, 'k0')
        self.panel.list.setCurrentRow(2)            # the user moved on before k0's audio arrived
        self.assertEqual(self.source.audio_requests[-1][0], 'k2')
        first_done('k0', struct.pack('<160h', *range(160)), '')
        self.assertIsNone(self.panel.player.source(), 'a late callback must not load the old row')
        second_key, second_done = self.source.audio_requests[-1]
        second_done(second_key, struct.pack('<320h', *range(320)), '')
        self.assertEqual(self.panel.player.source(), 'k2')
        self.assertEqual(self.panel.player.duration(), 20)

    def test_the_same_row_asked_twice_takes_the_latest_answer_only(self):
        self.show()
        _key, older = self.source.audio_requests[-1]
        self.panel.list.setCurrentRow(1)
        self.panel.list.setCurrentRow(0)
        _key, newer = self.source.audio_requests[-1]
        newer('k0', struct.pack('<320h', *range(320)), '')
        older('k0', struct.pack('<160h', *range(160)), '')
        self.assertEqual(self.panel.player.duration(), 20)

    def click(self, row, modifier=Qt.NoModifier):
        rect = self.panel.list.visualItemRect(self.panel.list.item(row))
        QTest.mouseClick(self.panel.list.viewport(), Qt.LeftButton, modifier, rect.center())

    def test_shift_click_selects_range_when_multi_select(self):
        self.source.multi_select = True
        panel = cpn.CorrectionPanel(state=self.source, shortcuts=False,
                                    player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
        self.addCleanup(close_and_delete, panel)
        self.panel = panel
        self.show()
        self.assertEqual(panel.list.selectionMode(), cpn.QAbstractItemView.ExtendedSelection)
        self.click(1)
        self.click(4, Qt.ShiftModifier)
        self.assertEqual(panel.selected_keys(), ['k1', 'k2', 'k3', 'k4'])
        self.click(2)       # a plain click starts over
        self.assertEqual(panel.selected_keys(), ['k2'])
        self.click(4, Qt.ControlModifier)
        self.assertEqual(panel.edit.toPlainText(), 'line 4')
        self.click(4, Qt.ControlModifier)       # out again
        self.assertEqual(panel.selected_keys(), ['k2'])

    def choose_as_a_screen_reader(self, row, clear=True):
        """It marks a row and leaves Qt's "current" row where it was (#442)."""
        view = QAccessible.queryAccessibleInterface(self.panel.list)
        if clear:
            view.selectionInterface().clear()
        self.assertTrue(view.selectionInterface().select(view.child(row)))

    def test_a_row_chosen_by_a_screen_reader_is_the_one_corrected(self):
        for several in (False, True):
            with self.subTest(multi_select=several):
                self.doCleanups()
                self.setUp()
                self.source.multi_select = several
                self.panel = cpn.CorrectionPanel(state=self.source, shortcuts=False,
                                                 player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
                self.addCleanup(close_and_delete, self.panel)
                self.show()
                self.panel.edit.setPlainText('typed for 0')
                self.choose_as_a_screen_reader(2)
                self.assertEqual(self.panel.selected_keys(), ['k2'])
                self.assertEqual(self.panel.edit.toPlainText(), 'line 2')
                self.assertEqual(self.source.drafts, {'k0': 'typed for 0'})
                self.panel.edit.setPlainText('line 2, fixed')
                self.panel.submit()
                self.assertEqual(self.source.records, [('k2', 'line 2', 'line 2, fixed', False, False)])

    def test_a_screen_reader_can_mark_a_range(self):
        self.source.multi_select = True
        self.panel = cpn.CorrectionPanel(state=self.source, shortcuts=False,
                                         player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
        self.addCleanup(close_and_delete, self.panel)
        self.show()
        self.choose_as_a_screen_reader(2)
        self.choose_as_a_screen_reader(3, clear=False)
        self.assertEqual(self.panel.selected_keys(), ['k2', 'k3'])
        self.assertEqual(self.panel.edit.toPlainText(), 'line 2')

    def test_each_way_of_choosing_a_row_loads_it_once(self):
        self.show()
        ways = (('mouse', lambda: self.click(1)), ('key', lambda: QTest.keyClick(self.panel.list, Qt.Key_Down)),
                ('program', lambda: self.panel.list.setCurrentRow(3)),
                ('screen reader', lambda: self.choose_as_a_screen_reader(4)))
        for row, (way, choose) in enumerate(ways, 1):
            with self.subTest(way):
                self.source.audio_requests.clear()
                choose()
                self.assertEqual([key for key, _done in self.source.audio_requests], [f'k{row}'])

    def test_single_select_source_keeps_one_selected_row(self):
        self.show()
        self.assertEqual(self.panel.list.selectionMode(), cpn.QAbstractItemView.SingleSelection)
        self.click(1)
        self.click(4, Qt.ShiftModifier)
        self.assertEqual(self.panel.selected_keys(), ['k4'])

    def test_verify_button_hidden_without_can_verify(self):
        self.source.can_verify = False
        panel = cpn.CorrectionPanel(state=self.source, shortcuts=False,
                                    player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
        self.addCleanup(close_and_delete, panel)
        panel.show()
        self.source.reload()
        APP.processEvents()
        self.assertTrue(panel.verify_button.isHidden())
        panel.label_only()
        self.assertEqual(self.source.records, [], 'no label without the capability')
        # a dictation panel keeps its button
        dictation = cpn.CorrectionPanel(state=cpn.CorrectionState(), shortcuts=False)
        self.addCleanup(close_and_delete, dictation)
        dictation.show()
        dictation.state.entries = [('a.wav', 'x')]
        dictation.state.historyChanged.emit()
        APP.processEvents()
        self.assertFalse(dictation.verify_button.isHidden())

    def test_pastes_defaults_to_the_source(self):
        self.assertFalse(self.panel.pastes)
        self.assertTrue(cpn.CorrectionPanel(state=cpn.CorrectionState()).pastes)
        self.assertFalse(cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False).pastes)


class DictationSourceFlags(unittest.TestCase):
    def test_the_dictation_state_is_a_source_with_the_old_behaviour_flags(self):
        state = cpn.CorrectionState()
        self.assertIsInstance(state, cpn.CorrectionSource)
        self.assertTrue(state.can_verify)
        self.assertFalse(state.multi_select)
        self.assertTrue(state.pastes)

    def test_record_picks_edit_accept_or_weak_like_the_panel_used_to(self):
        from unittest import mock
        state = cpn.CorrectionState()
        with mock.patch.object(state, '_hand_over') as given:
            self.assertEqual(state.record('a.wav', 'x', 'y', False, False), 'edit')
            self.assertEqual(state.record('a.wav', 'x', 'x', True, False), 'accept')
            self.assertEqual(state.record('a.wav', 'x', 'x', True, True), 'accept')
            self.assertEqual(state.record('a.wav', 'x', 'x', False, True), 'accept')
            self.assertEqual(state.record('a.wav', 'x', 'x', False, False), 'weak')
        labels = [label for call in given.call_args_list for label in call.args[2]]
        self.assertEqual([(file, row['action'], row['draft'], row['corrected']) for file, row in labels], [
            ('corrections.jsonl', 'edit', 'x', 'y'), *[('corrections.jsonl', 'accept', 'x', 'x')] * 3,
            ('corrections-weak.jsonl', 'weak', 'x', 'x')])


class TextAreasShareTheHeight(Case):
    """#96: on the 修正 page the result box (`committed`) and the correction box (`edit`) share
    the height the window leaves over, equally; the history list keeps its height; the popup's
    two boxes are equal too."""

    def setUp(self):
        super().setUp()
        self.page = CorrectionPage(self.state)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(self.page)

    def tearDown(self):
        close_and_delete(self.scroll)
        super().tearDown()

    def fit(self, height):
        """Show the page as the main window does: in its scroll area, `height` px tall."""
        self.scroll.resize(QSize(theme.px(40, 16), height))
        self.scroll.show()
        for _ in range(5):
            APP.processEvents()

    def test_a_taller_page_splits_the_rest_equally(self):
        self.fit(1200)
        panel = self.page.panel
        self.assertLessEqual(abs(panel.committed.height() - panel.edit.height()), 1)
        self.assertGreater(panel.committed.height(), panel.committed.minimumHeight())
        bottom = self.page.height() - self.page.layout().contentsMargins().bottom()
        self.assertEqual(panel.geometry().bottom() + 1, bottom, 'the boxes fill the rest')

    def heights(self):
        """What the page needs with all rows, and with the fewest."""
        self.fit(1200)
        rows = [self.page.usual_height(self.page.width(), n) for n in (VISIBLE_ROWS, LEAST_ROWS)]
        self.assertGreater(rows[0], rows[1])
        return rows

    def assert_whole_rows(self, rows):
        panel = self.page.panel
        self.assertEqual(panel.visible_rows(), rows)
        self.assertEqual(panel.list.height(), rows * panel.row_px() + 2 * panel.list.frameWidth())

    def test_the_list_keeps_its_rows_where_the_page_has_the_height(self):
        full, _least = self.heights()
        for height in (1200, full + 50, full):
            self.fit(height)
            with self.subTest(height):
                self.assert_whole_rows(VISIBLE_ROWS)
        self.assertEqual(self.page.panel.edit.height(), self.page.panel.edit.minimumHeight(), 'the boxes gave first')

    def test_a_lower_page_takes_rows_from_the_list_before_it_scrolls(self):
        """#518: whole rows, down to four; and they come back."""
        full, least = self.heights()
        panel, bar = self.page.panel, self.scroll.verticalScrollBar()
        row = panel.row_px()
        for height, rows in ((full - 1, 9), (full - row, 9), (full - row - 1, 8), (least + row, 5),
                             (least, LEAST_ROWS), (full, VISIBLE_ROWS)):
            self.fit(height)
            with self.subTest(height=height):
                self.assert_whole_rows(rows)
                self.assertEqual(bar.maximum(), 0)
                self.assertGreaterEqual(panel.edit.height(), panel.edit.minimumHeight())
                self.assertLess(panel.list.geometry().bottom(), panel.committed.geometry().top())
        self.fit(least - 1)
        self.assert_whole_rows(LEAST_ROWS)
        self.assertEqual(bar.maximum(), 1, 'below that the page scrolls')

    def test_a_message_takes_rows_and_gives_them_back(self):
        full, _least = self.heights()
        self.fit(full)
        self.page.actions.set_hint('Written.')
        self.fit(full)
        self.assertLess(self.page.panel.visible_rows(), VISIBLE_ROWS)
        self.assertEqual(self.scroll.verticalScrollBar().maximum(), 0)
        self.page.actions.set_hint('')
        self.fit(full)
        self.assert_whole_rows(VISIBLE_ROWS)

    def test_the_chosen_row_stays_in_view(self):
        full, least = self.heights()
        self.state.entries = [(f'{n:03d}.wav', f'text {n}') for n in range(40)]
        self.state.historyChanged.emit()
        self.fit(full)
        rows = self.page.panel.list
        self.assertGreater(rows.count(), 30, 'control')

        def in_view(row):
            return rows.viewport().rect().contains(rows.visualItemRect(rows.item(row)))
        rows.setCurrentRow(9)
        rows.scrollToTop()
        self.assertTrue(in_view(9), 'control: the last of ten')
        for height in (least, full, least):
            self.fit(height)
            self.assertTrue(in_view(9), height)
        self.fit(full)
        rows.scrollToBottom()       # the user went away from it: it is not pulled back
        self.assertFalse(in_view(9), 'control')
        self.fit(least)
        self.assertFalse(in_view(9))

    def test_the_height_that_the_page_needs_is_the_same_with_fewer_rows(self):
        """The window asks for it at another width while the page is hidden: after a small screen came a large one,
        and the smallest height of the window was too high by six rows."""
        widths = [theme.px(em, 16) for em in (40, 50)]
        want = CorrectionPage(self.state)
        self.addCleanup(close_and_delete, want)
        want = [want.usual_height(width) for width in widths]
        page = CorrectionPage(self.state)       # never shown
        self.addCleanup(close_and_delete, page)
        self.assertEqual(page.usual_height(widths[0]), want[0])
        page.resize(widths[0], want[0])
        page._fit_rows()
        self.assertEqual(page.panel.visible_rows(), LEAST_ROWS, 'control')
        self.assertEqual(page.usual_height(widths[1]), want[1])

    def test_a_dictation_that_comes_while_the_page_changes_its_height(self):
        """#516 and #518 together: the list moves on by a row and has more or fewer rows in view at the same time."""
        full, least = self.heights()
        said = iter(range(100))

        def dictate():
            with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
                f.write(f'20261025-1000{next(said):02d}-000.wav\t1.50\tmade up \n')
        for _ in range(30):
            dictate()
        self.state.reload()
        self.fit(full)
        panel, rows = self.page.panel, self.page.panel.list
        moved = []
        real = panel._moved_on
        panel._moved_on = lambda entries: moved.append(real(entries)) or moved[-1]

        def in_view(row):
            return rows.viewport().rect().contains(rows.visualItemRect(rows.item(row)))

        def arrives():
            dictate()
            self.state.dictated()
        for at in (0, 9, 20):
            for height, count in ((least, LEAST_ROWS), (full, VISIBLE_ROWS)) * 2:
                for steps in ((arrives, lambda: self.scroll.resize(self.scroll.width(), height)),
                              (lambda: self.scroll.resize(self.scroll.width(), height), arrives)):
                    self.fit(full if height == least else least)
                    rows.setCurrentRow(at)
                    rows.scrollToItem(rows.item(at))
                    wav = panel._shown_wav
                    moved.clear()
                    for step in steps:
                        step()
                    self.fit(height)
                    with self.subTest(at=at, height=height, dictation_first=steps[0] is arrives):
                        self.assertIsNotNone(moved[0], 'control: the short way')
                        self.assert_whole_rows(count)
                        self.assertEqual((rows.currentRow(), panel._shown_wav), (at + 1, wav))
                        self.assertTrue(in_view(at + 1))
                        self.assertEqual([rows.item(n).text() for n in range(rows.count())],
                                         [spec[2] for spec in panel._row_specs])
                        self.assertEqual(rows.count(), len(self.state.entries))
                        self.assertEqual(self.scroll.verticalScrollBar().maximum(), 0)

    def test_the_smallest_page_keeps_each_box_at_its_minimum(self):
        self.fit(100)
        panel = self.page.panel
        self.assertEqual(panel.committed.height(), panel.committed.minimumHeight())
        self.assertEqual(panel.edit.height(), panel.edit.minimumHeight())

    def test_the_popup_boxes_are_equal(self):
        self.popup.show()
        for _ in range(5):
            APP.processEvents()
        panel = self.popup.panel
        self.assertLessEqual(abs(panel.committed.height() - panel.edit.height()), 1)


class DiffHighlight(Case):
    """#106: the top box (`committed`) always holds the text that was recognised; it marks what
    the correction (`edit`, bottom) removed from it, in red, and the correction marks what it
    added, in green; both live. Whether the entry was submitted does not matter."""

    def setUp(self):
        super().setUp()
        self.panel.show()
        self.state.reload()
        APP.processEvents()
        self.wav = self.state.entries[0][0]

    def recognise(self, text, wav=None):
        """Make `text` what was recognised for a row (the first by default) and show that row
        again, so that both boxes start from it."""
        wav = wav or self.wav
        index = next(i for i, (key, _) in enumerate(self.state.entries) if key == wav)
        self.state.entries[index] = (wav, text)
        other = self.panel._row_of_entry(1 if index == 0 else 0)
        self.panel.list.setCurrentRow(other)
        self.panel.list.setCurrentRow(self.panel._row_of_entry(index))

    def spans(self, box):
        return [box.toPlainText()[start:end] for start, end in box.diff_ranges()]

    def type_and_settle(self, text):
        self.panel.edit.setPlainText(text)
        self.panel.update_diff()

    def test_a_replace_marks_both_boxes(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        self.assertEqual(self.spans(self.panel.committed), ['氣'])
        self.assertEqual(self.spans(self.panel.edit), ['器'])

    def test_the_boxes_get_the_deleted_and_the_inserted_colour(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        self.assertEqual(self.panel.committed.diff_colour().name().upper(),
                         theme.DIFF_DELETED_BACKGROUND)
        self.assertEqual(self.panel.edit.diff_colour().name().upper(),
                         theme.DIFF_INSERTED_BACKGROUND)

    def test_an_insertion_marks_only_the_correction(self):
        self.recognise('今天很好')
        self.type_and_settle('今天天氣很好')
        self.assertEqual(self.panel.committed.diff_ranges(), [])
        self.assertEqual(self.spans(self.panel.edit), ['天氣'])

    def test_a_deletion_marks_only_the_result(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天很好')
        self.assertEqual(self.spans(self.panel.committed), ['天氣'])
        self.assertEqual(self.panel.edit.diff_ranges(), [])

    def test_an_english_word_is_marked_whole(self):
        self.recognise('use whisper here')
        self.type_and_settle('use whispers here')
        self.assertEqual(self.spans(self.panel.committed), ['whisper'])
        self.assertEqual(self.spans(self.panel.edit), ['whispers'])

    def test_typing_updates_the_marks_after_the_debounce(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        stale = self.panel.edit.diff_ranges()
        self.panel.edit.setPlainText('今天天氣很好嗎')
        self.assertTrue(self.panel.diff_pending(), 'a short single-shot timer is waiting')
        self.assertEqual(self.panel.edit.diff_ranges(), stale, 'nothing moves before it fires')
        self.panel.update_diff()
        self.assertFalse(self.panel.diff_pending())
        self.assertEqual(self.panel.committed.diff_ranges(), [])
        self.assertEqual(self.spans(self.panel.edit), ['嗎'])

    def test_the_debounce_is_a_single_shot_on_the_token_scale(self):
        timer = self.panel._diff_timer
        self.assertTrue(timer.isSingleShot())
        self.assertEqual(timer.interval(), theme.DIFF_DEBOUNCE_MS)
        self.assertEqual(theme.DIFF_DEBOUNCE_MS, theme.DURATION_FAST_MS)

    def test_identical_texts_mark_nothing(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        self.type_and_settle('今天天氣很好')
        self.assertEqual(self.panel.committed.diff_ranges(), [])
        self.assertEqual(self.panel.edit.diff_ranges(), [])

    def test_an_untouched_entry_shows_the_recognition_on_top_and_marks_nothing(self):
        for row in range(self.panel.list.count()):
            self.panel.list.setCurrentRow(row)
            self.assertEqual(self.panel.committed.toPlainText(),
                             self.panel.edit.toPlainText(), f'row {row}')
            self.assertEqual(self.panel.committed.diff_ranges(), [])
            self.assertEqual(self.panel.edit.diff_ranges(), [])

    def test_the_top_box_is_the_recognition_even_when_a_correction_was_submitted_before(self):
        self.recognise('今天天氣很好')
        self.state.set_label(self.wav, action='edit', committed='今天天器很好')
        self.assertEqual(self.panel.committed.toPlainText(), '今天天氣很好')
        self.assertEqual(self.panel.committed.placeholderText(), '')

    def test_an_edited_entry_that_was_not_submitted_is_marked(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        self.assertNotIn(self.wav, self.state.statuses)
        self.assertEqual(self.spans(self.panel.committed), ['氣'])
        self.assertEqual(self.spans(self.panel.edit), ['器'])

    def test_submitting_keeps_the_recognition_on_top_and_the_marks(self):
        self.recognise('今天天氣很好')
        self.type_and_settle('今天天器很好')
        self.panel.verify_button.click()
        self.assertEqual(self.state.statuses[self.wav], 'edit')
        self.assertEqual(self.panel.committed.toPlainText(), '今天天氣很好')
        self.assertEqual(self.spans(self.panel.committed), ['氣'])
        self.assertEqual(self.spans(self.panel.edit), ['器'])

    def submit_earlier(self, text):
        """A correction submitted in an earlier session for the first row, then a restart: a
        new state and panel read it from the recordings folder."""
        with open(os.path.join(self.tmp, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': self.wav, 'action': 'edit', 'corrected': text},
                               ensure_ascii=False) + '\n')
        close_and_delete(self.panel)
        self.state = cpn.CorrectionState()
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.panel.show()
        self.state.reload()
        APP.processEvents()

    def test_a_row_submitted_earlier_shows_its_correction_below_with_marks_after_a_reload(self):
        recognised = self.panel.committed.toPlainText()
        self.assertTrue(recognised)
        corrected = recognised.replace('測試', '側試')
        self.submit_earlier(corrected)
        self.assertEqual(self.panel.list.currentRow(), self.panel._row_of_entry(0))
        self.assertEqual(self.panel.committed.toPlainText(), recognised)
        self.assertEqual(self.panel.edit.toPlainText(), corrected)
        self.assertEqual(self.spans(self.panel.committed), ['測'])
        self.assertEqual(self.spans(self.panel.edit), ['側'])
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')

    def test_a_draft_still_wins_over_the_submitted_correction(self):
        recognised = self.panel.committed.toPlainText()
        self.submit_earlier(recognised.replace('測試', '側試'))
        self.panel.edit.setPlainText('half a new correction')
        self.panel.list.setCurrentRow(1)
        self.assertNotEqual(self.panel.edit.toPlainText(), 'half a new correction')
        self.panel.list.setCurrentRow(0)
        self.assertEqual(self.panel.edit.toPlainText(), 'half a new correction')
        self.assertEqual(self.panel.committed.toPlainText(), recognised)

    def test_leaving_a_submitted_row_untouched_leaves_no_draft(self):
        recognised = self.panel.committed.toPlainText()
        self.submit_earlier(recognised.replace('測試', '側試'))
        self.panel.list.setCurrentRow(1)
        self.panel.list.setCurrentRow(0)
        self.assertNotIn(self.wav, self.state.drafts)

    def test_going_back_to_the_recognition_on_a_submitted_row_is_a_new_unsent_edit(self):
        recognised = self.panel.committed.toPlainText()
        self.submit_earlier(recognised.replace('測試', '側試'))
        self.panel.edit.setPlainText(recognised)
        self.panel.list.setCurrentRow(1)
        self.panel.list.setCurrentRow(0)
        self.assertEqual(self.panel.edit.toPlainText(), recognised)
        self.assertEqual(self.panel.edit.diff_ranges(), [])

    def test_an_empty_recognition_marks_the_whole_correction(self):
        self.recognise('')
        self.type_and_settle('something typed')
        self.assertEqual(self.panel.committed.diff_ranges(), [])
        self.assertEqual(self.spans(self.panel.edit), ['something typed'])

    def test_selecting_a_row_marks_at_once(self):
        self.panel.list.setCurrentRow(1)
        shown = self.panel.edit.toPlainText()
        self.panel.edit.setPlainText(shown.replace('測', '側'))      # a draft of row 1
        self.panel.update_diff()
        self.panel.list.setCurrentRow(0)
        self.assertEqual(self.panel.edit.diff_ranges(), [])
        self.panel.list.setCurrentRow(1)
        self.assertFalse(self.panel.diff_pending(), 'no wait for a row change')
        self.assertEqual(self.spans(self.panel.committed), ['測'])
        self.assertEqual(self.spans(self.panel.edit), ['側'])

    def test_marking_leaves_the_text_and_the_undo_stack_alone(self):
        self.recognise('今天天氣很好')
        self.panel.edit.setPlainText('今天天器很好')
        document = self.panel.edit.document()
        before = (self.panel.edit.toPlainText(), self.panel.committed.toPlainText(),
                  document.availableUndoSteps(), document.revision(),
                  self.panel.edit.textCursor().position())
        self.panel.update_diff()
        after = (self.panel.edit.toPlainText(), self.panel.committed.toPlainText(),
                 document.availableUndoSteps(), document.revision(),
                 self.panel.edit.textCursor().position())
        self.assertEqual(before, after)
        self.assertTrue(self.panel.edit.diff_ranges())

    def test_the_popup_and_the_main_window_page_have_it_too(self):
        self.popup.open_popup()
        shown = self.popup.panel.edit.toPlainText()
        self.assertEqual(self.popup.panel.committed.toPlainText(), shown)
        self.popup.panel.edit.setPlainText(shown.replace('測', '側'))
        self.popup.panel.update_diff()
        self.assertTrue(self.popup.panel.committed.diff_ranges())
        self.assertTrue(self.popup.panel.edit.diff_ranges())
        page = CorrectionPage(self.state)
        self.addCleanup(close_and_delete, page)
        self.assertTrue(hasattr(page.panel.edit, 'diff_ranges'))
        self.assertTrue(hasattr(page.panel.committed, 'diff_ranges'))


if __name__ == '__main__':
    unittest.main()
