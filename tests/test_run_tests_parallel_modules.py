# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): what a shard does with the modules it runs: a module
that raises while it is imported, a shard that died (exit -11), the memory freed between two
modules (#268), and the line that tells why a module was slow. Split from
test_run_tests_parallel.py on 2026-12-30 for its time.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_tests_parallel_modules
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import platform
import re
import subprocess
import tempfile
import textwrap
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402
from run_tests_parallel_support import (  # noqa: E402
    HEAP_VARIABLES,
    entry,
    write,
)


class ADeadShardTest(unittest.TestCase):
    """A shard died with exit -11 on 2026-12-23, and all that was left was its number."""

    DIES = '''
        import ctypes, os, signal, sys, unittest
        class T(unittest.TestCase):
            def test_a_fine(self):
                print('A LINE OF OUTPUT', file=sys.stderr)

            def test_b_dies_here(self):
                if sys.platform.startswith('linux'):
                    ctypes.CDLL(None).prctl(4, 0)       # PR_SET_DUMPABLE: on purpose, so no core
                os.kill(os.getpid(), {signal})
    '''

    def run_it(self, signal, **environment):
        env = {k: v for k, v in os.environ.items() if k not in HEAP_VARIABLES}
        env.update(environment)
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            write(os.path.join(tests, 'test_dies.py'), self.DIES.replace('{signal}', signal))
            write(os.path.join(tests, 'test_lives.py'), '''
                import unittest
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass
            ''')
            done = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '2', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count(' DIED, '), 1, 'the other shard lives')
        return done.stdout[done.stdout.index(' DIED, '):]

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_the_summary_shows_the_stack(self):
        text = self.run_it('signal.SIGSEGV')
        self.assertTrue(text.startswith(' DIED, probably in test_dies.'), text[:80])
        self.assertIn('Fatal Python error: Segmentation fault', text)
        self.assertIn('in test_b_dies_here', text)
        self.assertLess(text.index('in test_b_dies_here'), text.index('NO RESULT: module test_dies'))
        self.assertTrue(text.rstrip().endswith('FAILED'), 'the verdict stays the last line')

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_without_a_stack_it_shows_the_last_lines(self):
        text = self.run_it('signal.SIGKILL')        # nothing can be written then
        self.assertNotIn('Fatal Python error', text)
        self.assertIn('A LINE OF OUTPUT', text)
        self.assertIn('test_b_dies_here', text)

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_it_names_every_test_that_had_failed(self):
        """Their results die with the shard, and the guilty one may be among them."""
        dies = self.DIES.replace('def test_a_fine(self):', '''def test_a1(self):
                self.fail('plain')

            def test_a2(self):
                print('IT PRINTED', file=sys.stderr)
                raise ValueError

            def test_a3(self):
                """It has a docstring."""
                self.fail('x')

            def test_a4(self):
                with self.subTest(n=4):
                    self.fail('x')

            def test_a5_fine(self):
                for n in range(200):
                    print('line', n, file=sys.stderr)

            def test_a6_fine(self):''')
        for signal in ('signal.SIGSEGV', 'signal.SIGKILL'):
            with self.subTest(signal), mock.patch.object(type(self), 'DIES', dies):
                lines = self.run_it(signal).splitlines()
                begin = lines.index('These tests had failed:') + 1
                self.assertEqual(lines[begin:lines.index('', begin)], [
                    'FAIL: test_a1 (test_dies.T.test_a1)', 'ERROR: test_a2 (test_dies.T.test_a2)',
                    'FAIL: test_a3 (test_dies.T.test_a3)', 'FAIL: test_a4 (test_dies.T.test_a4) (n=4)'])
        self.assertNotIn('These tests had failed:', self.run_it('signal.SIGKILL'),
                         'control: none failed')

    def test_a_failure_just_before_the_end_is_named_too(self):
        """Its verdict is among the last lines, but its name stands above them."""
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, 'log')
            write(log, '\n'.join(['test_x (m.T.test_x) ... it printed', *['more'] * rtp.CRASH_TAIL, 'FAIL']))
            self.assertIn('FAIL: test_x (m.T.test_x)', rtp.crash_text(log).splitlines())

    def test_a_failure_of_a_module_that_was_over_is_named_once(self):
        self.assertEqual(rtp.failed_tests(
            ['test_x (m.T.test_x) ... FAIL', '', '=' * 70, 'FAIL: test_x (m.T.test_x)', '-' * 70,
             'ERROR: something else', 'Ran 1 test']), ['FAIL: test_x (m.T.test_x)'])

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_the_summary_says_how_freed_memory_was_filled(self):
        for name, environment, values in (
                ('the default', {}, ('165', 'glibc.malloc.tcache_count=0')),
                ("the caller's", {'MALLOC_PERTURB_': '90', 'GLIBC_TUNABLES': 'glibc.malloc.arena_max=2'},
                 ('90', 'glibc.malloc.arena_max=2'))):
            with self.subTest(name):
                text = self.run_it('signal.SIGKILL', **environment)
                said = [line for line in text.splitlines() if 'to repeat it' in line]
                self.assertEqual(said, ['It ran with MALLOC_PERTURB_={} GLIBC_TUNABLES={} (glibc fills freed '
                                        'memory); set the same to repeat it.'.format(*values)])

    def test_which_part_of_the_log(self):
        report = ['Fatal Python error: Aborted', 'Current thread:', '  File "x.py"']
        lines = [f'line {n}' for n in range(rtp.CRASH_LINES + 100)]
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, 'log')
            for name, content, wanted in (
                    ('a report at the end', lines + report, lines[-rtp.CRASH_BEFORE:] + report),
                    ("a child's report long before", report + lines, lines[-rtp.CRASH_TAIL:]),
                    ('a child\'s and its own', report + lines + report,
                     lines[-rtp.CRASH_BEFORE:] + report),
                    ('a short log', ['one'], ['one'])):
                with self.subTest(name):
                    write(log, '\n'.join(content))
                    self.assertEqual(rtp.crash_text(log).splitlines(), wanted)
            self.assertIn('cannot be read', rtp.crash_text(os.path.join(d, 'gone')))

    def test_one_that_dies_after_its_last_test(self):
        s = rtp.summarize([{'index': 4, 'modules': ['m1'], 'seconds': 1.0, 'returncode': -11,
                            'log': os.devnull, 'report': {'modules': {'m1': entry(1)}}}])
        self.assertIn('SHARD 4 DIED, after its last test.', rtp.format_summary(s, 1.0))


class WhyAModuleWasSlowTest(unittest.TestCase):
    """Each module's line has the time it computed and the time it waited for a CPU (#135)."""

    def test_the_text(self):
        self.assertEqual(rtp.times_text((1.0, 2.0), (3.25, 12.0)), 'cpu 2.2 waited 10.0')
        self.assertEqual(rtp.times_text((1.0, None), (3.0, None)), 'cpu 2.0', 'a system without it')

    def test_what_the_system_says(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'schedstat')
            write(path, '5000000000 2500000000 77\n')
            self.assertEqual(rtp.cpu_times(path)[1], 2.5)
            write(path, '')
            self.assertIsNone(rtp.cpu_times(path)[1])
            self.assertIsNone(rtp.cpu_times(os.path.join(d, 'none'))[1])

    @unittest.skipUnless(os.path.exists('/proc/self/schedstat'), 'Linux')
    def test_a_process_that_shares_its_core_waits(self):
        """The control: two busy processes on one core, each waits about as long as it computes."""
        code = textwrap.dedent(f'''
            import os, sys, time
            sys.path.insert(0, {os.path.join(REPO, 'tools')!r})
            import run_tests_parallel as rtp
            os.sched_setaffinity(0, {{min(os.sched_getaffinity(0))}})
            if os.fork() == 0:
                end = time.monotonic() + 30
                while os.getppid() != 1 and time.monotonic() < end:
                    pass
                os._exit(0)
            before = rtp.cpu_times()
            while rtp.cpu_times()[0] - before[0] < 0.3:
                pass
            print(rtp.cpu_times()[1] - before[1])
            os.kill(0, 9)
            ''')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              start_new_session=True, timeout=60, env=dict(os.environ, PYTHONUNBUFFERED='1'))
        self.assertGreater(float(done.stdout), 0.1, done.stderr)


class FreedMemoryTest(unittest.TestCase):
    """#268: glibc overwrites what a shard frees, so that a use of freed memory crashes near its
    cause instead of rarely."""

    DEFAULTS = ['165', 'glibc.malloc.tcache_count=0']

    def run_a_shard(self, body, **environment):
        """The lines `SEEN <json>` that the one test `body` writes into its shard's log."""
        env = {k: v for k, v in os.environ.items() if k not in HEAP_VARIABLES}
        env.update(environment)
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            write(os.path.join(tests, 'test_looks.py'), body)
            logs = os.path.join(d, 'logs')
            done = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--tests-dir', tests, '--log-dir', logs,
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            with open(os.path.join(logs, 'shard-01.log'), encoding='utf-8') as handle:
                return [json.loads(found) for found in re.findall(r'SEEN (.*)', handle.read())]

    def seen_by_a_shard(self, **environment):
        """The two variables as a test sees them, and as a child process of the test does."""
        return self.run_a_shard('''
            import json, os, subprocess, sys, unittest
            NAMES = ('MALLOC_PERTURB_', 'GLIBC_TUNABLES')
            LOOK = 'import json, os; print(json.dumps([os.environ.get(n) for n in %r]))' % (NAMES,)
            class T(unittest.TestCase):
                def test_look(self):
                    mine = [os.environ.get(n) for n in NAMES]
                    child = subprocess.run([sys.executable, '-c', LOOK],
                                           capture_output=True, text=True).stdout
                    print('SEEN', json.dumps([mine, json.loads(child)]), file=sys.stderr)
        ''', **environment)

    def test_every_shard_and_its_children_get_it(self):
        self.assertEqual(self.seen_by_a_shard(), [[self.DEFAULTS, self.DEFAULTS]])

    def test_the_callers_own_values_win(self):
        for values in (['90', 'glibc.malloc.arena_max=2'],      # other tunables: left alone
                       ['0', '']):                              # both off
            with self.subTest(values):
                seen = self.seen_by_a_shard(MALLOC_PERTURB_=values[0], GLIBC_TUNABLES=values[1])
                self.assertEqual(seen, [[values, values]])

    @unittest.skipUnless(platform.libc_ver()[0] == 'glibc', 'a glibc setting')
    def test_a_small_block_is_overwritten_the_first_time_it_is_freed(self):
        # without the tunable glibc keeps it, as it was, in the thread's cache
        self.assertEqual(self.run_a_shard('''
            import ctypes, json, sys, unittest
            class T(unittest.TestCase):
                def test_free(self):
                    libc = ctypes.CDLL(None)
                    libc.malloc.restype = ctypes.c_void_p
                    libc.free.argtypes = [ctypes.c_void_p]
                    block = libc.malloc(200)
                    ctypes.memset(block, 7, 200)
                    libc.free(block)
                    left = list(ctypes.string_at(block + 40, 4))    # (past the allocator's own links)
                    print('SEEN', json.dumps(left), file=sys.stderr)
        '''), [[165] * 4])


class ModuleImportTest(unittest.TestCase):
    """A module that raises while it is imported (issue #24): SkipTest skips the module and
    the shard keeps running; any other exception is still an error, never a skip."""

    OK_MODULE = '''
        import unittest
        class T(unittest.TestCase):
            def test_x(self):
                pass
    '''

    def run_tree(self, d, **modules):
        tests = os.path.join(d, 'tests')
        for name, text in modules.items():
            write(os.path.join(tests, name + '.py'), text)
        write(os.path.join(tests, 'test_after.py'), self.OK_MODULE)
        return subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
             '--jobs', '1', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
             '--durations-file', os.path.join(d, 'durations.json')],
            capture_output=True, text=True, timeout=120)

    def test_a_module_level_skiptest_skips_the_module_and_the_shard_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_needs_dep='''
                import unittest
                raise unittest.SkipTest('optional dependency not installed')
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 1 tests', proc.stdout)
            self.assertIn('failures=0 errors=0 skipped=1 expected_failures=0', proc.stdout)
            self.assertIn('no_result_modules=0', proc.stdout)
            self.assertIn('SKIPPED MODULE: test_needs_dep', proc.stdout)
            self.assertIn('optional dependency not installed', proc.stdout)
            self.assertNotIn('NO RESULT', proc.stdout)
            self.assertTrue(proc.stdout.rstrip().endswith('OK'), proc.stdout)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                modules = json.load(handle)['modules']
            self.assertEqual(modules['test_needs_dep']['skipped'], 1)
            self.assertEqual(modules['test_after']['run'], 1)

    def test_one_modules_fomantic_configuration_does_not_leak_into_the_next(self):
        # fomantic-qt freezes its root em and font family at the first widget; a later module
        # that applies the theme (configure(em_px=...)) used to fail with "must be called before
        # the first widget" when it ran after one that had built a widget at the defaults.
        try:
            import fomantic_qt  # noqa: F401
        except ImportError:
            self.skipTest('fomantic_qt is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            # the bigger module runs first (longest first), so the freezer comes before the
            # configurer
            proc = self.run_tree(
                d,
                test_a_freezes='''
                    import unittest
                    import fomantic_qt.config as config

                    class T(unittest.TestCase):
                        def test_first_read_freezes(self):
                            config.css_px(14)
                            self.assertTrue(config._frozen)
                ''' + '                    # padding\n' * 400,
                test_b_configures='''
                    import unittest
                    import fomantic_qt

                    class T(unittest.TestCase):
                        def test_configure_is_allowed_again(self):
                            fomantic_qt.configure(em_px=17.0, family='Lato')
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('failures=0 errors=0', proc.stdout)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                order = list(json.load(handle)['modules'])
            self.assertLess(order.index('test_a_freezes'), order.index('test_b_configures'))

    def test_what_a_module_scheduled_with_deletelater_is_deleted_before_the_next_module(self):
        # unittest runs no event loop, so `addCleanup(widget.deleteLater)` kept the widget (and
        # its timers) alive into the next module of the shard
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_schedules='''
                    import sys
                    import unittest
                    from PySide6.QtCore import QObject
                    from PySide6.QtWidgets import QApplication

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []
                    KEPT = []       # the wrapper stays alive, as a widget held by a window does

                    class T(unittest.TestCase):
                        def test_schedule_a_deletion(self):
                            leftover = QObject()
                            KEPT.append(leftover)
                            leftover.destroyed.connect(lambda *_: GONE.append(True))
                            self.addCleanup(leftover.deleteLater)
                            sys.modules['scheduled_deletion_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_deleted(self):
                            self.assertEqual(sys.modules['scheduled_deletion_probe'], [True])
                ''')
            order = os.path.join(d, 'logs', 'shard-01.json')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(order, encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_schedules'), names.index('test_b_checks'))

    def test_it_is_deleted_before_the_next_test_of_the_module(self):
        # #135: the 45 windows of one module, deleted together, took minutes; one by one they do not
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a_schedules='''
                import sys
                import unittest
                from PySide6.QtCore import QObject
                from PySide6.QtWidgets import QApplication

                APP = QApplication.instance() or QApplication(sys.argv)
                GONE = []
                KEPT = []
                SEEN = []

                class T(unittest.TestCase):
                    def run(self, result=None):
                        # as tests/modal_guard.py does: the first cleanup, so the last to run
                        self.addCleanup(lambda: SEEN.append(list(GONE)))
                        return super().run(result)

                    def test_1_schedule_a_deletion(self):
                        for name in ('window', 'its helper'):
                            KEPT.append(QObject())
                            KEPT[-1].destroyed.connect(lambda *_, name=name: GONE.append(name))
                        KEPT[0].destroyed.connect(KEPT[1].deleteLater)
                        self.addCleanup(KEPT[0].deleteLater)
                        self.addCleanup(lambda: self.assertEqual(GONE, []))     # control: not by itself

                    def test_2_it_was_deleted(self):
                        self.assertEqual(GONE, ['window', 'its helper'])
                        self.assertEqual(SEEN, [GONE])
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 3 tests', proc.stdout)

    def test_a_module_that_ends_in_a_dictation_does_not_stop_the_transcripts_of_the_next(self):
        """2026-12-29: a test of the program's status left the engine's gate paused, and a transcript in a later
        module of the shard waited for its turn until the shard was ended after 300 s."""
        module = f'''
                import sys
                import unittest
                sys.path.insert(0, {os.path.join(REPO, 'src')!r})
                from whispernib import engine_gate

                class T(unittest.TestCase):
                    def test_gets_its_turn_and_leaves_it_paused(self):
                        self.assertEqual(engine_gate.GATE.state()['paused_reasons'], [])
                        engine_gate.GATE.set_paused('dictation', True)
        '''
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a=module, test_b=module)       # whichever of them comes second
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 3 tests', proc.stdout)

    def test_a_timer_that_was_freed_on_another_thread_fails_the_test(self):
        """#513: Qt only says it, and the process dies later in a test without a fault."""
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a='''
                import sys
                import threading
                import unittest
                from PySide6.QtCore import QObject, QTimer
                from PySide6.QtWidgets import QApplication

                APP = QApplication.instance() or QApplication(sys.argv)

                class T(unittest.TestCase):
                    def drop(self, on_a_worker):
                        owner = QObject()
                        QTimer(owner).start(3600 * 1000)
                        held = [owner]
                        del owner
                        if on_a_worker:
                            thread = threading.Thread(target=held.clear)
                            thread.start()
                            thread.join()

                    def test_1_here(self):
                        self.drop(False)

                    def test_2_on_a_worker(self):
                        self.drop(True)

                    def test_3_here_again(self):
                        self.drop(False)
            ''')
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                entry = json.load(handle)['modules']['test_a']
        self.assertEqual([e['id'] for e in entry['errors']], ['test_a.T.test_2_on_a_worker'], proc.stdout)
        self.assertIn('another thread', entry['errors'][0]['traceback'])
        self.assertNotEqual(proc.returncode, 0)

    def test_what_a_collected_widget_schedules_is_deleted_before_the_next_module(self):
        # an animation's helper goes with deleteLater() when its widget is destroyed (live_animation)
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_leaks='''
                    import gc
                    import sys
                    import unittest
                    from PySide6.QtCore import QObject
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []

                    class T(unittest.TestCase):
                        def test_leave_a_cycle(self):
                            gc.disable()        # only the runner may collect it
                            widget, helper = QWidget(), QObject(APP)
                            widget.itself = widget
                            helper.destroyed.connect(lambda *_: GONE.append(True))
                            widget.destroyed.connect(helper.deleteLater)
                            sys.modules['helper_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_deleted(self):
                            self.assertEqual(sys.modules['helper_probe'], [True])
                ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_leaks'), names.index('test_b_checks'))

    def test_a_widget_left_in_a_cycle_is_destroyed_before_the_next_module(self):
        # #134: otherwise the collector frees it at a moment nobody chose, in a later module
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_leaks='''
                    import gc
                    import sys
                    import unittest
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []

                    class T(unittest.TestCase):
                        def test_leave_a_cycle(self):
                            gc.disable()        # only the runner may collect it
                            widget = QWidget()
                            widget.itself = widget
                            widget.destroyed.connect(lambda *_: GONE.append(True))
                            sys.modules['garbage_widget_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_destroyed(self):
                            self.assertEqual(sys.modules['garbage_widget_probe'], [True])
                ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_leaks'), names.index('test_b_checks'))

    def test_a_module_that_leaves_very_many_widgets_is_the_one_that_fails(self):
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        for count, faults in ((rtp.LEFT_WIDGETS_MAX, 0), (rtp.LEFT_WIDGETS_MAX + 1, 1)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as d:
                proc = self.run_tree(d, test_a_leaves=f'''
                    import sys
                    import unittest
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)

                    class T(unittest.TestCase):
                        def test_leave_them(self):
                            sys.modules['kept_probe'] = [QWidget() for _ in range({count})]
                ''')
                self.assertEqual(proc.returncode, faults, proc.stdout + proc.stderr)
                self.assertIn(f'left {count} widgets', proc.stdout)
                self.assertEqual('close_and_delete()' in proc.stdout, bool(faults))

    def test_a_module_that_leaves_an_application_without_widgets_is_the_one_that_fails(self):
        # test_early_notice did, and the shard aborted in whichever widget module came next
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        widget = '''
            import sys
            import unittest
            from PySide6.QtWidgets import QApplication, QWidget

            class T(unittest.TestCase):
                def test_make_a_widget(self):
                    sys.modules['widget_probe'] = QApplication.instance() or QApplication(sys.argv)
                    QWidget().deleteLater()
        '''
        for module, kind, faults in (('QtCore', 'QCoreApplication', 1),
                                     ('QtGui', 'QGuiApplication', 1),
                                     ('QtWidgets', 'QApplication', 0)):
            leaves = f'''
                # the longest module, so that the runner starts it first {'.' * 600}
                import sys
                import unittest
                from PySide6.{module} import {kind}

                class T(unittest.TestCase):
                    def test_leave_it(self):
                        sys.modules['application_probe'] = {kind}(sys.argv)
            '''
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                proc = self.run_tree(d, test_leaves=leaves, test_widget=widget)
                output = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, faults, output)
                with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                    modules = json.load(handle)['modules']
                self.assertEqual(list(modules)[0], 'test_leaves')
                # every module ran to its end, and only the one that left the wrong one is to blame
                self.assertEqual({name: len(entry['errors']) for name, entry in modules.items()},
                                 {'test_leaves': faults, 'test_widget': 0, 'test_after': 0})
                self.assertEqual(f'test_leaves left a {kind} behind' in output, bool(faults))

    def test_a_genuine_import_error_is_still_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_broken='import no_such_module_for_issue_24\n')
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn('failures=0 errors=1 skipped=0 expected_failures=0', proc.stdout)
            self.assertIn('no_result_modules=0', proc.stdout)
            self.assertNotIn('SKIPPED MODULE', proc.stdout)
            self.assertIn('no_such_module_for_issue_24', proc.stdout)
