# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#516: the files behind 「修正」 are read on, and its list is moved on. Whatever happens to the files, both must show
what they would show if they were made from nothing. How little work it takes: tests/test_work_budget.py.

Every text is made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_history_files
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import random
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from label_writes import workers_done  # noqa: E402
from test_correction_history import ConfigManager, Shown, wav_name  # noqa: E402
from whispernib import record_delete, training_exclusion  # noqa: E402
from whispernib.ui import correction_panel as cpn, history_files  # noqa: E402


def from_nothing():
    return history_files.HistoryFiles(cpn._read_all, cpn._entry_of, cpn._label_of, cpn._session_of)


class Case(Shown):
    def read(self, files, limit=30, also=()):
        return files.read(self.tmp, limit, also, lambda: training_exclusion.excluded_wavs(self.tmp))

    def add_session(self, i, first, number):
        with open(os.path.join(self.tmp, 'sessions.tsv'), 'a', encoding='utf-8') as f:
            f.write(f'{wav_name(i)}\t{wav_name(first)[:-4]}\t{number}\t\n')

    def listed(self, history):
        """Of a History what the list can show: more may be known than is listed."""
        wavs = [wav for wav, _text in history.entries]
        return (history.entries, history.excluded, [history.statuses.get(wav) for wav in wavs],
                [history.committed.get(wav) for wav in wavs], [history.sessions.get(wav) for wav in wavs])


    def by_other_means(self, limit):
        """The same from the functions that read a file from its end or its beginning, none of HistoryFiles."""
        entries = cpn.read_recent(limit)
        wavs = [wav for wav, _text in entries]
        statuses, texts, sessions = cpn.label_statuses(wavs), cpn.committed_texts(wavs), cpn.read_sessions(wavs)
        return (entries, training_exclusion.excluded_wavs(self.tmp) & set(wavs), [statuses.get(wav) for wav in wavs],
                [texts.get(wav) for wav in wavs], [sessions.get(wav) for wav in wavs])


class ReadOn(Case):
    def test_nothing_new_is_the_same_version_and_opens_no_file(self):
        self.write_index(40)
        files = from_nothing()
        with mock.patch.object(history_files, 'SETTLED_S', -1):
            first = self.read(files)
            with mock.patch.object(history_files, 'open', side_effect=AssertionError('opened'), create=True):
                self.assertEqual(self.read(files).version, first.version)
            self.append(40, '新的')
            again = self.read(files)
        self.assertNotEqual(again.version, first.version)
        self.assertEqual(again.entries[0], (wav_name(40), '新的'))

    def test_a_file_written_a_moment_ago_is_looked_into(self):
        """Its date and its length can be the same after another writing."""
        self.write_index(3, text=lambda i: f'甲{i}')
        files = from_nothing()
        first = self.read(files)
        self.assertEqual(self.read(files).version, first.version, 'control')
        path = os.path.join(self.tmp, 'index.tsv')
        stat = os.stat(path)
        self.write_index(3, text=lambda i: f'乙{i}')
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.read(files).entries[0][1], '乙2')

    def test_an_edit_in_the_middle_with_a_line_added_is_read_whole(self):
        self.write_index(10)
        files = from_nothing()
        self.read(files)
        self.write_index(11, text=lambda i: '改過了' if i == 4 else f'句子{i} ')
        self.assertIn((wav_name(4), '改過了'), self.read(files).entries)

    def test_a_line_that_is_still_being_written(self):
        self.write_index(5)
        files = from_nothing()
        self.read(files)
        path = os.path.join(self.tmp, 'index.tsv')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f'{wav_name(5)}\t1.00\t前半')
        self.read(files)
        with open(path, 'a', encoding='utf-8') as f:
            f.write('後半\n')
        self.assertEqual(self.read(files).entries[:2], [(wav_name(5), '前半後半'), (wav_name(4), '句子4 ')])

    def test_a_segment_whose_text_comes_after_the_reading(self):
        """sessions.tsv is written first; between the two somebody may read, on both ways."""
        for whole in (True, False):
            with self.subTest(whole=whole):
                self.write_index(5)
                files = from_nothing()
                if not whole:
                    self.read(files)
                self.add_session(5, 5, 1)
                self.read(files)
                self.append(5, '一段')
                self.assertEqual(self.read(files).sessions[wav_name(5)].number, 1)

    def test_a_line_that_comes_while_the_files_are_read_is_there_once(self):
        self.write_index(5)
        real = cpn._read_all

        def late(also):
            self.append(5, '晚到')
            return real(also)
        files = history_files.HistoryFiles(late, cpn._entry_of, cpn._label_of, cpn._session_of)
        self.read(files)
        self.assertEqual([wav for wav, _text in self.read(files).entries], [wav_name(i) for i in range(5, -1, -1)])

    def test_what_the_view_does_to_its_answer_changes_nothing_here(self):
        self.write_index(5)
        files = from_nothing()
        answer = self.read(files)
        answer.statuses[wav_name(1)] = 'edit'
        answer.sessions[wav_name(1)] = 'x'
        self.assertNotIn(wav_name(1), self.read(files).statuses)
        self.assertNotIn(wav_name(1), self.read(files).sessions)

    def test_a_reading_that_fails_is_forgotten(self):
        self.write_index(5)
        files = from_nothing()
        self.read(files)
        self.append(5, '新的')
        with mock.patch.object(files, '_entry_of', side_effect=OSError(5, 'no')), self.assertRaises(OSError):
            self.read(files)
        self.assertEqual(self.read(files).entries[0], (wav_name(5), '新的'))

    def test_nobody_waits_long_for_a_reader_that_stands(self):
        self.write_index(5)
        stands, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def slow(also):
            if threading.current_thread() is not threading.main_thread():
                stands.set()
                go.wait(60)
            return cpn._read_all(also)
        files = history_files.HistoryFiles(slow, cpn._entry_of, cpn._label_of, cpn._session_of)
        reader = threading.Thread(target=self.read, args=(files,), daemon=True)
        reader.start()
        self.assertTrue(stands.wait(20))
        with mock.patch.object(history_files, 'TURN_S', 0.01):
            self.assertEqual(len(self.read(files).entries), 5)
        go.set()
        reader.join(20)


class AsFromNothing(Case):
    """Many things in a random order, with a list that is shorter than the history."""

    STEPS, SEEDS = 60, 6

    def step(self, dice, panel):
        wav = wav_name(dice.randrange(max(0, self.count - 40), self.count))
        kind = dice.choice(('take',) * 4 + ('segment',) * 4 + (
            'edit', 'accept', 'weak', 'silence', 'taken back', 'exclude', 'include', 'delete', 'length', 'shown'))
        if kind in ('take', 'segment'):
            for _ in range(dice.choice((1, 1, 1, 3))):
                if kind == 'segment':
                    if self.session is None or dice.random() < .2:
                        self.session = [self.count, 0]
                    self.session[1] += 1
                    self.add_session(self.count, *self.session)
                else:
                    self.session = None
                self.append(self.count, f'第{self.count}句')
                self.count += 1
        elif kind == 'edit':
            cpn.record_edit(wav, '草稿', f'改{self.count}')
        elif kind == 'accept':
            cpn.record_verified(wav, '草稿')
        elif kind == 'weak':
            cpn.record_weak(wav, '草稿')
        elif kind == 'silence':
            cpn.record_silence(wav, '草稿')
        elif kind == 'taken back':
            cpn.undo_silence(wav)
        elif kind in ('exclude', 'include'):
            training_exclusion.set_excluded(self.tmp, wav, kind == 'exclude')
        elif kind == 'delete':
            record_delete.delete_record(self.tmp, wav)
        elif kind == 'length':
            ConfigManager._instance.config['correction_popup']['history_length'] = dice.choice((10, 25, 30))
        elif kind == 'shown':
            panel.list.setCurrentRow(dice.randrange(panel.list.count()))
        return kind

    def test_the_answer_and_the_list(self):
        moved = []
        real = cpn.CorrectionPanel._moved_on

        def seen(panel, entries):
            answer = real(panel, entries)
            moved.append(answer is not None)
            return answer
        for seed in range(self.SEEDS):
            self.doCleanups()
            self.setUp()
            dice = random.Random(seed)
            self.write_index(50)
            self.count, self.session = 50, None
            panel, files = self.panel(25), from_nothing()
            kinds = []
            for _ in range(self.STEPS):
                kinds.append(self.step(dice, panel))
                with self.subTest(seed=seed, steps=kinds[-5:]):
                    limit = cpn.history_length()
                    self.assertEqual(self.listed(self.read(files, limit)), self.by_other_means(limit))
                    with mock.patch.object(cpn.CorrectionPanel, '_moved_on', seen):
                        panel.state.reload()
                    shown = self.rows(panel), panel._layout_rows, panel._row_specs, dict(panel._entry_rows)
                    panel._listed_from = None       # all of it again
                    panel.list.clear()
                    panel._rebuild()
                    self.assertEqual(
                        shown, (self.rows(panel), panel._layout_rows, panel._row_specs, panel._entry_rows))
            workers_done()
        self.assertGreater(sum(moved), len(moved) // 2, 'control: the short way was taken')


if __name__ == '__main__':
    unittest.main()
