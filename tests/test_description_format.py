# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#55 (maintainer, 2026-12-10): the tooltip formatting audit of every setting's description, in
English and zh-TW (.claude/rules/ui-design.md, "Help text").

- a paragraph is short: a wall of text is split at a blank line (paragraph limits below);
- a run of parallel items ("x: ... y: ... z: ...") is a bulleted list, one item per line;
- a setting whose options have labels names them by label, never by the stored value;
- the zh-TW text has the same structure as the English (paragraphs and items), so the popup
  draws both the same way.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_description_format
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import back_to_source, use_language  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui.widgets.tip_body import LIST, PARAGRAPH, parse_tip  # noqa: E402

# A paragraph is at most this many characters: about five lines of the `wide` popup (350 px) in
# English, six in zh-TW (22 characters a line). The longest before the audit were 563 and 509.
MAX_PARAGRAPH = {'en': 260, 'zh_TW': 140}
# More than this many parallel "label: text" clauses in one paragraph is a list that was not set
# out as one.
MAX_RUN_ON_CLAUSES = 2
CLAUSE = re.compile(r'(?:^|[.;]\s)[^\s:.;]+(?:\s[^\s:.;]+){0,2}[:：]\s')


def settings():
    """{dotted path: meta} of every setting the window shows (with a description)."""
    out = {}

    def walk(node, trail=()):
        for key, entry in node.items():
            if isinstance(entry, dict) and 'value' in entry and 'type' in entry:
                if entry.get('in_window') is not False and not entry.get('hidden') \
                        and entry.get('description'):
                    out['.'.join(trail + (key,))] = entry
            elif isinstance(entry, dict):
                walk(entry, trail + (key,))

    walk(config_models.ui_schema())
    return out


def description(path, meta, language):
    back_to_source()
    if language != 'en':
        use_language(language)
    return sw.setting_text(path, meta['description'])


def run_on_clauses(paragraph):
    return len(CLAUSE.findall(paragraph))


class Checker(unittest.TestCase):
    """Control: the two checks below do fire on the texts the audit found."""

    def test_the_run_on_check_flags_the_old_recording_mode_description(self):
        old = ('When a recording ends. continuous: at a pause in speech, after which a new '
               'recording starts by itself until the key is pressed again. '
               'voice_activity_detection: at a pause in speech. press_to_toggle: when the key is '
               'pressed a second time. hold_to_record: when the key is let go.')
        self.assertGreater(run_on_clauses(old), MAX_RUN_ON_CLAUSES)

    def test_the_run_on_check_passes_an_ordinary_sentence(self):
        self.assertEqual(run_on_clauses('Where it runs: on the card, or on the CPU.'), 1)
        self.assertEqual(run_on_clauses('A list of words (a, b and 1,000) stays.'), 0)

    def test_the_settings_walk_finds_the_settings(self):
        found = settings()
        self.assertGreater(len(found), 40)
        self.assertIn('recording_options.recording_mode', found)


class Audit(unittest.TestCase):
    def tearDown(self):
        back_to_source()

    def each(self, language):
        for path, meta in settings().items():
            yield path, meta, parse_tip(description(path, meta, language))

    def test_no_paragraph_is_a_wall_of_text(self):
        for language, limit in MAX_PARAGRAPH.items():
            for path, _meta, blocks in self.each(language):
                for kind, content in blocks:
                    if kind == PARAGRAPH:
                        self.assertLessEqual(len(content), limit, f'{language} {path}')

    def test_no_list_item_is_a_wall_of_text(self):
        for language, limit in MAX_PARAGRAPH.items():
            for path, _meta, blocks in self.each(language):
                for kind, content in blocks:
                    if kind == LIST:
                        for item in content:
                            self.assertLessEqual(len(item), limit, f'{language} {path}')

    def test_no_paragraph_is_a_run_on_list(self):
        for path, _meta, blocks in self.each('en'):
            for kind, content in blocks:
                if kind == PARAGRAPH:
                    self.assertLessEqual(run_on_clauses(content), MAX_RUN_ON_CLAUSES,
                                         f'{path}: {content}')

    def test_a_setting_with_option_labels_does_not_name_its_options_by_stored_value(self):
        checked = 0
        for path, meta, blocks in self.each('en'):
            text = ' '.join(content if kind == PARAGRAPH else ' '.join(content)
                            for kind, content in blocks)
            for option, label in (meta.get('option_labels') or {}).items():
                if not isinstance(option, str) or option.lower() == str(label).lower():
                    continue
                checked += 1
                self.assertIsNone(re.search(rf'(?<![\w-]){re.escape(option)}(?![\w-])', text),
                                  f'{path} names {option!r}, which reads {label!r}')
        self.assertGreater(checked, 5)      # control: recording mode and compute type at least

    def test_zh_tw_has_the_structure_of_the_english(self):
        english = {path: [(kind, len(content) if kind == LIST else 1)
                          for kind, content in blocks]
                   for path, _meta, blocks in self.each('en')}
        for path, _meta, blocks in self.each('zh_TW'):
            shape = [(kind, len(content) if kind == LIST else 1) for kind, content in blocks]
            self.assertEqual(shape, english[path], path)

    def test_zh_tw_is_translated(self):
        for path, meta, _blocks in self.each('zh_TW'):
            self.assertNotEqual(description(path, meta, 'zh_TW'), meta['description'], path)


if __name__ == '__main__':
    unittest.main()
