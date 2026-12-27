# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
packaging/windows/notices.py: THIRD_PARTY_NOTICES.txt for the MSI (rc.4 wave E), generated in
CI from the hash-locked requirements and the packages' own metadata, plus a hand list for
what pip does not install (whisper.cpp, icons, theme values, model weights, Python itself).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_notices
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

import notices  # noqa: E402

LOCK = '''\
# a comment
annotated-types==0.8.0 \\
    --hash=sha256:aaa
pyside6-essentials==6.12.1 \\
    --hash=sha256:bbb
    # via pynput
Six==1.17.0 \\
    --hash=sha256:ccc
'''


class FakeDist:
    def __init__(self, version, meta, files):
        self.version = version
        self._meta = meta
        self._files = files       # {relative path: text}

    @property
    def metadata(self):
        return FakeMeta(self._meta)

    @property
    def files(self):
        return list(self._files)

    def read_text(self, name):
        return self._files.get(name)


class FakeMeta:
    def __init__(self, data):
        self.data = data

    def get(self, key, default=None):
        value = self.data.get(key, default)
        return value[0] if isinstance(value, list) else value

    def get_all(self, key, failobj=None):
        value = self.data.get(key)
        if value is None:
            return failobj
        return value if isinstance(value, list) else [value]


DISTS = {
    'annotated-types': FakeDist('0.8.0', {'License-Expression': 'MIT', 'License-File': ['LICENSE']},
                                {'annotated_types-0.8.0.dist-info/licenses/LICENSE': 'MIT TEXT A'}),
    'pyside6-essentials': FakeDist('6.12.1', {'License-Expression': 'LGPL-3.0-only OR GPL-3.0-only'}, {}),
    'six': FakeDist('1.17.0', {'License': 'MIT', 'License-File': ['LICENSE'],
                               'Classifier': ['License :: OSI Approved :: MIT License']},
                    {'six-1.17.0.dist-info/LICENSE': 'MIT TEXT SIX'}),
}


def find(name):
    try:
        return DISTS[name]
    except KeyError:
        import importlib.metadata
        raise importlib.metadata.PackageNotFoundError(name)


class LockFile(unittest.TestCase):
    def test_names_and_versions_normalised(self):
        self.assertEqual(notices.lock_packages(LOCK),
                         [('annotated-types', '0.8.0'), ('pyside6-essentials', '6.12.1'),
                          ('six', '1.17.0')])

    def test_lines_whose_marker_excludes_the_msi_target_are_skipped(self):
        # #17: `poetry export` writes every platform's packages, each with an environment
        # marker; only those that apply to the MSI's target (Windows x64, CPython 3.14) ship.
        lock = ('evdev==1.9.3 ; python_version == "3.14" and sys_platform == "linux" \\\n'
                '    --hash=sha256:aaa\n'
                'pydantic==2.13.4 ; python_version == "3.14" and sys_platform != "win32" \\\n'
                '    --hash=sha256:bbb\n'
                'pydantic==2.14.4 ; python_version == "3.14" and sys_platform == "win32" \\\n'
                '    --hash=sha256:ccc\n'
                'colorama==0.4.6 ; python_version == "3.14" and platform_system == "Windows" \\\n'
                '    --hash=sha256:ddd\n'
                'six==1.17.0 ; python_version == "3.14" \\\n'
                '    --hash=sha256:eee\n')
        self.assertEqual(notices.lock_packages(lock),
                         [('pydantic', '2.14.4'), ('colorama', '0.4.6'), ('six', '1.17.0')])

    def test_the_real_lock_has_the_gui(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            names = [n for n, _v in notices.lock_packages(f.read())]
        self.assertGreater(len(names), 20)
        self.assertIn('pyside6-essentials', names)


class Collect(unittest.TestCase):
    def setUp(self):
        self.fallback_dir = tempfile.mkdtemp()
        with open(os.path.join(self.fallback_dir, 'LGPL-3.0.txt'), 'w', encoding='utf-8') as f:
            f.write('LGPL TEXT')
        self.fallbacks = {'pyside6-essentials': ('LGPL-3.0', os.path.join(self.fallback_dir, 'LGPL-3.0.txt'))}

    def collect(self, lock=LOCK):
        return notices.collect(notices.lock_packages(lock), find, self.fallbacks)

    def test_identifier_and_text_from_metadata(self):
        entries, problems = self.collect()
        self.assertEqual(problems, [])
        by_name = {e.name: e for e in entries}
        self.assertEqual(by_name['annotated-types'].licence, 'MIT')
        self.assertEqual(by_name['annotated-types'].texts, [('LICENSE', 'MIT TEXT A')])
        self.assertEqual(by_name['six'].texts, [('LICENSE', 'MIT TEXT SIX')])

    def test_a_package_without_text_uses_the_declared_fallback(self):
        entries, _ = self.collect()
        pyside = next(e for e in entries if e.name == 'pyside6-essentials')
        self.assertIn('LGPL-3.0', pyside.licence)
        self.assertEqual(pyside.texts, [('LGPL-3.0.txt', 'LGPL TEXT')])

    def test_missing_package_or_text_is_a_problem(self):
        self.fallbacks = {}
        _entries, problems = self.collect(LOCK + 'notinstalled==1.0 \\\n    --hash=sha256:d\n')
        joined = '\n'.join(problems)
        self.assertIn('notinstalled', joined)
        self.assertIn('pyside6-essentials', joined)     # no text, no fallback

    def test_version_mismatch_is_a_problem(self):
        _e, problems = self.collect(LOCK.replace('Six==1.17.0', 'Six==1.16.0'))
        self.assertTrue(any('six' in p and '1.16.0' in p for p in problems), problems)


class Render(unittest.TestCase):
    def setUp(self):
        fallback = tempfile.NamedTemporaryFile('w', delete=False, suffix='.txt')
        fallback.write('LGPL TEXT')
        fallback.close()
        self.addCleanup(os.unlink, fallback.name)
        self.entries, problems = notices.collect(
            notices.lock_packages(LOCK), find, {'pyside6-essentials': ('LGPL-3.0', fallback.name)})
        self.assertEqual(problems, [])
        self.hand = [notices.Entry('whisper.cpp', 'v1.9.6', 'MIT', [('LICENSE', 'WCPP TEXT')], ''),
                     notices.Entry('Breeze model', 'r32', notices.SEE_MODEL_CARD, [], 'https://example')]
        self.text = notices.render(self.entries, self.hand)

    def test_every_package_and_text_is_in_the_file(self):
        for needle in ('annotated-types 0.8.0', 'MIT TEXT A', 'six 1.17.0', 'pyside6-essentials 6.12.1',
                       'LGPL TEXT', 'whisper.cpp v1.9.6', 'WCPP TEXT', notices.SEE_MODEL_CARD):
            self.assertIn(needle, self.text)

    def test_the_header_names_the_programs_licence_and_the_gpl_text_the_lgpl_builds_on(self):
        head = self.text.split(notices.RULE)[0]
        self.assertIn('Apache-2.0', head)
        self.assertIn('0.2.0-rc.8', head)
        self.assertIn('GPL-3.0.txt', head)
        self.assertNotIn('GPL-3.0 as a whole', head)

    def test_check_finds_a_missing_package(self):
        packages = notices.lock_packages(LOCK)
        self.assertEqual(notices.missing_from(self.text, packages), [])
        self.assertEqual(notices.missing_from(self.text, packages + [('zzz', '1')]), ['zzz 1'])


class LgplSources(unittest.TestCase):
    """rc.8 item 8: every LGPL entry says where the corresponding source of ITS version is."""

    LGPL = ('pyside6-essentials', 'shiboken6', 'pynput')

    def real_lock(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            return dict(notices.lock_packages(f.read()))

    def test_every_lgpl_package_of_the_real_lock_has_a_source_for_its_locked_version(self):
        lock = self.real_lock()
        for name in self.LGPL:
            self.assertIn(name, lock)       # control: the three are what the MSI bundles
            template = notices.LGPL_SOURCES.get(name)
            self.assertTrue(template, name)
            source = template.format(version=lock[name])
            self.assertTrue(source.startswith('https://'), name)
            self.assertIn(f'v{lock[name]}', source, name)     # the tag of exactly this version

    def test_collected_lgpl_entries_never_have_an_empty_source(self):
        # the real distributions where installed (the lock's three LGPL ones are in the dev
        # environment and on the Windows runner), every LGPL entry among them
        import importlib.metadata
        lock = self.real_lock()
        packages = [(name, lock[name]) for name in self.LGPL]
        try:
            entries, problems = notices.collect(packages)
        except importlib.metadata.PackageNotFoundError:
            self.skipTest('the LGPL packages are not installed here')
        lgpl = [e for e in entries if 'LGPL' in e.licence.upper()]
        self.assertEqual(sorted(e.name for e in lgpl), sorted(self.LGPL))     # control
        self.assertEqual([e.name for e in lgpl if not e.source], [])
        self.assertFalse([p for p in problems if 'source' in p], problems)

    def test_a_fake_lgpl_package_without_a_source_is_a_problem(self):
        DISTS['fakelib'] = FakeDist('2.0', {'License': 'LGPLv3'}, {'x.dist-info/COPYING': 'TEXT'})
        self.addCleanup(DISTS.pop, 'fakelib')
        entries, problems = notices.collect([('fakelib', '2.0')], find, {})
        self.assertEqual(entries[0].source, '')
        self.assertTrue(any('fakelib' in p and 'LGPL_SOURCES' in p for p in problems), problems)

    def test_the_source_is_rendered_next_to_the_package(self):
        fallback = tempfile.NamedTemporaryFile('w', delete=False, suffix='.txt')
        fallback.write('LGPL TEXT')
        fallback.close()
        self.addCleanup(os.unlink, fallback.name)
        entries, problems = notices.collect(
            [('pyside6-essentials', '6.12.1')], find, {'pyside6-essentials': ('LGPL-3.0', fallback.name)})
        self.assertEqual(problems, [])
        text = notices.render(entries, [])
        self.assertIn('  source: https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1', text)


class MplSources(unittest.TestCase):
    """#41: MPL-2.0 section 3.2(a): every MPL entry says where the source of ITS version is."""

    MPL = ('certifi', 'tqdm')

    def real_lock(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            return dict(notices.lock_packages(f.read()))

    def test_every_mpl_package_of_the_real_lock_has_a_source_for_its_locked_version(self):
        lock = self.real_lock()
        for name in self.MPL:
            self.assertIn(name, lock)       # control: the two MPL packages the MSI bundles
            template = notices.MPL_SOURCES.get(name)
            self.assertTrue(template, name)
            source = template.format(version=lock[name])
            self.assertTrue(source.startswith('https://'), name)
            self.assertIn(lock[name], source, name)     # the tree of exactly this version

    def test_a_fake_mpl_package_without_a_source_is_a_problem(self):
        DISTS['fakempl'] = FakeDist('3.0', {'License-Expression': 'MPL-2.0 AND MIT'},
                                    {'x.dist-info/licenses/LICENCE': 'TEXT'})
        self.addCleanup(DISTS.pop, 'fakempl')
        entries, problems = notices.collect([('fakempl', '3.0')], find, {})
        self.assertEqual(entries[0].source, '')
        self.assertTrue(any('fakempl' in p and 'MPL_SOURCES' in p for p in problems), problems)

    def test_a_listed_mpl_package_gets_its_versioned_source_rendered(self):
        DISTS['certifi'] = FakeDist('2026.11.20', {'License-Expression': 'MPL-2.0'},
                                    {'certifi-2026.11.20.dist-info/licenses/LICENSE': 'MPL TEXT'})
        self.addCleanup(DISTS.pop, 'certifi')
        entries, problems = notices.collect([('certifi', '2026.11.20')], find, {})
        self.assertEqual(problems, [])
        text = notices.render(entries, [])
        self.assertIn('  source: https://github.com/certifi/python-certifi/tree/2026.11.20', text)

    def test_a_non_mpl_package_needs_no_source(self):
        _entries, problems = notices.collect([('six', '1.17.0')], find, {})
        self.assertEqual(problems, [])


EXCEPTION_SENTENCE = 'unlimited permission to link or embed compiled bootloader'

# What the wheels of the locked versions really declare (read 2026-12-07 from
# pyinstaller 6.22.3 and pyinstaller-hooks-contrib 2026.10): the long License string of
# pyinstaller is over declared_licence()'s 100-character limit, so only its GPLv2 classifier
# used to reach the notices.
PYINSTALLER_META = {
    'License': 'GPLv2-or-later with a special exception which allows to use PyInstaller to build '
               'and distribute non-free programs (including commercial ones)',
    'Classifier': ['License :: OSI Approved :: GNU General Public License v2 (GPLv2)'],
}
HOOKS_META = {
    'Classifier': ['License :: OSI Approved :: Apache Software License',
                   'License :: OSI Approved :: GNU General Public License v2 (GPLv2)'],
}


class GplEntries(unittest.TestCase):
    """#7: a GPL entry names the exception that lets the MSI ship it, or the licence chosen instead."""

    def setUp(self):
        self.addCleanup(DISTS.pop, 'pyinstaller', None)
        self.addCleanup(DISTS.pop, 'pyinstaller-hooks-contrib', None)

    def real_like(self, pyinstaller_files=None):
        DISTS['pyinstaller'] = FakeDist(
            '6.22.3', PYINSTALLER_META,
            {'pyinstaller-6.22.3.dist-info/licenses/COPYING.txt': 'FULL GPL TEXT'}
            if pyinstaller_files is None else pyinstaller_files)
        DISTS['pyinstaller-hooks-contrib'] = FakeDist(
            '2026.10', HOOKS_META, {'pyinstaller_hooks_contrib-2026.10.dist-info/licenses/LICENSE': 'APACHE'})
        return notices.collect([('pyinstaller', '6.22.3'), ('pyinstaller-hooks-contrib', '2026.10')], find)

    def test_the_pyinstaller_entry_states_the_bootloader_exception(self):
        entries, problems = self.real_like()
        self.assertEqual(problems, [])
        entry = next(e for e in entries if e.name == 'pyinstaller')
        self.assertIn('GPL-2.0-or-later WITH Bootloader-exception', entry.licence)
        self.assertIn('only the bootloader is distributed', entry.licence)

    def test_the_exception_text_is_in_the_rendered_notices_even_when_the_wheel_lacks_it(self):
        entries, problems = self.real_like(pyinstaller_files={})
        self.assertEqual(problems, [])
        text = notices.render(entries, [])
        self.assertIn(EXCEPTION_SENTENCE, ' '.join(text.split()))

    def test_the_exception_text_is_not_duplicated_when_the_wheel_carries_it(self):
        files = {'pyinstaller-6.22.3.dist-info/licenses/COPYING.txt':
                 'Bootloader Exception\n' + EXCEPTION_SENTENCE.replace(' link', '\nlink')}
        entries, _ = self.real_like(pyinstaller_files=files)
        text = notices.render(entries, [])
        self.assertEqual(' '.join(text.split()).count(EXCEPTION_SENTENCE), 1)

    def test_hooks_contrib_names_the_licence_chosen_of_apache_or_gpl(self):
        entries, problems = self.real_like()
        self.assertEqual(problems, [])
        entry = next(e for e in entries if e.name == 'pyinstaller-hooks-contrib')
        self.assertIn('Apache-2.0', entry.licence)
        self.assertIn('chosen of', entry.licence)

    def test_a_gpl_entry_without_exception_or_alternative_fails(self):
        for licence in ('GNU General Public License v2 (GPLv2)', 'GPL-3.0-only', 'GPLv2 OR Apache-2.0'):
            problems = notices.gpl_problems([notices.Entry('x', '1', licence, [('COPYING', 't')])])
            self.assertTrue(problems, licence)

    def test_entries_that_are_not_gpl_or_that_name_their_way_out_pass(self):
        ok = ['MIT', 'Apache-2.0', 'LGPL-3.0-only (chosen of LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only)',
              'GNU Lesser General Public License v3 (LGPLv3)', 'LGPLv3',
              'GPL-2.0-or-later WITH Bootloader-exception; only the bootloader is distributed']
        for licence in ok:
            texts = [('COPYING', EXCEPTION_SENTENCE)]
            self.assertEqual(notices.gpl_problems([notices.Entry('x', '1', licence, texts)]), [], licence)

    def test_a_claimed_bootloader_exception_needs_its_text(self):
        entry = notices.Entry('pyinstaller', '1', 'GPL-2.0-or-later WITH Bootloader-exception', [('x', 'GPL')])
        self.assertTrue(notices.gpl_problems([entry]))

    def test_collect_reports_a_gpl_package_that_has_no_exception(self):
        DISTS['gplpkg'] = FakeDist('1.0', {'License': 'GPL-3.0-only'}, {'g.dist-info/COPYING': 'TEXT'})
        self.addCleanup(DISTS.pop, 'gplpkg')
        _entries, problems = notices.collect([('gplpkg', '1.0')], find, {})
        self.assertTrue(any('gplpkg' in p and 'GPL' in p for p in problems), problems)

    def test_the_overridden_packages_are_in_the_real_lock(self):
        # control: an override for a package the MSI does not lock would be dead code
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            names = [n for n, _v in notices.lock_packages(f.read())]
        self.assertTrue(notices.LICENCE_OVERRIDES)
        for name in notices.LICENCE_OVERRIDES:
            self.assertIn(name, names)


def ci_adapter_name():
    """The adapter the full packages carry: the newest round's (ci.py bundled_adapter_name)."""
    from whispernib import models
    return models.adapter_asset(models.NEWEST.key).file


class HandList(unittest.TestCase):
    def test_hand_entries_never_guess_a_model_licence(self):
        entries = notices.hand_entries(whispercpp_licence=None, whispercpp_version='v1.9.6',
                                       python_licence=None, repo=REPO)
        names = {e.name: e for e in entries}
        # the bundled model and, since #208, its live preview adapter
        bundled = [e for e in entries if 'whisper-turbo-zhtw' in e.name]
        self.assertEqual(len(bundled), 2)
        model, adapter = bundled
        # #41: the weights are Apache-2.0 (maintainer, 2026-12-07); the base model's MIT stays named
        self.assertIn('fine-tuned weights Apache-2.0', model.licence)
        self.assertIn('adapter weights Apache-2.0', adapter.licence)
        for e in bundled:
            self.assertIn('base model MIT', e.licence)
            self.assertIn(notices.SEE_MODEL_CARD, e.licence)
            self.assertTrue(e.texts, f'{e.name}: MIT needs its text with every copy')
        self.assertTrue(os.path.isfile(os.path.join(REPO, notices.ADAPTER_CARD_PATH)))
        self.assertIn(ci_adapter_name(), adapter.name)
        self.assertIn('Phosphor Icons', names)
        self.assertIn('MIT License', names['Phosphor Icons'].texts[0][1])

    def test_strict_mode_requires_whispercpp_and_python_texts(self):
        problems = notices.hand_problems(notices.hand_entries(None, 'v1.9.6', None, REPO))
        self.assertTrue(any('whisper.cpp' in p for p in problems), problems)
        self.assertTrue(any('Python' in p for p in problems), problems)


class FFmpegEntry(unittest.TestCase):
    """#14: the decode-only FFmpeg the MSI ships (packaging/windows/build-ffmpeg.sh). LGPL-2.1
    asks for its text with every copy and for the source; the entry quotes the licence and the
    configure line, and names the exact tarball by URL and SHA-256."""

    SHA = 'ab' * 32

    def ffmpeg_dir(self, root, drop=()):
        files = {
            'COPYING.LGPLv2.1': 'GNU LESSER GENERAL PUBLIC LICENSE\nVersion 2.1, February 1999\n',
            'CONFIGURE.txt': '--disable-gpl --disable-nonfree --enable-shared\n',
            'SOURCE.txt': ('FFmpeg 9.1\nsource: https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz\n'
                           f'sha256: {self.SHA}\n'),
        }
        os.makedirs(root, exist_ok=True)
        for name, body in files.items():
            if name not in drop:
                with open(os.path.join(root, name), 'w', encoding='utf-8') as f:
                    f.write(body)
        return root

    def ffmpeg(self, entries):
        found = [e for e in entries if e.name.startswith('FFmpeg')]
        self.assertEqual(len(found), 1, [e.name for e in entries])
        return found[0]

    def test_notices_require_ffmpeg_entry(self):
        # no FFmpeg build at hand: the entry is there, empty, and it is a problem
        hand = notices.hand_entries(None, 'v1.9.6', None, REPO)
        self.assertEqual(self.ffmpeg(hand).texts, [])
        problems = notices.hand_problems(hand)
        self.assertTrue(any(p.startswith('FFmpeg') for p in problems), problems)

    def test_the_entry_quotes_the_licence_the_configure_line_and_the_pinned_source(self):
        with tempfile.TemporaryDirectory() as t:
            hand = notices.hand_entries(None, 'v1.9.6', None, REPO, ffmpeg_dir=self.ffmpeg_dir(t))
        e = self.ffmpeg(hand)
        self.assertEqual(e.version, '9.1')
        self.assertEqual(e.licence, 'LGPL-2.1-or-later')
        self.assertEqual(e.source, f'https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz (SHA-256 {self.SHA})')
        self.assertEqual([n for n, _ in e.texts], ['COPYING.LGPLv2.1', 'configure'])
        self.assertIn('--disable-gpl', dict(e.texts)['configure'])
        self.assertFalse([p for p in notices.hand_problems(hand) if p.startswith('FFmpeg')])
        text = notices.render([], hand)
        self.assertIn('FFmpeg (decode-only build: ffmpeg.exe and its libav* DLLs) 9.1 -- COPYING.LGPLv2.1', text)
        self.assertIn(f'  source: https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz (SHA-256 {self.SHA})', text)

    def test_each_missing_part_of_the_build_is_a_problem(self):
        for drop in ('COPYING.LGPLv2.1', 'CONFIGURE.txt', 'SOURCE.txt'):
            with self.subTest(drop=drop), tempfile.TemporaryDirectory() as t:
                hand = notices.hand_entries(None, 'v1.9.6', None, REPO,
                                            ffmpeg_dir=self.ffmpeg_dir(t, drop=(drop,)))
                self.assertTrue([p for p in notices.hand_problems(hand) if p.startswith('FFmpeg')], drop)


class CompilerRuntime(unittest.TestCase):
    """#471: MinGW-w64 and GCC link parts of their runtimes into every file they build, and both have to be
    named with it. build-ffmpeg.sh takes the texts from the packages of the compiler that it used."""

    GCC_TEXT = 'GCC RUNTIME LIBRARY EXCEPTION\nVersion 3.1, 31 March 2009\n'
    # what builds with this compiler: FFmpeg (`RUNTIMES`), the helper of #376 (`HELPER_RUNTIMES`)
    BUILT_WITH_MINGW = {'packaging/windows/build-ffmpeg.sh', 'tools/app-audio/build.sh'}

    def folder(self, drop=()):
        files = {'MINGW-W64-RUNTIME.txt': 'Upstream-Name: mingw-w64\nLicense: ZPL-2.1\n',
                 'GCC-RUNTIME-EXCEPTION.txt': self.GCC_TEXT,
                 'SOURCE.txt': 'FFmpeg 9.1\nmingw-w64: 11.0.1-3build1 mingw-w64/11.0.1-3build1\n'
                               'gcc: 13.2.0-6ubuntu1+26.1 gcc-mingw-w64/26.1\n'}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, body in files.items():
            if name not in drop:
                with open(os.path.join(tmp.name, name), 'w', encoding='utf-8') as f:
                    f.write(body)
        return tmp.name

    @staticmethod
    def script(*parts):
        with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
            return '\n'.join(line for line in f.read().splitlines() if not line.lstrip().startswith('#'))

    def test_both_runtimes_are_named_with_version_source_and_text(self):
        entries = notices.runtime_entries(self.folder())
        self.assertEqual([(e.version, e.source) for e in entries], [
            ('11.0.1-3build1', 'https://launchpad.net/ubuntu/+source/mingw-w64/11.0.1-3build1'),
            ('13.2.0-6ubuntu1+26.1', 'https://launchpad.net/ubuntu/+source/gcc-mingw-w64/26.1')])
        self.assertEqual(notices.hand_problems(entries), [])
        text = notices.render([], entries)
        self.assertIn('License: ZPL-2.1', text)
        self.assertIn('GPL-3.0-or-later WITH GCC-exception-3.1', text)
        self.assertIn(self.GCC_TEXT.strip(), text)

    def test_a_build_without_one_of_the_texts_or_versions_is_refused(self):
        for drop, count in (('MINGW-W64-RUNTIME.txt', 1), ('GCC-RUNTIME-EXCEPTION.txt', 1), ('SOURCE.txt', 2)):
            with self.subTest(drop):
                problems = notices.hand_problems(notices.runtime_entries(self.folder(drop=(drop,))))
                self.assertEqual(len(problems), count, problems)
        self.assertEqual(len(notices.hand_problems(notices.runtime_entries(None))), 4)

    def test_the_link_options_of_ffmpeg_bring_no_other_runtime(self):
        """Another option may link another library (winpthreads, libstdc++): look, then name it."""
        script = self.script('packaging', 'windows', 'build-ffmpeg.sh')
        options = script.split('configure_args=(', 1)[1].split('\n)', 1)[0].split()
        linking = [o for o in options if 'static' in o or 'threads' in o or o.startswith('--extra-')]
        self.assertEqual(linking, ['--disable-static', '--enable-w32threads', '--extra-ldflags=-static-libgcc'])
        self.assertIn('host=x86_64-w64-mingw32', script)

    def test_the_script_takes_the_texts_of_the_compiler_it_uses(self):
        script = self.script('packaging', 'windows', 'build-ffmpeg.sh')
        for name in ('MINGW-W64-RUNTIME.txt', 'GCC-RUNTIME-EXCEPTION.txt'):
            self.assertIn(f'"${{out}}/{name}"', script)
        self.assertLess(script.index('GCC-RUNTIME-EXCEPTION.txt'), script.index('src}/configure"'),
                        'a missing text stops the build before the long part')

    def test_nothing_else_of_the_windows_packages_is_built_with_this_compiler(self):
        """A new build of that kind has to be named in the notices, and then here."""
        folder = os.path.join(REPO, 'packaging', 'windows')
        scripts = [('packaging', 'windows', n) for n in sorted(os.listdir(folder))
                   if n.endswith(('.sh', '.ps1', '.spec', '.cmd', '.bat'))]
        workflow = self.script('.github', 'workflows', 'windows-msi.yml')
        # what the workflow runs from elsewhere, tools/app-audio/build.sh for example
        scripts += [tuple(p.split('/')) for p in sorted(set(re.findall(r'[\w./-]+/[\w-]+\.(?:sh|ps1)', workflow)))]
        compiler = re.compile(r'mingw|windows-gnu|msys|\bgcc\b|\bclang\b', re.I)
        found = {'/'.join(parts) for parts in scripts if compiler.search(self.script(*parts))}
        self.assertEqual(found, self.BUILT_WITH_MINGW)
        # and the workflow itself: only the job that makes FFmpeg has the compiler (the helper's is in a container)
        jobs = re.split(r'^  (?=[\w-]+:$)', workflow, flags=re.M)
        self.assertEqual([j.split(':', 1)[0] for j in jobs if compiler.search(j)], ['ffmpeg'])


class ModelCard(unittest.TestCase):
    """#41: the bundled model's entry points at a model card that exists in the repository, and
    no entry presents Breeze-ASR-25 as part of what the MSI ships or derives from."""

    def entries(self):
        return notices.hand_entries(None, 'v1.9.6', None, REPO)

    def test_the_model_card_exists_and_the_model_entry_points_at_it(self):
        self.assertTrue(os.path.isfile(os.path.join(REPO, notices.MODEL_CARD_PATH)), notices.MODEL_CARD_PATH)
        model = next(e for e in self.entries() if 'ggml-whisper-turbo-zhtw-r7.1' in e.name)
        self.assertTrue(model.source.endswith('/' + notices.MODEL_CARD_PATH), model.source)
        self.assertIn('MIT', model.licence)          # the base model's licence, verified

    def test_the_entry_names_the_round_the_msi_bundles(self):
        # #78: the MSI bundles the newest round, so the notices name it (not r3.2)
        from whispernib import models
        model = next(e for e in self.entries() if 'ggml-whisper-turbo-zhtw' in e.name)
        self.assertIn(models.bundle_asset().file[len('ggml-'):-len('-q8_0.bin')], model.name)
        self.assertEqual(model.version, models.NEWEST.key)
        self.assertEqual(notices.MODEL_CARD_URL, models.NEWEST.card)
        self.assertEqual(len([e for e in self.entries() if 'ggml-whisper-turbo-zhtw' in e.name]), 1)

    def test_the_renamed_model_card_and_the_pointer_at_the_old_path(self):
        # #42: the r3.2 card moved; 0.2.0's About page links to the old path, which stays as a
        # pointer. #78, #152, #177: the notices link the newest round's card, r7.1's
        self.assertEqual(notices.MODEL_CARD_PATH, 'docs/models/whisper-turbo-zhtw-r7.1.md')
        self.assertEqual(notices.MODEL_CARD_URL,
                         'https://github.com/iblislin/whisper-nib/blob/main/'
                         'docs/models/whisper-turbo-zhtw-r7.1.md')
        with open(os.path.join(REPO, 'docs', 'models', 'breeze-turbo-r32.md'), encoding='utf-8') as f:
            pointer = f.read()
        self.assertIn('(whisper-turbo-zhtw-r3.2.md)', pointer)
        self.assertLess(len(pointer.splitlines()), 20, 'a pointer, not a second copy of the card')
        with open(os.path.join(REPO, 'docs', 'models', 'whisper-turbo-zhtw-r3.2.md'),
                  encoding='utf-8') as f:
            card = f.read()
        self.assertIn('## 舊名稱', card)
        self.assertIn('ggml-breeze-turbo-r32-q8_0.bin', card)

    def test_the_model_card_says_breeze_asr_25_is_not_the_base(self):
        with open(os.path.join(REPO, notices.MODEL_CARD_PATH), encoding='utf-8') as f:
            card = f.read()
        self.assertIn('openai/whisper-large-v3-turbo', card)
        flat = ' '.join(card.split())           # the sentence wraps in the file
        self.assertIn('**不是** MediaTek 的 Breeze-ASR-25，也不是從它衍生的', flat)
        self.assertIn("It is not MediaTek's Breeze-ASR-25 and not derived from it", flat)
        self.assertIn('Licence of the weights: Apache-2.0', flat)   # what MODEL_CARD_LICENCE says

    def test_breeze_asr_25_is_not_listed_as_shipped_or_as_a_training_source(self):
        for e in self.entries():
            self.assertNotIn('training reference', e.name)
            self.assertFalse(e.name.startswith('Model: MediaTek-Research/Breeze-ASR-25'), e.name)
        model = next(e for e in self.entries() if 'ggml-whisper-turbo-zhtw-r7.1' in e.name)
        self.assertIn('not derived from MediaTek Breeze-ASR-25', model.name)

    def test_the_entry_says_real_speech_only_and_the_r4_synthetic_speech_is_not_repeated(self):
        # #152, #177: r6 and r7.1 were trained on real speech only (model card,
        # train-data-licences.md); r3.2 and r4 had BreezyVoice synthetic speech, which must not be
        # said of the bundled round
        model = next(e for e in self.entries() if 'ggml-whisper-turbo-zhtw' in e.name)
        self.assertIn('human speech only, no synthetic speech', model.name)
        for text in (model.name, model.licence):
            self.assertNotIn('BreezyVoice', text)
            self.assertNotIn('CosyVoice', text)
        with open(os.path.join(REPO, notices.MODEL_CARD_PATH), encoding='utf-8') as f:
            card = f.read()
        self.assertIn('沒有使用任何合成語音', card)          # the card says the same

    def test_the_r6_card_moved_and_the_old_path_stays_as_a_pointer(self):
        # #152: the published Hugging Face cards and the GitHub release link to
        # docs/model-cards/whisper-turbo-zhtw-r6.md; the card itself is with the other published ones
        old = os.path.join(REPO, 'docs', 'model-cards', 'whisper-turbo-zhtw-r6.md')
        with open(old, encoding='utf-8') as f:
            pointer = f.read()
        self.assertIn('(../models/whisper-turbo-zhtw-r6.md)', pointer)
        self.assertLess(len(pointer.splitlines()), 20, 'a pointer, not a second copy of the card')
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(old), '..', 'models',
                                                    'whisper-turbo-zhtw-r6.md')))

    def test_silero_vad_states_its_verified_licence(self):
        from whispernib import models
        silero = next(e for e in self.entries() if 'Silero' in e.name)
        self.assertTrue(silero.licence.startswith('MIT'), silero.licence)
        self.assertIn(models.VAD_FILE, silero.name)         # the file that the packages carry (#306)

    def test_the_mit_models_quote_their_full_text(self):
        # MIT's one condition: the copyright and permission notice go with every copy. The MSI
        # ships the Silero VAD and weights derived from OpenAI's, so both texts are quoted in full.
        expected = {'Silero': 'Copyright (c) 2020-present Silero Team',
                    'whisper-large-v3-turbo': 'Copyright (c) 2022 OpenAI',
                    'Whisper tokenizer': 'Copyright (c) 2022 OpenAI',
                    'ggml-whisper-turbo-zhtw-r7.1': 'Copyright (c) 2022 OpenAI'}
        for key, copyright_line in expected.items():
            entry = next(e for e in self.entries() if key in e.name)
            texts = dict(entry.texts)
            self.assertIn('LICENSE', texts, entry.name)
            self.assertIn(copyright_line, texts['LICENSE'], entry.name)
            self.assertIn('Permission is hereby granted, free of charge', texts['LICENSE'], entry.name)

    def test_a_model_entry_without_its_text_is_a_problem(self):
        bare = notices.Entry('Model: Silero VAD (ggml-silero-v6.0.0.bin)', 'v6.0.0', 'MIT', [], '')
        self.assertTrue(notices.hand_problems([bare]))


class ThemeLicences(unittest.TestCase):
    """#41: the theme's values come from Semantic UI 2.5.0 and Fomantic-UI 2.9.4 CSS; the notices
    quote their MIT texts from src/whispernib/ui/LICENSES/, not a one-line paraphrase."""

    SEMANTIC = 'Semantic UI (semantic-ui-css)'
    FOMANTIC = 'Fomantic-UI (fomantic-ui-css)'

    def entries(self, repo=REPO):
        return {e.name: e for e in notices.hand_entries(None, 'v1.9.6', None, repo)}

    def test_both_entries_quote_the_mit_text_from_the_repo(self):
        names = self.entries()
        semantic = dict(names[self.SEMANTIC].texts)
        self.assertIn('Copyright (c) 2015 Semantic Org', semantic['LICENSE'])
        self.assertIn('Permission is hereby granted, free of charge', semantic['LICENSE'])
        fomantic = dict(names[self.FOMANTIC].texts)
        self.assertIn('Permission is hereby granted, free of charge', fomantic['LICENSE.md'])
        self.assertIn('Copyright 2025 Contributors', fomantic['copyright'])

    def test_the_texts_are_rendered(self):
        text = notices.render([], list(self.entries().values()))
        self.assertIn(self.SEMANTIC + ' 2.5.0 -- LICENSE', text)
        self.assertIn(self.FOMANTIC + ' 2.9.4 -- LICENSE.md', text)

    def test_a_missing_theme_licence_file_is_a_problem(self):
        empty_repo = tempfile.mkdtemp()     # no src/whispernib/ui/LICENSES/ in it
        problems = notices.hand_problems(list(self.entries(empty_repo).values()))
        self.assertTrue(any(self.SEMANTIC in p for p in problems), problems)
        self.assertTrue(any(self.FOMANTIC in p for p in problems), problems)    # copyright note alone is not enough

    def test_with_the_files_present_neither_is_a_problem(self):
        problems = notices.hand_problems(list(self.entries().values()))
        self.assertFalse([p for p in problems if 'UI' in p], problems)


class FomanticQtEntry(unittest.TestCase):
    """#16 Task A1: the notices list fomantic-qt from its wheel's own metadata. Its NOTICE names
    the Fomantic-UI, Lato, Phosphor and Noto works the wheel carries, so no hand entry is needed;
    these tests read the REAL installed wheel and the real lock."""

    def locked(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            return [p for p in notices.lock_packages(f.read()) if p[0] == 'fomantic-qt']

    def test_the_real_lock_lists_it_for_the_msi(self):
        self.assertEqual(len(self.locked()), 1)

    def test_entry_carries_its_notice(self):
        entries, problems = notices.collect(self.locked())
        self.assertEqual(problems, [])
        text = notices.render(entries, [])
        self.assertIn('fomantic-qt ' + self.locked()[0][1], text)
        self.assertIn('Apache License', text)               # its LICENSE
        self.assertIn('SIL Open Font License', text)        # its NOTICE: Lato and the Noto fonts
        self.assertIn('Lato', text)
        self.assertIn('Phosphor', text)
        self.assertIn('Fomantic-UI 2.9.4', text)
        names = [name for e in entries for name, _body in e.texts]
        self.assertTrue(any('NOTICE' in n for n in names), names)


class CredentialStorePackages(unittest.TestCase):
    """#48 P1: keyring and what it needs on Windows are in the MSI's notices with licence texts.
    The Linux-only backends (SecretStorage, jeepney, cryptography) are in the lock for Linux
    and are not shipped in the MSI. pywin32-ctypes (BSD-3-Clause, LICENSE.txt in its wheel's
    dist-info, read from the locked wheel) is not installed on Linux, so only its lock line is
    checked here; the rest are read from the real installed distributions."""
    WINDOWS = ('keyring', 'jaraco-classes', 'jaraco-context', 'jaraco-functools', 'more-itertools',
               'pywin32-ctypes')
    LINUX_ONLY = ('secretstorage', 'jeepney', 'cryptography')

    def locked(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            return notices.lock_packages(f.read())

    def test_the_msi_lists_keyring_and_its_windows_dependencies(self):
        names = [n for n, _v in self.locked()]
        for name in self.WINDOWS:
            self.assertIn(name, names)

    def test_the_msi_does_not_list_the_linux_only_backends(self):
        names = [n for n, _v in self.locked()]
        for name in self.LINUX_ONLY:
            self.assertNotIn(name, names)

    def test_each_installed_one_has_a_licence_and_a_text_and_needs_no_fallback(self):
        mine = [p for p in self.locked() if p[0] in self.WINDOWS and p[0] != 'pywin32-ctypes']
        self.assertEqual(len(mine), len(self.WINDOWS) - 1)
        entries, problems = notices.collect(mine, fallbacks={}, overrides={})
        self.assertEqual(problems, [])
        for entry in entries:
            # License-Expression 'MIT'; jaraco.classes has only the classifier "MIT License"
            self.assertIn(entry.licence, ('MIT', 'MIT License'), entry)
            self.assertTrue(entry.texts, entry)


class Comtypes(unittest.TestCase):
    """#85: comtypes (MIT; its wheel carries LICENSE.txt in dist-info/licenses) is in the MSI, so in
    its notices, and in nothing for Linux. It cannot be imported on Linux and is not installed there:
    its text is collected by `ci.py notices` on the Windows runner, which fails without one."""

    def locked(self, system):
        with open(os.path.join(REPO, 'packaging', system, 'requirements.txt'), encoding='utf-8') as f:
            return f.read()

    def test_the_msi_lists_it_and_the_appimage_does_not_know_it(self):
        self.assertIn(('comtypes', '1.5.0'), notices.lock_packages(self.locked('windows')))
        self.assertIn('jeepney', self.locked('linux'), 'control')
        self.assertNotIn('comtypes', self.locked('linux'))

    def test_it_needs_no_fallback_text(self):
        self.assertNotIn('comtypes', notices.FALLBACKS)


if __name__ == '__main__':
    unittest.main()
