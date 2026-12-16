# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#139: the first install's two pages and the desktop shortcut, read from
packaging/windows/WhisperWriter.wxs, the pages' C source and the workflow.

What Windows Installer does with them is proved on the Windows runner
(packaging/windows/first_install_ci.py); here are the conditions as a decision table, and the
structural rules whose breaking would only show on an update months later.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = os.path.join(REPO, 'packaging', 'windows')
sys.path.insert(0, WINDOWS)
sys.path.insert(0, os.path.join(REPO, 'src'))

import ci  # noqa: E402
import first_install_ci as fi  # noqa: E402
import msi_ui  # noqa: E402

WIX = '{http://wixtoolset.org/schemas/v4/wxs}'


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


def evaluate(condition, props):
    """A Windows Installer condition over `props` (unset = missing): NOT, AND, OR, parentheses, a
    bare property, `property = integer`. Anything else raises, so a condition of another shape
    cannot pass unnoticed."""
    tokens = re.findall(r'\(|\)|=|[A-Za-z_][A-Za-z0-9_]*|\d+|\S', condition)

    def take(expected=None):
        token = tokens.pop(0) if tokens else None
        if expected and token != expected:
            raise ValueError(f'expected {expected!r}, got {token!r} in {condition!r}')
        return token

    def factor():
        token = take()
        if token == 'NOT':
            return not factor()
        if token == '(':
            value = either()
            take(')')
            return value
        if not token or not re.fullmatch(r'[A-Za-z_]\w*', token) or token in ('AND', 'OR'):
            raise ValueError(f'unexpected {token!r} in {condition!r}')
        if tokens[:1] == ['=']:
            take()
            number = take()
            if not number or not number.isdigit():
                raise ValueError(f'only integers are compared here: {condition!r}')
            return props.get(token) == number
        return bool(props.get(token))

    def both():
        value = factor()
        while tokens[:1] == ['AND']:
            take()
            value = factor() and value
        return value

    def either():
        value = both()
        while tokens[:1] == ['OR']:
            take()
            value = both() or value
        return value
    result = either()
    if tokens:
        raise ValueError(f'left over {tokens} in {condition!r}')
    return result


def wxs_text():
    return read('packaging', 'windows', 'WhisperWriter.wxs')


class Package:
    """The .wxs with its preprocessor defines expanded, and what the cases below ask of it."""

    def __init__(self, text=None):
        text = wxs_text() if text is None else text
        self.defines = dict(re.findall(r'<\?define (\w+) = "([^"]*)" \?>', text))
        for name, value in self.defines.items():
            text = text.replace(f'$(var.{name})', value)
        self.root = ET.fromstring(text.encode('utf-8'))
        self.components = {c.get('Id'): c for c in self.root.iter(f'{WIX}Component')}

    def all(self, tag):
        return list(self.root.iter(WIX + tag))

    def one(self, tag, ident):
        (found,) = [e for e in self.all(tag) if e.get('Id') == ident]
        return found

    def ui_actions(self):
        return {c.get('Action'): c for seq in self.all('InstallUISequence') for c in seq}

    def install(self, props):
        """(writes the shortcut, owns it afterwards) for one install with these properties."""
        write = evaluate(self.one('SetProperty', 'WriteDesktopShortcut').get('Condition'), props)
        props = dict(props, WriteDesktopShortcut='1' if write else None)
        return tuple(evaluate(self.components[c].get('Condition'), props)
                     for c in ('DesktopShortcut', 'DesktopShortcutOwner'))

    def shows_a_page(self, props):
        return tuple(evaluate(self.ui_actions()[a].get('Condition'), props)
                     for a in ('ShowFirstInstallPage', 'ShowInstalledPage'))


DESKTOP = {'DESKTOPFOLDERFOUND': 'C:\\Users\\x\\Desktop\\'}
LINK = dict(DESKTOP, DESKTOPLINKFOUND='C:\\Users\\x\\Desktop\\WhisperNib.lnk')
MARK = {'DESKTOPSHORTCUTMARKER': '#1'}
ASKED = {'DESKTOPSHORTCUT': '1'}
UPGRADE = {'WIX_UPGRADE_DETECTED': '{X}'}
BY_HAND = {'UILevel': '5'}


class Evaluator(unittest.TestCase):
    def test_precedence_and_refusals(self):
        self.assertTrue(evaluate('A OR B AND C', {'A': '1'}))
        self.assertFalse(evaluate('(A OR B) AND C', {'A': '1'}))
        self.assertTrue(evaluate('NOT A AND B = 1', {'B': '1'}))
        self.assertFalse(evaluate('B = 1', {'B': '0'}))
        for bad in ('A AND', 'A B', 'A <> 1', 'A = "1"', '(A', 'A = &quot;1&quot;'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                evaluate(bad, {})


class DesktopShortcut(unittest.TestCase):
    def setUp(self):
        self.package = Package()

    def test_the_decision_table(self):
        for what, props, expected in (
                ('first install, ticked or DESKTOPSHORTCUT=1', {**DESKTOP, **ASKED}, (True, True)),
                ('first install, silent, not asked', DESKTOP, (False, False)),
                ('first install, DESKTOPSHORTCUT=0', {**DESKTOP, 'DESKTOPSHORTCUT': '0'}, (False, False)),
                ("first install, the user's own WhisperNib.lnk is there", {**LINK, **ASKED}, (False, False)),
                ('first install, the desktop is out of reach', ASKED, (False, False)),
                ('first install after a leftover mark', {**DESKTOP, **MARK}, (False, False)),
                ('update, the shortcut is there', {**LINK, **MARK, **UPGRADE}, (False, True)),
                ('update, the user deleted or renamed it', {**DESKTOP, **MARK, **UPGRADE}, (False, False)),
                ('update, the desktop is out of reach', {**MARK, **UPGRADE}, (False, True)),
                ("update, the user's own shortcut", {**LINK, **UPGRADE}, (False, False)),
                ('update, no shortcut', {**DESKTOP, **UPGRADE}, (False, False)),
                ('update given the property', {**DESKTOP, **ASKED, **UPGRADE}, (False, False)),
                ('update given the property, deleted', {**DESKTOP, **MARK, **ASKED, **UPGRADE}, (False, False)),
                ('an older MSI over a newer one', {**DESKTOP, **ASKED, 'WIX_DOWNGRADE_DETECTED': '{X}'},
                 (False, False))):
            with self.subTest(what):
                self.assertEqual(self.package.install(props), expected)

    def test_the_searches_look_where_windows_says_the_desktop_is(self):
        folder = self.package.one('Property', 'DESKTOPFOLDERFOUND').find(f'{WIX}DirectorySearch')
        self.assertEqual((folder.get('Path'), folder.get('Depth')), ('[DesktopFolder]', '0'))
        link = self.package.one('Property', 'DESKTOPLINKFOUND').find(f'{WIX}DirectorySearch')
        self.assertEqual((link.get('Path'), link.get('Depth')), ('[DesktopFolder]', '0'))
        self.assertEqual(link.find(f'{WIX}FileSearch').get('Name'), ci.SHORTCUT_NAME)
        mark = self.package.one('Property', 'DESKTOPSHORTCUTMARKER').find(f'{WIX}RegistrySearch')
        self.assertEqual((mark.get('Root'), mark.get('Key'), mark.get('Name')),
                         ('HKCU', ci.APP_REG_KEY, fi.DESKTOP_MARKER_VALUE))

    def test_the_decision_is_made_after_the_searches_and_cannot_be_set_from_outside(self):
        action = self.package.one('SetProperty', 'WriteDesktopShortcut')
        self.assertEqual((action.get('After'), action.get('Sequence')), ('AppSearch', 'execute'))
        # a public property is all upper case; only those are taken from a command line
        self.assertNotEqual(action.get('Id'), action.get('Id').upper())

    def test_the_public_property_has_no_default(self):
        prop = self.package.one('Property', fi.DESKTOP_PROPERTY)
        self.assertIsNone(prop.get('Value'))
        self.assertEqual(prop.get('Secure'), 'yes')

    def test_no_product_owns_the_file_so_no_update_removes_it(self):
        c = self.package.components['DesktopShortcut']
        self.assertEqual(c.get('Guid'), '', 'a component with an id is removed by RemoveExistingProducts')
        shortcut = c.find(f'{WIX}Shortcut')
        self.assertEqual(shortcut.get('Name') + '.lnk', ci.SHORTCUT_NAME)
        self.assertEqual(shortcut.get('Target'), '[INSTALLFOLDER]' + ci.APP_EXE)
        self.assertIsNone(shortcut.get('Icon'), "the installer's icon file goes with the product code")

    def test_a_real_uninstall_deletes_it_and_an_update_does_not(self):
        owner = self.package.components['DesktopShortcutOwner']
        (remove,) = self.package.all('RemoveFile')
        self.assertIs(remove, owner.find(f'{WIX}RemoveFile'))
        self.assertEqual((remove.get('Name'), remove.get('On')), (ci.SHORTCUT_NAME, 'uninstall'))
        folder = self.package.one('SetProperty', remove.get('Property'))
        self.assertEqual(folder.get('Value'), '[DesktopFolder]')
        condition = folder.get('Condition')
        self.assertTrue(evaluate(condition, {**LINK, 'REMOVE': 'ALL'}))
        self.assertFalse(evaluate(condition, {**LINK, 'REMOVE': 'ALL', 'UPGRADINGPRODUCTCODE': '{Y}'}),
                         'a newer MSI is removing this product')
        self.assertFalse(evaluate(condition, {'REMOVE': 'ALL'}),
                         'a desktop out of reach would fail the uninstall')
        self.assertFalse(evaluate(condition, LINK))

    def test_both_components_write_the_mark_the_search_reads_under_hkcu(self):
        for ident in ('DesktopShortcut', 'DesktopShortcutOwner'):
            value = self.package.components[ident].find(f'{WIX}RegistryValue')
            self.assertEqual((value.get('Root'), value.get('Key'), value.get('Name'), value.get('KeyPath')),
                             ('HKCU', ci.APP_REG_KEY, fi.DESKTOP_MARKER_VALUE, 'yes'))

    def test_the_desktop_is_no_directory_of_the_package(self):
        # a Directory is resolved on every install: an unreachable desktop then fails even an update
        ids = [d.get('Id') for tag in ('StandardDirectory', 'Directory', 'DirectoryRef') for d in self.package.all(tag)]
        self.assertIn('LocalAppDataFolder', ids)                                  # control
        self.assertNotIn('DesktopFolder', ids)
        to_desktop = [(s.get('Id'), s.get('Condition'), s.get('Sequence')) for s in self.package.all('SetDirectory')
                      if 'Desktop' in s.get('Value')]
        self.assertEqual(to_desktop, [('DesktopLinkFolder', 'WriteDesktopShortcut', 'execute')])

    def test_the_ids_of_the_older_components_are_unchanged(self):
        guids = {k: c.get('Guid') for k, c in self.package.components.items()}
        self.assertEqual(guids['StartMenuShortcut'], '0e6f2b8a-4c1d-4b7e-8f35-9d2a6c71e4b0')
        self.assertEqual(guids['LegacyPathShim'], '5b0f3c52-8d3e-4f6a-9a71-2c4e8b1d7e93')
        self.assertEqual(guids['DesktopShortcutOwner'], '7c1e9d04-3b62-4a58-9f0e-6d85b1a2c7f3')
        feature = [r.get('Id') for r in self.package.one('Feature', 'Main').iter(f'{WIX}ComponentRef')]
        self.assertEqual(sorted(feature), sorted(self.package.components))


class Pages(unittest.TestCase):
    def setUp(self):
        self.package = Package()

    def test_who_sees_the_pages(self):
        both, none = (True, True), (False, False)
        for what, props, expected in (
                ('a first install by hand', BY_HAND, both),
                ('msiexec /qr', {'UILevel': '4'}, none),
                ('an older version, another variant or an old WhisperWriter is there', {**BY_HAND, **UPGRADE}, none),
                ('a newer version is there', {**BY_HAND, 'WIX_DOWNGRADE_DETECTED': '{X}'}, none),
                ('the same MSI again', {**BY_HAND, 'Installed': '00:00:00'}, none)):
            with self.subTest(what):
                self.assertEqual(self.package.shows_a_page(props), expected)

    def test_they_run_only_in_the_sequence_that_silent_installs_skip(self):
        executed = [c.get('Action') for seq in self.package.all('InstallExecuteSequence') for c in seq]
        self.assertEqual(executed, ['RelaunchApp'])
        ui = self.package.ui_actions()
        self.assertEqual(sorted(ui), ['CancelFirstInstall', 'ShowFirstInstallPage', 'ShowInstalledPage'])
        self.assertEqual(ui['ShowFirstInstallPage'].get('Before'), 'CancelFirstInstall')
        self.assertEqual(ui['CancelFirstInstall'].get('Before'), 'ExecuteAction')
        self.assertEqual(ui['ShowInstalledPage'].get('After'), 'ExecuteAction')

    def test_a_page_that_fails_never_stops_the_install_and_cancel_does(self):
        returns = {a.get('Id'): a.get('Return') for a in self.package.all('CustomAction') if a.get('BinaryRef')}
        self.assertEqual(returns, {'ShowFirstInstallPage': 'ignore', 'ShowInstalledPage': 'ignore',
                                   'CancelFirstInstall': 'check'})
        self.assertEqual(self.package.ui_actions()['CancelFirstInstall'].get('Condition'), 'FirstInstallCancelled')

    def test_the_package_has_no_dialogs_of_its_own(self):
        # An MSI with a Dialog table loses Windows Installer's own progress window: an update by
        # hand then shows nothing (measured on windows-2022, #139).
        for tag in ('UI', 'UIRef', 'Dialog', 'DialogRef', 'EmbeddedUI', 'TextStyle'):
            self.assertEqual(self.package.all(tag), [], tag)
        self.assertNotIn('schemas/v4/wxs/ui', wxs_text())

    def test_the_relaunch_is_as_it_was(self):
        (relaunch,) = [c for c in self.package.all('Custom') if c.get('Action') == 'RelaunchApp']
        self.assertEqual(relaunch.get('Condition'), 'WWRELAUNCH = "1" AND NOT Installed AND NOT REMOVE')


class Source(unittest.TestCase):
    """firstinstall/FirstInstallPages.c against the .wxs and the checks of first_install_ci.py."""

    def setUp(self):
        self.text = read('packaging', 'windows', 'firstinstall', 'FirstInstallPages.c')
        code = re.sub(r'/\*.*?\*/', '', self.text, flags=re.DOTALL)
        self.strings = re.findall(r'L"((?:[^"\\]|\\.)*)"', re.sub(r'"\s*\n\s*L"', '', code))

    def test_the_pages_say_what_ci_looks_for(self):
        for want in (fi.PAGE_TITLE, fi.PAGE_HEADING.format(version='%s'), fi.PAGE_DONE_HEADING.format(version='%s'),
                     fi.PAGE_INSTALL, fi.PAGE_CANCEL, fi.PAGE_FINISH, fi.PAGE_OPEN_START, fi.PAGE_OPEN_DESKTOP,
                     fi.PAGE_CHECK_BOX + '(&D)'):
            self.assertIn(want, self.strings)
        joined = '\n'.join(self.strings)
        for want in (fi.PAGE_PER_USER, fi.PAGE_LINK_FAILED, fi.PAGE_LINK_THERE):
            self.assertIn(want, joined)

    def test_the_compiler_is_told_the_source_is_utf_8(self):
        # without it cl reads the zh-TW texts in the runner's ANSI code page
        self.assertIn(' /utf-8 ', read('packaging', 'windows', 'firstinstall', 'build.ps1'))

    def test_every_action_of_the_wxs_is_exported(self):
        exports = read('packaging', 'windows', 'firstinstall', 'FirstInstallPages.def').split('EXPORTS')[1].split()
        entries = [a.get('DllEntry') for a in Package().all('CustomAction') if a.get('DllEntry')]
        self.assertEqual(sorted(entries), sorted(exports))
        for name in exports:
            self.assertIn(f'UINT __stdcall {name}(MSIHANDLE install)', self.text)

    def test_the_properties_it_reads_and_sets_are_the_ones_of_the_wxs(self):
        package = Package()
        known = {p.get('Id') for p in package.all('Property')} | {'ProductVersion', 'ProductName', 'INSTALLFOLDER',
                                                                 'FirstInstallCancelled'}
        used = re.findall(r'(?:property|has_property|MsiSetPropertyW)\(install, L"(\w+)"', self.text)
        self.assertIn(fi.DESKTOP_PROPERTY, used)
        self.assertLessEqual(set(used), known)
        self.assertIn(f'SHORTCUT_FILE L"{ci.SHORTCUT_NAME}"', self.text)

    def test_the_files_carry_the_licence_header(self):
        for name in ('FirstInstallPages.c', 'FirstInstallPages.rc', 'FirstInstallPages.def', 'build.ps1', 'uia.ps1'):
            head = read('packaging', 'windows', 'firstinstall', name)[:200]
            self.assertIn('Copyright 2026 Iblis Lin <iblis@apache.org>', head, name)
            self.assertIn('SPDX-License-Identifier: Apache-2.0', head, name)


class Workflow(unittest.TestCase):
    def setUp(self):
        import yaml
        self.steps = yaml.safe_load(read('.github', 'workflows', 'windows-msi.yml'))['jobs']['msi']['steps']
        self.names = [s.get('name') for s in self.steps]

    def run_of(self, name):
        return self.steps[self.names.index(name)]['run']

    def test_every_msi_is_built_with_the_pages(self):
        builds = [s['run'] for s in self.steps if 'wix build ' in s.get('run', '')]
        self.assertEqual(len(builds), 4)               # q8_0, app, f16, the newer one of the update test
        for run in builds:
            self.assertIn('-d "PagesPath=$env:PAGES_DLL"', run)
        self.assertLess(self.names.index('Build the first-install pages'), self.names.index('Build the q8_0 MSI'))

    def test_ice_runs_on_both_variants_with_five_suppressions(self):
        run = self.run_of('Validate the MSIs (ICE)')
        self.assertIn("'q8_0', 'app'", run)
        self.assertIn('-wx', run)
        self.assertEqual(re.findall(r'-sice (\w+)', run), ['ICE38', 'ICE60', 'ICE61', 'ICE64', 'ICE91'])

    def test_the_tests_run_after_the_in_app_update_and_before_the_release(self):
        order = [self.names.index(n) for n in (
            'In-app update from a local MSI (msiexec, relaunch, outcome, no PowerShell)',
            'Desktop shortcut (silent installs, updates, uninstall, redirected desktop)',
            "The first install's pages (and none for an update)",
            'Upgrade from the previous public release (app-only and full MSI)',
            'Publish the MSIs, source zip, checksums and notes')]
        self.assertEqual(order, sorted(order))
        self.assertIn('--shots logs/first-install', self.run_of("The first install's pages (and none for an update)"))


class Checks(unittest.TestCase):
    """The judgements of first_install_ci.py that need no Windows."""

    def test_desktop_problem(self):
        mark, other = (b'x', 1), (b'x', 2)
        for found, found_marker, link, marker, good in (
                (None, None, None, False, True), (mark, 1, True, True, True), (mark, 1, mark, True, True),
                (None, 1, None, True, True), (mark, None, mark, False, True),
                (mark, None, None, False, False),                                   # one appeared
                (None, 1, True, True, False), (None, 1, mark, True, False),         # one is gone
                (other, 1, mark, True, False),                                      # written again
                (mark, None, mark, True, False), (mark, 1, mark, False, False)):    # the wrong owner
            with self.subTest(found=found, marker=found_marker, link=link, want=marker):
                self.assertEqual(fi.desktop_problem(found, found_marker, link, marker) is None, good)

    def test_no_page_problem(self):
        own = ('WhisperNib (app)', '#32770', (('Static', 'Please wait'), (fi.PROGRESS_BAR, '')))
        page = (fi.PAGE_TITLE, '#32770', (('Button', fi.PAGE_INSTALL),))
        preparing = (fi.INSTALLER_TITLE, '#32770', (('Static', 'Preparing to install...'),))
        self.assertIsNone(fi.no_page_problem([preparing, own], progress=True))
        self.assertIsNone(fi.no_page_problem([], progress=False))
        self.assertIn('progress', fi.no_page_problem([], progress=True))
        self.assertIn(fi.PAGE_TITLE, fi.no_page_problem([own, page], progress=True))

    def test_the_png_writer(self):
        import struct
        import zlib
        data = msi_ui.png(2, 1, bytes((255, 0, 0, 0, 0, 255)))
        self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(struct.unpack('>II', data[16:24]), (2, 1))
        start = data.index(b'IDAT') + 4
        self.assertEqual(zlib.decompress(data[start:data.index(b'IEND') - 8]), b'\0\xff\0\0\0\0\xff')


class Mutations(unittest.TestCase):
    """The decision table notices the mistakes that would matter."""

    def package(self, old, new):
        text = wxs_text()
        self.assertIn(old, text)
        return Package(text.replace(old, new))

    def test_a_first_install_rule_that_forgets_the_older_product(self):
        package = self.package('NOT Installed AND NOT WIX_UPGRADE_DETECTED AND', 'NOT Installed AND')
        self.assertEqual(package.shows_a_page({**BY_HAND, **UPGRADE}), (True, True))
        self.assertEqual(package.install({**DESKTOP, **ASKED, **UPGRADE}), (True, True))

    def test_an_owner_that_ignores_a_deleted_shortcut(self):
        package = self.package('(DESKTOPLINKFOUND OR NOT DESKTOPFOLDERFOUND)', '(DESKTOPFOLDERFOUND)')
        self.assertEqual(package.install({**DESKTOP, **MARK, **UPGRADE}), (False, True))


if __name__ == '__main__':
    unittest.main()
