# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The links of the READMEs that download a file at once (#312). Each has the version in it twice, in the
tag and in the name of the file, so it goes stale with the next release. Pinned: all of them name one
final version, and that is the newest one of CHANGELOG.md or the one being prepared there. Nothing here
uses the network: until a version is out, its links answer 404.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_readme_downloads
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
READMES = ('README.md', 'README.en.md')
FILES = ('WhisperNib-{}-q8_0.msi', 'WhisperNib-{}-x86_64.AppImage')
LINK = re.compile(r'https://github\.com/iblislin/whisper-nib/releases/download/([^/\s)]+)/([^\s)>"]+)')
HEADING = re.compile(r'^## (\d+\.\d+\.\d+)(-rc\.\d+)?\s*$', re.M)


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


def allowed_versions(changelog):
    """The newest final version of the change log, and the version of its first heading (`0.4.0-rc.7` is
    0.4.0 being prepared); the newest one first."""
    headings = HEADING.findall(changelog)
    final = next(version for version, candidate in headings if not candidate)
    return list(dict.fromkeys([headings[0][0], final]))


def wrong_links(text, allowed):
    """[(link, what is wrong)] of the download links that do not name one version of `allowed`."""
    found = []
    for link in LINK.finditer(text):
        tag, name = link.groups()
        version = next((v for v in allowed if tag == f'v{v}' and name in [f.format(v) for f in FILES]), None)
        if version is None:
            found.append((link.group(), f'change it to version {allowed[0]}, in the tag (v{allowed[0]}) and '
                                        f'in the name of the file ({", ".join(FILES).format(*[allowed[0]] * 2)})'))
    return found


class TheRule(unittest.TestCase):
    BASE = 'https://github.com/iblislin/whisper-nib/releases/download/'

    def test_the_versions_that_the_change_log_allows(self):
        self.assertEqual(allowed_versions('## 0.4.0-rc.7\n\n## 0.4.0-rc.6\n\n## 0.3.6\n'), ['0.4.0', '0.3.6'])
        self.assertEqual(allowed_versions('## 0.4.0\n\n## 0.4.0-rc.7\n\n## 0.3.6\n'), ['0.4.0'])

    def test_a_wrong_link_is_found(self):
        good = self.BASE + 'v0.4.0/WhisperNib-0.4.0-q8_0.msi'
        self.assertEqual(wrong_links(f'[a]({good})', ['0.4.0']), [])
        for bad in ('v0.3.6/WhisperNib-0.3.6-q8_0.msi', 'v0.4.0/WhisperNib-0.3.6-q8_0.msi',
                    'v0.3.6/WhisperNib-0.4.0-q8_0.msi', 'v0.4.0-rc.7/WhisperNib-0.4.0-rc.7-q8_0.msi',
                    'v0.4.0/WhisperNib-0.4.0-q8.msi'):
            with self.subTest(link=bad):
                self.assertEqual(len(wrong_links(f'[a]({self.BASE + bad})', ['0.4.0'])), 1)


class TheReadmes(unittest.TestCase):
    def test_every_download_link_names_the_newest_final_version(self):
        allowed = allowed_versions(read('CHANGELOG.md'))
        for name in READMES:
            for link, advice in wrong_links(read(name), allowed):
                self.fail(f'{name}: {link}\n{advice}. See 「發佈新版本」 in docs/windows-msi.md.')

    def test_all_the_links_name_the_same_version_and_both_files_are_there(self):
        tags = {name: {tag for tag, _file in LINK.findall(read(name))} for name in READMES}
        self.assertEqual(len(set().union(*tags.values())), 1,
                         f'the download links name several versions, change them to one: {tags}')
        for name in READMES:
            self.assertEqual(len({file for _tag, file in LINK.findall(read(name))}), len(FILES), name)

    def test_no_other_page_has_such_a_link(self):
        pages = glob.glob('docs/**/guide-*.md', root_dir=REPO, recursive=True)
        self.assertGreater(len(pages), 10, 'control: the pages were found')
        for page in pages:
            self.assertEqual(LINK.findall(read(page)), [], f'{page}: link to the README or to releases/latest')


if __name__ == '__main__':
    unittest.main()
