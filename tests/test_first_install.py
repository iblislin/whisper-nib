# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#139: the dialogs of an install by hand and the desktop shortcut, read from
packaging/windows/WhisperWriter.wxs and the workflow.

What Windows Installer does with them is proved on the Windows runner
(packaging/windows/first_install_ci.py); here are the conditions as a decision table, and the
structural rules whose breaking would only show on an update months later.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import re
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = os.path.join(REPO, 'packaging', 'windows')
sys.path.insert(0, WINDOWS)
sys.path.insert(0, os.path.join(REPO, 'src'))

import ci  # noqa: E402
import first_install_ci as fi  # noqa: E402
import windows_workflow  # noqa: E402
import msi_ui  # noqa: E402

WIX = '{http://wixtoolset.org/schemas/v4/wxs}'


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


def evaluate(condition, props):
    """A Windows Installer condition over `props` (unset = missing): NOT, AND, OR, parentheses, a
    bare property, `property = integer` and `<>`. Anything else raises, so a condition of another
    shape cannot pass unnoticed."""
    tokens = re.findall(r'\(|\)|=|<>|[A-Za-z_][A-Za-z0-9_]*|\d+|\S', condition)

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
        if tokens[:1] in (['='], ['<>']):
            equal = take() == '='
            number = take()
            if not number or not number.isdigit():
                raise ValueError(f'only integers are compared here: {condition!r}')
            return (props.get(token) == number) == equal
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

    def scheduled(self, tag, key, sequence='InstallUISequence'):
        """{action or dialog: its element} of the sequence."""
        return {e.get(key): e for seq in self.all(sequence) for e in seq.iter(WIX + tag)}

    def dialog(self, ident):
        """{control: element} of a dialog."""
        return {c.get('Id'): c for c in self.one('Dialog', ident).iter(f'{WIX}Control')}

    def install(self, props):
        """(writes the shortcut, owns it afterwards) for one install with these properties."""
        write = evaluate(self.one('SetProperty', 'WriteDesktopShortcut').get('Condition'), props)
        props = dict(props, WriteDesktopShortcut='1' if write else None)
        return tuple(evaluate(self.components[c].get('Condition'), props)
                     for c in ('DesktopShortcut', 'DesktopShortcutOwner'))

    def shows_a_page(self, props):
        shown = self.scheduled('Show', 'Dialog')
        return tuple(evaluate(shown[d].get('Condition'), props) for d in ('FirstInstallDlg', 'InstalledDlg'))

    def check_box(self, props):
        """DESKTOPSHORTCUT as the first page finds it: ticked when it is set to anything."""
        actions = self.scheduled('Custom', 'Action')
        for name in ('TickDesktopShortcut', 'ClearDesktopShortcut'):
            if evaluate(actions[name].get('Condition'), props):
                props = dict(props, DESKTOPSHORTCUT=self.one('CustomAction', name).get('Value') or None)
        return props.get('DESKTOPSHORTCUT')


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
        self.assertTrue(evaluate('B <> 1', {'B': '0'}))
        self.assertFalse(evaluate('B <> 1', {'B': '1'}))
        for bad in ('A AND', 'A B', 'A > 1', 'A = "1"', '(A', 'A = &quot;1&quot;'):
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
                ('an older version, another variant or an old WhisperWriter is there', {**BY_HAND, **UPGRADE}, none),
                ('a newer version is there', {**BY_HAND, 'WIX_DOWNGRADE_DETECTED': '{X}'}, none),
                ('the same MSI again', {**BY_HAND, 'Installed': '00:00:00'}, none)):
            with self.subTest(what):
                self.assertEqual(self.package.shows_a_page(props), expected)

    def test_no_native_code_runs_in_the_installer(self):
        # the maintainer's decision (2026-12-16): no custom action DLL or EXE, because of antivirus
        # false positives (#77); the one program the MSI starts is the installed one
        for action in self.package.all('CustomAction'):
            self.assertIsNone(action.get('BinaryRef'), action.get('Id'))
            self.assertIsNone(action.get('DllEntry'), action.get('Id'))
        self.assertEqual([a.get('Id') for a in self.package.all('CustomAction') if a.get('ExeCommand')],
                         ['RelaunchApp', 'RelaunchAfterFailure'])
        for action in self.package.all('CustomAction'):
            if action.get('ExeCommand'):
                self.assertTrue(action.get('ExeCommand').startswith('"[INSTALLFOLDER]WhisperNib.exe"'))
        self.assertEqual([(b.get('Id'), b.get('SourceFile')) for b in self.package.all('Binary')],
                         [('WhisperNib', '$(var.IconPath)')])
        self.assertEqual(self.package.all('EmbeddedUI'), [])
        executed = list(self.package.scheduled('Custom', 'Action', 'InstallExecuteSequence'))
        self.assertEqual(executed, ['RelaunchApp', 'RelaunchAfterFailure'])

    def test_the_progress_window_is_shown_for_every_install_by_hand(self):
        # a Dialog table takes Windows Installer's own progress window away (measured, #139)
        shown = self.package.scheduled('Show', 'Dialog')
        self.assertIsNone(shown['ProgressDlg'].get('Condition'))
        self.assertEqual(shown['ProgressDlg'].get('Before'), 'ExecuteAction')
        self.assertEqual(shown['FirstInstallDlg'].get('Before'), 'ProgressDlg')
        self.assertEqual(self.package.one('Dialog', 'ProgressDlg').get('Modeless'), 'yes', 'it waits for nobody')
        bar = self.package.dialog('ProgressDlg')['Bar'].find(f'{WIX}Subscribe')
        self.assertEqual((bar.get('Event'), bar.get('Attribute')), ('SetProgress', 'Progress'))

    def test_the_progress_window_says_one_thing(self):
        controls = self.package.dialog('ProgressDlg')
        texts = {i: c for i, c in controls.items() if c.get('ShowCondition')}
        for props, want in (({}, 'Installing'), (UPGRADE, 'Updating'), ({'REMOVE': 'ALL', 'Installed': '1'}, 'Removing'),
                            ({'Installed': '1'}, 'Installing')):
            with self.subTest(want, props=props):
                self.assertEqual([i for i, c in texts.items() if evaluate(c.get('ShowCondition'), props)], [want])
        self.assertTrue(all(c.get('Hidden') == 'yes' for c in texts.values()))
        # action texts come in the package's language, English: none is shown
        self.assertEqual([s.get('Event') for s in self.package.all('Subscribe')], ['SetProgress'])

    def test_how_an_install_by_hand_ends(self):
        shown = self.package.scheduled('Show', 'Dialog')
        ends = {e.get('OnExit'): (d, e.get('Condition')) for d, e in shown.items() if e.get('OnExit')}
        self.assertEqual({k: v[0] for k, v in ends.items()},
                         {'success': 'InstalledDlg', 'cancel': 'UserExitDlg', 'error': 'FatalErrorDlg'})
        # an older MSI over a newer one says its one sentence and no more, as before
        self.assertFalse(evaluate(ends['error'][1], {'WIX_DOWNGRADE_DETECTED': '{X}'}))
        self.assertTrue(evaluate(ends['error'][1], UPGRADE))

    def test_the_dialogs_windows_installer_looks_for_by_name(self):
        ids = {d.get('Id') for d in self.package.all('Dialog')}
        self.assertLessEqual({'MsiRMFilesInUse', 'FilesInUse', 'ErrorDlg'}, ids)
        self.assertEqual(self.package.one('Property', 'ErrorDialog').get('Value'), 'ErrorDlg')
        error = self.package.one('Dialog', 'ErrorDlg')
        self.assertEqual(error.get('ErrorDialog'), 'yes')
        controls = self.package.dialog('ErrorDlg')
        # names and order are Windows Installer's: otherwise error 2814 / 2835 replaces the message
        self.assertEqual(list(controls)[0], 'ErrorText')
        self.assertEqual(sorted(controls), ['A', 'C', 'ErrorIcon', 'ErrorText', 'I', 'N', 'O', 'R', 'Y'])
        self.assertEqual({i for i, c in controls.items() if c.get('TabSkip') == 'yes'}, set('YNORIAC'))

    def test_the_question_about_the_running_program_closes_it(self):
        controls = self.package.dialog('MsiRMFilesInUse')
        ok = controls['OK']
        self.assertEqual(ok.get('Default'), 'yes')
        self.assertEqual([p.get('Event') for p in ok.iter(f'{WIX}Publish')], ['EndDialog', 'RMShutdownAndRestart'])
        self.assertEqual(controls['Text'].get('Text'), fi.IN_USE_TEXT)
        self.assertEqual(controls['List'].get('Property'), 'FileInUseProcess')

    def test_every_dialog_has_a_default_and_an_esc_button(self):
        for dialog in self.package.all('Dialog'):
            if dialog.get('Id') == 'ErrorDlg':
                continue                                           # Windows Installer picks its buttons
            buttons = [c for c in dialog.iter(f'{WIX}Control') if c.get('Type') == 'PushButton']
            for wanted in ('Default', 'Cancel'):
                with self.subTest(dialog.get('Id'), wanted=wanted):
                    self.assertEqual(len([b for b in buttons if b.get(wanted) == 'yes']), 1)

    def test_the_first_page(self):
        controls = self.package.dialog('FirstInstallDlg')
        tabbed = [i for i, c in controls.items() if c.get('Type') in ('PushButton', 'CheckBox')]
        self.assertEqual(tabbed, ['Install', 'Cancel', 'DesktopShortcut'])
        self.assertEqual(list(controls)[0], 'Install', 'the first control has the focus')
        box = controls['DesktopShortcut']
        self.assertEqual((box.get('Property'), box.get('CheckBoxValue')), (fi.DESKTOP_PROPERTY, '1'))
        for props, box_there, note in ((DESKTOP, True, False), (LINK, False, True), ({}, False, False)):
            with self.subTest(props=props):
                self.assertEqual(not evaluate(box.get('HideCondition'), props), box_there)
                self.assertEqual(evaluate(controls['DesktopLinkThere'].get('ShowCondition'), props), note)

    def test_the_box_is_ticked_unless_the_command_line_says_otherwise(self):
        self.assertEqual(self.package.check_box(BY_HAND), '1')
        self.assertEqual(self.package.check_box({**BY_HAND, 'DESKTOPSHORTCUT': '1'}), '1')
        self.assertIsNone(self.package.check_box({**BY_HAND, 'DESKTOPSHORTCUT': '0'}), 'any value is a tick')
        self.assertIsNone(self.package.check_box({'UILevel': '4'}), '/qr shows no page: nobody was asked')
        self.assertIsNone(self.package.check_box({**BY_HAND, **UPGRADE}))

    def test_the_last_page_speaks_of_the_desktop_only_when_a_shortcut_was_asked_for(self):
        controls = self.package.dialog('InstalledDlg')
        for props, want in (({**DESKTOP, **ASKED}, 'FromDesktop'), (DESKTOP, 'FromStart'), (ASKED, 'FromStart'),
                            ({**LINK, **ASKED}, 'FromStart')):
            with self.subTest(want, props=props):
                self.assertEqual([i for i in ('FromStart', 'FromDesktop')
                                  if evaluate(controls[i].get('ShowCondition'), props)], [want])

    def test_the_code_page_holds_the_texts_and_leaves_the_in_app_update_alone(self):
        # 950 holds them too, but then Windows Installer draws its own window, the one /passive
        # shows, in PMingLiU instead of the font it had (measured, #139)
        self.assertEqual(self.package.all('Package')[0].get('Codepage'), '65001')
        ours = {'Control', 'Dialog'}
        for element in self.package.root.iter():
            if element.tag.replace(WIX, '') not in ours:
                for value in element.attrib.values():
                    self.assertTrue(value.isascii(), f'{element.tag} {value!r}: only the dialogs are zh-TW')

    def test_the_dialogs_say_what_ci_looks_for(self):
        texts = {c.get('Text') for c in self.package.all('Control')} | {d.get('Title') for d in self.package.all('Dialog')}
        version = '[ProductVersion]'
        for want in (fi.PAGE_TITLE, r'{\UiTitle}' + fi.PAGE_HEADING.format(version=version),
                     r'{\UiTitle}' + fi.PAGE_DONE_HEADING.format(version=version), fi.PAGE_CHECK_BOX, fi.PAGE_INSTALL,
                     fi.PAGE_CANCEL, fi.PAGE_FINISH, fi.PAGE_PER_USER, fi.PAGE_OPEN_START, fi.PAGE_OPEN_DESKTOP,
                     fi.PAGE_LINK_THERE, fi.PROGRESS_UPDATING.format(version=version), fi.STOP_GO_ON, fi.STOP_YES,
                     fi.CLOSE, fi.CANCELLED_TEXT, fi.MESSAGE_OK, fi.IN_USE_TEXT):
            self.assertIn(want, texts)

    def test_the_relaunch_is_as_it_was(self):
        (relaunch,) = [c for c in self.package.all('Custom') if c.get('Action') == 'RelaunchApp']
        self.assertEqual(relaunch.get('Condition'), 'WWRELAUNCH = "1" AND NOT Installed AND NOT REMOVE')


class Workflow(unittest.TestCase):
    def setUp(self):
        import yaml
        self.steps = windows_workflow.steps(yaml.safe_load(read('.github', 'workflows', 'windows-msi.yml')))
        self.names = [s.get('name') for s in self.steps]

    def run_of(self, name):
        return self.steps[self.names.index(name)]['run']

    def test_every_msi_comes_from_the_one_wxs_and_no_wix_extension(self):
        builds = [s['run'] for s in self.steps if 'wix build ' in s.get('run', '')]
        self.assertEqual(len(builds), 4)               # q8_0, app, f16, the newer one of the update test
        for run in builds:
            self.assertIn('wix build packaging/windows/WhisperWriter.wxs', run)
            self.assertNotIn(' -ext ', run)

    def test_ice_runs_on_both_variants_with_five_suppressions(self):
        run = self.run_of('Validate the MSIs (ICE)')
        self.assertIn("'q8_0', 'app'", run)
        self.assertIn('-wx', run)
        self.assertEqual(re.findall(r'-sice (\w+)', run), ['ICE38', 'ICE60', 'ICE61', 'ICE64', 'ICE91'])

    def test_the_tests_have_their_own_suites_and_run_before_the_release(self):
        for name, suite in (('Desktop shortcut (silent installs, updates, uninstall, redirected desktop)',
                             'desktop-shortcut'),
                            ("The first install's pages (and none for an update)", 'first-install')):
            self.assertEqual(self.steps[self.names.index(name)]['if'], f"matrix.suite == '{suite}'")
            self.assertLess(self.names.index(name),
                            self.names.index('Publish the MSIs, source zip, checksums and notes'))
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

    BUILT_IN = ('WhisperNib (app)', '#32770', (('Static', 'Please wait'), (fi.PROGRESS_BAR, '')))
    PREPARING = (fi.INSTALLER_TITLE, '#32770', (('Static', 'Preparing to install...'),))
    OURS = ('WhisperNib', fi.MSI_DIALOG, (('Button', fi.PAGE_CANCEL), ('Static', '正在更新到 WhisperNib 0.3.4…'),
                                          (fi.PROGRESS_BAR, '')))
    PAGE = (fi.PAGE_TITLE, fi.MSI_DIALOG, (('Button', fi.PAGE_INSTALL),))
    MESSAGE = ('WhisperNib', fi.MSI_DIALOG, (('Button', fi.MESSAGE_OK), ('Static', 'The error code is 2803.')))

    def test_only_progress_problem(self):
        text = fi.PROGRESS_UPDATING.format(version='0.3.4')
        self.assertIsNone(fi.only_progress_problem([self.PREPARING, self.OURS], text))
        for seen in ([self.PREPARING], [self.OURS, self.PAGE], [self.OURS, self.MESSAGE], [self.BUILT_IN, self.OURS]):
            with self.subTest(seen=seen):
                self.assertIsNotNone(fi.only_progress_problem(seen, text))
        self.assertIsNotNone(fi.only_progress_problem([self.OURS], fi.PROGRESS_UPDATING.format(version='0.3.5')))

    # #227: msi_ui.watch's [state, samples] runs; the last run is the sample taken after msiexec ended
    BARE = ('WhisperNib', fi.MSI_DIALOG, ())

    def settled(self, timeline):
        """What run_by_hand hands on: every window seen, minus a dialog caught while it closed."""
        seen = []
        for state, _ in timeline:
            seen += [w for w in state if w not in seen]
        closing = fi.closing_dialogs(timeline)
        return [w for w in seen if w not in closing]

    def test_a_dialog_caught_while_it_closed_is_not_judged_from_that_sample(self):
        text = fi.PROGRESS_UPDATING.format(version='0.3.4')
        failed_run = [[[], 5], [[self.PREPARING], 4], [[self.PREPARING, self.OURS], 40],
                      [[self.BARE], 1], [[], 1]]
        raw = [self.PREPARING, self.OURS, self.BARE]
        self.assertIsNotNone(fi.only_progress_problem(raw, text), 'the old judgement: what the issue saw')
        self.assertEqual(fi.closing_dialogs(failed_run), {self.BARE})
        self.assertIsNone(fi.only_progress_problem(self.settled(failed_run), text))
        # the same, with the bare dialog followed by the progress controls again
        again = [[[self.OURS], 9], [[self.BARE], 2], [[self.OURS], 9], [[], 1]]
        self.assertIsNone(fi.only_progress_problem(self.settled(again), text))

    def test_a_bare_dialog_that_stays_is_still_reported(self):
        text = fi.PROGRESS_UPDATING.format(version='0.3.4')
        other = ('Other', '#32770', (('Static', 'x'),))
        for name, timeline in (
                ('still bare in the next sample', [[[self.OURS], 9], [[self.BARE], 2], [[self.BARE, other], 1], [[], 1]]),
                ('on screen when msiexec ended', [[[self.OURS], 9], [[self.BARE], 1]]),
                ('for longer than a teardown', [[[self.OURS], 9], [[self.BARE], fi.CLOSING_SAMPLES + 1], [[], 1]])):
            with self.subTest(name):
                self.assertEqual(fi.closing_dialogs(timeline), set())
                self.assertIsNotNone(fi.only_progress_problem(self.settled(timeline), text))
        # a page being built: the bare sample is dropped, the page that follows it is not
        building = [[[self.OURS], 9], [[self.BARE], 1], [[self.PAGE], 3], [[], 1]]
        self.assertIsNotNone(fi.only_progress_problem(self.settled(building), text))

    def test_a_dialog_with_unexpected_controls_is_never_dropped(self):
        text = fi.PROGRESS_UPDATING.format(version='0.3.4')
        for window in (self.PAGE, self.MESSAGE):
            timeline = [[[self.OURS], 9], [[window], 1], [[], 1]]
            with self.subTest(window=window):
                self.assertEqual(fi.closing_dialogs(timeline), set())
                self.assertIsNotNone(fi.only_progress_problem(self.settled(timeline), text))

    def test_a_page_still_being_built_is_not_answered(self):
        # #240: on a fresh runner the last page was caught with one button that had no caption
        # yet, and the Enter meant for an unknown dialog closed it before it was read
        window = msi_ui.Window(1, 2, fi.MSI_DIALOG, 'WhisperNib')

        def control(cls, text):
            return msi_ui.Control(3, cls, text, True)

        samples = iter([[control('Button', '')], [control('Button', 'Done'), control('Button', '')],
                        [control('Button', 'Done')], []])
        current = []

        class Proc:
            def poll(self):
                current[:] = next(samples)
                return None if current else 0

        answered = []
        with mock.patch.object(msi_ui, 'windows', lambda: [window] if current else []), \
                mock.patch.object(msi_ui, 'controls', lambda hwnd: list(current)), \
                mock.patch.object(msi_ui, 'screenshot'), mock.patch.object(msi_ui.time, 'sleep'), \
                contextlib.redirect_stdout(io.StringIO()):
            msi_ui.watch(Proc(), lambda w, buttons: answered.append(buttons), 'shots', 'x')
        self.assertEqual(answered, [['Done']])

    def start(self, servers, boxes=(), ended=None):
        """start_program() with these answers, one a look: (its result or the text of its failure, what was
        done in which order)."""
        servers, boxes, done = iter(servers), iter(boxes), []
        program = mock.Mock(poll=mock.Mock(return_value=ended), returncode=ended, pid=7)

        def wait_for(what, predicate, timeout):
            for _ in range(5):
                if predicate():
                    return
            print(f'timed out waiting for {what}')
            raise SystemExit(1)
        box = [msi_ui.Window(5, 7, '#32770', 'Unhandled exception in script'), msi_ui.Window(6, 7, 'QWindow', 'x')]
        text = [msi_ui.Control(8, 'Static', 'DLL load failed', True), msi_ui.Control(9, 'Button', '', True)]
        out = io.StringIO()
        with mock.patch.object(fi.ci, 'install_dir', return_value='nowhere'), \
                mock.patch.object(fi.ci, 'installed_exe', return_value=os.path.join('x', 'WhisperNib.exe')), \
                mock.patch.object(fi.ci, 'wait_for', wait_for), \
                mock.patch.object(fi.ci, 'servers_running', lambda: next(servers, 0)), \
                mock.patch.object(fi.ci, 'app_log_tail', lambda: done.append('log')), \
                mock.patch.object(fi.msi_ui, 'windows', lambda exe: box if next(boxes, exe != 'whispernib.exe') else []), \
                mock.patch.object(fi.msi_ui, 'controls', lambda hwnd: text), \
                mock.patch.object(fi.install_files, 'files_in', return_value=['a.dll']), \
                mock.patch.object(fi.install_files, 'programs_using', lambda files: done.append('asked') or {}), \
                mock.patch.object(fi.time, 'sleep', lambda s: done.append(s)), \
                mock.patch.object(fi.subprocess, 'run', lambda cmd: done.append(cmd[0])), \
                mock.patch.object(fi.subprocess, 'Popen', return_value=program), contextlib.redirect_stdout(out):
            try:
                result = fi.start_program() is program
            except SystemExit as e:
                result = f'{out.getvalue()}{e}'
        return result, done

    def test_the_running_program_is_one_that_started_its_engine(self):
        # #240: with only its libraries loaded it is still starting, and msiexec cannot close it
        self.assertEqual(self.start([0, 0, 0, 1]), (True, [fi.SETTLE_S]))

    def test_an_engine_that_ran_before_does_not_count(self):
        self.assertIn('timed out', self.start([1, 1, 1, 1, 1, 1])[0])

    def test_nobody_asks_for_the_files_while_the_program_starts(self):
        # #557: the question itself made its start fail, in 2 of 10 starts on a Windows 11
        result, done = self.start([0, 0, 0, 1])
        self.assertTrue(result)
        self.assertNotIn('asked', done)

    def test_a_program_at_a_message_box_fails_at_once_with_its_text(self):
        result, done = self.start([0, 0, 0, 0, 0], boxes=[False, True, True])
        self.assertIn('Unhandled exception in script | DLL load failed', result)
        self.assertNotIn('timed out', result)
        self.assertEqual(done, ['asked', 'tasklist', 'log'], 'the question comes when the start is over')

    def test_without_an_engine_the_log_says_where_the_program_stood(self):
        result, done = self.start([])
        self.assertIn('timed out', result)
        self.assertEqual(done, ['asked', 'tasklist', 'log'])

    def test_a_program_that_ended_by_itself_is_no_running_program(self):
        self.assertIn('ended by itself with 3', self.start([0, 0], ended=3)[0])

    def test_built_in_fonts(self):
        line = 'MSI (c) (88:A8) [09:06:08:914]: Font created.  Charset: Req={0}, Ret={1}, Font: Req={2}, Ret={2}'
        was = '\n'.join([line.format(0, 0, 'MS Shell Dlg'), line.format(1, 0, 'Arial')])
        self.assertIsNone(fi.built_in_fonts_problem(was))
        self.assertIsNotNone(fi.built_in_fonts_problem(was + '\n' + line.format(136, 136, 'PMingLiU')))
        self.assertIsNotNone(fi.built_in_fonts_problem('no such line'), 'nothing measured is not a pass')

    def test_built_in_problem(self):
        self.assertIsNone(fi.built_in_problem([self.PREPARING, self.BUILT_IN]))
        self.assertIsNotNone(fi.built_in_problem([self.PREPARING]))
        self.assertIsNotNone(fi.built_in_problem([self.BUILT_IN, self.OURS]))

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


class AnUpdateOverAProgramThatIsNotClosed(unittest.TestCase):
    """#533, `unclosed-update-test`: what it must refuse, and that the policy never stays."""

    def run_test(self, ended=None, queued=(), there=True, version='0.5.1'):
        policy, during = {}, []

        class Reg:
            HKEY_LOCAL_MACHINE, KEY_SET_VALUE, REG_DWORD = 'HKLM', 2, 4

            @staticmethod
            def CreateKeyEx(root, key, _reserved, _access):     # noqa: N802
                return contextlib.nullcontext((root, key))

            @staticmethod
            def SetValueEx(key, name, _reserved, _kind, value):     # noqa: N802
                policy[key + (name,)] = value

            @staticmethod
            def DeleteValue(key, name):     # noqa: N802
                del policy[key + (name,)]
        program = mock.Mock(pid=7, poll=mock.Mock(return_value=ended))
        args = mock.Mock(app_msi='a.msi', next_msi='b.msi', next_version='0.5.1', log_dir='logs')
        answers = iter([[], list(queued)])
        with mock.patch.dict(sys.modules, winreg=Reg), \
                mock.patch.object(fi.ci, 'msiexec', lambda what, msi, log: during.append(
                    (what, os.path.basename(msi), dict(policy)))), \
                mock.patch.object(fi.ci, 'install_dir', return_value='app'), \
                mock.patch.object(fi.ci, 'bundle_version', return_value=version), \
                mock.patch.object(fi, 'start_program', return_value=program), \
                mock.patch.object(fi, 'print_holders'), \
                mock.patch.object(fi.subprocess, 'run'), \
                mock.patch.object(fi.os.path, 'exists', return_value=there), \
                mock.patch.object(fi.install_files, 'programs_using', return_value={7: 'WhisperNib'}), \
                mock.patch.object(fi.install_files, 'read_operations', return_value=[]), \
                mock.patch.object(fi.install_files, 'queued_here', lambda *_: next(answers)), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                fi.cmd_unclosed_update_test(args)
                result = 'ok'
            except SystemExit:
                result = 'refused'
        self.assertEqual(policy, {}, 'the policy stays behind')
        return result, during

    def test_the_policy_holds_during_the_update_only(self):
        result, during = self.run_test()
        on = {('HKLM', fi.POLICY_KEY, fi.POLICY_VALUE): 1}
        self.assertEqual(result, 'ok')
        self.assertEqual(during, [('/i', 'a.msi', {}), ('/i', 'b.msi', on), ('/x', 'b.msi', {})])

    def test_what_it_refuses(self):
        for name, case in (('the program was closed', {'ended': 0}), ('a deletion waits', {'queued': ['x']}),
                           ('a file is missing', {'there': False}), ('the older version', {'version': '0.5.0'})):
            with self.subTest(name):
                self.assertEqual(self.run_test(**case)[0], 'refused')


if __name__ == '__main__':
    unittest.main()
