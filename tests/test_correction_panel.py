# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 5: the correction view is one widget (ui.correction_panel.CorrectionPanel) that sits
both in the floating popup and in the main window, over ONE shared state (history, labels,
drafts): what one view shows, the other shows at once.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_correction_panel
"""
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui import correction_popup as cp  # noqa: E402
from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from test_correction_popup import (  # noqa: E402
    WAV_NAMES, FakeStream, make_recordings, read_jsonl, write_wav,
)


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
        self.popup.close()
        self.panel.close()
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
        self.addCleanup(popup.close)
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


class SharedLabels(Case):
    def test_a_label_set_in_one_view_shows_in_the_other(self):
        self.open_both()
        wav = self.state.entries[0][0]
        self.popup.edit.setPlainText('corrected text')
        self.popup.verify_button.click()
        icon_panel = self.panel.list.item(0).data(Qt.UserRole)
        icon_popup = self.popup.list.item(0).data(Qt.UserRole)
        self.assertEqual((icon_panel, icon_popup), ('edit', 'edit'))
        self.assertEqual(self.panel.committed.toPlainText(), 'corrected text')
        rows = read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))
        self.assertEqual([r['wav'] for r in rows], [wav])

    def test_a_label_set_in_the_embedded_view_shows_in_the_popup(self):
        self.open_both()
        self.panel.edit.setPlainText('fixed in the main window')
        self.panel.verify_button.click()
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'edit')
        self.assertEqual(self.popup.committed.toPlainText(), 'fixed in the main window')

    def test_enter_in_the_embedded_view_labels_and_does_not_paste(self):
        self.open_both()
        self.panel.edit.setPlainText('typed in the main window')
        self.panel.submit()
        QTest.qWait(cp.PASTE_DELAY_MS + 100)
        self.assertEqual(self.pasted, [])
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')
        self.assertEqual(read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))[0]['corrected'],
                         'typed in the main window')

    def test_enter_in_the_popup_still_pastes(self):
        self.open_both()
        self.popup.edit.setPlainText('typed in the popup')
        self.popup.submit()
        QTest.qWait(cp.PASTE_DELAY_MS + 150)
        self.assertEqual(self.pasted, [('typed in the popup', '0xACTIVE')])
        self.assertEqual(self.panel.list.item(0).data(Qt.UserRole), 'edit')

    def test_a_weak_enter_never_downgrades_a_strong_label_in_either_view(self):
        self.open_both()
        self.panel.edit.setPlainText('strong')
        self.panel.verify_button.click()
        QTest.qWait(cpn.SUBMIT_DEBOUNCE_S * 1000 + 50)
        self.popup.edit.setPlainText(self.state.entries[0][1].rstrip())    # back to the transcript
        self.popup.submit()
        self.assertEqual(self.state.statuses[self.state.entries[0][0]], 'edit')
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
from whisperwriter.ui import theme
theme.apply_theme(app)
if sys.argv[2] == 'platform-list-font':
    app.setFont(QFont(app.font().family(), 9), 'QAbstractItemView')
from whisperwriter.ui import correction_panel as cpn, correction_popup as cp
from whisperwriter.audio_player import AudioPlayer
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


if __name__ == '__main__':
    unittest.main()
