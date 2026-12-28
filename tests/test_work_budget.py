# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#330: what each interaction may cost, as counts: paints, layouts, resizes, file calls, our own refreshes.
A repaint or layout storm looks right and passes every other test; until now a person had to feel it.

- BUDGETS: what each interaction of fixtures/work_budget_probe.py did, the most of 24 runs at the same
  time on each of two machines with other fonts, half of them with many rows. Few runs are not enough: a
  busy machine lays a page out once more. A kind that is not named has the budget 0.
- A count may be above its budget by a tenth, or by SLACK where a tenth is less: about one more repaint
  of the window. Another font changed no count by more, but for resize_model_page (see there). What is
  above is measured three times more, and the least counts (least_of_four).
- With many rows an interaction costs what it costs with few, or it is in GROWS.
- FINDINGS: a budget that is a known fault, at today's count. When the fault is gone the test fails
  too: write the lower count into BUDGETS and take the entry out.
- FAULTS: the faults of the past, put back one at a time, are each found.

After a change that is meant to cost more: run the probe a few times, write down the new count, and say
why in the commit. The counts are of Linux without a screen: a guard, not the numbers of Windows.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_work_budget
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'work_budget_probe.py')

BUDGETS = {
    # #409: the first opening of a page after a start, without the idle queue (idle_queue.py), so what a
    # click costs that comes before it; eight runs in the suite's container. 「逐字稿」 makes its content then,
    # and 「診斷」 its tables
    'first 修正': {'layouts': 11, 'painted_px': 9378658, 'paints': 256, 'resizes': 4},
    'first 詞庫': {'file_calls': 1, 'layouts': 15, 'painted_px': 10269070, 'paints': 224, 'polishes': 1,
                 'refreshes': 1, 'resizes': 342, 'table_layouts': 2},
    'first 逐字稿': {'file_calls': 111, 'layouts': 53, 'painted_px': 19695203, 'paints': 265, 'polishes': 634,
                  'refreshes': 1, 'resizes': 632, 'table_layouts': 2},
    # #460: each heading of 「診斷」 is two widgets, the library's header and the one that holds its margins,
    # where it was one label: 30 resizes, 20 polishes and 8 layouts more, and not one pass more over the page
    'first 診斷': {'file_calls': 24, 'layouts': 34, 'painted_px': 28279505, 'paints': 264, 'polishes': 60,
                 'refreshes': 2, 'resizes': 162, 'rows_made': 46, 'table_layouts': 21},
    'first 關於': {'layouts': 8, 'painted_px': 9109083, 'paints': 200, 'resizes': 15, 'table_layouts': 1},
    # (one painting of the page more than with the late scroll bar, but a third fewer resizes; the 28 file
    # calls are those of 'open 模型')
    'first 模型': {'blurred_px': 2590, 'field_heights': 114, 'file_calls': 28, 'layouts': 124,
                 'painted_px': 18313816, 'paints': 287, 'polishes': 1, 'refreshes': 1, 'resizes': 184,
                 'table_layouts': 1},
    'first 錄音': {'field_heights': 273, 'layouts': 179, 'painted_px': 17652792, 'paints': 355, 'polishes': 1,
                 'resizes': 222},
    'first 後處理': {'field_heights': 224, 'layouts': 86, 'painted_px': 12229430, 'paints': 291, 'resizes': 133},
    'first 其他': {'field_heights': 86, 'layouts': 57, 'painted_px': 8852592, 'paints': 235, 'resizes': 51},
    'first 更新': {'layouts': 10, 'painted_px': 7756742, 'paints': 195, 'resizes': 8, 'table_layouts': 1},
    # another page and back; the marker of the tab column glides for about 20 frames
    'open 狀態': {'layouts': 7, 'painted_px': 9142868, 'paints': 226, 'refreshes': 1},
    # #516: nothing changed since the last visit, so no record is read and the list is left alone
    'open 修正': {'layouts': 11, 'painted_px': 9257826, 'paints': 250, 'resizes': 6},
    'open 詞庫': {'file_calls': 1, 'layouts': 7, 'painted_px': 11018536, 'paints': 230, 'refreshes': 1,
                'resizes': 2},
    'open 逐字稿': {'layouts': 9, 'painted_px': 11060678, 'paints': 239},
    # 19 file calls since #272: whisper.cpp is the engine of a new configuration, so the rows of its
    # server and its VAD model are always there
    'open 診斷': {'file_calls': 19,'layouts': 4, 'painted_px': 8779895, 'paints': 196, 'refreshes': 2},
    'open 關於': {'layouts': 6, 'painted_px': 9330395, 'paints': 207},
    # 28 file calls since #293: one look for each of r8.1's three files, as for every model of the list
    'open 模型': {'field_heights': 18, 'file_calls': 28, 'layouts': 15, 'painted_px': 10988302,
                'paints': 240, 'refreshes': 1},
    'open 錄音': {'field_heights': 14, 'layouts': 7, 'painted_px': 9431082, 'paints': 271},
    'open 後處理': {'layouts': 4, 'painted_px': 8604059, 'paints': 251},
    'open 其他': {'field_heights': 6, 'layouts': 11, 'painted_px': 7924881, 'paints': 224},
    'open 更新': {'layouts': 7, 'painted_px': 7715538, 'paints': 199},
    # one opening or closing, 23 frames; the resizes are those of the hidden pages, once in a window
    'fold_older_rounds': {'field_heights': 65, 'layouts': 78, 'painted_px': 29952526, 'paints': 331,
                          'polishes': 2, 'resizes': 811, 'table_layouts': 2},
    # a question opens and closes, 72 frames: 803 million pixels until 0.4.0-rc.10 (#345). What is left is
    # the picture of the page and the dimmer over it; the hidden pages when it is the first in a window
    'ask_and_answer': {'blurred_px': 65868, 'field_heights': 17, 'layouts': 78, 'painted_px': 176762232,
                       'paints': 634, 'polishes': 4, 'resizes': 851, 'table_layouts': 1},
    'unfold_an_error': {'layouts': 4, 'painted_px': 11581460, 'paints': 31, 'resizes': 15},
    # ten steps
    'scroll_model_page': {'painted_px': 102570519, 'paints': 636},
    'scroll_history': {'painted_px': 24232000, 'paints': 120},
    'scroll_dictionary': {'painted_px': 76615478, 'paints': 349},
    'scroll_transcripts': {'painted_px': 95240495, 'paints': 523},
    # ten characters
    'type_a_correction': {'painted_px': 5304590, 'paints': 112},
    'type_in_a_setting': {'field_heights': 24, 'layouts': 12, 'painted_px': 115276, 'paints': 27,
                          'polishes': 2, 'resizes': 10, 'values_checked': 20},
    # ten reports, a second
    'download_ticks': {'layouts': 6, 'painted_px': 382368, 'paints': 594},
    'transcript_ticks': {'layouts': 7, 'painted_px': 5053250, 'paints': 131, 'resizes': 2},
    # the file call is the probe's own: it writes the dictation. #516: its line, the empty rest behind it, its row
    'dictation_ends_on_history': {'file_calls': 1, 'layouts': 7, 'list_layouts': 1, 'painted_px': 2606616,
                                  'paints': 34, 'records_read': 3, 'refreshes': 1, 'resizes': 4, 'rows_made': 1},
    'dictation_ends_on_status': {'file_calls': 1},
    # nothing that keeps Python's lock, on any thread (#381)
    'first_dictation_is_counted': {},
    # 1800 levels, 3600 frames of the label
    'record_a_minute': {'painted_px': 41140800, 'paints': 3600},
    'typing_preview_runs': {},
    # five sizes. With some fonts a line of the model page unwraps at one of them, and the page is laid out
    # once more: 14 layouts and 99 heights in the suite's container, none and 75 on a workstation.
    'resize_model_page': {'field_heights': 99, 'layouts': 14,
                          'painted_px': 61495163, 'paints': 422, 'resizes': 775, 'table_layouts': 5},
    'resize_history': {'painted_px': 45263040, 'paints': 310, 'resizes': 180},
    # #376: 38 paints and 25 resizes more in all five, for the block of a window's sound; it has no rows
    'resize_transcripts': {'painted_px': 58016002, 'paints': 425, 'resizes': 310, 'table_layouts': 5},
    # 13 frames of the row that leaves (#346); the file calls are the deletion itself. #358: 4 more for its
    # note, which says what labels and sounds there were; the same number however many rows there are.
    # #516: 6 more, each file is looked at and then, because it is another one, read
    'delete_an_entry': {'file_calls': 34, 'layouts': 9, 'list_layouts': 1, 'painted_px': 6017510,
                        'paints': 53, 'records_read': 10001,'refreshes': 1, 'resizes': 5, 'rows_made': 1},
}
SLACK = {'paints': 15, 'painted_px': 1_200_000, 'layouts': 5, 'resizes': 5, 'polishes': 3,
         'refreshes': 1, 'rows_made': 1, 'table_layouts': 2, 'field_heights': 5, 'file_calls': 2,
         'blurred_px': 100_000, 'list_layouts': 2, 'values_checked': 5, 'locked_reads': 0, 'records_read': 3}

FINDINGS = {    # (interaction, kind): what is wrong
}
GROWS = {
    ('scroll_transcripts', 'paints'): 'the queue has widgets for each file, in view or not',
    ('resize_transcripts', 'paints'): 'the same',
    ('resize_transcripts', 'resizes'): 'the same',
    ('first 逐字稿', 'resizes'): 'the same: they are made on the first visit',
    ('first 逐字稿', 'layouts'): 'the same',
    ('first 逐字稿', 'polishes'): 'the same',
    ('first 逐字稿', 'file_calls'): 'the page looks for the files of each transcript in its list',
    ('first 詞庫', 'resizes'): 'the table has a button and a toggle in each row',
    ('delete_an_entry', 'records_read'): 'a deletion writes the files anew, so they are read from their beginning',
}
# Growth that need not show in every run. Since #376 a block stands over the queue, so less of the queue is
# in view and its paints with many rows are only about SLACK above those with few (468 and 516, 395 and
# 425). The `resizes` above have the same cause and say when it is gone; take these out with it.
NEAR_THE_LIMIT = {('scroll_transcripts', 'paints'), ('resize_transcripts', 'paints')}

FAULTS = {      # the name in the probe: (interaction, the kind that must go over its budget)
    'progress_refreshes': ('download_ticks', 'refreshes'),              # 0.3.6-rc.1
    'page_shadow': ('resize_model_page', 'blurred_px'),                 # #328 (a fold has two heights now)
    'fold_layouts': ('fold_older_rounds', 'field_heights'),             # #328
    'question_over_the_page': ('ask_and_answer', 'painted_px'),         # #345
    'breath': ('record_a_minute', 'painted_px'),                        # #260
    'history_rows': ('dictation_ends_on_history', 'rows_made'),         # #320
    'typing_preview': ('typing_preview_runs', 'layouts'),               # 7c418bf2
    'diagnostics_rebuilt': ('open 診斷', 'rows_made'),                   # #88
    'list_layout': ('delete_an_entry', 'list_layouts'),                 # #346, never shipped
    'rows_look_again': ('open 模型', 'file_calls'),                      # #337
    'tokenizer_package': ('first_dictation_is_counted', 'locked_reads'),    # #381
    'scroll_bar_late': ('first 模型', 'resizes'),                         # #409
    'history_read_again': ('open 修正', 'records_read'),                  # #516
    'history_described_again': ('dictation_ends_on_history', 'records_read'),   # #516
}


def slack(kind, count):
    return max(SLACK[kind], count // 10)


def limit(interaction, kind):
    budget = BUDGETS[interaction].get(kind, 0)
    return budget + slack(kind, budget)


def over_budget(interaction, found):
    """[(kind, message)] for each count of `found` that is above its limit."""
    over = []
    for kind in SLACK:
        count = found['totals'].get(kind, 0)
        if count > limit(interaction, kind):
            most = ', '.join(f'{name} ({n})' for name, n in found['biggest'][kind])
            over.append((kind, f'{interaction}: {count} {kind}, the budget is '
                               f'{BUDGETS[interaction].get(kind, 0)}; most from {most}'))
    return over


def grew(few, many, kind):
    """Whether the counts of the runs with many rows lie above those of all runs with few. Some work comes
    in some runs only, whatever the rows (a page that is laid out twice: 7 or 14 layouts), so the least of
    both sides can differ by chance: main was red for it on 2026-12-24."""
    return min(many) > max(few) + slack(kind, max(few))


class Grew(unittest.TestCase):
    def test_a_second_layout_that_comes_and_goes_is_no_growth(self):
        self.assertFalse(grew([7, 14, 7, 7], [14, 14, 14, 14], 'layouts'))
        self.assertFalse(grew([7, 7, 7, 7], [14, 7, 14, 14], 'layouts'))

    def test_work_for_each_row_is_growth(self):
        self.assertTrue(grew([7, 14, 7, 7], [70, 77, 70, 70], 'layouts'))
        self.assertTrue(grew([7, 7, 7, 7], [14, 14, 14, 14], 'layouts'))


class WorkBudget(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        commands = {'few': ['few'], 'many': ['many']}
        for fault, (interaction, _kind) in FAULTS.items():
            commands[fault] = ['many', '--fault', fault, interaction]
        cls.results = cls.probe(commands)

    @staticmethod
    def probe(commands):
        """{name: what the probe printed} for {name: its arguments}, all at the same time."""
        runs = {name: subprocess.Popen([sys.executable, PROBE, REPO, *arguments],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for name, arguments in commands.items()}
        results = {}
        try:
            for name, run in runs.items():
                out, err = run.communicate(timeout=280)
                lines = [line for line in out.splitlines() if line.startswith('{')]
                if run.returncode or not lines:
                    raise AssertionError(f'the probe failed ({name}):\n{out[-2000:]}\n{err[-4000:]}')
                results[name] = json.loads(lines[-1])
            return results
        finally:
            for run in runs.values():
                if run.poll() is None:
                    run.kill()
                    run.communicate()

    def test_every_interaction_has_a_budget_and_every_budget_an_interaction(self):
        for rows in ('few', 'many'):
            self.assertEqual(list(self.results[rows]), list(BUDGETS), rows)

    def least_of_four(self, interactions):
        """{(rows, interaction): what the probe found}, each count the least of this run and three more.
        A busy machine only adds work (one more layout of the page), and not in every run; a fault is
        there every time."""
        only = sorted(interactions)
        again = self.probe({(rows, n): [rows, *only] for rows in ('few', 'many') for n in range(3)})
        least = {}
        for rows in ('few', 'many'):
            for interaction in only:
                found = [self.results[rows][interaction], *(again[rows, n][interaction] for n in range(3))]
                least[rows, interaction] = {'totals': {}, 'biggest': {}, 'counts': {}}
                for kind in SLACK:
                    least[rows, interaction]['counts'][kind] = [one['totals'].get(kind, 0) for one in found]
                    run = min(found, key=lambda one: one['totals'].get(kind, 0))
                    least[rows, interaction]['totals'][kind] = run['totals'].get(kind, 0)
                    least[rows, interaction]['biggest'][kind] = run['biggest'].get(kind, [])
        return least

    def test_no_interaction_goes_over_its_budget(self):
        over = {interaction for rows in ('few', 'many') for interaction, found in self.results[rows].items()
                if over_budget(interaction, found)}
        if over:
            for (rows, interaction), found in self.least_of_four(over).items():
                with self.subTest(rows=rows, interaction=interaction):
                    self.assertEqual([message for _kind, message in over_budget(interaction, found)], [])

    def test_the_work_does_not_grow_with_the_rows(self):
        grown = {}
        for interaction, many in self.results['many'].items():
            for kind in SLACK:
                few = self.results['few'][interaction]['totals'].get(kind, 0)
                count = many['totals'].get(kind, 0)
                if count > few + slack(kind, few):
                    grown[interaction, kind] = (few, count, many['biggest'][kind])
        new = {what: numbers for what, numbers in grown.items() if what not in GROWS}
        if new:
            least = self.least_of_four({interaction for interaction, _kind in new})
            for interaction, kind in list(new):
                few, many = (least[rows, interaction]['counts'][kind] for rows in ('few', 'many'))
                if not grew(few, many, kind):
                    del new[interaction, kind]
        self.assertEqual(new, {}, '(few rows, many rows, the widgets with the most)')
        self.assertEqual(set(GROWS) - set(grown) - NEAR_THE_LIMIT, set(), 'grows no more: take it out of GROWS')

    def test_a_finding_that_is_repaired_leaves_the_list(self):
        for (interaction, kind), what in FINDINGS.items():
            budget = BUDGETS[interaction][kind]
            count = self.results['many'][interaction]['totals'].get(kind, 0)
            self.assertGreaterEqual(
                count, budget - slack(kind, budget),
                f'{interaction} costs less {kind} than its finding says ({what}): lower the budget to '
                f'{count} and take the entry out of FINDINGS')

    def test_each_old_fault_is_found(self):
        for fault, (interaction, kind) in FAULTS.items():
            with self.subTest(fault=fault):
                over = dict(over_budget(interaction, self.results[fault][interaction]))
                self.assertIn(kind, over, f'only {over}')


if __name__ == '__main__':
    unittest.main()
