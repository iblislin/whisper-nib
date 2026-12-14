# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/gpu-train/colab_helpers.py, the GPU-free logic of notebooks/train_lora_colab.ipynb (#74).

Run:  PYTHONDONTWRITEBYTECODE=1 ~/venv/whisper-nib-314/bin/python -m unittest tests.test_colab_helpers -v

Standard library only (so is the module). Nothing reads a real recording or a real checkpoint: every
directory is built under a TemporaryDirectory.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import importlib.util
import io
import json
import os
import re
import shlex
import tarfile
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'gpu-train')
_SPEC = importlib.util.spec_from_file_location('colab_helpers', os.path.join(TOOLS, 'colab_helpers.py'))
ch = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ch)

SECRET = 'SENTINEL-私密文字'   # a label that must never be echoed


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def make_checkpoint(root, step, reason='periodic', complete=True, state=True, meta=True):
    d = os.path.join(root, f'ckpt-{step}' + ('' if complete else '.tmp'))
    os.makedirs(d, exist_ok=True)
    if meta:
        write(os.path.join(d, 'meta.json'), json.dumps({'step': step, 'reason': reason}))
    if state:
        write(os.path.join(d, 'trainer_state.pt'), 'x')


class PlatformAndPaths(unittest.TestCase):
    def test_detect_platform(self):
        no_dir = lambda p: False  # noqa: E731
        self.assertEqual(ch.detect_platform({}, {}, no_dir), 'local')
        self.assertEqual(ch.detect_platform({}, {'google.colab': object()}, no_dir), 'colab')
        self.assertEqual(ch.detect_platform({'COLAB_RELEASE_TAG': 'r2026'}, {}, no_dir), 'colab')
        self.assertEqual(ch.detect_platform({'KAGGLE_KERNEL_RUN_TYPE': 'Interactive'}, {}, no_dir), 'kaggle')
        self.assertEqual(ch.detect_platform({}, {}, lambda p: p == '/kaggle/working'), 'kaggle')

    def test_colab_keeps_progress_on_drive_and_data_on_the_local_disk(self):
        p = ch.plan_paths('colab', 'r32-v3')
        self.assertEqual(p.persist, '/content/drive/MyDrive/whisper-nib-train/r32-v3')
        for kept in (p.checkpoint_dir, p.models_dir, p.mix_dir, p.vocab_dir, p.outputs_dir, p.logs_dir):
            self.assertTrue(kept.startswith(p.persist + '/'), kept)
        for scratch in (p.data, p.mix_work, p.merge_work):
            self.assertTrue(scratch.startswith('/content/work/'), scratch)
            self.assertFalse(scratch.startswith(p.persist), scratch)
        self.assertEqual(p.progress_file, p.persist + '/checkpoints/progress.json')
        self.assertEqual(p.final_adapter, p.persist + '/models/r32-v3/final')

    def test_kaggle_uses_working_for_what_must_be_kept(self):
        p = ch.plan_paths('kaggle', 'r32-v3')
        self.assertTrue(p.persist.startswith('/kaggle/working/'))
        self.assertTrue(p.work.startswith('/kaggle/temp/'))

    def test_a_run_name_that_could_escape_the_folder_is_refused(self):
        for bad in ('', '../x', 'a/b', 'a b', '.hidden', 'x' * 65, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ch.plan_paths('colab', bad)
        ch.plan_paths('colab', 'ok-1.2_x')

    def test_make_dirs_and_free_gb(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = ch.plan_paths('local', 'x', home=tmp)
            p.make_dirs()
            for d in (p.data, p.checkpoint_dir, p.vocab_dir, p.outputs_dir):
                self.assertTrue(os.path.isdir(d))
            self.assertGreater(ch.free_gb(os.path.join(tmp, 'does', 'not', 'exist')), 0)

    def test_restore_previous_output_for_a_new_kaggle_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            prev = os.path.join(tmp, 'input', 'prev')
            old = os.path.join(prev, 'whisper-nib-train', 'r1')
            make_checkpoint(os.path.join(old, 'checkpoints'), 300)
            write(os.path.join(old, 'vocab', 'hotwords.txt'), 'a, b')
            p = ch.plan_paths('local', 'r1', home=os.path.join(tmp, 'home'))
            logs = []
            self.assertEqual(ch.restore_previous_output(prev, p, log=logs.append), 1)
            self.assertEqual(read(p.hotwords_file), 'a, b')
            # nothing to do when checkpoints are already there, or no folder was given
            self.assertEqual(ch.restore_previous_output(prev, p, log=logs.append), 1)
            q = ch.plan_paths('local', 'r2', home=os.path.join(tmp, 'home2'))
            self.assertEqual(ch.restore_previous_output('', q), 0)
            self.assertEqual(ch.restore_previous_output(os.path.join(tmp, 'nope'), q, log=logs.append), 0)


class GpuCheck(unittest.TestCase):
    def test_parse_nvidia_smi(self):
        self.assertEqual(ch.parse_nvidia_smi('Tesla T4, 15360\n'), [{'name': 'Tesla T4', 'mib': 15360}])
        self.assertEqual(len(ch.parse_nvidia_smi('Tesla T4, 15360\nTesla T4, 15360\n')), 2)
        self.assertEqual(ch.parse_nvidia_smi(''), [])
        self.assertEqual(ch.parse_nvidia_smi('NVIDIA-SMI has failed because it could not communicate'), [])

    def test_query_gpus_survives_a_missing_nvidia_smi(self):
        def boom(*a, **k):
            raise FileNotFoundError('nvidia-smi')
        self.assertEqual(ch.query_gpus(run=boom), [])

        class Done:
            returncode, stdout = 9, 'Tesla T4, 15360'
        self.assertEqual(ch.query_gpus(run=lambda *a, **k: Done()), [])

    def test_verdicts(self):
        v, zh, en = ch.judge_gpu([{'name': 'Tesla T4', 'mib': 15360}])
        self.assertEqual(v, 'ok')
        self.assertIn('Tesla T4', zh)
        v, zh, en = ch.judge_gpu([{'name': 'Tesla K80', 'mib': 11441}])
        self.assertEqual(v, 'low_memory')
        self.assertIn('15 GB', zh)
        v, zh, en = ch.judge_gpu([])
        self.assertEqual(v, 'none')
        self.assertIn('T4 GPU', zh)                 # the menu path is spelled out for a first-time user
        self.assertIn('Runtime', en)
        v, zh, _ = ch.judge_gpu([], platform='kaggle')
        self.assertIn('Accelerator', zh)
        # the larger of several cards decides
        self.assertEqual(ch.judge_gpu([{'name': 'a', 'mib': 4000}, {'name': 'b', 'mib': 16384}])[0], 'ok')


class CommandsMatchTheRecipe(unittest.TestCase):
    """The notebook's command lines are the recipe of pipeline_r4.sh and the trainer's real flags."""

    def setUp(self):
        self.paths = ch.plan_paths('colab', 'r32-v3')

    def flags_of(self, script):
        return set(re.findall(r'add_argument\(\s*"(--[a-z0-9-]+)"', read(os.path.join(TOOLS, script))))

    @staticmethod
    def pairs(cmd):
        """{flag: [values]} of a command line."""
        out, cur = {}, None
        for tok in cmd[2:]:
            if tok.startswith('--'):
                cur = tok
                out.setdefault(cur, [])
            elif cur:
                out[cur].append(tok)
        return out

    def test_every_flag_exists_in_the_scripts(self):
        train = self.pairs(ch.train_command(TOOLS, self.paths))
        self.assertLessEqual(set(train), self.flags_of('train_lora_r32.py') | {'--gradient-checkpointing'})
        mix = self.pairs(ch.mix_command(TOOLS, self.paths, user_manifest='/m', user_audio_root='/w'))
        self.assertLessEqual(set(mix), self.flags_of('build_train_mix_real.py'))

    def test_train_command_has_the_round_3_2_hyperparameters(self):
        t = self.pairs(ch.train_command(TOOLS, self.paths))
        pipeline = read(os.path.join(TOOLS, 'pipeline_r4.sh'))
        self.assertEqual(t['--lora-r'], ['32'])
        self.assertEqual(t['--lora-alpha'], ['64'])
        self.assertEqual(t['--lora-dropout'], ['0.05'])
        self.assertEqual(t['--lr'], ['1e-4'])
        self.assertEqual(t['--seed'], ['0'])
        self.assertEqual(t['--timestamp-fraction'], ['0.5'])
        self.assertEqual(t['--prompt-fraction'], ['0.5'])
        # the default is the number of steps that makes the SAME 3.6 passes round 3.2 made (1,793 steps
        # of 32 over 15,931 rows) over the real-speech mix
        rows = sum(ch.MIX_ROWS.values())
        self.assertEqual(t['--max-steps'], [str(ch.steps_for(rows))])
        self.assertAlmostEqual(ch.RECIPE['max_steps'] * 32 / rows, 1793 * 32 / 15931, delta=0.02)
        self.assertAlmostEqual(ch.steps_for(15931), 1793, delta=1)      # the control: the formula gives r3.2's own number
        self.assertEqual(ch.MIX_ROWS['cv_train'] + ch.MIX_ROWS['ntuml'], 10113)     # the real rows of r3.2's mix
        self.assertEqual(t['--warmup-steps'], ['200'])
        self.assertEqual(t['--dev-loss-every'], ['250'])
        # ... as the pipeline that trained r3.2 / r4 states them
        for needle in ('--lr 1e-4', '--lora-r 32 --lora-alpha 64 --lora-dropout 0.05', '--seed 0',
                       '--timestamp-fraction 0.5', '--prompt-fraction 0.5',
                       'WARMUP_STEPS=200', 'DEV_LOSS_EVERY=250'):
            self.assertIn(needle, pipeline)

    def test_train_command_resumes_into_the_drive_checkpoint_dir(self):
        t = self.pairs(ch.train_command(TOOLS, self.paths))
        self.assertEqual(t['--resume'], ['auto'])
        self.assertEqual(t['--checkpoint-dir'], [self.paths.checkpoint_dir])
        self.assertTrue(t['--models-dir'][0].startswith(self.paths.persist))
        self.assertTrue(t['--log-dir'][0].startswith(self.paths.persist))
        self.assertTrue(t['--hotwords-file'][0].startswith(self.paths.persist))
        self.assertEqual(t['--base-model'], ['openai/whisper-large-v3'])

    def test_the_effective_batch_is_always_32(self):
        for b, a in ((4, 8), (8, 4), (16, 2), (2, 16)):
            ch.train_command(TOOLS, self.paths, batch_size=b, grad_accum=a)
        for b, a in ((4, 4), (8, 8), (1, 1)):
            with self.assertRaises(ValueError):
                ch.train_command(TOOLS, self.paths, batch_size=b, grad_accum=a)

    def test_ctc_weight_is_off_by_default_and_adds_exactly_its_two_flags(self):
        plain = ch.train_command(TOOLS, self.paths)
        self.assertNotIn('--ctc-weight', plain)
        self.assertEqual(ch.train_command(TOOLS, self.paths, ctc_weight=0), plain)
        with_ctc = ch.train_command(TOOLS, self.paths, ctc_weight=0.3)
        self.assertEqual(with_ctc[:len(plain)], plain)
        t = self.pairs(with_ctc)
        self.assertEqual((t['--ctc-weight'], t['--ctc-targets']), (['0.3'], ['chars']))
        self.assertLessEqual(set(t), self.flags_of('train_lora_r32.py') | {'--gradient-checkpointing'})
        for bad in (-0.1, 1.5):
            with self.assertRaises(ValueError):
                ch.train_command(TOOLS, self.paths, ctc_weight=bad)

    def test_a_short_test_run_gets_a_short_warmup(self):
        t = self.pairs(ch.train_command(TOOLS, self.paths, max_steps=20))
        self.assertEqual(t['--warmup-steps'], ['2'])

    def test_mix_command_keeps_the_real_rows_sampling_of_pipeline_r4s_build_step(self):
        """The sampling and label flags both builders share are the same as in pipeline_r4.sh; the
        flags that only shaped the synthetic pool are gone (build_train_mix_real.py has none)."""
        pipeline = read(os.path.join(TOOLS, 'pipeline_r4.sh'))
        block = pipeline.split('python3 /work/train/build_train_mix_r4.py', 1)[1].split('"${USER_ARGS[@]}"', 1)[0]
        block = block.replace('\\\n', ' ')
        theirs = self.pairs(['x', 'x'] + shlex.split(block))
        ours = self.pairs(ch.mix_command(TOOLS, self.paths))
        compared = 0
        for flag in ('--clean-cjk-labels', '--normalise-labels', '--ntuml-sample-n', '--dev-sample-n', '--seed'):
            self.assertIn(flag, ours, flag)
            self.assertEqual(ours[flag], theirs[flag], flag)
            compared += 1
        self.assertEqual(compared, 5)
        for gone in ('--no-oversample', '--multi-fraction', '--dedupe-synth-by-text', '--synth-manifests-drop-source',
                     '--multi-wav-dir'):
            self.assertIn(gone, theirs, f'control: pipeline_r4.sh does use {gone}')
            self.assertNotIn(gone, ours, gone)
        self.assertNotIn('synth', ' '.join(ch.mix_command(TOOLS, self.paths)))

    def test_nothing_of_the_hosted_or_fetched_data_is_synthetic(self):
        self.assertEqual(ch.DEFAULT_DATASET_REPO, 'iblislin/whisper-zhtw-train-real')
        text = read(os.path.join(TOOLS, 'package_dataset.py'))
        self.assertNotIn('--synth', text)                     # no option to package it
        self.assertNotIn('select_synth', text)
        self.assertNotIn('"license: odc-by"', text)

    def test_the_user_slot_and_the_cap_are_opt_in(self):
        plain = ch.mix_command(TOOLS, self.paths)
        self.assertNotIn('--user-manifest', plain)
        self.assertNotIn('--cap-total', plain)
        with_user = ch.mix_command(TOOLS, self.paths, user_manifest='/m/user_set.jsonl',
                                   user_audio_root='/m/wav', user_copies=4, cap_total=400)
        self.assertEqual(with_user[with_user.index('--user-copies') + 1], '4')
        self.assertEqual(with_user[with_user.index('--cap-total') + 1], '400')

    def test_pinned_versions_are_the_ones_of_the_training_image(self):
        plan = read(os.path.join(REPO, 'docs', 'PLAN-breeze-turbo-pilot.md'))
        for pkg, ver in (('transformers', '4.57.6'), ('peft', '0.21.0'), ('ctranslate2', '4.8.2')):
            self.assertIn(f'{pkg}=={ver}', ch.PINNED_PACKAGES)
            self.assertIn(f'{pkg} {ver}', plan)


class Checkpoints(unittest.TestCase):
    def test_only_complete_checkpoints_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_checkpoint(tmp, 100)
            make_checkpoint(tmp, 200, reason='final')
            make_checkpoint(tmp, 300, complete=False)        # a crashed write: ckpt-300.tmp
            make_checkpoint(tmp, 400, state=False)           # synced halfway: no trainer_state.pt
            make_checkpoint(tmp, 500, meta=False)
            write(os.path.join(tmp, 'ckpt-600', 'meta.json'), '{not json')
            write(os.path.join(tmp, 'notes.txt'), 'x')
            self.assertEqual(ch.list_checkpoints(tmp), [(100, 'ckpt-100', 'periodic'), (200, 'ckpt-200', 'final')])
            self.assertEqual(ch.list_checkpoints(os.path.join(tmp, 'missing')), [])

    def test_resume_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = ch.plan_paths('local', 'x', home=tmp)
            p.make_dirs()
            s = ch.resume_status(p)
            self.assertEqual(s['kind'], 'fresh')
            self.assertIn('第 0 步', s['zh'])
            make_checkpoint(p.checkpoint_dir, 500)
            s = ch.resume_status(p)
            self.assertEqual((s['kind'], s['step']), ('resume', 500))
            self.assertIn('第 500 步', s['zh'])
            self.assertIn('not start over', s['en'])
            # finished needs BOTH the progress file and the final adapter
            write(p.progress_file, json.dumps({'state': 'finished', 'step': 1793}))
            self.assertEqual(ch.resume_status(p)['kind'], 'resume')
            os.makedirs(p.final_adapter)
            s = ch.resume_status(p)
            self.assertEqual((s['kind'], s['step']), ('finished', 1793))


class Progress(unittest.TestCase):
    SAMPLE = {"state": "running", "step": 640, "max_steps": 1793, "epoch": 1, "loss": 1.2345, "lr": 0.0001,
              "elapsed_s": 5120.4, "eta_s": 9210.0, "resumed_from_step": 500,
              "last_checkpoint": {"step": 500, "path": "x/ckpt-500", "time": "2026-12-12T03:10:00+0800"},
              "updated": "2026-12-12T03:41:12+0800"}   # the example of tools/gpu-train/README.md

    def test_format_progress(self):
        line = ch.format_progress(self.SAMPLE)
        self.assertIn('640/1793', line)
        self.assertIn('35.7%', line)
        self.assertIn('loss 1.234', line)
        self.assertIn('2 小時 33 分', line)
        self.assertIn('從第 500 步接續', line)
        self.assertIn('第 500 步', line)
        done = dict(self.SAMPLE, state='finished', stop_reason='max_steps', eta_s=None)
        self.assertIn('已結束（max_steps）', ch.format_progress(done))
        self.assertIn('剛開始', ch.format_progress(None))
        self.assertNotIn('CTC', line)
        with_ctc = ch.format_progress(dict(self.SAMPLE, ce_loss=1.1, ctc_loss=2.5))
        self.assertIn('loss 1.234（CE 1.100、CTC 2.500）', with_ctc)
        self.assertEqual(ch.format_duration(59), '0 分')
        self.assertEqual(ch.format_duration(3600), '1 小時 0 分')
        self.assertEqual(ch.format_duration(None), '?')

    def test_read_progress_tolerates_a_missing_or_torn_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(ch.read_progress(os.path.join(tmp, 'none.json')))
            write(os.path.join(tmp, 'p.json'), '{"step": 4')
            self.assertIsNone(ch.read_progress(os.path.join(tmp, 'p.json')))
            write(os.path.join(tmp, 'q.json'), '[1]')
            self.assertIsNone(ch.read_progress(os.path.join(tmp, 'q.json')))
            write(os.path.join(tmp, 'r.json'), json.dumps(self.SAMPLE))
            self.assertEqual(ch.read_progress(os.path.join(tmp, 'r.json'))['step'], 640)


class FakeProc:
    def __init__(self, polls):
        self.polls = list(polls)
        self.terminated = self.killed = False

    def poll(self):
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed = True


class RunAndWatch(unittest.TestCase):
    def test_prints_each_change_once_and_returns_the_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            progress = os.path.join(tmp, 'progress.json')
            steps = [{'step': 1, 'max_steps': 10, 'state': 'running'},
                     {'step': 1, 'max_steps': 10, 'state': 'running'},     # unchanged: not printed again
                     {'step': 5, 'max_steps': 10, 'state': 'running'},
                     {'step': 10, 'max_steps': 10, 'state': 'finished', 'stop_reason': 'max_steps'}]
            proc = FakeProc([None, None, None, None, 0])
            sleeps = []

            def sleep(_s):
                write(progress, json.dumps(steps[min(len(sleeps), len(steps) - 1)]))
                sleeps.append(_s)

            lines = []
            code = ch.run_and_watch(['trainer'], os.path.join(tmp, 'logs', 't.log'), progress, interval=7,
                                    out=lines.append, sleep=sleep, popen=lambda *a, **k: proc)
            self.assertEqual(code, 0)
            self.assertEqual(sleeps, [7, 7, 7, 7])
            texts = [re.sub(r'^\d\d:\d\d:\d\d  ', '', ln) for ln in lines]
            self.assertEqual(len(texts), len(set(texts)), texts)
            self.assertIn('剛開始', texts[0])
            self.assertIn('第 10/10 步', texts[-1])
            self.assertTrue(os.path.isfile(os.path.join(tmp, 'logs', 't.log')))

    def test_a_failing_trainer_returns_its_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = ch.run_and_watch(['x'], os.path.join(tmp, 'l.log'), os.path.join(tmp, 'p.json'),
                                    out=lambda *_: None, sleep=lambda _s: None,
                                    popen=lambda *a, **k: FakeProc([3]))
            self.assertEqual(code, 3)

    def test_the_stop_button_terminates_the_trainer(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = FakeProc([None])

            def sleep(_s):
                raise KeyboardInterrupt

            with self.assertRaises(KeyboardInterrupt):
                ch.run_and_watch(['x'], os.path.join(tmp, 'l.log'), os.path.join(tmp, 'p.json'),
                                 out=lambda *_: None, sleep=sleep, popen=lambda *a, **k: proc)
            self.assertTrue(proc.terminated)

    def test_really_runs_a_child_process_and_logs_its_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, 'child.log')
            code = ch.run_and_watch(['python3', '-c', 'print("hello from the trainer")'], log,
                                    os.path.join(tmp, 'p.json'), interval=0.05, out=lambda *_: None)
            self.assertEqual(code, 0)
            self.assertIn('hello from the trainer', read(log))
            self.assertEqual(ch.log_tail(log, 5), ['hello from the trainer'])
            self.assertEqual(ch.log_tail(os.path.join(tmp, 'absent.log')), [])

    def test_run_logged_keeps_the_full_output_in_the_log_and_returns_the_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, 'sub', 'step.log')
            code, tail = ch.run_logged(['python3', '-c', 'import sys; print("\\n".join(map(str, range(50))), flush=True); '
                                        'print("boom", file=sys.stderr); sys.exit(4)'], log, tail=3)
            self.assertEqual(code, 4)
            self.assertEqual(tail, ['48', '49', 'boom'])
            self.assertIn('\n0\n', read(log))
            code, _ = ch.run_logged(['python3', '-c', 'pass'], log)      # appended, not replaced
            self.assertEqual(code, 0)
            self.assertIn('\n0\n', read(log))
            self.assertEqual(read(log).count('$ python3'), 2)


class Integrity(unittest.TestCase):
    def make_tree(self, tmp):
        write(os.path.join(tmp, 'a', 'one.txt'), 'one')
        write(os.path.join(tmp, 'two.txt'), 'two')
        sums = ''.join(f'{ch.file_sha256(os.path.join(tmp, rel))}  {rel}\n' for rel in ('a/one.txt', 'two.txt'))
        write(os.path.join(tmp, 'SHA256SUMS'), sums)

    def test_verify_sha256sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_tree(tmp)
            self.assertEqual(ch.verify_sha256sums(tmp), (2, []))
            write(os.path.join(tmp, 'two.txt'), 'TWO')
            n, problems = ch.verify_sha256sums(tmp)
            self.assertEqual((n, problems), (1, ['checksum differs: two.txt']))
            os.remove(os.path.join(tmp, 'a', 'one.txt'))
            self.assertIn('missing: a/one.txt', ch.verify_sha256sums(tmp)[1])
            self.assertEqual(ch.verify_sha256sums(os.path.join(tmp, 'a'))[0], 0)
            write(os.path.join(tmp, 'SHA256SUMS'), 'garbage\n')
            self.assertTrue(ch.verify_sha256sums(tmp)[1][0].startswith('unreadable'))

    def test_check_user_set_reports_counts_never_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [{'audio': 'ok.wav', 'text': SECRET, 'duration': 3.0},
                    {'audio': 'long.wav', 'text': SECRET, 'duration': 31.0},
                    {'audio': 'gone.wav', 'text': SECRET, 'duration': 2.0},
                    {'audio': 'sub/x.wav', 'text': SECRET, 'duration': 2.0},
                    {'audio': 'empty.wav', 'text': '  ', 'duration': 2.0},
                    {'text': SECRET}]
            for name in ('ok.wav', 'long.wav', 'empty.wav'):
                write(os.path.join(tmp, 'wav', name), 'x')
            write(os.path.join(tmp, 'user_set.jsonl'), '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n')
            n, problems = ch.check_user_set(tmp)
            self.assertEqual(n, 6)
            self.assertEqual(len(problems), 4, problems)
            self.assertNotIn(SECRET, ' '.join(problems))
            self.assertIn('2 malformed rows', ' '.join(problems))
            self.assertIn('1 rows whose wav is missing', ' '.join(problems))
            # the control: a clean folder has no problem
            write(os.path.join(tmp, 'user_set.jsonl'), json.dumps(rows[0], ensure_ascii=False) + '\n')
            self.assertEqual(ch.check_user_set(tmp), (1, []))
            self.assertIn('not found', ch.check_user_set(os.path.join(tmp, 'wav'))[1][0])
            self.assertEqual(ch.check_user_set(tmp)[0], 1)

    def test_compare_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            kept, rebuilt = os.path.join(tmp, 'kept'), os.path.join(tmp, 'rebuilt')
            write(os.path.join(rebuilt, 'train_mix.jsonl'), 'A')
            write(os.path.join(rebuilt, 'dev.jsonl'), 'D')
            self.assertEqual(ch.compare_mix(kept, rebuilt), 'new')
            ch.persist_mix(rebuilt, kept)
            self.assertEqual(read(os.path.join(kept, 'dev.jsonl')), 'D')
            self.assertEqual(ch.compare_mix(kept, rebuilt), 'same')
            write(os.path.join(rebuilt, 'train_mix.jsonl'), 'B')
            self.assertEqual(ch.compare_mix(kept, rebuilt), 'different')


def make_tar(path, members):
    """members: [(name, bytes | None for a directory | ('link', target))]"""
    with tarfile.open(path, 'w') as t:
        for name, payload in members:
            info = tarfile.TarInfo(name)
            if payload is None:
                info.type = tarfile.DIRTYPE
                t.addfile(info)
            elif isinstance(payload, tuple):
                info.type, info.linkname = tarfile.SYMTYPE, payload[1]
                t.addfile(info)
            else:
                info.size = len(payload)
                t.addfile(info, io.BytesIO(payload))


class Archives(unittest.TestCase):
    def test_safe_extract_refuses_anything_that_escapes_or_is_not_a_plain_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, 'dest')
            os.makedirs(dest)
            for bad in ('../evil.txt', '/abs/evil.txt', 'a/../../evil.txt'):
                tar = os.path.join(tmp, 'bad.tar')
                make_tar(tar, [(bad, b'x')])
                with self.assertRaises(ValueError, msg=bad):
                    ch.safe_extract(tar, dest)
            make_tar(os.path.join(tmp, 'link.tar'), [('l', ('x', '/etc/passwd'))])
            with self.assertRaises(ValueError):
                ch.safe_extract(os.path.join(tmp, 'link.tar'), dest)
            self.assertEqual(os.listdir(dest), [])
            self.assertFalse(os.path.exists(os.path.join(tmp, 'evil.txt')))
            # the control: a well-formed archive extracts
            make_tar(os.path.join(tmp, 'ok.tar'), [('wav', None), ('wav/a.flac', b'abc')])
            self.assertEqual(ch.safe_extract(os.path.join(tmp, 'ok.tar'), dest), 2)
            self.assertEqual(read(os.path.join(dest, 'wav', 'a.flac')), 'abc')

    def test_extract_shards_runs_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tar(os.path.join(tmp, 'wav-00000.tar'), [('wav/a.flac', b'a')])
            make_tar(os.path.join(tmp, 'wav-00001.tar'), [('wav/b.flac', b'b')])
            make_tar(os.path.join(tmp, 'other.tar'), [('wav/c.flac', b'c')])      # not a shard name
            self.assertEqual(ch.extract_shards(tmp), 2)
            self.assertEqual(sorted(os.listdir(os.path.join(tmp, 'wav'))), ['a.flac', 'b.flac'])
            os.remove(os.path.join(tmp, 'wav', 'a.flac'))
            self.assertEqual(ch.extract_shards(tmp), 0)        # the marker: not extracted again

    def test_pack_dir_round_trip_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, 'src')
            write(os.path.join(src, 'wavs', 'x.wav'), 'w')
            write(os.path.join(src, 'manifest.jsonl'), 'm')
            tar = os.path.join(tmp, 'cache', 'ntuml.tar')
            ch.pack_dir(src, tar)
            self.assertEqual(os.listdir(os.path.join(tmp, 'cache')), ['ntuml.tar'])
            dst = os.path.join(tmp, 'dst')
            os.makedirs(dst)
            ch.safe_extract(tar, dst)
            self.assertEqual(read(os.path.join(dst, 'wavs', 'x.wav')), 'w')
            self.assertEqual(read(os.path.join(dst, 'manifest.jsonl')), 'm')
            self.assertAlmostEqual(ch.dir_size_gb(src), 2e-9)


class AfterTraining(unittest.TestCase):
    def test_find_final_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = ch.plan_paths('local', 'x', home=tmp)
            p.make_dirs()
            self.assertIsNone(ch.find_final_adapter(p))
            make_checkpoint(p.checkpoint_dir, 100)                          # periodic: not it
            write(os.path.join(p.checkpoint_dir, 'ckpt-100', 'adapter', 'adapter_config.json'), '{}')
            self.assertIsNone(ch.find_final_adapter(p))
            make_checkpoint(p.checkpoint_dir, 200, reason='final')
            write(os.path.join(p.checkpoint_dir, 'ckpt-200', 'adapter', 'adapter_config.json'), '{}')
            self.assertEqual(ch.find_final_adapter(p), os.path.join(p.checkpoint_dir, 'ckpt-200', 'adapter'))
            write(os.path.join(p.final_adapter, 'adapter_config.json'), '{}')
            self.assertEqual(ch.find_final_adapter(p), p.final_adapter)       # models/<run>/final wins

    def test_output_names(self):
        self.assertEqual(ch.output_names('R32 v3'), {'ct2': 'r32-v3-ct2', 'ggml_f16': 'ggml-r32-v3-f16.bin',
                                                    'ggml_q8': 'ggml-r32-v3-q8_0.bin'})

    def test_install_text_covers_both_platforms_and_both_languages(self):
        p = ch.plan_paths('colab', 'My Run'.replace(' ', '-'))
        text = ch.install_text(p, 'openai/whisper-large-v3', '/content/drive/x/ct2',
                               ['/content/drive/x/ggml-a-q8_0.bin'])
        self.assertIn('%LOCALAPPDATA%\\WhisperNib\\models', text)
        self.assertIn('ggml-a-q8_0.bin', text)
        self.assertIn('whisper-profile my-run', text)
        self.assertIn('model_path: models/my-run-ct2', text)
        self.assertIn('Windows', text)
        self.assertIn('Linux', text)
        self.assertIn('NEWEST', text)
        self.assertIn('沒有 GPU', text)
        self.assertIn('no ggml file', ch.install_text(p, 'b', '/x', []))

    def test_profile_yaml_has_the_shape_of_the_shipped_profile(self):
        import yaml
        mine = yaml.safe_load(ch.profile_yaml('x', 'models/x-ct2', 'openai/whisper-large-v3'))
        shipped = yaml.safe_load(read(os.path.join(REPO, 'profiles', 'whisper-turbo-zhtw-r3.2.yaml')))
        self.assertEqual(set(mine), set(shipped))
        self.assertEqual(set(mine['model_options']), set(shipped['model_options']))
        self.assertEqual(mine['model_options']['local']['model_path'], 'models/x-ct2')
        self.assertIsNone(mine['model_options']['common']['initial_prompt'])

    def test_model_slug(self):
        self.assertEqual(ch.model_slug('R32_v3.final'), 'r32-v3-final')
        self.assertEqual(ch.model_slug('---'), 'model')

    def test_the_example_vocabulary_is_in_the_format_the_trainer_reads(self):
        hot, terms = ch.default_vocab(TOOLS)
        self.assertEqual(len(hot.strip().splitlines()), 1)
        self.assertGreaterEqual(len(hot.split(',')), 5)
        usable = [l for l in terms.splitlines() if l.strip() and not l.startswith('#')]
        self.assertGreaterEqual(len(usable), 20)
        self.assertEqual(len(usable), len(set(usable)))


class HelperScriptsAreWired(unittest.TestCase):
    def test_every_script_the_notebook_runs_compiles(self):
        for name in ('colab_helpers.py', 'package_dataset.py', 'fetch_ntuml_subset.py',
                     'build_colab_notebook.py', 'train_lora_r32.py', 'build_train_mix_r4.py',
                     'build_train_mix_real.py'):
            ast.parse(read(os.path.join(TOOLS, name)), name)     # no bytecode file is written


class TorchaoBeforePeft(unittest.TestCase):
    """Step 4 removes an installed torchao older than TORCHAO_MIN (0.16): the pinned peft raises
    ImportError for it instead of treating it as absent (#74). The runner is injected, so no pip runs."""

    def decide(self, found, code=0):
        calls, lines = [], []

        class Done:
            returncode = code

        def run(argv):
            calls.append(list(argv))
            return Done

        removed = ch.remove_old_torchao(lookup=lambda name: found, run=run, log=lines.append)
        return removed, calls, lines

    def test_the_colab_image_torchao_is_removed_with_pip_and_the_reason_is_printed(self):
        removed, calls, lines = self.decide('0.10.0')
        self.assertEqual(removed, '0.10.0')
        self.assertEqual(calls, [[sys.executable, '-m', 'pip', 'uninstall', '-y', 'torchao']])
        self.assertEqual(len(lines), 1)                       # one line, Chinese and English together
        self.assertIn('移除 torchao 0.10.0', lines[0])
        self.assertIn('Removing torchao 0.10.0', lines[0])
        self.assertIn('0.16', lines[0])

    def test_every_version_below_the_minimum_is_removed(self):
        for found in ('0.9.0', '0.15.9', '0.10.0+cu121'):
            removed, calls, _ = self.decide(found)
            self.assertEqual(removed, found, found)
            self.assertEqual(len(calls), 1, found)

    def test_the_minimum_and_newer_are_left_alone(self):
        for found in ('0.16.0', '0.16.1', '0.17.0', '1.0.0'):
            removed, calls, lines = self.decide(found)
            self.assertIsNone(removed, found)
            self.assertEqual((calls, lines), ([], []), found)

    def test_an_absent_or_unreadable_version_is_left_alone(self):
        for found in (None, '', 'unknown'):
            removed, calls, lines = self.decide(found)
            self.assertIsNone(removed, found)
            self.assertEqual((calls, lines), ([], []), found)

    def test_a_failed_uninstall_stops_the_cell_with_a_message(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.decide('0.10.0', code=1)
        self.assertIn('torchao', str(ctx.exception))

    def test_release_tuple_ignores_local_and_dev_suffixes(self):
        self.assertEqual(ch.release_tuple('0.10.0+cu121'), (0, 10, 0))
        self.assertEqual(ch.release_tuple('0.16.0.dev1'), (0, 16, 0))
        self.assertIsNone(ch.release_tuple('unknown'))
        self.assertIsNone(ch.release_tuple(None))

    def test_installed_version_of_a_missing_distribution_is_none(self):
        self.assertIsNone(ch.installed_version('whisper-nib-no-such-distribution-74'))


if __name__ == '__main__':
    unittest.main()
