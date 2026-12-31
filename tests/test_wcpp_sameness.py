# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#465: the comparing of tools/streaming-d/wcpp_server.py, which says whether two servers give the same texts and
times. Its worth is that it finds a difference, so every case here is one it must not call equal. No model and
no server: the answers are made up.

Run:  $PY -m unittest tests.test_wcpp_sameness -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import copy  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from io import StringIO  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    'wcpp_server_sameness', os.path.join(REPO, 'tools', 'streaming-d', 'wcpp_server.py'))
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

TEXT, SEGMENTS, PREVIEW = 'p/text/a', 'p/segments/a', 'preview/preview/a'


def run(**change):
    """What a run of one clip and one option set gives."""
    results = {
        TEXT: ['ok', ' one two three'],
        SEGMENTS: ['ok', [[0.0, 1.5, ' one two'], [1.5, 2.25, ' three']]],
        PREVIEW: ['ok', [[64000, [['block', 0, 1]], '', ' one'], [96000, [['block', 0, 2]], ' one', ' two']]],
    }
    meta = {'tree': 't', 'processor': 'x', 'models': {'model': 'm'}, 'device': 'CPU', 'chunk_samples': 1600,
            'requests': {'p': {'text': [['language', 'zh']], 'segments': [['language', 'zh']]}},
            'server_flags': ['-t', '8'], 'preview_flags': ['-t', '8'],
            'clips': {'a': {'sha256': 'c', 'seconds': 6.0}}}
    data = {'meta': meta, 'results': results}
    meta.update(change.get('meta', {}))
    return data


def compared(old, new, **kw):
    """(the keys that are not equal, the printed lines)."""
    lines = []
    return tool.report(old, new, out=lines.append, **kw), lines


class Differences(unittest.TestCase):

    def changed(self, key, change):
        new = run()
        change(new['results'][key][1])
        keys, lines = compared(run(), new)
        self.assertEqual(keys, [key])
        self.assertEqual(lines[-1], 'compared 3, equal 2, different 1 (of them no answer or no text: 0)')
        return lines[0]

    def test_equal_runs_have_nothing(self):
        self.assertEqual(compared(run(), run()), ([], ['compared 3, equal 3, different 0'
                                                       ' (of them no answer or no text: 0)']))

    def test_one_character(self):
        new = run()
        new['results'][TEXT][1] = ' one two threE'
        keys, lines = compared(run(), new)
        self.assertEqual(keys, [TEXT])
        self.assertIn('character 13 (of 14 / 14)', lines[0])
        self.assertNotIn('three', lines[0])     # hashes, unless asked
        self.assertIn('threE', compared(run(), new, show_text=True)[1][0])

    def test_one_time(self):
        line = self.changed(SEGMENTS, lambda v: v[1].__setitem__(1, 2.26))
        self.assertIn('segment 1, end', line)

    def test_a_segment_less(self):
        self.assertIn('segment 1: 2 / 1 segments', self.changed(SEGMENTS, lambda v: v.pop()))

    def test_a_missing_preview_step(self):
        self.assertIn('step 1: 2 / 1 steps', self.changed(PREVIEW, lambda v: v.pop()))

    def test_a_late_preview_step(self):
        self.assertIn('step 1, committed', self.changed(PREVIEW, lambda v: v[1].__setitem__(2, '')))

    def test_provisional_text_of_one_step(self):
        self.assertIn('step 0, provisional', self.changed(PREVIEW, lambda v: v[0].__setitem__(3, ' once')))

    def test_no_text_is_not_equal_even_on_both_sides(self):
        for status, value in (('empty', ''), ('failed', 'HTTP 500'), ('failed', 'the server ended (-11)')):
            old, new = run(), run()
            old['results'][TEXT] = new['results'][TEXT] = [status, value]
            keys, lines = compared(old, new)
            self.assertEqual(keys, [TEXT], status)
            self.assertIn('no answer or no text: 1', lines[-1])

    def test_an_item_left_out_of_both_sides(self):
        for key in (TEXT, SEGMENTS, PREVIEW):
            old, new = run(), run()
            del old['results'][key], new['results'][key]
            keys, lines = compared(old, new)
            self.assertEqual(keys, [key])
            self.assertIn('missing on both sides', lines[0])

    def test_a_short_clip_has_no_preview_item(self):
        old = run()
        old['meta']['clips']['a']['seconds'] = 4.0
        self.assertEqual(tool.expected_keys(old['meta']), [TEXT, SEGMENTS])


class Reference(unittest.TestCase):

    def test_what_may_differ(self):
        self.assertEqual(tool.refusal(run(), run(meta={'tree': 'other'})), [])

    def test_another_model_or_other_options(self):
        for name, value in (('models', {'model': 'x'}), ('device', 'card'), ('processor', 'y'), ('requests', {}),
                            ('server_flags', ['-t', '4']), ('preview_flags', None), ('chunk_samples', 800),
                            ('clips', {'a': {'sha256': 'x', 'seconds': 6.0}})):
            self.assertEqual(tool.refusal(run(), run(meta={name: value})), [name])

    def compare(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, data in enumerate((old, new)):
                paths.append(os.path.join(tmp, f'{i}.json'))
                with open(paths[-1], 'w', encoding='utf-8') as f:
                    json.dump(data, f)
            a = SimpleNamespace(files=[], ref=paths[0], old=None, server=None, results=paths[1], repeat=1,
                                show_text=False, write=None, model=None, vad=None, list=None)
            said = StringIO()
            with redirect_stdout(said):
                return tool.cmd_compare(a), said.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.compare(run(), run())[0], 0)
        other = copy.deepcopy(run())
        other['results'][TEXT][1] += '.'
        self.assertEqual(self.compare(run(), other)[0], 1)
        code, said = self.compare(run(), run(meta={'models': {'model': 'x'}}))
        self.assertEqual(code, 2)
        self.assertIn('REFUSED', said)
        self.assertNotIn('compared', said)

    def test_nothing_to_compare_is_not_equal(self):
        nothing = run()
        nothing['meta'].update(clips={})
        nothing['results'] = {}
        with self.assertRaises(SystemExit):
            tool.require_items(nothing)


class Answers(unittest.TestCase):
    """What one request counts as, with a server that is made up."""

    def server(self, status=200, body='', error=None):
        class Connection:
            def request(self, *a, **kw):
                if error:
                    raise error

            def getresponse(self):
                return SimpleNamespace(status=status, read=lambda: body.encode())

            def close(self):
                pass
        return SimpleNamespace(connect=Connection)

    def test_a_dictation(self):
        def item(**kw):
            return tool.infer_item(self.server(**kw), [], np.zeros(160, '<i2'), 'text')
        self.assertEqual(item(body=' a\n b\n'), ('ok', ' a b'))
        self.assertEqual(item(body='\n')[0], 'empty')
        self.assertEqual(item(status=500, body='x'), ('failed', 'HTTP 500'))
        self.assertEqual(item(error=ConnectionResetError()), ('failed', 'ConnectionResetError'))

    def test_a_transcript(self):
        def item(body):
            return tool.infer_item(self.server(body=body), [], np.zeros(160, '<i2'), 'segments')
        self.assertEqual(item('{"segments": [{"start": 0.5, "end": 1, "text": " a"}]}'), ('ok', [[0.5, 1.0, ' a']]))
        self.assertEqual(item('{"segments": []}')[0], 'empty')
        self.assertEqual(item('{"segments": [{"text": " a"}]}')[0], 'failed')

    def test_a_take_of_the_preview(self):
        def take(text, status=200):
            server = SimpleNamespace(take=7)
            server.post = lambda path, body=b'': ((200, {}) if path == '/stream/begin' else (status, {
                'steps': [{'event': 'block', 'piece': 0, 'step': 1}], 'committed': '', 'provisional': text}))
            return tool.preview_item(server, np.zeros(3200, '<i2'))
        self.assertEqual(take(' a'), ('ok', [[1600, [['block', 0, 1]], '', ' a'],
                                             [3200, [['block', 0, 1]], '', ' a']]))
        self.assertEqual(take('')[0], 'empty')
        self.assertEqual(take(' a', status=409), ('failed', 'feed: HTTP 409'))


class Clips(unittest.TestCase):

    def test_the_same_clips_every_time(self):
        rng = np.random.default_rng(0)
        jfk = rng.integers(-3000, 3000, 176000).astype(float)
        voices = [rng.integers(-3000, 3000, 80000).astype(float) for _ in tool.VOICES]
        a, b = tool.build_clips(jfk, voices), tool.build_clips(jfk, voices)
        self.assertEqual(list(a), list(b))
        for name in a:
            self.assertEqual(a[name].tobytes(), b[name].tobytes(), name)
            self.assertEqual(a[name].dtype, np.dtype('<i2'), name)


if __name__ == '__main__':
    unittest.main()
