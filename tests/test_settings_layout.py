# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 items 7 and 8: the Post processing tab's sections and order (`section` metadata rendered
as `ui dividing header`s) and the recording mode as a button group with a live description.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_layout.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import config_models  # noqa: E402
from whispernib import i18n  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from whispernib.ui.widgets.field_row import FieldRow  # noqa: E402
from whispernib.ui.widgets.buttons import ButtonGroup  # noqa: E402
from fomantic_qt.header import Header as FomanticHeader  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402
from whispernib.ui.widgets.toggle import Toggle  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed, width_of  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402

WIN = ENVIRONMENTS['win32']
LINUX = ENVIRONMENTS['linux (all tools)']


def tab_order(window, category):
    """The tab's layout, top to bottom: ('header', title) and ('field', dotted path)."""
    index = window.tab_categories.index(category)
    layout = window.tabs.widget(index).widget().layout()
    # (#254: a setting with `beside` stands in another's field and is no row of its own)
    fields = {s.field: path for path, s in window.settings.items() if s.anchor is None}
    links = {link.field: path for path, link in window.links.items()}
    out = []
    for i in range(layout.count()):
        widget = layout.itemAt(i).widget()
        if isinstance(widget, DividingHeader):
            out.append(('header', widget.text()))
        elif widget in fields:
            out.append(('field', fields[widget]))
        elif widget in links:
            out.append(('link', links[widget]))
        elif isinstance(widget, FieldRow):     # 0.2.1 #35: fields side by side, in order
            out.extend(('field', fields[field]) for field in widget.fields)
    return out


class PostProcessingOrder(unittest.TestCase):
    """rc.5 item 7: input method, then the 'Text adjustments' section (the toggles, then the
    replacements), then the 'OpenCC conversion' section."""

    def check(self, window, texts):
        adjustments, opencc = texts
        order = tab_order(window, 'post_processing')
        pp = 'post_processing.'
        kinds = [(kind, name.replace(pp, '')) for kind, name in order]
        # input_method is the first setting of the tab, before any header
        self.assertEqual(kinds[0], ('field', 'input_method'))
        self.assertLess(kinds.index(('field', 'input_method')), kinds.index(('header', adjustments)))
        # every on/off setting of the tab sits in the "Text adjustments" section, replacements
        # after them, then the OpenCC header, then opencc_keep and opencc_config in that order
        toggles = [p.replace(pp, '') for p, s in window.settings.items()
                   if p.startswith(pp) and isinstance(s.widget, Toggle)
                   and p != 'post_processing.exact_replace']        # on the Correction tab (#85)
        self.assertEqual(len(toggles), 8)     # control: remove_trailing_period ... remove_capitalization, fullwidth_comma, numerals_to_digits
        first, last = kinds.index(('header', adjustments)), kinds.index(('header', opencc))
        between = kinds[first + 1:last]
        self.assertEqual(sorted(between[:-1]), sorted(('field', name) for name in toggles))
        self.assertEqual(between[-1], ('link', 'replacements'))     # to the 「詞庫」 page (#224)
        self.assertEqual([name for kind, name in kinds[last:] if kind == 'field'],
                         ['opencc_keep', 'opencc_config'])
        self.assertEqual(sum(1 for kind, _ in kinds if kind == 'header'), 2)

    def test_english(self):
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            self.check(w, ('Text adjustments', 'OpenCC conversion'))

    def test_zh_tw(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            self.check(w, ('文字調整', 'OpenCC 繁簡轉換'))

    def test_the_headers_are_fomantic_dividing_headers(self):
        themed(self)
        w = env_window(self, WIN)
        headers = [h for h, _ in w.sections]
        # rc.6 items 12, 13 added 'Feedback', 'Keeping recordings', the Post processing tab has
        # two, and #53 added the four sections of the local model (Model, Run, Decoding, Advanced)
        self.assertEqual(len(headers), 9)      # #184: + 'Compatibility' (the Misc page)
        for header in headers:
            self.assertIsInstance(header, DividingHeader)
            self.assertIsInstance(header.header, FomanticHeader)      # drawn by fomantic-qt
            self.assertTrue(header.header.variant['dividing'])
            self.assertEqual(header.header.text(), header.text())

    def test_a_header_with_no_visible_setting_is_hidden(self):
        w = env_window(self, WIN)
        header, settings = next((h, members) for h, members in w.sections
                                if h.objectName().startswith('post_processing_'))
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('post_processing'))
        self.assertTrue(header.isVisible())     # control: it is visible while a setting is
        for setting in settings:
            setting.field.setVisible(False)
        w.refresh_tabs()
        self.assertFalse(header.isVisible())

    def test_post_processing_values_still_round_trip(self):
        # the order is display only: every setting keeps its path, widget and value
        w = env_window(self, WIN, **{'post_processing.opencc_config': 's2twp',
                                     'post_processing.add_trailing_space': False})
        self.assertEqual(w.settings['post_processing.opencc_config'].value(), 's2twp')
        self.assertEqual(w.settings['post_processing.add_trailing_space'].value(), False)


class SectionMechanism(unittest.TestCase):
    """`section` is generic metadata: any setting can carry it, and the settings of one section
    are shown together under one header, wherever they are declared."""

    @staticmethod
    def schema():
        def entry(name, section=None):
            meta = {'value': False, 'type': 'bool', 'title': name}
            if section:
                meta['section'] = section
            return meta
        return {'a': entry('a'), 'b': entry('b', 'S1'), 'c': entry('c'),
                'd': entry('d', 'S1'), 'e': entry('e', 'S2')}

    def test_settings_of_one_section_are_gathered_at_its_first_setting(self):
        order = [key for _sub, key, _meta in sw.ordered_settings(self.schema())]
        self.assertEqual(order, ['a', 'b', 'd', 'c', 'e'])

    def test_no_section_leaves_the_declared_order(self):
        schema = {k: {'value': False, 'type': 'bool'} for k in 'abc'}
        self.assertEqual([k for _s, k, _m in sw.ordered_settings(schema)], ['a', 'b', 'c'])

    def test_the_models_declare_sections_not_the_window(self):
        # the window knows no setting's name: the two sections come from the models' metadata
        titles = set()
        for entries in config_models.ui_schema().values():
            for meta in entries.values():
                # a category holds settings directly or in sub-categories (model_options.local)
                for one in ([meta] if 'value' in meta else meta.values()):
                    if 'section' in one:
                        titles.add(one['section'])
        self.assertEqual(titles, {config_models.TEXT_ADJUSTMENTS, config_models.OPENCC_SECTION,
                                  config_models.KEEPING_RECORDINGS, config_models.FEEDBACK,
                                  config_models.COMPATIBILITY, *config_models.LOCAL_SECTIONS})
        with open(os.path.join(REPO, 'src', 'whispernib', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            source = f.read()
        for name in ('opencc_keep', 'opencc_config', 'replacements', 'remove_trailing_period'):
            self.assertNotIn(name, source)


class RecordingMode(unittest.TestCase):
    """rc.5 item 8: a button group (four options fit one row in both languages) with the
    selected mode's description under it."""

    PATH = 'recording_options.recording_mode'
    MODES = ['continuous', 'voice_activity_detection', 'press_to_toggle', 'hold_to_record']

    def test_it_is_a_button_group_of_the_four_modes_that_fits_in_both_languages(self):
        themed(self)
        for language in ('en', 'zh_TW'):
            if language == 'zh_TW':
                use_language('zh_TW')
                self.addCleanup(back_to_source)
            for environment in (WIN, LINUX):
                w = env_window(self, environment)
                group = w.settings[self.PATH].widget
                self.assertIsInstance(group, ButtonGroup, language)
                self.assertEqual(group.options(), self.MODES)
                self.assertLessEqual(group.sizeHint().width(), w.control_width_at_minimum(), language)
                # the stored values are unchanged; only the labels are short
                self.assertEqual(w.settings[self.PATH].value(), 'continuous')

    def test_labels_in_both_languages(self):
        themed(self)
        w = env_window(self, WIN)
        group = w.settings[self.PATH].widget
        self.assertEqual([b.text() for b in group.buttons],
                         ['Continuous', 'Auto stop', 'Toggle', 'Hold'])
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = env_window(self, WIN)
        self.assertEqual([b.text() for b in w.settings[self.PATH].widget.buttons],
                         ['連續', '語音偵測', '按一下切換', '按住錄音'])

    def test_the_description_follows_the_selected_mode(self):
        w = env_window(self, WIN)
        setting = w.settings[self.PATH]
        seen = []
        for mode in self.MODES:
            setting.widget.set_value(mode)
            hint = setting.field.hint()
            self.assertEqual(hint, sw.option_help(self.PATH, setting.meta, mode))
            self.assertTrue(hint, mode)
            self.assertFalse(setting.field.hint_label.isHidden(), mode)
            seen.append(hint)
        self.assertEqual(len(set(seen)), 4)      # four different sentences

    def test_the_description_is_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = env_window(self, WIN, **{self.PATH: 'hold_to_record'})
        self.assertEqual(w.settings[self.PATH].field.hint(), '按住快捷鍵時錄音，放開就結束。')

    def test_a_click_updates_the_description_live(self):
        w = env_window(self, WIN)
        setting = w.settings[self.PATH]
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        before = setting.field.hint()
        setting.widget.buttons[2].click()
        self.assertEqual(setting.widget.value(), 'press_to_toggle')
        self.assertNotEqual(setting.field.hint(), before)
        self.assertEqual(setting.field.hint(), sw.option_help(self.PATH, setting.meta,
                                                              'press_to_toggle'))
        self.assertTrue(setting.field.hint_label.isVisible())

    def test_reset_to_saved_restores_the_description(self):
        w = env_window(self, WIN)
        setting = w.settings[self.PATH]
        setting.widget.set_value('hold_to_record')
        w.reset_settings()
        self.assertEqual(setting.widget.value(), 'continuous')
        self.assertEqual(setting.field.hint(),
                         sw.option_help(self.PATH, setting.meta, 'continuous'))

    def test_only_settings_with_option_help_have_a_description(self):
        w = env_window(self, WIN)
        with_hint = [p for p, s in w.settings.items() if s.field.hint()]
        with_option_help = [p for p, s in w.settings.items() if s.meta.get('option_help')]
        # control: recording_mode, (#247) recording_quality and (#255) the status window's style and
        # its waveform declare option_help; the style's is on its cards, not in a line under them
        self.assertEqual(sorted(with_option_help),
                         ['misc.recording_quality', 'misc.status_style', 'misc.status_waveform', self.PATH])
        self.assertEqual(sorted(with_hint + ['misc.status_style']), sorted(with_option_help))

    def test_a_too_long_row_falls_back_to_a_dropdown(self):
        # The exception is conditional: labels that do not fit one row at the minimum width make
        # four options a dropdown again (the raw stored values of this setting do not fit).
        themed(self)
        w = env_window(self, WIN)
        self.assertFalse(w.row_fits(self.MODES))
        meta = dict(w.settings[self.PATH].meta)
        meta.pop('option_labels')
        self.assertEqual(sw.widget_kind(meta, self.MODES, lambda: w.row_fits(self.MODES)), 'dropdown')
        self.assertEqual(sw.widget_kind(meta, self.MODES, lambda: True), 'button_group')
        self.assertEqual(sw.widget_kind(meta, self.MODES[:3]), 'button_group')
        self.assertEqual(sw.widget_kind(meta, self.MODES + ['more']), 'dropdown')


class FiveOptionsOnlyWhenSaidSo(unittest.TestCase):
    """#485: five fixed options are a button group only where the setting declares `five_buttons`
    and the labels fit one row. Four keep their own rule; six or more are a dropdown. The rule
    reads the metadata and the answer of the fit, so each case is a plain entry, not a window."""

    FIVE = ['top', 'bottom', 'left', 'right', 'custom']

    @staticmethod
    def entry(options, **extra):
        return dict(type='str', options=list(options), **extra)

    @staticmethod
    def never_asked():
        raise AssertionError('the labels were measured where the rule does not ask for it')

    def test_four_options_are_a_button_group_when_the_labels_fit(self):
        four = self.FIVE[:4]
        self.assertEqual(sw.widget_kind(self.entry(four), None, lambda: True), 'button_group')
        self.assertEqual(sw.widget_kind(self.entry(four), None, lambda: False), 'dropdown')

    def test_five_options_without_the_key_are_a_dropdown_and_the_labels_are_not_measured(self):
        self.assertEqual(sw.widget_kind(self.entry(self.FIVE), None, self.never_asked), 'dropdown')

    def test_five_options_with_the_key_are_a_button_group_when_the_labels_fit(self):
        meta = self.entry(self.FIVE, five_buttons=True)
        self.assertEqual(sw.widget_kind(meta, None, lambda: True), 'button_group')

    def test_five_options_with_the_key_are_a_dropdown_when_the_labels_do_not_fit(self):
        meta = self.entry(self.FIVE, five_buttons=True)
        self.assertEqual(sw.widget_kind(meta, None, lambda: False), 'dropdown')

    def test_six_options_with_the_key_are_a_dropdown_and_the_labels_are_not_measured(self):
        meta = self.entry(self.FIVE + ['more'], five_buttons=True)
        self.assertEqual(sw.widget_kind(meta, None, self.never_asked), 'dropdown')


# The two things the Model tab's segment can show (config overrides on the schema defaults).
MODES = {
    'local': {'model_options.use_api': False},
    'api': {'model_options.use_api': True},
}


class EveryPageFitsTheMinimumWidth(unittest.TestCase):
    """#56: at the window's minimum width no page of the form is wider than its viewport, in
    zh-TW and in English. A page wider than its viewport has no horizontal scroll bar (the
    pages switch it off), so its right edge is clipped. The 4-option and the button-group
    checks above measure one control against the width it gets; this one measures what the
    whole page asks for, so a row made of several widgets (a control and its action button,
    the add bar of a list editor) is caught too."""

    @staticmethod
    def widest_children(page, count=3):
        """The widest direct children of the page's body (the fields, rows and headers), widest
        first, for the failure message."""
        children = page.widget().findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
        by_path = {}
        for window_ in (page.window(),):
            by_path = {s.field: p for p, s in getattr(window_, 'settings', {}).items()}
        ranked = sorted(((c.minimumSizeHint().width(), by_path.get(c, type(c).__name__))
                         for c in children if not c.isHidden()), reverse=True)
        return ranked[:count]

    def test_every_page_fits_in_both_languages(self):
        themed(self)
        measured = 0
        for language in ('en', 'zh_TW'):
            if language == 'zh_TW':
                use_language('zh_TW')
                self.addCleanup(back_to_source)
            for name, environment in ENVIRONMENTS.items():
                # the Model tab's segment differs per mode (#54: the local one has a model list
                # that must fit)
                for mode, overrides in MODES.items():
                    w = env_window(self, environment, **overrides)
                    w.resize(w.minimumSize())
                    w.show()
                    self.addCleanup(w.hide)
                    APP.processEvents()
                    for index, category in enumerate(w.tab_categories):
                        w.tabs.setCurrentIndex(index)
                        APP.processEvents()
                        page = w.tab_pages[category]
                        viewport = page.viewport().width()
                        body = page.widget()
                        measured += 1
                        where = f'{language}/{name}/{mode}/{category}'
                        self.assertGreater(viewport, 0, where)      # control: the page is laid out
                        ask = max(body.width(), body.minimumSizeHint().width())
                        with self.subTest(page=where):      # every page is reported, not the first
                            self.assertLessEqual(
                                ask, viewport,
                                f'{where}: the page asks for {ask} px of a {viewport} px viewport; '
                                f'widest rows {self.widest_children(page)}')
                            self.assertFalse(page.horizontalScrollBar().isVisible(), where)
        # control: every tab of every environment and mode in both languages was looked at
        self.assertGreaterEqual(measured, 2 * len(ENVIRONMENTS) * len(MODES) * 6)

    def test_the_measure_sees_a_page_that_is_too_wide(self):
        # control: the same measure reports a page that does overflow (a zero must be able to
        # be a miss): a plain label wider than the viewport makes the page ask for more
        themed(self)
        w = env_window(self, WIN)
        w.resize(w.minimumSize())
        w.show()
        self.addCleanup(w.hide)
        page = w.tab_pages[w.tab_categories[0]]
        wide = QLabel('x' * 400)
        wide.setWordWrap(False)
        page.widget().layout().insertWidget(0, wide)
        APP.processEvents()
        self.assertGreater(page.widget().minimumSizeHint().width(), page.viewport().width())


class ControlWidthEstimate(unittest.TestCase):
    """The width the form leaves a control at the minimum window width, as the 4-option rule
    reads it before anything is laid out, is the width a real window gives (#58: it used to be
    4 em, 15 px under, so a label set that fit was turned into a dropdown)."""

    def shown(self):
        themed(self)
        w = env_window(self, WIN)     # on a screen big enough not to cap it
        w.resize(w.minimumSize())
        w.show()
        self.addCleanup(w.hide)
        APP.processEvents()
        return w

    def test_the_estimate_is_the_real_width_on_the_page(self):
        w = self.shown()
        real = w.settings['model_options.common.language'].field.body.width()
        self.assertEqual(w.control_width_at_minimum(), real)

    def test_inside_the_mode_segment_it_is_the_real_width_too(self):
        w = self.shown()
        field = w.settings['model_options.whispercpp.extra_args'].field
        self.assertEqual(field.body.width(), w.control_width_at_minimum() - w.segment_overhead())

    def test_a_label_set_decides_by_the_width_the_layout_gives(self):
        # the widest set of labels that fits the real width is one row, one pixel step wider
        # is not (before #58 sets 15 px wider than the estimate were refused though they fit)
        w = self.shown()
        real = w.settings['model_options.whispercpp.extra_args'].field.body.width()

        def labels(n):
            return ['l' * n, 'l', 'l']

        n = 1
        while width_of(labels(n + 1)) <= real:
            n += 1
        self.assertLessEqual(width_of(labels(n)), real)
        self.assertGreater(width_of(labels(n + 1)), real)
        self.assertTrue(w.row_fits(labels(n), depth=1))
        self.assertFalse(w.row_fits(labels(n + 1), depth=1))
        # control: it is the segment depth that matters, not the page
        self.assertTrue(w.row_fits(labels(n + 1), depth=0))


if __name__ == '__main__':
    unittest.main()
