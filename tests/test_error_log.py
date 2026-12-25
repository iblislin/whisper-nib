# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
error_log (0.3.0 #69): what a failure is called (category, code), the persisted list of the last
50 failures behind the diagnostics page's 「最近的錯誤」, the 60 s merge of toasts, and the
dev-only simulate switch (`--simulate-error`) every other test of the feature injects through.

The two messages of the real incident (2026-12-11) are the classifier's fixtures: the CUDA
runtime's `out of memory` and `cudaErrorInvalidDevice: invalid device ordinal`.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_error_log
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from whisperwriter import error_log, simulate  # noqa: E402

REAL_OOM = 'CUDA failed with error out of memory'
REAL_ORDINAL = 'parallel_for failed: cudaErrorInvalidDevice: invalid device ordinal'


def raised(error):
    """`error` as an exception that has a traceback."""
    try:
        raise error
    except Exception as caught:
        return caught


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class Classify(unittest.TestCase):
    def test_the_two_real_cuda_errors_are_gpu_errors(self):
        self.assertEqual(error_log.classify(RuntimeError(REAL_OOM)), ('gpu', 'cuda-oom'))
        self.assertEqual(error_log.classify(RuntimeError(REAL_ORDINAL)), ('gpu', 'cuda-device'))

    def test_other_cuda_runtime_failures_are_gpu_errors(self):
        for message, code in (
                ('CUDA driver version is insufficient for CUDA runtime version', 'cuda-device'),
                ('CUDA failed with error no CUDA-capable device is detected', 'cuda-device'),
                ('cublas failed with status CUBLAS_STATUS_ALLOC_FAILED', 'cuda-oom'),
                ('CUDA failed with error unspecified launch failure', 'cuda-other')):
            with self.subTest(message=message):
                self.assertEqual(error_log.classify(RuntimeError(message)), ('gpu', code))

    def test_is_cuda_error_follows_the_category(self):
        self.assertTrue(error_log.is_cuda_error(RuntimeError(REAL_OOM)))
        self.assertFalse(error_log.is_cuda_error(RuntimeError('list index out of range')))
        self.assertFalse(error_log.is_cuda_error(ConnectionError('no route to host')))

    def test_a_cause_is_looked_at_too(self):
        try:
            try:
                raise RuntimeError(REAL_ORDINAL)
            except RuntimeError as inner:
                raise ValueError('decode failed') from inner
        except ValueError as outer:
            self.assertEqual(error_log.classify(outer), ('gpu', 'cuda-device'))

    def test_the_stage_names_the_category_of_anything_that_is_not_cuda(self):
        plain = RuntimeError('something broke')
        self.assertEqual(error_log.classify(plain, stage='model_load'),
                         ('model_load', 'model-load'))
        self.assertEqual(error_log.classify(plain, stage='paste'), ('paste', 'paste'))
        self.assertEqual(error_log.classify(plain, stage='transcribe'),
                         ('transcribe', 'transcribe'))
        self.assertEqual(error_log.classify(plain), ('transcribe', 'transcribe'))
        self.assertEqual(error_log.classify(OSError('no such device'), stage='recording'),
                         ('microphone', 'microphone'))

    def test_cuda_wins_over_the_stage(self):
        self.assertEqual(error_log.classify(RuntimeError(REAL_OOM), stage='model_load'),
                         ('gpu', 'cuda-oom'))

    def test_connection_trouble_is_a_network_error(self):
        for error in (ConnectionError('refused'), TimeoutError('timed out'),
                      type('APIConnectionError', (Exception,), {})('Connection error.'),
                      type('ReadTimeout', (Exception,), {})('slow')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(error_log.classify(error), ('network', 'network'))

    def test_every_category_has_texts_in_both_languages(self):
        for category in error_log.CATEGORIES:
            self.assertTrue(error_log.category_label(category))
            self.assertTrue(error_log.category_name(category))
        for code in error_log.CODES:
            self.assertTrue(error_log.code_title(code))
            self.assertTrue(error_log.code_summary(code))
            self.assertTrue(error_log.code_advice(code))
            self.assertTrue(error_log.code_hint(code))


class TheSkillThatCannotBePrepared(unittest.TestCase):
    """#126: the export of the server setup skill failed with a ValueError (a SKILL.md without
    its front matter) and the user was told to choose another folder and free disk space. That
    advice is right for an OSError only; anything else is the program's own skill that could not
    be read or prepared, and the words say so and ask for a report."""

    def test_an_oserror_of_a_save_is_the_disk_one(self):
        self.assertEqual(error_log.classify(OSError('No space left'), 'export'), ('export', 'export'))

    def test_any_other_exception_of_the_skill_has_its_own_code_in_the_same_category(self):
        for error in (ValueError('SKILL.md has no front matter'), KeyError('x'), RuntimeError('y')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(error_log.classify(error, error_log.SKILL),
                                 ('export', 'skill-unreadable'))

    def test_the_new_code_is_listed_and_has_every_text(self):
        self.assertIn('skill-unreadable', error_log.CODES)

    def test_the_words_do_not_send_the_user_to_another_folder_or_the_disk(self):
        disk = error_log.code_advice('export')
        self.assertIn('資料夾', disk)               # control: the OSError advice does say it
        for text in (error_log.code_title('skill-unreadable'),
                     error_log.code_summary('skill-unreadable'),
                     error_log.code_advice('skill-unreadable'),
                     error_log.code_hint('skill-unreadable')):
            self.assertNotIn('資料夾', text)
            self.assertNotIn('磁碟', text)
        self.assertIn('回報', error_log.code_advice('skill-unreadable'))
        self.assertIn('skill', error_log.code_summary('skill-unreadable'))

    def test_a_simulated_unreadable_skill_is_a_valueerror_that_takes_the_same_path(self):
        self.assertIn('skill', simulate.KINDS)
        simulate.arm('skill')
        self.addCleanup(simulate.disarm)
        with self.assertRaises(ValueError):
            simulate.fire('skill')


class TheSkillThatCannotBeRemoved(unittest.TestCase):
    """#128: removing the skill from Claude Code can fail (a program holds a file of the folder
    open). It is a failure of its own: 「The file was not saved」 would say the wrong thing."""

    def test_the_remove_stage_has_its_own_code_in_the_export_category(self):
        for error in (PermissionError(13, 'Access is denied'), OSError('x'), RuntimeError('y')):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(error_log.classify(error, error_log.SKILL_REMOVE),
                                 ('export', 'skill-not-removed'))
        self.assertIn('skill-not-removed', error_log.CODES)

    def test_the_words_are_about_a_folder_that_stayed_not_about_saving(self):
        for text in (error_log.code_title('skill-not-removed'),
                     error_log.code_summary('skill-not-removed'),
                     error_log.code_advice('skill-not-removed'),
                     error_log.code_hint('skill-not-removed')):
            self.assertTrue(text)
            self.assertNotIn('儲存', text)
            self.assertNotIn('磁碟', text)
        self.assertIn('移除', error_log.code_title('skill-not-removed'))
        self.assertIn('原樣', error_log.code_advice('skill-not-removed'))

    def test_the_simulated_failure_is_a_permission_error_spent_after_one_use(self):
        self.addCleanup(simulate.disarm)
        simulate.arm('skill-remove')
        with self.assertRaises(PermissionError):
            simulate.fire('skill-remove')
        simulate.fire('skill-remove')           # control: spent, the next one passes


class Texts(unittest.TestCase):
    def test_the_label_says_a_short_reason_in_zh_tw(self):
        self.assertEqual(error_log.category_label('gpu'), 'GPU 錯誤')
        self.assertEqual(error_log.category_label('model_load'), '模型載入失敗')

    def test_the_gpu_device_error_names_the_cause_and_the_remedy(self):
        self.assertEqual(error_log.code_title('cuda-device'), 'GPU 無法使用')
        self.assertIn('驅動', error_log.code_summary('cuda-device'))
        self.assertIn('重新開機', error_log.code_advice('cuda-device'))

    def test_the_hint_of_a_fallback_says_so(self):
        entry = {'category': 'gpu', 'code': 'cuda-oom', 'fallback': 'cpu'}
        self.assertIn('CPU', error_log.entry_hint(entry))
        self.assertNotIn('CPU', error_log.entry_hint(dict(entry, fallback=None)))


class Report(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'),
                                      wall=lambda: '2026-12-11T10:00:00')

    def test_an_entry_keeps_what_is_needed_to_explain_it_later(self):
        entry = self.log.report(raised(RuntimeError(REAL_ORDINAL)))
        self.assertEqual((entry['category'], entry['code']), ('gpu', 'cuda-device'))
        self.assertEqual(entry['error_type'], 'RuntimeError')
        self.assertEqual(entry['message'], REAL_ORDINAL)
        self.assertIn('Traceback (most recent call last)', entry['traceback'])
        self.assertIn(REAL_ORDINAL, entry['traceback'])
        self.assertEqual(entry['time'], '2026-12-11T10:00:00')
        self.assertIsNone(entry['fallback'])

    def test_the_stage_is_kept_and_the_standalone_ones_are_named(self):
        entry = self.log.report(raised(RuntimeError('x')), stage='paste')
        self.assertEqual(entry['stage'], 'paste')
        self.assertEqual(error_log.STANDALONE_STAGES, ('model_load', 'paste'))

    def test_it_survives_a_restart(self):
        self.log.report(raised(RuntimeError(REAL_OOM)), fallback='cpu')
        again = error_log.ErrorLog(self.log.path)
        entries = again.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]['code'], entries[0]['fallback']), ('cuda-oom', 'cpu'))

    def test_entries_come_newest_first(self):
        for text in ('first', 'second', 'third'):
            self.log.report(raised(RuntimeError(text)))
        self.assertEqual([e['message'] for e in self.log.entries()], ['third', 'second', 'first'])

    def test_only_the_last_fifty_are_kept(self):
        for number in range(error_log.LIMIT + 7):
            self.log.report(raised(RuntimeError(f'failure {number}')))
        entries = error_log.ErrorLog(self.log.path).entries()
        self.assertEqual(len(entries), error_log.LIMIT)
        self.assertEqual(error_log.LIMIT, 50)
        self.assertEqual(entries[0]['message'], f'failure {error_log.LIMIT + 6}')
        self.assertEqual(entries[-1]['message'], 'failure 7')

    def test_clear_empties_the_file_too(self):
        self.log.report(raised(RuntimeError('x')))
        self.log.clear()
        self.assertEqual(error_log.ErrorLog(self.log.path).entries(), [])

    def test_an_unreadable_file_is_set_aside_not_overwritten(self):
        with open(self.log.path, 'w', encoding='utf-8') as f:
            f.write('{ not json')
        again = error_log.ErrorLog(self.log.path)
        self.assertEqual(again.entries(), [])
        self.assertTrue(os.path.exists(self.log.path + '.unreadable'))
        again.report(raised(RuntimeError('after')))
        self.assertEqual(len(error_log.ErrorLog(self.log.path).entries()), 1)

    def test_the_file_is_plain_json_a_user_could_attach(self):
        self.log.report(raised(RuntimeError('x')))
        with open(self.log.path, encoding='utf-8') as f:
            data = json.load(f)
        self.assertEqual(data['version'], 1)
        self.assertEqual(len(data['entries']), 1)

    def test_a_message_is_cut_so_the_file_stays_small(self):
        entry = self.log.report(raised(RuntimeError('x' * 5000)))
        self.assertLessEqual(len(entry['message']), error_log.MESSAGE_LIMIT)

    def test_a_log_that_cannot_be_written_never_raises(self):
        broken = error_log.ErrorLog(os.path.join(self.dir.name, 'no', 'such', 'dir', 'x'))
        os.chmod(self.dir.name, 0o500)
        self.addCleanup(os.chmod, self.dir.name, 0o700)
        entry = broken.report(raised(RuntimeError('x')))
        self.assertEqual(entry['code'], 'transcribe')


class Listeners(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'))

    def test_every_report_reaches_the_listeners_after_it_was_recorded(self):
        seen = []
        self.log.add_listener(lambda entry: seen.append((entry['code'], len(self.log.entries()))))
        self.log.report(raised(RuntimeError(REAL_OOM)))
        self.assertEqual(seen, [('cuda-oom', 1)])

    def test_a_listener_that_raises_does_not_stop_the_others(self):
        seen = []

        def bad(entry):
            raise ValueError('boom')
        self.log.add_listener(bad)
        self.log.add_listener(seen.append)
        self.log.report(raised(RuntimeError('x')))
        self.assertEqual(len(seen), 1)

    def test_a_removed_listener_hears_nothing(self):
        seen = []
        self.log.add_listener(seen.append)
        self.log.remove_listener(seen.append)
        self.log.report(raised(RuntimeError('x')))
        self.assertEqual(seen, [])


class Merge(unittest.TestCase):
    def test_the_same_category_within_a_minute_counts_up(self):
        clock = Clock()
        merger = error_log.ToastMerger(clock=clock)
        self.assertEqual(merger.count('gpu'), 1)
        clock.now += 59.9
        self.assertEqual(merger.count('gpu'), 2)
        clock.now += 59.9
        self.assertEqual(merger.count('gpu'), 3)       # the window follows the latest one

    def test_after_a_quiet_minute_it_starts_over(self):
        clock = Clock()
        merger = error_log.ToastMerger(clock=clock)
        merger.count('gpu')
        clock.now += 60.0
        self.assertEqual(merger.count('gpu'), 1)

    def test_categories_do_not_merge_into_each_other(self):
        merger = error_log.ToastMerger(clock=Clock())
        self.assertEqual(merger.count('gpu'), 1)
        self.assertEqual(merger.count('paste'), 1)
        self.assertEqual(merger.count('gpu'), 2)

    def test_the_window_is_sixty_seconds(self):
        self.assertEqual(error_log.MERGE_WINDOW_S, 60)


class Simulate(unittest.TestCase):
    def tearDown(self):
        simulate.disarm()

    def test_the_flag_arms_the_kinds_it_names(self):
        self.assertEqual(simulate.parse(['--simulate-error', 'cuda-oom'], {}), ['cuda-oom'])
        self.assertEqual(simulate.parse(['--simulate-error=paste,network'], {}),
                         ['paste', 'network'])
        self.assertEqual(simulate.parse([], {'WHISPERNIB_SIMULATE_ERROR': 'model-load'}),
                         ['model-load'])
        self.assertEqual(simulate.parse(['--other'], {}), [])

    def test_an_unknown_kind_is_refused_loudly(self):
        with self.assertRaises(ValueError) as caught:
            simulate.parse(['--simulate-error', 'cuda-oomm'], {})
        self.assertIn('cuda-oom|cuda-device|model-load|paste|network|dead-mic|target-gone|font|export',
                      str(caught.exception))

    def test_the_kinds_are_the_five_of_the_issue_the_dead_microphone_of_76_the_gone_window_of_75_and_the_font(self):
        self.assertEqual(simulate.KINDS,
                         ('cuda-oom', 'cuda-device', 'model-load', 'paste', 'network',
                          'dead-mic', 'target-gone', 'font', 'export', 'skill', 'skill-remove',
                          'screen-locked', 'own-window', 'model-delete', 'clipboard-not-kept',
                          'another-window', 'transcript-delete', 'record-delete',
                          'transcript-save', 'copy-delete'))

    def test_dev_mode_is_off_unless_asked_for(self):
        self.assertFalse(simulate.dev_mode([], {}))
        self.assertTrue(simulate.dev_mode(['--simulate-error', 'paste'], {}))
        self.assertTrue(simulate.dev_mode(['--dev'], {}))
        self.assertTrue(simulate.dev_mode([], {'WHISPERNIB_DEV': '1'}))
        self.assertFalse(simulate.dev_mode([], {'WHISPERNIB_DEV': '0'}))

    def test_an_armed_kind_fires_once_at_its_site(self):
        simulate.arm('cuda-oom')
        with self.assertRaises(RuntimeError) as caught:
            simulate.fire('cuda-oom', 'cuda-device')
        self.assertEqual(str(caught.exception), REAL_OOM)
        simulate.fire('cuda-oom', 'cuda-device')               # spent: nothing happens

    def test_a_kind_does_not_fire_at_another_sites(self):
        simulate.arm('paste')
        simulate.fire('cuda-oom', 'cuda-device')
        self.assertEqual(simulate.armed(), ['paste'])

    def test_the_raised_errors_are_the_real_messages_and_say_they_are_simulated(self):
        for kind, base in (('cuda-oom', RuntimeError), ('cuda-device', RuntimeError),
                           ('model-load', RuntimeError), ('paste', OSError),
                           ('network', ConnectionError)):
            with self.subTest(kind=kind):
                error = simulate.exception_for(kind)
                self.assertIsInstance(error, base)
                self.assertTrue(error.simulated)
                self.assertEqual(type(error).__name__, 'SimulatedError')

    def test_each_simulated_error_is_classified_as_its_kind(self):
        expected = {'cuda-oom': ('gpu', 'cuda-oom'), 'cuda-device': ('gpu', 'cuda-device'),
                    'model-load': ('model_load', 'model-load'), 'paste': ('paste', 'paste'),
                    'network': ('network', 'network')}
        stages = {'model-load': 'model_load', 'paste': 'paste'}
        for kind, result in expected.items():
            with self.subTest(kind=kind):
                error = simulate.exception_for(kind)
                self.assertEqual(error_log.classify(error, stage=stages.get(kind)), result)


if __name__ == '__main__':
    unittest.main()
