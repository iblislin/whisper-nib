# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/static_check.py (#269): what counts as new, what the baseline forgives, and when the check calls
itself broken. ruff and pyright are not installed where this suite runs: stand-ins answer for them. The
real ones run in the `static` job, each time with tests/fixtures/static_check_planted.py as control.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_static_check
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import json
import re
import tempfile
import textwrap
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import static_check as sc  # noqa: E402

CODE = '''\
class Panel:
    def show(self):
        return self.nothing_here


def other():
    pass
'''
GONE_NAME = 'Cannot access attribute "nothing_here" for class "Panel*"'


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def write(self, path, text):
        path = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path


class WhatIsNew(Files):
    """The baseline is made from CODE; each test changes the file and asks what the check says."""

    def look(self, code, line, *more):
        self.write('src/a.py', code)
        found = [sc.Finding('reportAttributeAccessIssue', 'src/a.py', n, GONE_NAME) for n in (line, *more)]
        return sc.count(found, sc.Scopes(self.root))

    def compared(self, code, *lines):
        baseline, _ = self.look(CODE, 3)
        keys, where = self.look(code, *lines) if lines else sc.count([], sc.Scopes(self.root))
        said = []
        with mock.patch.dict(os.environ, {'GITHUB_ACTIONS': ''}):
            return sc.compare(keys, where, baseline, said.append), '\n'.join(said)

    def test_the_same_is_not_new(self):
        self.assertEqual(self.compared(CODE, 3), (0, '1 findings, 0 new, 0 gone'))

    def test_a_line_that_moved_is_not_new(self):
        self.assertEqual(self.compared('# a comment\n' * 40 + CODE, 43)[0], 0)
        moved = CODE.replace('        return', '        one = 1\n        return')
        self.assertEqual(self.compared(moved, 4)[0], 0, 'inside its function')

    def test_the_same_line_a_second_time_is_new(self):
        status, said = self.compared(CODE.replace('    def show', '    def more').replace(
            'class Panel:\n', 'class Panel:\n    def show(self):\n        return self.nothing_here\n\n'), 3, 6)
        self.assertEqual(status, 1)
        self.assertIn('NEW   src/a.py:6: reportAttributeAccessIssue', said)
        self.assertIn('2 findings, 1 new, 0 gone', said)

    def test_twice_in_one_function_is_counted(self):
        status, said = self.compared(CODE.replace('here\n', 'here\n        return self.nothing_here\n', 1), 3, 4)
        self.assertEqual(status, 1)
        self.assertIn('2 findings, 1 new, 0 gone', said)

    def test_one_that_was_repaired_only_warns(self):
        status, said = self.compared(CODE)
        self.assertEqual(status, 0, 'a repair never turns main red')
        self.assertIn('GONE  reportAttributeAccessIssue | src/a.py | Panel.show | return self.nothing_here', said)
        self.assertIn('0 findings, 0 new, 1 gone', said)
        self.assertIn('~/venv/whisper-nib-static/bin/python tools/static_check.py --write', said)

    def test_a_repair_does_not_hide_what_is_new(self):
        status, said = self.compared(CODE.replace('def show', 'def open'), 3)
        self.assertEqual(status, 1)
        self.assertIn('1 findings, 1 new, 1 gone', said)

    def test_github_shows_a_warning_for_what_is_gone(self):
        baseline, _ = self.look(CODE, 3)
        said = []
        with mock.patch.dict(os.environ, {'GITHUB_ACTIONS': 'true'}):
            self.assertEqual(sc.compare(collections.Counter(), {}, baseline, said.append), 0)
        self.assertEqual([line for line in said if line.startswith('::')],
                         ['::warning::1 finding(s) of the baseline are gone. Renew it before the next release: '
                          '~/venv/whisper-nib-static/bin/python tools/static_check.py --write'])

    def test_the_baseline_survives_being_written(self):
        keys, _ = self.look(CODE, 3)
        path = os.path.join(self.root, 'baseline.json')
        sc.write_baseline(path, keys)
        with open(path, encoding='utf-8') as f:
            self.assertEqual(collections.Counter(json.load(f)), keys)

    def test_a_file_that_does_not_parse_is_still_reported(self):
        self.write('src/a.py', 'def (:\n')
        keys, _ = sc.count([sc.Finding('E999', 'src/a.py', 1, 'syntax')], sc.Scopes(self.root))
        self.assertEqual(list(keys), ['E999 | src/a.py |  | def (: | syntax'])


class WhatCounts(Files):
    NAMES = sc.Names(classes={'LabelledProgress': {'Mixin', 'Progress'}, 'Panel': {'QWidget'}, 'Progress': {'BoxWidget'},
                              'BoxWidget': {'QWidget'}, 'Route': {'Route', 'object'}},
                     library={'Progress', 'BoxWidget'}, defined={'edit'}, qt={'viewport', 'pressed'},
                     modules={'whisperwriter'})

    def wanted(self, rule, message):
        return sc.wanted(rule, message, self.NAMES)

    def attribute(self, cls, name='x', verb='access'):
        return self.wanted('reportAttributeAccessIssue', f'Cannot {verb} attribute "{name}" for class "{cls}"\n  more')

    def test_only_classes_of_ours_and_of_the_library(self):
        for cls in ('Panel', 'Panel*', 'type[Panel]', 'LabelledProgress*'):
            self.assertTrue(self.attribute(cls), cls)
        for cls in ('type[Qt]', 'QWidget', 'None', 'str'):      # the stubs' gaps, see the tool
            self.assertFalse(self.attribute(cls), cls)

    def test_a_name_that_something_still_has_is_not_gone(self):
        self.assertFalse(self.attribute('Panel*', 'edit'), 'a subclass, or an object behind hasattr()')
        self.assertFalse(self.attribute('Panel*', 'viewport'), 'a mixin of a widget')

    def test_a_value_over_a_name_of_qt(self):
        self.assertTrue(self.attribute('Route', 'gone'), 'control: a class of ours')
        self.assertFalse(self.attribute('Route', 'pressed', 'assign to'), 'no class of Qt below it')
        for cls in ('Panel', 'Panel*', 'LabelledProgress'):
            self.assertTrue(self.attribute(cls, 'pressed', 'assign to'), cls)
            self.assertFalse(self.attribute(cls, 'edit', 'assign to'), 'no name of Qt')
        self.assertFalse(self.attribute('Other', 'pressed', 'assign to'))

    def test_a_name_a_module_does_not_have(self):
        self.assertTrue(self.wanted('reportAttributeAccessIssue', '"RECORDINGS_DIR" is unknown import symbol'))
        self.assertFalse(self.wanted('reportAttributeAccessIssue',
                                     '"WinDLL" is not a known attribute of module "ctypes"'))
        self.assertTrue(self.wanted('reportAttributeAccessIssue',
                                    '"clip" is not a known attribute of module "whisperwriter.utils"'))

    def test_a_method_that_answers_something_else(self):
        def override(base, why='Return type mismatch: base method returns type "QStyle"'):
            return self.wanted('reportIncompatibleMethodOverride',
                               f'Method "style" overrides class "{base}" in an incompatible manner\n  {why}')
        self.assertTrue(override('QWidget'))
        self.assertTrue(override('Progress'), 'of the library')
        self.assertFalse(override('Panel'), 'between classes of ours')
        self.assertFalse(override('QWidget', 'Parameter 2 name mismatch'))

    def test_the_other_rules(self):
        self.assertTrue(self.wanted('reportIncompatibleVariableOverride', 'anything'))
        self.assertTrue(self.wanted('reportUndefinedVariable', 'anything'))
        self.assertTrue(self.wanted('reportAssignmentType', 'Type "Signal" is not assignable to declared type "x"'))
        self.assertFalse(self.wanted('reportAssignmentType', 'Type "None" is not assignable to declared type "int"'))
        self.assertFalse(self.wanted('reportOptionalMemberAccess', 'anything'))

    def test_which_names_are_defined(self):
        path = self.write('a.py', '''\
            from fomantic_qt.table import Table as Base
            LIMIT = 3
            class Panel(Base, widgets.Mixin):
                size = 1
                def show(self, given):
                    local = self.kept = given
                    class Inner:
                        inside = local
            ''')
        with open(path, encoding='utf-8') as f:
            text = textwrap.dedent(f.read())
        self.write('a.py', text)
        broken = self.write('b.py', 'def (:\n')
        self.assertEqual(sc.read_names([path, broken]),
                         ({'Panel': {'Table', 'Mixin'}, 'Inner': set()},
                          {'LIMIT', 'Panel', 'size', 'show', 'kept', 'Inner', 'inside'}))

    def test_the_names_of_qt_come_from_its_stubs(self):
        stub = ('class QListView:\n\n    pressed                  : typing.ClassVar[Signal] = ... # pressed(QModelIndex)\n'
                '    destroyed: typing.ClassVar[Signal] = ...\n    def viewport(self, /) -> QWidget: ...\n    Left = 0x1\n')
        folder = os.path.dirname(self.write('PySide6/QtWidgets.pyi', stub))
        self.assertEqual(sc.qt_names(folder), {'pressed', 'destroyed', 'viewport'})
        with self.assertRaisesRegex(sc.Broken, 'no stubs'):
            sc.qt_names(self.root)


class WhenTheCheckIsBroken(Files):
    """It fails as broken rather than report nothing."""

    def pyright(self, analysed=1, warning='', files=1):
        answer = json.dumps({'summary': {'filesAnalyzed': analysed}, 'generalDiagnostics': [
            {'rule': 'reportUndefinedVariable', 'file': os.path.join(self.root, 'src', 'a.py'),
             'message': '"x" is not defined', 'range': {'start': {'line': 0}}}]})
        binary = self.write('pyright', textwrap.dedent(f'''\
            #!{sys.executable}
            import sys
            print({answer!r})
            sys.stderr.write({warning!r})
            sys.exit(1)
            '''))
        os.chmod(binary, 0o700)
        self.write('src/a.py', 'x\n')
        return sc.pyright(binary, sys.executable, self.root, 'src', ['src'], files, WhatCounts.NAMES)

    def test_ruff_counts_in_the_trees_that_run_on_windows(self):
        found = [{'code': code, 'filename': os.path.join(self.root, path), 'location': {'row': 1}, 'message': 'm'}
                 for code, path in (('PLW1514', 'src/a.py'), ('PLW1514', 'tools/a.py'), ('PLW1514', sc.PLANTED),
                                    ('invalid-syntax', 'tools/b.py'), (None, 'src/b.py'))]
        binary = self.write('ruff', f'#!{sys.executable}\nprint({json.dumps(json.dumps(found))})\n')
        os.chmod(binary, 0o700)
        self.assertEqual([(f.rule, f.path) for f in sc.ruff(binary, self.root, ['src', 'tools'])],
                         [('PLW1514', 'src/a.py'), ('PLW1514', sc.PLANTED), ('E999', 'tools/b.py'), ('E999', 'src/b.py')])

    def test_control_the_answer_is_read(self):
        self.assertEqual(self.pyright(), [sc.Finding('reportUndefinedVariable', 'src/a.py', 1, '"x" is not defined')])

    def test_pyright_read_fewer_files_than_there_are(self):
        with self.assertRaisesRegex(sc.Broken, 'read 0 files of src, there are 1'):
            self.pyright(analysed=0)

    def test_pyright_does_not_know_a_setting(self):
        with self.assertRaisesRegex(sc.Broken, 'unrecognized setting'):
            self.pyright(warning='Config contains unrecognized setting "reportNothing".\n')

    def test_a_planted_fault_is_not_found(self):
        self.write(sc.PLANTED, 'a = 1\nb = c  # PLANTED F821\nd = e  # PLANTED F821\n')
        both = [sc.Finding('F821', sc.PLANTED, n, 'm') for n in (2, 3)]
        kept = sc.Finding('F821', 'src/a.py', 9, 'm')
        self.assertEqual(sc.check_control(self.root, [*both, kept]), [kept])
        with self.assertRaisesRegex(sc.Broken, r"\('F821', 3\)"):
            sc.check_control(self.root, [both[0], kept])

    def test_nothing_is_planted(self):
        self.write(sc.PLANTED, 'a = 1\n')
        with self.assertRaisesRegex(sc.Broken, 'nothing is planted'):
            sc.check_control(self.root, [])

    def test_the_libraries_are_not_those_of_the_lock(self):
        # 2026-12-23: a venv two versions behind the lock reported a fault that was none, and hid another
        self.write(sc.PINS, 'ruff==1.0 \\\npyright==2.0 \\\n')
        self.write('poetry.lock', ''.join(f'[[package]]\nname = "{n.lower()}"\nversion = "0.0.1"\n' for n in sc.LIBRARIES))
        with mock.patch.object(sc.importlib.metadata, 'version', {'ruff': '1.0', 'pyright': '2.0'}.get):
            with self.assertRaisesRegex(sc.Broken, 'fomantic-qt 0.0.1 is in poetry.lock'):
                sc.check_versions(self.root, sys.executable)
        with mock.patch.object(sc.importlib.metadata, 'version', {'ruff': '1.1', 'pyright': '2.0'}.get):
            with self.assertRaisesRegex(sc.Broken, 'ruff 1.0 is wanted'):
                sc.check_versions(self.root, sys.executable)


class TheCommittedFiles(unittest.TestCase):
    def test_the_control_has_a_fault_for_every_kind(self):
        planted = [rule for rule, _line in sc.planted(REPO)]
        self.assertEqual(set(planted), {*sc.PYRIGHT_RULES, *sc.RUFF_RULES})
        self.assertEqual(planted.count('reportAttributeAccessIssue'), 5,
                         'an import, a function of a module, two names that are gone, a name of Qt')

    def test_the_two_crashes_are_in_the_control(self):
        with open(os.path.join(REPO, sc.PLANTED), encoding='utf-8') as f:
            text = f.read()
        self.assertRegex(text, r'def showEvent\(.*\n.*\n +self\._sync_\w+\(\)  # PLANTED reportAttributeAccessIssue')
        self.assertRegex(text, r'class Hides\(Overhang, Progress\):  # PLANTED reportIncompatibleVariableOverride')

    def test_every_entry_of_the_baseline_is_of_a_rule_that_is_checked(self):
        # Not that its file exists: who deletes a file does not have to renew the baseline.
        with open(os.path.join(REPO, sc.BASELINE), encoding='utf-8') as f:
            baseline = json.load(f)
        self.assertTrue(baseline)
        for key in baseline:
            rule = key.split(' | ')[0]
            self.assertTrue(rule in sc.PYRIGHT_RULES or rule.startswith(sc.RUFF_RULES), key)

    def test_the_pins_agree(self):
        def pins(name):
            with open(os.path.join(REPO, 'tools', 'static-check', name), encoding='utf-8') as f:
                return dict(re.findall(r'^([\w-]+)==([\w.]+)', f.read(), re.M))
        self.assertEqual(set(pins('requirements.in')), {'ruff', 'pyright'})
        self.assertLessEqual(pins('requirements.in').items(), pins('requirements.txt').items())

    def test_the_job_needs_nothing_and_nothing_waits_for_it(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'tests.yml'), encoding='utf-8') as f:
            text = f.read()
        workflow = yaml.safe_load(text)
        job = workflow['jobs']['static']
        self.assertEqual(workflow['permissions'], {'contents': 'read'})
        self.assertFalse({'permissions', 'needs', 'if'} & job.keys())
        self.assertNotIn('secrets.', text)
        self.assertNotIn('static', workflow['jobs']['verify']['needs'])
        commands = '\n'.join(step.get('run', '') for step in job['steps'])
        self.assertIn('--require-hashes', commands)
        self.assertIn('tools/static_check.py --python .venv/bin/python', commands)


if __name__ == '__main__':
    unittest.main()
