# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui-state.json holds the small choices of the windows, all of them in one file (#385). A write replaces
the file whole, so a write that fails, or a program that ends during one, loses none of them; and a
file that is there but cannot be read is not written over. ui_state.py is the one place that opens it.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ui_state
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import builtins
import contextlib
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
SOURCE = REPO / 'src'
sys.path.insert(0, str(SOURCE))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import app_paths, model_notice  # noqa: E402
from whisperwriter.transcripts import audio_export, subtitles  # noqa: E402
from whisperwriter.ui import activity_heatmap, capture_block, export_toolbox, token_rate_chart  # noqa: E402

OLD = b'{"somebody_elses_key": "kept", "model_notice_dismissed": ["r3.2"]}'

# every place of the program that writes a choice
WRITERS = {
    'heatmap metric': lambda: activity_heatmap.save_metric(activity_heatmap.METRICS[1][0]),
    'chart length': lambda: token_rate_chart.save_length(token_rate_chart.LENGTHS[1]),
    'export style': lambda: export_toolbox.save_style(subtitles.DEFAULT_STYLE),
    'style shown': lambda: export_toolbox.save_advanced(True),
    'audio format': lambda: export_toolbox.save_audio_format(next(iter(audio_export.FORMATS))),
    'notice shown': lambda: model_notice.dismiss('r7.1'),
    'recording notice': lambda: capture_block.remember_notice(),
}


class UiStateCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        self.path = os.path.join(self.folder, 'ui-state.json')
        patch = mock.patch.object(app_paths, 'ui_state_path', return_value=self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, content=OLD):
        with open(self.path, 'wb') as f:
            f.write(content)

    def content(self):
        with open(self.path, 'rb') as f:
            return f.read()

    def state(self):
        return json.loads(self.content())


class Writing(UiStateCase):
    def test_a_write_that_fails_half_way_leaves_the_old_file(self):
        def half(_value, f, *_args, **_kwargs):
            f.write('{"some')
            f.flush()
            raise OSError(28, 'No space left on device')
        for name, write in WRITERS.items():
            with self.subTest(name):
                self.put()
                with mock.patch('json.dump', half), contextlib.redirect_stdout(io.StringIO()) as out:
                    write()
                self.assertEqual(self.content(), OLD)
                self.assertEqual(os.listdir(self.folder), ['ui-state.json'])
                self.assertIn('could not', out.getvalue())

    def test_a_file_that_cannot_be_read_now_is_not_written_over(self):
        real = builtins.open

        def held(path, mode='r', *args, **kwargs):
            if path == self.path and 'r' in mode:
                raise PermissionError(13, 'in use', path)
            return real(path, mode, *args, **kwargs)
        for name, write in WRITERS.items():
            with self.subTest(name):
                self.put()
                with mock.patch('builtins.open', held), contextlib.redirect_stdout(io.StringIO()) as out:
                    write()
                self.assertEqual(self.content(), OLD)
                self.assertIn('could not', out.getvalue())

    def test_the_keys_of_one_after_another_are_all_there(self):
        self.put()
        for write in WRITERS.values():
            write()
        self.assertEqual(set(self.state()), {
            'somebody_elses_key', 'model_notice_dismissed', 'heatmap_metric', 'token_rate_length',
            'export_style', 'export_advanced', 'export_audio_format', 'capture_notice_seen'})
        self.assertEqual(self.state()['model_notice_dismissed'], ['r3.2', 'r7.1'])

    def test_a_broken_file_is_replaced(self):
        for broken in (b'{not json', b'[]', b'', b'\xff\xfe'):
            with self.subTest(broken=broken):
                self.put(broken)
                token_rate_chart.save_length(token_rate_chart.LENGTHS[1])
                self.assertEqual(self.state(), {'token_rate_length': token_rate_chart.LENGTHS[1]})


def names_the_file(source):
    """Whether a module asks for the path of ui-state.json."""
    return any(getattr(node, 'attr', getattr(node, 'id', None)) == 'ui_state_path'
               or (isinstance(node, ast.alias) and node.name == 'ui_state_path')
               for node in ast.walk(ast.parse(source)))


class OnlyTheHelperOpensIt(unittest.TestCase):
    def test_a_planted_use_is_found(self):
        for planted in ('open(app_paths.ui_state_path())', 'from whisperwriter.app_paths import ui_state_path'):
            with self.subTest(planted):
                self.assertTrue(names_the_file(planted))

    def test_nobody_else_asks_for_the_path(self):
        users = {path.relative_to(SOURCE / 'whisperwriter').as_posix()
                 for path in SOURCE.rglob('*.py') if names_the_file(path.read_text(encoding='utf-8'))}
        # (app_paths.py defines it, and its `def` is none of the nodes looked for)
        self.assertEqual(users, {'ui_state.py'})


if __name__ == '__main__':
    unittest.main()
