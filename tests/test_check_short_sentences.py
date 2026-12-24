# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/check_short_sentences.py (#312): what it finds and what it leaves out, the READMEs and their
pages docs/guide-*.md and docs/en/guide-*.md inside the limits, and every relative link of these pages leading to a file and a
heading that exist.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_check_short_sentences
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import glob
import io
import re
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import check_short_sentences as check  # noqa: E402

CHINESE, ENGLISH = ([os.path.join(REPO, readme)] + sorted(glob.glob(os.path.join(REPO, *folder, 'guide-*.md')))
                    for readme, folder in (('README.md', ['docs']), ('README.en.md', ['docs', 'en'])))
PAGES = CHINESE + ENGLISH
FORTY = '字' * 40


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def run(*paths):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        status = check.main(list(paths))
    return status, out.getvalue()


class TheProgram(unittest.TestCase):
    def lines(self, text):
        return [line for line, _message in check.problems(text)]

    def test_a_long_sentence_is_found_wherever_it_stands(self):
        for text in (f'{FORTY}字。', f'- {FORTY}字。', f'1. {FORTY}字。', f'> {FORTY}字。', f'## {FORTY}字',
                     f'| 名稱 | {FORTY}字 |', f'{"字" * 20}\n{"字" * 21}。'):
            with self.subTest(text=text):
                self.assertEqual(self.lines(text), [1])

    def test_forty_characters_are_allowed(self):
        self.assertEqual(self.lines(f'{FORTY}。{FORTY}！{FORTY}？'), [])

    def test_four_sentences_are_too_many_for_one_paragraph_only(self):
        self.assertEqual(self.lines('一。二。三。四。'), [1])
        self.assertEqual(self.lines('一。二。\n三。四。'), [1])
        self.assertEqual(self.lines('一。二。\n\n三。四。'), [])
        self.assertEqual(self.lines('- 一。二。\n- 三。四。'), [])
        self.assertEqual(self.lines('| 一。二。 | 三。四。 |'), [])

    def test_code_files_links_and_the_rule_of_a_table_do_not_count(self):
        for text in (f'打開 `{FORTY}`。', f'打開[{FORTY}](x.md)。', f'![{FORTY}](x.png)',
                     f'打開 https://example.com/{"a" * 60} 。', f'打開 docs/{"a" * 60}.md。',
                     f'```sh\n{FORTY}{FORTY}\n```', f'<!-- {FORTY}{FORTY} -->', f'|{"-" * 60}|',
                     f'<img src="{"a" * 60}">'):
            with self.subTest(text=text):
                self.assertEqual(self.lines(text), [])

    def test_an_english_page_is_counted_in_words(self):
        words = ' '.join(['word'] * 20)
        self.assertEqual(self.lines(f'{words} and five more words here.'), [])
        self.assertEqual(self.lines(f'{words} and six more words are here.'), [1])
        self.assertEqual(self.lines(f'1. {words}.'), [])
        self.assertEqual(self.lines(f'1. {words} more.'), [1])
        self.assertEqual(self.lines(f'- {words} more, press 「安裝」.'), [])
        self.assertEqual(self.lines('One. Two. Version 3.5 is three. Four.'), [1])

    def test_the_text_after_code_and_a_comment_keeps_its_line_number(self):
        self.assertEqual(self.lines(f'<!-- 一\n二 -->\n```\n{FORTY}{FORTY}\n```\n{FORTY}字。'), [6])

    def test_the_exit_status(self):
        with tempfile.TemporaryDirectory() as folder:
            good, bad = os.path.join(folder, 'good.md'), os.path.join(folder, 'bad.md')
            for path, text in ((good, '一句話。\n'), (bad, f'\n{FORTY}字。\n')):
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(text)
            self.assertEqual(run(good), (0, '1 files, 0 found\n'))
            status, out = run(good, bad)
            self.assertEqual(status, 1)
            self.assertIn(f'{bad}:2: 41 characters', out)
        self.assertEqual(run()[0], 2)


class ThePages(unittest.TestCase):
    def test_the_readmes_and_their_pages_are_inside_the_limits(self):
        self.assertGreater(len(CHINESE), 10)
        self.assertGreater(len(ENGLISH), 4)
        for page in PAGES:                              # control: the pages were read
            self.assertGreater(len(check.blocks(read(page))), 10, page)
        status, out = run(*PAGES)
        self.assertEqual(status, 0, out)

    def test_the_readme_leads_to_every_page(self):
        # directly, or through a page that it links to
        def targets(page):
            return {os.path.normpath(os.path.join(os.path.dirname(page), link.partition('#')[0]))
                    for link in re.findall(r'\]\(([^)\s]+)\)', read(page)) if '://' not in link}
        for pages in (CHINESE, ENGLISH):
            reached = targets(pages[0])
            for page in pages[1:]:
                if page in reached:
                    reached |= targets(page)
            self.assertEqual(set(pages[1:]) - reached, set())

    def test_every_relative_link_leads_to_a_file_and_to_a_heading(self):
        def anchors(path):
            text = re.sub(r'^```.*?^```', '', read(path), flags=re.S | re.M)
            slugs = {re.sub(r'[^\w\- ]', '', re.sub(r'\[([^]]*)\]\([^)]*\)', r'\1', title).strip().lower())
                     .replace(' ', '-') for title in re.findall(r'^#{1,6} (.+)$', text, re.M)}
            return slugs | set(re.findall(r'<a name="([^"]+)"', text))
        count = 0
        for page in PAGES:
            for link in re.findall(r'\]\(([^)\s]+)\)', read(page)):
                if '://' in link:
                    continue
                name, _, anchor = link.partition('#')
                path = os.path.normpath(os.path.join(os.path.dirname(page), name)) if name else page
                with self.subTest(page=os.path.relpath(page, REPO), link=link):
                    self.assertTrue(os.path.exists(path))
                    if anchor:
                        self.assertIn(anchor, anchors(path))
                count += 1
        self.assertGreater(count, 50, 'control: the links were read')


if __name__ == '__main__':
    unittest.main()
