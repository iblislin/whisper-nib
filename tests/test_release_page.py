# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The text of the release page (#316): packaging/windows/release-notes.md and `ci.py notes`.

What is pinned: a final page and a candidate's page stay short and in the agreed order; the text of
an earlier candidate, or for another version, never reaches a page; every file of the table is one
that the workflows upload; no placeholder, marker or comment is left; and every link to a page of the
repository leads to a file and a heading that exist.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_release_page
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402

TEMPLATE = os.path.join(REPO, 'packaging', 'windows', 'release-notes.md')
SIZES = {'q8_0': '956 MB', 'app': '90 MB', 'portable': '91 MB', 'portable_q8_0': '1.01 GB', 'f16': '—'}
GITHUB = 'https://github.com/iblislin/whisper-nib/'
CANDIDATE = re.compile(r'\d+\.\d+\.\d+-rc\.\d+')
MAX_FINAL, MAX_CANDIDATE = 2500, 3500
# #470: who has a very old version installs this release by hand first
STEPPING_STONE = f'{GITHUB}releases/tag/v0.4.3'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def headings(text):
    return re.findall(r'^#+ (.+)$', text, re.M)


def characters(page):
    """The length of a page without the addresses of its links."""
    return len(re.sub(r'\]\([^)]*\)', ']', page))


def earlier_candidates(template):
    """The headings that name another candidate than the one the rc part is for."""
    current = [block[0] for block in ci.RC_BLOCK.findall(template)]
    return [h for h in headings(template) if any(v not in current for v in CANDIDATE.findall(h))]


SYNTHETIC = ('<!--\nhow to edit\n-->\nintro @VERSION@\n\n'
             '<!-- rc:begin 1.2.0-rc.3 -->\n<!-- a draft -->\n## 1.2.0-rc.3：和 rc.2 的差別\n\n- fixed\n\n'
             '<!-- rc:end -->\n## 1.2.0 的新功能\n\n- new @SIZE_app@ @COMMIT@\n')


class Rendering(unittest.TestCase):
    def refused(self, template, version):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.render_notes(template, version, 'abc', SIZES)
        self.assertIn('FAIL', out.getvalue())

    def test_a_final_page_leaves_the_rc_part_and_the_comments_out(self):
        self.assertEqual(ci.render_notes(SYNTHETIC, '1.2.0', 'abc', SIZES),
                         'intro 1.2.0\n\n## 1.2.0 的新功能\n\n- new 90 MB abc\n')

    def test_a_candidate_shows_its_part_above_the_features(self):
        self.assertEqual(ci.render_notes(SYNTHETIC, '1.2.0-rc.3', 'abc', SIZES),
                         'intro 1.2.0-rc.3\n\n## 1.2.0-rc.3：和 rc.2 的差別\n\n- fixed\n\n'
                         '## 1.2.0 的新功能\n\n- new 90 MB abc\n')

    def test_a_text_written_for_another_version_is_refused(self):
        for version in ('1.2.0-rc.4', '1.2.0-rc.2', '1.2.1', '1.3.0-rc.3'):
            with self.subTest(version=version):
                self.refused(SYNTHETIC, version)
        self.refused(ci.RC_BLOCK.sub('', SYNTHETIC), '1.2.0-rc.3')
        self.refused(SYNTHETIC, '1.2')

    def test_a_ci_build_is_not_refused(self):
        self.assertEqual(headings(ci.render_notes(SYNTHETIC, '0.0.123', 'abc', SIZES)), ['1.2.0 的新功能'])

    def test_the_sizes_are_in_the_unit_of_the_documents(self):
        self.assertEqual([ci.size_text(n) for n in (89541000, 956172947, 1012871475)],
                         ['90 MB', '956 MB', '1.01 GB'])


class ThePage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = read(TEMPLATE)
        cls.version = ci.FEATURES.findall(cls.template)[0]
        cls.pages = {cls.version: ci.render_notes(cls.template, cls.version, 'abc', SIZES)}
        # Between a final version and the first candidate after it there may be no rc part.
        for candidate, _text in ci.RC_BLOCK.findall(cls.template):
            cls.pages[candidate] = ci.render_notes(cls.template, candidate, 'abc', SIZES)

    def each(self):
        for version, page in self.pages.items():
            with self.subTest(version=version):
                yield version, page

    def test_the_pages_are_short(self):
        for version, page in self.each():
            self.assertGreater(characters(page), 500, 'control: there is a page')
            self.assertLess(characters(page), MAX_CANDIDATE if '-rc.' in version else MAX_FINAL)

    def test_no_heading_of_an_earlier_candidate_is_left(self):
        self.assertEqual(earlier_candidates(self.template), [])
        # control: the check sees one
        old = SYNTHETIC.replace('- fixed\n', '- fixed\n\n## 1.2.0-rc.2：和 rc.1 的差別\n')
        self.assertEqual(earlier_candidates(old), ['1.2.0-rc.2：和 rc.1 的差別'])
        self.assertEqual(earlier_candidates(SYNTHETIC), [])

    def test_the_order_of_the_parts_and_at_most_ten_features(self):
        for version, page in self.each():
            found = headings(page)
            self.assertEqual(found[0], '下載')
            self.assertEqual(found[-2:], [f'{self.version} 的新功能', '安裝前要知道'])
            self.assertEqual(len(found), 5 if '-rc.' in version else 3, found)
            features = page.split(f'## {self.version} 的新功能')[1].split('\n## ')[0]
            self.assertIn(len(re.findall(r'^- ', features, re.M)), range(1, 11))

    def test_no_placeholder_marker_or_comment_is_left(self):
        for _version, page in self.each():
            self.assertNotIn('@', page)
            self.assertNotIn('<!--', page)
            self.assertNotIn('-->', page)

    def test_the_table_downloads_the_files_that_are_uploaded(self):
        for version, page in self.each():
            uploaded = {os.path.basename(path) for path in ci.release_assets(version, False)}
            uploaded.add(f'WhisperNib-{version}-x86_64.AppImage')           # linux-appimage.yml
            rows = [line for line in page.split('## 下載')[1].split('\n\n')[1].splitlines()][2:]
            files = [re.search(r'\]\((\S+)\)', row).group(1) for row in rows]
            start = f'{GITHUB}releases/download/v{version}/'
            self.assertTrue(all(link.startswith(start) for link in files), files)
            names = {link.removeprefix(start) for link in files}
            old_name = f'WhisperWriter-zhTW-{version}-app.msi'
            # the MSIs and the zips. No file has the old name, and the page names none (#470)
            self.assertEqual(names, {n for n in uploaded if n.startswith('WhisperNib-')})
            self.assertNotIn(old_name, uploaded)
            self.assertNotIn(old_name, page)
            for size in ('956 MB', '90 MB', '91 MB', '1.01 GB'):
                self.assertIn(size, page)

    def test_who_has_a_very_old_version_is_sent_to_the_release_in_between(self):
        for _version, page in self.each():
            self.assertIn(f']({STEPPING_STONE})', page.split('## 安裝前要知道')[1])

    def test_every_link_into_the_repository_leads_to_a_file_and_a_heading(self):
        # The pages docs/guide-*.md land with #312; until then only the others can be checked.
        guides = os.path.exists(os.path.join(REPO, 'docs', 'guide-install-windows.md'))
        checked = 0
        for version, page in self.each():
            self.assertNotIn('](#', page)
            for link in re.findall(r'\]\((\S+)\)', page):
                if link.startswith(f'{GITHUB}releases/download/') or link == STEPPING_STONE:
                    continue
                self.assertTrue(link.startswith(f'{GITHUB}blob/v{version}/'), link)
                name, _, anchor = link.removeprefix(f'{GITHUB}blob/v{version}/').partition('#')
                if name.startswith('docs/guide-') and not guides:
                    continue
                text = read(os.path.join(REPO, name))
                if anchor:
                    slugs = [re.sub(r'[^\w\- ]', '', h.lower()).replace(' ', '-') for h in headings(text)]
                    self.assertIn(anchor, slugs, link)
                checked += 1
        self.assertGreater(checked, 5, 'control: the links were read')


if __name__ == '__main__':
    unittest.main()
