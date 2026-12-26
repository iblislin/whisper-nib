# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #71: the floating label is set in a subset of the Iansui-derived Light font while
`misc.playful_status_text` (#70) is on.

- the subset (assets/fonts/WhisperNibLabel-Light.ttf, built by tools/subset_label_font.py): its
  cmap holds every character of every string the label can show, in both languages, and the
  checker really fails when a character is missing; its names (own family, the upstream notices
  kept) and the OFL.txt that ships with it;
- the label: playful on -> the subset at normal weight, off -> exactly the old look (system font,
  bold), switching live, falling back to the plain font when the file cannot be loaded, and the
  same height in both modes;
- shipping: the PyInstaller spec, THIRD_PARTY_NOTICES' hand entries and LICENSING.md name it.

fontTools is a dev dependency (the `test` group of pyproject.toml); the cmap tests skip, saying so,
only when it is not installed.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_label_font.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import back_to_source, use_language  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402

from PySide6.QtGui import QFontInfo, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui import rec_indicator, status_phrases  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

try:
    from fontTools import subset as font_subset
    from fontTools.ttLib import TTFont
except ImportError:       # the only case the cmap tests skip in: stated in their skip reason
    TTFont = None
SKIP_REASON = 'fontTools is not installed (poetry install --only main,linux,test brings it)'

FONT = os.path.join(REPO, 'assets', 'fonts', 'WhisperNibLabel-Light.ttf')
OFL = os.path.join(REPO, 'assets', 'fonts', 'OFL.txt')

# Every fixed text a notice flashes in the label (main.py's ENGINE_LOADING, correction_paste.py),
# written out here on purpose: the tool reads them from the catalogues, this list from the code
# as read today, so one cannot be wrong without the other disagreeing.
NOTICE_SOURCES = (
    ('main', 'The model is loading; please wait.'),
    ('correction_paste', 'replaced {count} chars'),
    ('correction_paste', 'deleted {count} chars but the paste failed; the corrected text '
                         'is on the clipboard, press Ctrl+V'),
    ('correction_paste', 'deleted {count} chars but the paste failed; something else is on the '
                         'clipboard, the corrected text is in the correction window'),
    ('correction_paste', 'replace was not attempted'),
    ('correction_paste', 'nothing was pasted (the paste keystroke failed)'),
    ('correction_paste', 'plain paste (reason: {reason})'),
    # the short sentences during a take (#434)
    ('correction_paste', 'the paste failed; the corrected text is in the correction window'),
    ('correction_paste', 'not replaced; delete the old text by hand'),
    ('correction_paste', 'check the text; the corrected one is on the clipboard'),
    ('correction_paste', 'stopped while deleting; check the text, then press Ctrl+V'),
    ('correction_paste', 'the paste failed; press Ctrl+V'),
    ('correction_paste', 'the paste failed; the text is in the correction window'),
    ('correction_paste', 'only a part was typed; delete it, then press Ctrl+V'),
    ('correction_paste', 'not replaced, only pasted'),
)


def setUpModule():  # noqa: N802
    from label_scale_support import reference_label_size
    reference_label_size()


def label_strings():
    """Every string the label can show, in both languages, asked of the program itself: the
    status texts through `translate` under each installed language, the phrase lists, the
    notices."""
    strings = set(status_phrases.ZH_TW) | set(status_phrases.EN)
    for language in ('zh_TW', 'en'):
        use_language(language)
        try:
            for status, (text, *_rest) in rec_indicator.STYLES.items():
                strings.add(rec_indicator.translate('rec_indicator', text))
            for context, source in NOTICE_SOURCES:
                strings.add(rec_indicator.translate(context, source))
        finally:
            back_to_source()
    return strings


def missing_characters(font_path, strings):
    """The characters of `strings` the font at `font_path` has no glyph for."""
    cmap = TTFont(font_path, lazy=True).getBestCmap()
    return sorted({c for text in strings for c in text if c.isprintable() and ord(c) not in cmap})


def tool():
    spec = importlib.util.spec_from_file_location(
        'subset_label_font', os.path.join(REPO, 'tools', 'subset_label_font.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipIf(TTFont is None, SKIP_REASON)
class SubsetCoversTheLabel(unittest.TestCase):
    def test_the_control_strings_were_collected(self):
        # a zero in the checks below is only worth something when the strings were really read
        strings = label_strings()
        joined = ''.join(strings)
        self.assertGreater(len(strings), 60)
        for expected in ('REC', '轉寫中', '錯誤', '筆走龍蛇中', 'Wordsmithing', 'Transcribing'):
            self.assertIn(expected, joined)

    def test_the_font_has_a_glyph_for_every_character_of_every_label_string(self):
        self.assertEqual(missing_characters(FONT, label_strings()), [])

    def test_the_tools_character_list_is_at_least_those_strings_and_all_in_the_font(self):
        wanted = set(tool().label_characters())
        self.assertTrue(set(''.join(label_strings())) - {'\n'} <= wanted)
        self.assertEqual(missing_characters(FONT, [''.join(sorted(wanted))]), [])

    def test_digits_ascii_letters_and_the_marks_are_in_it(self):
        text = '0123456789 ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz · % :'
        self.assertEqual(missing_characters(FONT, [text]), [])

    def test_the_checker_fails_when_one_character_is_dropped(self):
        # mutation: cut 研 out of a copy of the subset; the checker must name exactly that
        with tempfile.TemporaryDirectory() as directory:
            cut = os.path.join(directory, 'cut.ttf')
            font = TTFont(FONT)
            options = font_subset.Options()
            options.name_IDs = ['*']
            subsetter = font_subset.Subsetter(options)
            subsetter.populate(unicodes=[c for c in font.getBestCmap() if c != ord('研')])
            subsetter.subset(font)
            font.save(cut)
            self.assertEqual(missing_characters(cut, label_strings()), ['研'])

    def test_the_shipped_font_is_the_whole_font_not_a_cut_down_one(self):
        # #89 (maintainer 2026-12-12): every character a transcript can hold, rare ones included
        cmap = TTFont(FONT, lazy=True).getBestCmap()
        self.assertGreater(len(cmap), 12000)
        self.assertGreater(os.path.getsize(FONT), 10 * 1024 * 1024)
        for rare in '龘鱻犇矗麤驫鑫森爨':
            self.assertIn(ord(rare), cmap, rare)

    def test_the_names(self):
        names = {(r.nameID): r.toUnicode() for r in TTFont(FONT)['name'].names if r.platformID == 3}
        self.assertEqual(names[1], 'WhisperNib Label')
        self.assertEqual(names[16], 'WhisperNib Label')
        self.assertIn('WhisperNib Label', names[4])
        self.assertEqual(names[6], 'WhisperNibLabel-Light')
        self.assertNotIn('Iansui', names[1] + names[4] + names[6] + names[16])
        # the notices the OFL asks to keep: the upstream copyright, the modification note, the licence
        self.assertTrue(names[0].startswith('Copyright 2025 The Iansui Project Authors'))
        self.assertIn('Modified Version of Iansui', names[10])
        self.assertIn('Renamed WhisperNib Label for the WhisperNib floating label', names[10])
        self.assertIn('every glyph is kept', names[10])
        self.assertNotIn('Subset for', names[10])
        self.assertIn('SIL Open Font License, Version 1.1', names[13])
        self.assertIn('OFL', names[14])
        self.assertNotIn(19, names)

    def test_no_internal_address_is_in_the_font(self):
        blob = open(FONT, 'rb').read()
        self.assertIn('ButTaiwan'.encode('utf-16-be'), blob)      # control: the name table is there
        for forbidden in ('git-host', 'internal.example'):
            self.assertNotIn(forbidden.encode(), blob)
            self.assertNotIn(forbidden.encode('utf-16-be'), blob)


@unittest.skipIf(TTFont is None, SKIP_REASON)
class TheToolsModes(unittest.TestCase):
    """The tool builds the shipped (whole) font by default and the cut-down one with `subset`;
    checked on a tiny synthetic font, so the 15 MB source is not needed."""

    def setUp(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        characters = 'A研龘'                  # the label can show the first two; 龘 only a transcript
        names = ['.notdef'] + [f'uni{ord(c):04X}' for c in characters]
        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder(names)
        builder.setupCharacterMap({ord(c): f'uni{ord(c):04X}' for c in characters})
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        pen.lineTo((0, 500))
        pen.lineTo((500, 500))
        pen.closePath()
        glyph = pen.glyph()
        builder.setupGlyf({name: glyph for name in names})
        builder.setupHorizontalMetrics({name: (600, 0) for name in names})
        builder.setupHorizontalHeader(ascent=800, descent=-200)
        builder.setupNameTable({'familyName': 'Iansui DTTO Light', 'styleName': 'Regular',
                                'copyright': 'Copyright 2025 The Iansui Project Authors',
                                'description': 'Modified Version of Iansui 1.012'})
        builder.setupOS2(usWeightClass=300)
        builder.setupPost()
        self.source = os.path.join(self.directory.name, 'source.ttf')
        builder.save(self.source)

    def build(self, **options):
        out = os.path.join(self.directory.name, 'out.ttf')
        tool().build(self.source, out, **options)
        return TTFont(out)

    def test_by_default_every_glyph_is_kept_and_the_font_is_renamed(self):
        font = self.build()
        self.assertEqual(sorted(font.getBestCmap()), sorted(ord(c) for c in 'A研龘'))
        names = {r.nameID: r.toUnicode() for r in font['name'].names if r.platformID == 3}
        self.assertEqual((names[1], names[6]), ('WhisperNib Label', 'WhisperNibLabel-Light'))
        self.assertIn('every glyph is kept', names[10])
        self.assertTrue(names[0].startswith('Copyright 2025 The Iansui Project Authors'))

    def test_subset_keeps_only_the_characters_the_label_can_show(self):
        font = self.build(subset=True)
        self.assertEqual(sorted(font.getBestCmap()), sorted(ord(c) for c in 'A研'))
        names = {r.nameID: r.toUnicode() for r in font['name'].names if r.platformID == 3}
        self.assertIn('Subset for the WhisperNib floating label', names[10])
        self.assertNotIn('every glyph is kept', names[10])

    def test_the_command_line_default_is_the_whole_font(self):
        out = os.path.join(self.directory.name, 'cli.ttf')
        self.assertEqual(tool().main([self.source, '--out', out]), 0)
        self.assertIn(ord('龘'), TTFont(out).getBestCmap())
        self.assertEqual(tool().main([self.source, '--out', out, '--subset']), 0)
        self.assertNotIn(ord('龘'), TTFont(out).getBestCmap())


ELLIPSIS_CHARACTERS = '…⋯‥︙⋮'      # horizontal and vertical ellipses, two-dot leader, mid-line ellipsis


def has_ellipsis(text):
    return any(c in text for c in ELLIPSIS_CHARACTERS) or '..' in text


class NoEllipsis(unittest.TestCase):
    """User decision 2026-12-08: the floating label shows no ellipsis of any kind, in either
    language; the Chinese phrases end in 「中」, the English ones are plain words."""

    def test_the_detector_sees_every_kind(self):
        # control: a guard that cannot fail proves nothing
        for text in ('Inking…', 'Inking...', 'Inking..', '載入中⋯', '載入中‥', '載入中︙'):
            self.assertTrue(has_ellipsis(text), text)
        for text in ('Inking', '研墨中', 'plain paste (reason: x.y)', 'v1.5'):
            self.assertFalse(has_ellipsis(text), text)

    def test_no_label_string_has_one(self):
        strings = label_strings()
        self.assertGreater(len(strings), 60)
        self.assertEqual(sorted(s for s in strings if has_ellipsis(s)), [])

    def test_no_phrase_has_one(self):
        for phrase in status_phrases.ZH_TW + status_phrases.EN:
            self.assertFalse(has_ellipsis(phrase), phrase)

    def test_neither_does_the_catalogue_text_the_tool_reads(self):
        strings = tool().label_strings()
        self.assertGreater(len(strings), 60)
        self.assertEqual(sorted(s for s in strings if has_ellipsis(s)), [])

    def test_the_tool_does_not_ask_for_the_character(self):
        characters = ''.join(tool().label_characters())
        for c in ELLIPSIS_CHARACTERS:
            self.assertNotIn(c, characters)

    def test_the_label_never_paints_one(self):
        use_language('en')
        self.addCleanup(back_to_source)
        for phrase in status_phrases.EN:
            badge = RecIndicator(playful_source=lambda: True, phrase_chooser=lambda items, p=phrase: p)
            self.addCleanup(badge.deleteLater)
            badge.updateStatus('transcribing')
            self.assertFalse(has_ellipsis(badge.text()), badge.text())
            badge.hide()

    def test_the_other_texts_the_label_flashes_have_none_in_their_source(self):
        # the diagnostics last_paste.py puts in a notice are free text, written in code
        for name in ('last_paste.py', 'correction_paste.py', os.path.join('ui', 'status_phrases.py')):
            with open(os.path.join(REPO, 'src', 'whisperwriter', name), encoding='utf-8') as f:
                source = f.read()
            self.assertGreater(len(source), 500, name)
            for line in source.splitlines():
                if line.lstrip().startswith(('#', '"""')):
                    continue
                self.assertFalse(any(c in line for c in ELLIPSIS_CHARACTERS), (name, line))


class Licence(unittest.TestCase):
    def read(self, path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            return f.read()

    def test_the_ofl_text_carries_the_upstream_notice_and_one_line_for_the_renaming(self):
        text = self.read(OFL)
        self.assertTrue(text.startswith('Copyright 2025 The Iansui Project Authors'))
        self.assertIn('Modifications Copyright 2026 DTTO, CMUH.', text)
        self.assertIn('Renamed for the WhisperNib floating label and transcript box, 2026', text)
        self.assertNotIn('Subset for', text)
        self.assertIn('SIL OPEN FONT LICENSE Version 1.1', text)
        for forbidden in ('git-host', 'internal.example'):
            self.assertNotIn(forbidden, text)

    def test_the_licence_is_named_where_the_font_is_shipped(self):
        spec = self.read(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'))
        self.assertIn("os.path.join(ASSETS, 'fonts', 'WhisperNibLabel-Light.ttf')", spec)
        self.assertIn("os.path.join(ASSETS, 'fonts', 'OFL.txt')", spec)
        licensing = self.read(os.path.join(REPO, 'LICENSING.md'))
        # one row in the zh-TW table and one in the English one
        self.assertEqual(licensing.count('(assets/fonts/OFL.txt)'), 2)
        self.assertEqual(licensing.count('SIL OFL 1.1'), 2)
        import notices
        entries = notices.hand_entries(None, '', None, REPO)
        entry = next(e for e in entries if e.name.startswith('WhisperNib Label font'))
        self.assertIn('OFL-1.1', entry.licence)
        self.assertIn('SIL OPEN FONT LICENSE', entry.texts[0][1])
        self.assertEqual(notices.hand_problems([entry]), [])


class TheLabel(unittest.TestCase):
    def setUp(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        self.playful = True
        self.badge = RecIndicator(playful_source=lambda: self.playful,
                                  phrase_chooser=lambda items: items[0])
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def family(self):
        return QFontInfo(self.badge.font()).family()

    def test_the_bundled_font_loads(self):
        self.assertEqual(rec_indicator.label_font_family(), 'WhisperNib Label')
        self.assertTrue(os.path.isfile(rec_indicator.label_font_path()))

    def test_on_every_status_is_set_in_the_subset_at_normal_weight(self):
        for status in ('recording', 'transcribing', 'error'):
            self.badge.updateStatus(status)
            self.assertEqual(self.family(), 'WhisperNib Label', status)
            self.assertFalse(self.badge.font().bold(), status)
        self.badge.updateStatus('idle')
        self.badge.show_notice('x', rec_indicator.RED)
        self.assertEqual(self.family(), 'WhisperNib Label')

    def test_off_it_is_exactly_the_old_look(self):
        self.playful = False
        old = rec_indicator.plain_label_font()
        old_reference = QApplication.font()
        old_reference.setPointSize(rec_indicator.BASE_FONT_PT * rec_indicator.FONT_SCALE)
        old_reference.setBold(True)
        for status in ('recording', 'transcribing', 'error'):
            self.badge.updateStatus(status)
            self.assertEqual(self.badge.font(), old, status)
            self.assertEqual(self.family(), QFontInfo(old_reference).family(), status)
            self.assertNotEqual(self.family(), 'WhisperNib Label', status)
            self.assertTrue(self.badge.font().bold(), status)
            self.assertEqual(self.badge.font().pointSize(),
                             rec_indicator.BASE_FONT_PT * rec_indicator.FONT_SCALE, status)
        self.assertEqual(self.badge.text(), '錯誤')
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.text(), '轉寫中')       # the fixed word, not a phrase

    def test_the_size_is_the_same_in_both_modes(self):
        self.badge.updateStatus('recording')
        on = (self.badge.font().pointSize(), self.badge._em())
        self.playful = False
        self.badge.updateStatus('recording')
        self.assertEqual((self.badge.font().pointSize(), self.badge._em()), on)

    def test_the_setting_switches_live_in_both_directions(self):
        self.badge.updateStatus('recording')
        self.assertEqual(self.family(), 'WhisperNib Label')
        self.playful = False
        self.badge.updateStatus('transcribing')
        self.assertNotEqual(self.family(), 'WhisperNib Label')
        self.assertTrue(self.badge.font().bold())
        self.badge.updateStatus('recording')
        self.playful = True
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.family(), 'WhisperNib Label')
        self.assertFalse(self.badge.font().bold())

    def test_the_height_is_the_same_in_both_modes_for_every_state(self):
        heights = {}
        for playful in (True, False):
            self.playful = playful
            for status in ('recording', 'transcribing', 'error'):
                self.badge.updateStatus(status)
                heights[(playful, status)] = self.badge.sizeHint().height()
                self.assertEqual(self.badge.height(), heights[(playful, status)])
            self.badge.updateStatus('idle')
            self.badge.show_notice('plain paste', rec_indicator.RED, icon='copy')
            heights[(playful, 'notice')] = self.badge.sizeHint().height()
        for state in ('recording', 'transcribing', 'error', 'notice'):
            self.assertEqual(heights[(True, state)], heights[(False, state)], state)
        # control: the two fonts really differ in line height, so equal heights are not vacuous
        plain = QFontMetrics(rec_indicator.plain_label_font()).height()
        playful_height = QFontMetrics(rec_indicator.playful_label_font()).height()
        self.assertNotEqual(plain, playful_height)

    def test_the_height_is_the_same_in_both_modes_under_the_application_theme(self):
        # #50: the plain label font is the application font, which the theme sets to Lato with
        # the CJK fallbacks. Lato's line is shorter than the logo (43 px in plain mode at the
        # base size), so the logo, not the line, set the height of the plain label and the
        # playful one was a pixel shorter. The test above ran on whatever font the process had,
        # so it passed or failed with the order of the modules (after test_keycap_fit, which
        # applies the theme at import, it failed): this one applies the theme itself.
        from whisperwriter.ui import theme
        font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

        def restore():
            theme.remove_theme_helpers(APP)
            set_style_sheet(APP, sheet)
            APP.setPalette(palette)
            APP.setFont(font)

        self.addCleanup(restore)
        apply_theme_fresh(APP)
        self.assertIn('FQT Latin', APP.font().families())       # control: the theme is on
        heights = {}
        for playful in (True, False):
            self.playful = playful
            badge = RecIndicator(playful_source=lambda: self.playful,
                                 phrase_chooser=lambda items: items[0])
            self.addCleanup(badge.deleteLater)
            for status in ('recording', 'transcribing', 'error'):
                badge.updateStatus(status)
                heights[(playful, status)] = badge.sizeHint().height()
            badge.updateStatus('idle')
            badge.show_notice('plain paste', rec_indicator.RED, icon='copy')
            heights[(playful, 'notice')] = badge.sizeHint().height()
        for state in ('recording', 'transcribing', 'error', 'notice'):
            self.assertEqual(heights[(True, state)], heights[(False, state)], state)

    def test_a_phrase_is_set_in_the_subset_and_fits_the_label(self):
        self.badge.updateStatus('transcribing')
        self.assertIn(self.badge.text(), status_phrases.ZH_TW)
        metrics = QFontMetrics(self.badge.font())
        self.assertGreater(metrics.horizontalAdvance(self.badge.text()), 0)
        self.assertEqual(self.badge.sizeHint().width(), self.badge.width())

    def test_the_default_source_is_the_setting(self):
        with mock.patch('whisperwriter.utils.ConfigManager.get_config_value', return_value=True):
            badge = RecIndicator()
            self.addCleanup(badge.deleteLater)
            badge.updateStatus('recording')
            self.assertEqual(QFontInfo(badge.font()).family(), 'WhisperNib Label')
        with mock.patch('whisperwriter.utils.ConfigManager.get_config_value', return_value=False):
            badge.updateStatus('recording')
            self.assertNotEqual(QFontInfo(badge.font()).family(), 'WhisperNib Label')
            self.assertTrue(badge.font().bold())
        badge.hide()


class FailureFallback(unittest.TestCase):
    def setUp(self):
        self.saved = dict(rec_indicator._label_font_state)
        self.addCleanup(rec_indicator._label_font_state.update, self.saved)
        rec_indicator._label_font_state.update(tried=False, family=None)

    def test_a_missing_file_falls_back_to_the_plain_font_with_one_log_line(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, 'absent.ttf')
            with mock.patch.object(rec_indicator, 'label_font_path', return_value=missing), \
                    self.assertLogs('rec_indicator', 'WARNING') as logs:
                badge = RecIndicator(playful_source=lambda: True)
                self.addCleanup(badge.deleteLater)
                for status in ('recording', 'transcribing', 'error', 'recording'):
                    badge.updateStatus(status)
                    self.assertEqual(badge.font(), rec_indicator.plain_label_font(), status)
                    self.assertTrue(badge.font().bold(), status)
                badge.hide()
        self.assertEqual(len(logs.records), 1)
        self.assertIn(missing, logs.output[0])

    def test_a_file_that_is_not_a_font_falls_back_too(self):
        with tempfile.TemporaryDirectory() as directory:
            junk = os.path.join(directory, 'junk.ttf')
            with open(junk, 'wb') as f:
                f.write(b'not a font')
            with mock.patch.object(rec_indicator, 'label_font_path', return_value=junk), \
                    self.assertLogs('rec_indicator', 'WARNING'):
                self.assertIsNone(rec_indicator.label_font_family())
                self.assertEqual(rec_indicator.playful_label_font(), rec_indicator.plain_label_font())


if __name__ == '__main__':
    unittest.main()
