# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#488: no file dialog of the program starts in the working directory, which a frozen build sets to
its own `_internal` folder. `ui/dialog_folder.py` says where one starts; a scan of the sources
holds every `QFileDialog` call to it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_dialog_folder
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import io
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_paths, config_transfer  # noqa: E402
from whispernib.ui import dialog_folder, setting_actions, settings_window  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

# (file, function) -> why its start is not written as a call of dialog_folder
ALLOWED = {('src/whispernib/ui/widgets/path_field.py', 'native_picker'):
           'the callers give path_field.start_dir(), which is always an absolute folder'}
STARTS = ('folder', 'file')


def dialog_calls(source):
    """(function, line, whether the start folder comes from dialog_folder) of each file dialog."""
    found = []

    def visit(node, function):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name) and target.id == 'QFileDialog':
                found.append((function, node.lineno, False))
            elif (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                    and target.value.id == 'QFileDialog' and target.attr.startswith('get')):
                start = node.args[2] if len(node.args) > 2 else next(
                    (k.value for k in node.keywords if k.arg == 'dir'), None)
                right = (isinstance(start, ast.Call) and isinstance(start.func, ast.Attribute)
                         and isinstance(start.func.value, ast.Name)
                         and start.func.value.id == 'dialog_folder' and start.func.attr in STARTS)
                found.append((function, node.lineno, right))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(ast.parse(source), '')
    return found


class EveryDialogOfTheSources(unittest.TestCase):
    def test_the_scan_sees_an_empty_start_a_bare_name_and_none(self):
        source = ('def f(self):\n'
                  '    QFileDialog.getOpenFileName(self, "t", "")\n'
                  '    QFileDialog.getSaveFileName(self, "t", "settings.yaml", "x")\n'
                  '    QFileDialog.getExistingDirectory(self)\n'
                  '    QFileDialog(self)\n'
                  '    QFileDialog.getSaveFileName(self, "t", dialog_folder.file("a", "k"))\n')
        self.assertEqual([right for _f, _line, right in dialog_calls(source)],
                         [False, False, False, False, True])

    def test_each_one_takes_its_start_from_dialog_folder(self):
        wrong, seen, used = [], 0, set()
        for folder, _dirs, names in os.walk(os.path.join(REPO, 'src')):
            for name in names:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as handle:
                    calls = dialog_calls(handle.read())
                relative = os.path.relpath(path, REPO).replace(os.sep, '/')
                for function, line, right in calls:
                    seen += 1
                    if (relative, function) in ALLOWED:
                        used.add((relative, function))
                    elif not right:
                        wrong.append(f'{relative}:{line} {function}()')
        self.assertGreaterEqual(seen, 10, 'the scan did not find the dialogs that are known')
        self.assertEqual(sorted(wrong), [])
        self.assertEqual(used, set(ALLOWED), 'an exception that no call needs')


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.documents = self.folder('Documents')
        self.home = self.folder('home')
        dialog_folder.forget()
        self.addCleanup(dialog_folder.forget)
        for patch in (mock.patch.object(dialog_folder, 'documents', lambda: self.documents),
                      mock.patch.dict(os.environ, {'HOME': self.home, 'USERPROFILE': self.home}),
                      contextlib.redirect_stdout(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)

    def folder(self, name):
        path = os.path.join(self.tmp, name)
        os.makedirs(path, exist_ok=True)
        return path


class WhereADialogStarts(Case):
    def test_in_the_documents_and_in_the_home_when_the_system_names_none(self):
        self.assertEqual(dialog_folder.file('a.yaml', 'k'), os.path.join(self.documents, 'a.yaml'))
        with mock.patch.object(dialog_folder, 'documents', lambda: ''):
            self.assertEqual(dialog_folder.folder('k'), self.home)

    def test_in_the_folder_that_the_same_dialog_used_last(self):
        there = self.folder('there')
        dialog_folder.used('k', os.path.join(there, 'f.txt'))
        self.assertEqual(dialog_folder.folder('k'), there)
        self.assertEqual(dialog_folder.folder('other'), self.documents)
        dialog_folder.used('k', '')                             # cancelled
        self.assertEqual(dialog_folder.folder('k'), there)
        dialog_folder.used('d', there, directory=True)
        self.assertEqual(dialog_folder.folder('d'), there)

    def test_a_folder_that_has_gone_is_not_proposed(self):
        dialog_folder.used('k', os.path.join(self.tmp, 'unplugged', 'f.txt'))
        self.assertEqual(dialog_folder.folder('k'), self.documents)
        self.assertEqual(dialog_folder.folder('k', own=os.path.join(self.tmp, 'gone')), self.documents)

    def test_the_callers_own_folder_goes_first(self):
        own, there = self.folder('own'), self.folder('there')
        dialog_folder.used('k', there, directory=True)
        self.assertEqual(dialog_folder.folder('k', own=own), own)


class TheSettingsFile(Case):
    def setUp(self):
        super().setUp()
        before = os.getcwd()
        os.chdir(app_paths.bundle_dir())                # as a frozen build does
        self.addCleanup(os.chdir, before)
        self.window = mock.MagicMock()
        self.window.is_read_only.return_value = False
        self.window.has_unsaved_changes.return_value = False

    def export(self, target=''):
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')) as asked, \
                mock.patch.object(ConfigManager, '_require'), \
                mock.patch.object(config_transfer, 'export_to'):
            settings_window.SettingsWindow.export_settings(self.window)
        return asked.call_args.args[2]

    def import_start(self):
        with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=('', '')) as asked:
            settings_window.SettingsWindow.import_settings(self.window)
        return asked.call_args.args[2]

    def test_it_is_proposed_in_the_documents_under_the_programs_name(self):
        self.assertEqual(self.export(), os.path.join(self.documents, 'whispernib-settings.yaml'))
        self.assertEqual(self.import_start(), self.documents)

    def test_import_and_the_next_export_begin_where_the_last_export_went(self):
        stick = self.folder('stick')
        self.export(os.path.join(stick, 'mine.yaml'))
        self.assertEqual(self.import_start(), stick)
        self.assertEqual(os.path.dirname(self.export()), stick)

    def test_a_connection_file_is_asked_for_in_the_documents(self):
        field = mock.MagicMock()
        with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=('', '')) as asked:
            setting_actions.run_import_connection(field)
        self.assertEqual(asked.call_args.args[2], self.documents)


if __name__ == '__main__':
    unittest.main()
