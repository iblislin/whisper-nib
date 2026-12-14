# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/normalize_labels.py and src/whisperwriter/label_rules.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_normalize_labels

Every file operation happens on a temporary copy of synthetic rows: the real
recordings/corrections.jsonl is never read or written here.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import label_rules  # noqa: E402
from whisperwriter import postprocess  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    'normalize_labels', os.path.join(REPO, 'tools', 'normalize_labels.py'))
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)

# synthetic rows (invented sentences; never real labels)
ROWS = [
    {'wav': 'a1.wav', 'draft': 'd', 'corrected': '你可以Edit它,然後Commit', 'action': 'edit'},
    {'wav': 'a2.wav', 'draft': 'd', 'corrected': '這個設定項目是隻有三個值可以選擇而已', 'action': 'edit'},
    {'wav': 'a3.wav', 'draft': 'd', 'corrected': '已經很好了', 'action': 'accept'},       # no change
    {'wav': 'a4.wav', 'draft': 'd', 'corrected': None, 'action': 'exclude'},             # no text
    {'wav': 'a5.wav', 'draft': 'd', 'corrected': '牠是一隻有毛的貓', 'action': 'edit'},   # measure word
]
ODD_LAYOUT = '{"wav": "a6.wav",   "corrected": "已經很好了",  "action": "accept"}'


def dump(rows, extra_lines=()):
    lines = [json.dumps(r, ensure_ascii=False) for r in rows] + list(extra_lines)
    return ('\n'.join(lines) + '\n').encode('utf-8')


class Rules(unittest.TestCase):
    def test_the_formatting_rules_run_in_the_pipelines_order(self):
        new, changes = label_rules.normalize('你可以Edit它,然後Commit!!')
        self.assertEqual(new, '你可以 Edit 它，然後 Commit..')   # '!' after a Latin letter is '.'
        self.assertEqual(list(changes), ['fullwidth_comma', 'exclamation_to_period',
                                         'cjk_latin_spacing'])
        self.assertEqual(label_rules.normalize('好,,然後')[0], '好，然後')
        # collapse runs after the comma rule, so a run it makes is reduced
        self.assertEqual(label_rules.normalize('好，！！然')[0], '好。然')

    def test_an_untouched_text_gives_no_changes(self):
        self.assertEqual(label_rules.normalize('已經很好了 OK 3 次。'), ('已經很好了 OK 3 次。', {}))

    def test_no_opencc_conversion_and_no_replacements(self):
        # Simplified characters stay (a label is the human's); only formatting moves
        self.assertEqual(label_rules.normalize('这是软件')[0], '这是软件')
        self.assertEqual(label_rules.normalize('文件,參數')[0], '文件，參數')

    def test_keep_list_repair_undoes_the_known_damage(self):
        for text, want in (('r 是隻有我們', 'r 是只有我們'), ('最多隻用兩個', '最多只用兩個'),
                           ('它說明瞭現有行為', '它說明了現有行為'), ('這張別名錶', '這張別名表'),
                           ('或是隻是被', '或是只是被')):
            with self.subTest(text):
                self.assertEqual(label_rules.keep_list_repair(text), want)

    def test_a_measure_word_is_left_alone(self):
        for text in ('牠是一隻有毛的貓', '這隻有點大', '那隻是黑的', '每隻有名字', '兩隻能飛',
                     '3隻有毛', '另一隻會叫', '幾隻想吃', '十隻用過的'):
            with self.subTest(text):
                self.assertEqual(label_rules.keep_list_repair(text), text)

    def test_every_entry_of_the_keep_list_is_repaired_from_its_own_example(self):
        entries = json.load(open(postprocess.OPENCC_BUILTIN_KEEP_FILE, encoding='utf-8'))['words']
        self.assertGreaterEqual(len(entries), 20)
        self.assertGreaterEqual(len(label_rules.DAMAGE), 20)      # control: the data was read
        for entry in entries:
            with self.subTest(entry['word']):
                self.assertEqual(label_rules.keep_list_repair(entry['opencc_makes']),
                                 entry['in_text'])

    def test_the_repair_lists_each_place(self):
        found = label_rules.keep_list_repairs('是隻有A，一隻有B，最大隻有C')
        self.assertEqual([(damaged, word) for _, damaged, word in found],
                         [('隻有', '只有'), ('隻有', '只有')])

    def test_label_text_prefers_the_normalised_field(self):
        self.assertEqual(label_rules.label_text({'corrected': 'a', 'corrected_normalized': 'b'}), 'b')
        self.assertEqual(label_rules.label_text({'corrected': 'a'}), 'a')
        self.assertEqual(label_rules.label_text({'corrected': 'a', 'corrected_normalized': ''}), 'a')
        self.assertEqual(label_rules.label_text({'ref': 'x', 'ref_normalized': 'y'}, 'ref'), 'y')
        self.assertIsNone(label_rules.label_text({'corrected': None}))

    def test_spans_are_short(self):
        (before, after), = label_rules.spans('x' * 50 + '好,然' + 'y' * 50,
                                             'x' * 50 + '好，然' + 'y' * 50)
        self.assertEqual(before, 'xx好,然yy')
        self.assertEqual(after, 'xx好，然yy')


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'corrections.jsonl')
        self.original = dump(ROWS, [ODD_LAYOUT, 'not json at all'])
        with open(self.path, 'wb') as f:
            f.write(self.original)
        os.chmod(self.path, 0o600)

    def read(self):
        with open(self.path, 'rb') as f:
            return f.read()

    def rows(self):
        return [json.loads(line) for line in self.read().decode('utf-8').splitlines()
                if line.startswith('{')]

    def run_tool(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main(['--recordings', self.tmp.name, *args])
        return code, out.getvalue(), err.getvalue()

    def backups(self):
        return sorted(n for n in os.listdir(self.tmp.name) if '.bak-' in n)

    def test_a_dry_run_reports_and_writes_nothing(self):
        before = os.stat(self.path)
        code, out, _ = self.run_tool('--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(self.read(), self.original)
        self.assertEqual(os.stat(self.path).st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.backups(), [])
        self.assertEqual(os.listdir(self.tmp.name), ['corrections.jsonl'])
        for rule in label_rules.RULE_NAMES:
            self.assertIn(rule, out)
        self.assertIn('keep_list_repair, every one (1)', out)
        self.assertIn("'項目是隻有三個' -> '項目是只有三個'", out)

    def test_the_dry_run_prints_no_full_row_and_no_whole_label(self):
        _, out, _ = self.run_tool('--dry-run')
        for row in ROWS:
            if row['corrected']:
                self.assertNotIn(row['corrected'], out)

    def test_a_real_run_adds_the_two_fields_and_keeps_the_human_text(self):
        code, out, _ = self.run_tool()
        self.assertEqual(code, 0)
        rows = self.rows()
        self.assertEqual([r['corrected'] for r in rows[:5]], [r['corrected'] for r in ROWS])
        self.assertEqual(rows[0]['corrected_normalized'], '你可以 Edit 它，然後 Commit')
        self.assertEqual(rows[1]['corrected_normalized'], '這個設定項目是只有三個值可以選擇而已')
        self.assertEqual(rows[0]['normalized_rules'], label_rules.NORMALIZED_RULES)
        self.assertEqual(rows[4]['corrected'], '牠是一隻有毛的貓')
        self.assertNotIn('corrected_normalized', rows[4])    # a measure word: nothing to change
        self.assertIn('backup:', out)

    def test_lines_that_do_not_change_are_copied_byte_for_byte(self):
        self.run_tool()
        before = self.original.split(b'\n')
        after = self.read().split(b'\n')
        self.assertEqual(len(before), len(after))
        for index in (2, 3, 5, 6):          # no change, exclude, odd layout, not json
            self.assertEqual(after[index], before[index], index)
        # a row that does not change gets no fields (nothing to say about it)
        self.assertNotIn('corrected_normalized', self.rows()[2])
        # a row that changes keeps its other keys in their order, the new ones last
        self.assertEqual(list(self.rows()[0]), ['wav', 'draft', 'corrected', 'action',
                                                'corrected_normalized', 'normalized_rules'])

    def test_a_backup_is_made_first_and_is_the_original_file(self):
        self.run_tool()
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.tmp.name, backups[0]), 'rb') as f:
            self.assertEqual(f.read(), self.original)
        self.assertEqual(os.stat(os.path.join(self.tmp.name, backups[0])).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), sorted(['corrections.jsonl'] + backups))

    def test_running_twice_changes_nothing_the_second_time(self):
        self.run_tool()
        first = self.read()
        code, out, _ = self.run_tool()
        self.assertEqual(code, 0)
        self.assertEqual(self.read(), first)
        self.assertEqual(len(self.backups()), 1)        # no second backup
        self.assertIn('nothing to change', out)

    def test_a_row_normalised_under_older_rules_is_redone(self):
        self.run_tool()
        rows = self.rows()
        rows[0]['normalized_rules'] = 'v0:old'
        rows[0]['corrected_normalized'] = 'stale'
        lines = [json.dumps(r, ensure_ascii=False) for r in rows]
        with open(self.path, 'wb') as f:
            f.write(('\n'.join(lines) + '\n').encode('utf-8'))
        self.run_tool()
        self.assertEqual(self.rows()[0]['corrected_normalized'], '你可以 Edit 它，然後 Commit')
        self.assertEqual(self.rows()[0]['normalized_rules'], label_rules.NORMALIZED_RULES)

    def test_a_file_that_changed_meanwhile_is_not_replaced(self):
        stale = (os.stat(self.path).st_size - 1, os.stat(self.path).st_mtime_ns)
        with self.assertRaises(tool.FileChanged):
            tool.write_atomically(self.path, b'{}\n', stale)
        self.assertEqual(self.read(), self.original)
        self.assertNotIn('corrections.jsonl.tmp-normalize', os.listdir(self.tmp.name))

    def test_an_append_that_lands_during_the_run_makes_it_refuse(self):
        real = tool.process_bytes

        def append_while_working(*args, **kwargs):
            result = real(*args, **kwargs)
            with open(self.path, 'ab') as f:
                f.write(b'{"wav": "late.wav", "corrected": "late", "action": "edit"}\n')
            return result

        with mock.patch.object(tool, 'process_bytes', append_while_working):
            code, _, err = self.run_tool()
        self.assertEqual(code, 3)
        self.assertIn('changed while', err)
        self.assertIn(b'late.wav', self.read())                      # the append is still there
        self.assertNotIn(b'corrected_normalized', self.read())      # and nothing was replaced

    def test_the_evalset_file_gets_ref_normalized_when_it_exists(self):
        os.makedirs(os.path.join(self.tmp.name, 'evalset'))
        eval_path = os.path.join(self.tmp.name, 'evalset', 'evalset.jsonl')
        with open(eval_path, 'wb') as f:
            f.write(dump([{'id': 'e1', 'kind': 'free', 'wav': 'e1.wav', 'ref': '用Docker跑,然後'}]))
        code, out, _ = self.run_tool()
        self.assertEqual(code, 0)
        with open(eval_path, encoding='utf-8') as f:
            row = json.loads(f.readline())
        self.assertEqual(row['ref'], '用Docker跑,然後')
        self.assertEqual(row['ref_normalized'], '用 Docker 跑，然後')
        self.assertEqual(row['normalized_rules'], label_rules.NORMALIZED_RULES)

    def test_a_missing_corrections_file_is_an_error(self):
        os.unlink(self.path)
        code, _, err = self.run_tool('--dry-run')
        self.assertEqual(code, 2)
        self.assertIn('no corrections.jsonl', err)


class Readers(unittest.TestCase):
    def test_the_evalset_scorer_uses_ref_normalized_when_present(self):
        from whisperwriter.evalset import score
        base = {'id': 'e1', 'kind': 'free', 'wav': 'e1.wav'}
        with_field = dict(base, ref='這是隻有一個', ref_normalized='這是只有一個')
        only_typed = dict(base, ref='這是隻有一個')
        hyps = {'e1': '這是只有一個'}
        # (the CER ignores spaces and punctuation, so the example is a word: 隻 left in a label)
        # the right text is exact against the normalised ref and one character away from the typed one
        self.assertEqual(score.score_records([with_field], hyps, [])['all']['cer'], 0)
        self.assertAlmostEqual(score.score_records([only_typed], hyps, [])['all']['cer'], 1 / 6)

    def test_the_r4_builder_reads_corrected_normalized(self):
        spec = importlib.util.spec_from_file_location(
            'build_r4_for_labels', os.path.join(REPO, 'tools', 'build_r4_user_set.py'))
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        row = {'wav': 'a.wav', 'corrected': '用Docker跑', 'corrected_normalized': '用 Docker 跑',
               'action': 'edit'}
        self.assertEqual(builder.normalise(label_rules.label_text(row)), '用 Docker 跑')
        self.assertIs(builder.label_rules, label_rules)


if __name__ == '__main__':
    unittest.main()
