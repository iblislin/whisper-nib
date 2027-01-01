# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#269: the sanitizer runs of the whisper.cpp fork (tools/native-sanitizers.sh, the workflow of the same name,
tools/streaming-d/tiny_model.py). What needs no compiler and no whisper.cpp is pinned here; the runs themselves are
the workflow's, with planted faults in each and two controls by hand.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_native_sanitizers
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import fnmatch
import io
import contextlib
import re
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

import numpy as np
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-d'))
import tiny_model  # noqa: E402
import wcpp_adapter  # noqa: E402
import wcpp_server_test  # noqa: E402

SCRIPT = os.path.join(REPO, 'tools', 'native-sanitizers.sh')
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'native-sanitizers.yml')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class TheTinyModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        # like models/for-tests-ggml-large.bin of whisper.cpp: hyperparameters, filters, words, no tensor
        cls.words = [b'a', b'bc', b'']
        cls.head = (struct.pack('<2i', 80, 3) + np.arange(240, dtype='<f4').tobytes() + struct.pack('<i', 3)
                    + b''.join(struct.pack('<i', len(w)) + w for w in cls.words))
        source = os.path.join(folder.name, 'vocabulary.bin')
        with open(source, 'wb') as f:
            f.write(struct.pack('<I11i', 0x67676d6c, 51865, 1500, 1280, 20, 32, 448, 1280, 20, 32, 80, 1) + cls.head)
        cls.source, cls.out = source, os.path.join(folder.name, 'model')
        with contextlib.redirect_stdout(io.StringIO()):
            tiny_model.main(['--vocabulary', source, '--out', cls.out])

    def path(self, name):
        return os.path.join(self.out, name)

    def test_it_makes_the_four_files(self):
        self.assertEqual(sorted(os.listdir(self.out)), ['adapter.gguf', 'clip.wav', 'model.bin', 'wrong.gguf'])

    def test_the_vocabulary_and_the_filters_are_copied(self):
        self.assertEqual(tiny_model.read_vocabulary(self.path('model.bin')), (51865, 80, self.head))

    def test_it_has_the_layout_that_the_stream_wants(self):
        # whisper-stream.cpp: TURBO_TEXT_LAYERS, TURBO_TEXT_HEADS, equal widths, 1500 frames, multilingual
        hp, _ = wcpp_adapter.read_ggml(self.path('model.bin'), [])
        self.assertEqual((hp['n_text_layer'], hp['n_text_head'], hp['n_audio_ctx']), (4, 20, 1500))
        self.assertEqual(hp['n_text_state'], hp['n_audio_state'])
        self.assertEqual(hp['n_text_state'] % hp['n_text_head'], 0)
        self.assertGreaterEqual(hp['n_vocab'], 51865)

    def test_it_has_every_tensor_and_nothing_behind_them(self):
        names, end = [], 0
        with open(self.path('model.bin'), 'rb') as f:
            f.seek(48 + len(self.head))
            while head := f.read(12):
                dims, length, kind = struct.unpack('<3i', head)
                ne = struct.unpack(f'<{dims}i', f.read(4 * dims))
                names.append(f.read(length).decode())
                f.seek(wcpp_adapter.tensor_bytes(kind, ne), 1)
                end = f.tell()
        self.assertEqual(end, os.path.getsize(self.path('model.bin')))
        self.assertEqual(len(names), len(set(names)))
        # 3 embeddings, 4 of the convolutions, 4 of the last norms; 15 tensors in an encoder layer, 24 in a decoder layer
        self.assertEqual(len(names), 3 + 4 + 4 + 15 * tiny_model.AUDIO_LAYERS + 24 * tiny_model.TEXT_LAYERS)

    def test_one_adapter_fits_the_model_and_the_other_does_not(self):
        _hp, mine = wcpp_adapter.fingerprint(self.path('model.bin'))
        keys = [wcpp_adapter.read_gguf(self.path(name))[0]['whisper.adapter.base.fingerprints']
                for name in ('adapter.gguf', 'wrong.gguf')]
        self.assertEqual(keys[0], [mine])
        self.assertNotIn(mine, keys[1])

    def test_the_clip_is_long_enough_for_the_server_test(self):
        clip = wcpp_server_test.read_audio(self.path('clip.wav'))
        self.assertGreaterEqual(len(clip), 12 * wcpp_server_test.SAMPLE_RATE)
        self.assertGreater(np.abs(clip).max(), 3000)

    def test_a_file_that_is_no_model_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'not a whisper.cpp ggml file'):
            tiny_model.read_vocabulary(self.path('clip.wav'))


class TheLimitsOfTheServerTest(unittest.TestCase):
    """The two sizes that were constants: a run by hand with a real model stays as it was."""

    def arguments(self, *more):
        seen = []

        class Suite:
            check = wcpp_server_test.Checks()
            cancel_ms = leave_ms = None
            alloc = {}

            def __init__(self, a, tmp):
                seen.append(a)

            def __getattr__(self, name):
                return lambda: None
        needed = ['--server', 's', '--model', 'm', '--adapter', 'a', '--wrong-adapter', 'w', '--clip', 'c']
        with mock.patch.object(wcpp_server_test, 'Suite', Suite), \
                mock.patch.object(sys, 'argv', ['wcpp_server_test.py', *needed, *more]), \
                contextlib.redirect_stdout(io.StringIO()):
            wcpp_server_test.main()
        return seen[0]

    def test_the_defaults_are_the_old_constants(self):
        a = self.arguments()
        self.assertEqual((a.kv_min, a.alloc_min), (50000000, 1000000))

    def test_a_smaller_one_reaches_the_library_that_fails_allocations(self):
        a = self.arguments('--alloc-min', '200000', '--kv-min', '3000000')
        with tempfile.TemporaryDirectory() as tmp:
            suite = wcpp_server_test.Suite.__new__(wcpp_server_test.Suite)
            suite.a, suite.tmp = a, tmp
            suite.server = mock.Mock()
            with mock.patch.object(wcpp_server_test.subprocess, 'run'):
                suite.failing('x', None, 1)
                suite.failing('y', None, 1, at_least=a.kv_min)
        sizes = [call.kwargs['env']['FAIL_MIN'] for call in suite.server.call_args_list]
        self.assertEqual(sizes, ['200000', '3000000'])


class TheScript(unittest.TestCase):
    def test_it_parses(self):
        done = subprocess.run(['bash', '-n', SCRIPT], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_a_wrong_call_says_how(self):
        for arguments in ([], ['msan'], ['asan', '--nothing'], ['tsan', '--work']):
            done = subprocess.run([SCRIPT, *arguments], capture_output=True, text=True)
            self.assertEqual(done.returncode, 2, arguments)
            self.assertIn('native-sanitizers.sh asan|tsan [--control]', done.stderr)

    def test_the_controls_still_fit_the_patches(self):
        patches = os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches')
        self.assertEqual(len(fnmatch.filter(os.listdir(patches), '0014-*.patch')), 1)
        # the lock that the tsan control takes out: the first one after `void begin(`
        routes = [p for p in os.listdir(patches) if p.startswith('0015-')]
        text = '\n'.join(line[1:] for line in read(os.path.join(patches, routes[0])).split('\n') if line.startswith('+'))
        begin = text[text.index('void begin('):]
        self.assertIn('std::lock_guard<std::mutex> lock(stream_mutex);', begin[:begin.index('lock_guard') + 60])
        # the address that the asan control moves by one column: where the q8_0 tiles write
        tiles = [p for p in os.listdir(patches) if 'multiply-q8_0-weights-in-tiles' in p]
        self.assertEqual(read(os.path.join(patches, tiles[0])).count('(char *)dst->data + ir0*nb1,'), 1)

    def test_the_engine_controls_still_fit_the_engine(self):
        # asan: a piece of the sound is read into one sample less; tsan: the queue's lock in run() is taken out, and the
        # preview's begin takes no lock (#465 step 3). Each sed must find exactly one place (the script also dies when
        # the copy does not differ in one line)
        main = read(os.path.join(REPO, 'engine', 'src', 'main.cpp'))
        self.assertEqual(main.count('piece(SOUND_PIECE_BYTES / sizeof(std::int16_t));'), 1)
        queue = read(os.path.join(REPO, 'engine', 'src', 'recognizer.cpp'))
        run = queue[queue.index('void compute_queue::run('):]
        run = run[:run.index('tasks.push_back')]
        self.assertEqual(run.count('std::lock_guard<std::mutex> lock(mutex);'), 1)
        preview = read(os.path.join(REPO, 'engine', 'src', 'preview.cpp'))
        begin = preview[preview.index('json preview::begin('):]
        begin = begin[:begin.index('lock_guard') + len('std::lock_guard<std::mutex> lock(stream_mutex);') + 20]
        self.assertEqual(begin.count('std::lock_guard<std::mutex> lock(stream_mutex);'), 1)
        script = read(SCRIPT)
        for fault in ("engine_fault piece main.cpp", "engine_fault queue recognizer.cpp", "engine_fault begin preview.cpp"):
            self.assertIn(fault, script)

    def test_the_tiles_are_built_in(self):
        # without the switch the products would be computed the old way, and the run would say nothing about the tiles
        self.assertIn('-DGGML_LLAMAFILE=ON', read(SCRIPT))
        for package in (('packaging', 'linux', 'build-native.sh'), ('packaging', 'windows', 'build-whispercpp.ps1')):
            self.assertIn('-DGGML_LLAMAFILE=ON', read(os.path.join(REPO, *package)))


class TheWorkflow(unittest.TestCase):
    def setUp(self):
        self.text = read(WORKFLOW)
        self.workflow = yaml.safe_load(self.text)
        self.on = self.workflow[True]       # YAML reads the key `on` as true

    def test_it_needs_no_secret_and_only_reads(self):
        self.assertEqual(self.workflow['permissions'], {'contents': 'read'})
        self.assertNotIn('secrets.', self.text)
        for job in self.workflow['jobs'].values():
            self.assertNotIn('permissions', job)

    def test_every_action_is_pinned(self):
        uses = re.findall(r'uses: (\S+)', self.text)
        self.assertTrue(uses)
        for ref in uses:
            self.assertRegex(ref, r'^(\./\.github/actions/test-env|[\w./-]+@[0-9a-f]{40})$')

    def test_it_runs_when_something_it_uses_changes_and_only_then(self):
        paths = self.on['push']['paths']
        script = read(SCRIPT)
        used = {'packaging/linux/common.sh', 'packaging/linux/pins.env', 'tools/native-sanitizers.sh',
                '.github/workflows/native-sanitizers.yml', 'packaging/whisper.cpp/patches/*.patch',
                'tools/streaming-d/wcpp_server.py', 'tools/streaming-d/wcpp_adapter.py',        # imported
                'src/whispernib/whispercpp_tokens.py', 'src/whispernib/token_table.py',   # (#381)
                # what the server test's "tokens" case reads (#294)
                'tests/fixtures/whispercpp_token_ids.json', 'assets/whisper-tokenizer.json', 'assets/whisper-tokens.bin',
                # what the bridge asks, and where the engine's answer comes from (#383)
                'tests/contract/server_suite.py', 'src/whispernib/model_details.py',
                # the engine that is built and tested on the fork (#465)
                'engine/**'}
        used |= set(re.findall(r'\$REPO/((?:tools/streaming-d|tests)/\w+\.py|tools/whispercpp-q8-tiles/\w+\.cpp)', script))
        self.assertEqual(set(paths), used)
        for path in paths:
            self.assertTrue(any(fnmatch.fnmatch(os.path.join(os.path.dirname(path), name), path)
                                for name in os.listdir(os.path.join(REPO, os.path.dirname(path)))), path)

    def test_both_sanitizers_and_the_control_by_hand(self):
        job = self.workflow['jobs']['sanitizer']
        self.assertEqual(job['strategy']['matrix']['kind'], ['asan', 'tsan'])
        self.assertIs(self.on['workflow_dispatch']['inputs']['control']['default'], False)
        self.assertIn('--control', self.text)
        self.assertLessEqual(job['timeout-minutes'], 60)        # (without one a hanging server costs six hours)

    def test_the_guide_has_the_commands(self):
        guide = read(os.path.join(REPO, 'docs', 'whispercpp-backend.md'))
        for kind in ('asan', 'tsan'):
            self.assertRegex(guide, rf'(?m)^tools/native-sanitizers\.sh {kind} +#')
            self.assertRegex(guide, rf'(?m)^tools/native-sanitizers\.sh {kind} --control +#')


if __name__ == '__main__':
    unittest.main()
