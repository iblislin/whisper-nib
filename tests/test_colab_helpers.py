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
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import tempfile
import traceback
import unittest
import unittest.mock
import urllib.error
import urllib.request
import wave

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
        for scratch in (p.base_dir, p.mix_work, p.merge_work, p.compare_work):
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
            for d in (p.base_dir, p.checkpoint_dir, p.vocab_dir, p.outputs_dir):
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
        v, zh, en = ch.judge_gpu([{'name': 'GTX 1650', 'mib': 4096}])
        self.assertEqual(v, 'low_memory')
        self.assertIn('估計至少需要 7.5 GB', zh)
        v, zh, en = ch.judge_gpu([])
        self.assertEqual(v, 'none')
        self.assertIn('T4 GPU', zh)                 # the menu path is spelled out for a first-time user
        self.assertIn('Runtime', en)
        v, zh, _ = ch.judge_gpu([], platform='kaggle')
        self.assertIn('Accelerator', zh)
        # the larger of several cards decides
        self.assertEqual(ch.judge_gpu([{'name': 'a', 'mib': 4000}, {'name': 'b', 'mib': 16384}])[0], 'ok')

    def test_no_gpu_says_training_is_impossible_but_conversion_is_not(self):
        # #74: the conversion steps run without a GPU, and step 1 says so instead of only refusing
        for gpus in ([], [{'name': 'GTX 1650', 'mib': 4096}]):
            _, zh, en = ch.judge_gpu(gpus)
            self.assertIn('無法訓練', zh)
            self.assertIn('第 9 到 12 步', zh)
            self.assertIn('training is not possible', en)
            self.assertIn('conversion steps', en)

    def test_no_gpu_gate_lets_only_a_finished_training_go_on(self):
        self.assertIsNone(ch.no_gpu_gate('ok', 'fresh'))
        self.assertIsNone(ch.no_gpu_gate('ok', 'resume'))
        self.assertIsNone(ch.no_gpu_gate('none', 'finished'))
        self.assertIsNone(ch.no_gpu_gate('low_memory', 'finished'))
        for verdict in ('none', 'low_memory'):
            for kind in ('fresh', 'resume'):
                why = ch.no_gpu_gate(verdict, kind)
                self.assertIsNotNone(why, (verdict, kind))
                zh, en = why
                self.assertIn('T4', zh)
                self.assertIn('has not finished', en)


SKILL = os.path.join(TOOLS, 'skill', 'whisper-personal-training')
NUMBERS = {'clips': 312, 'train_clips': 281, 'dev_clips': 31, 'copies': 4, 'rows': 1124,
           'steps': 53, 'warmup': 5, 'ctc_warmup': 5, 'every': 6}


class CommandsMatchTheRecipe(unittest.TestCase):
    """The notebook's command lines are the training skill's local route and the trainer's real flags (#68)."""

    def setUp(self):
        self.paths = ch.plan_paths('colab', 'r32-v3')

    def train(self, **kw):
        return ch.train_command(TOOLS, self.paths, '/content/work/base/r9-hf', NUMBERS, **kw)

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
        self.assertLessEqual(set(self.pairs(self.train())), self.flags_of('train_lora_r32.py'))
        mix = self.pairs(ch.mix_command(TOOLS, self.paths, '/m', '/w'))
        script = read(os.path.join(SKILL, 'scripts', 'build_personal_mix.py'))
        self.assertLessEqual(set(mix), set(re.findall(r"add_argument\('(--[a-z0-9-]+)'", script)))

    def test_the_training_flags_are_the_ones_of_the_skills_local_route(self):
        """references/training-run.md step 6, flag by flag; only paths, the batch and the schedule are variables there."""
        text = read(os.path.join(SKILL, 'references', 'training-run.md'))
        block = text.split('train_lora_r32.py" \\\n', 1)[1].split('>> "$W/logs', 1)[0].replace('\\\n', ' ')
        theirs = self.pairs(['x', 'x'] + shlex.split(block))
        ours = self.pairs(self.train())
        self.assertGreater(len(theirs), 30)                       # control: the block was found and parsed
        self.assertEqual(set(ours), set(theirs))
        fixed = {k: v for k, v in theirs.items() if not any('$' in x for x in v)}
        self.assertGreater(len(fixed), 20)
        self.assertEqual({k: ours[k] for k in fixed}, fixed)

    def test_the_recipe_is_the_released_rounds_pipelines_without_its_noise(self):
        """The round the app recommends, which the notebook starts from: a pipeline of a round that is still
        being trained or judged (r8, #145) is not the users' recipe. r7.1 -> pipeline_r7.sh."""
        released = ch.load_skill(TOOLS, 'newest_round').newest(REPO)['round']
        pipeline = read(os.path.join(TOOLS, f"pipeline_{released.split('.')[0]}.sh"))
        block = pipeline.split('train_lora_r32.py" \\\n', 1)[1].split('>> "$LOG_DIR', 1)[0].replace('\\\n', ' ')
        theirs = self.pairs(['x', 'x'] + shlex.split(block))
        ours = self.pairs(list(('x', 'x') + ch.RECIPE_FLAGS))
        self.assertGreater(len(ours), 20)
        for flag, value in ours.items():
            self.assertEqual(theirs.get(flag), value, flag)
        self.assertNotIn('--noise', ' '.join(self.train()))

    def test_the_schedule_and_the_base_come_from_the_caller(self):
        t = self.pairs(self.train())
        self.assertEqual(t['--base-model'], ['/content/work/base/r9-hf'])
        self.assertEqual((t['--max-steps'], t['--warmup-steps'], t['--ctc-warmup-steps']), (['53'], ['5'], ['5']))
        self.assertEqual((t['--dev-loss-every'], t['--checkpoint-every']), (['6'], ['6']))
        self.assertEqual((t['--batch-size'], t['--grad-accum']), (['16'], ['2']))

    def test_train_command_resumes_into_the_drive_checkpoint_dir(self):
        t = self.pairs(self.train())
        self.assertEqual(t['--resume'], ['auto'])
        self.assertEqual(t['--checkpoint-dir'], [self.paths.checkpoint_dir])
        self.assertTrue(t['--models-dir'][0].startswith(self.paths.persist))
        self.assertTrue(t['--log-dir'][0].startswith(self.paths.persist))
        self.assertTrue(t['--hotwords-file'][0].startswith(self.paths.persist))

    def test_the_effective_batch_is_always_32(self):
        for b, a in ((4, 8), (8, 4), (16, 2), (2, 16)):
            self.train(batch_size=b, grad_accum=a)
        for b, a in ((4, 4), (8, 8), (1, 1)):
            with self.assertRaises(ValueError):
                self.train(batch_size=b, grad_accum=a)

    def test_the_best_dev_adapter_is_merged_into_the_given_base(self):
        cmd = ch.merge_command(TOOLS, self.paths, '/base/r9-hf', '/m', '/c')
        self.assertEqual(cmd[2:], ['--best-dev', self.paths.checkpoint_dir, '/m', '/c', '/base/r9-hf'])
        self.assertTrue(os.path.isfile(cmd[1]))

    def test_the_mix_is_the_users_clips_four_times_and_nothing_else(self):
        cmd = ch.mix_command(TOOLS, self.paths, '/m/user_set.jsonl', '/m/wav')
        t = self.pairs(cmd)
        self.assertEqual(cmd[1], os.path.join(SKILL, 'scripts', 'build_personal_mix.py'))
        self.assertEqual((t['--copies'], t['--release']), (['4'], [REPO]))
        self.assertEqual((t['--user-manifest'], t['--audio-root']), (['/m/user_set.jsonl'], ['/m/wav']))
        self.assertIn('--copies 4', read(os.path.join(SKILL, 'references', 'training-run.md')))
        for public in ('cv-zhtw', 'ntuml', 'synth'):
            self.assertNotIn(public, ' '.join(cmd))

    def test_the_memory_limit_is_the_skills(self):
        self.assertEqual(ch.MIN_GPU_MIB, ch.load_skill(TOOLS, 'detect_gpu').MIN_GB * 1024)

    def test_the_numbers_of_the_real_mix_builder_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = ch.plan_paths('local', 'x', home=tmp)
            p.make_dirs()
            rows = []
            for i in range(40):
                write(os.path.join(tmp, 'mine', 'wav', f'c{i}.wav'), 'x')
                rows.append(json.dumps({'audio': f'c{i}.wav', 'text': f'{SECRET}{i}', 'duration': 3.0}, ensure_ascii=False))
            write(os.path.join(tmp, 'mine', 'user_set.jsonl'), '\n'.join(rows) + '\n')
            code, tail = ch.run_logged(ch.mix_command(TOOLS, p, *ch.user_set_paths(os.path.join(tmp, 'mine')), python=sys.executable),
                                       os.path.join(tmp, 'mix.log'), tail=8)
            self.assertEqual(code, 0, tail)
            self.assertNotIn(SECRET, read(os.path.join(tmp, 'mix.log')))
            numbers = ch.parse_numbers(tail)
            self.assertEqual(numbers, {'clips': 40, 'train_clips': 36, 'dev_clips': 4, 'copies': 4, 'rows': 144,
                                       'steps': 7, 'warmup': 1, 'ctc_warmup': 1, 'every': 1})
            with self.assertRaises(RuntimeError):
                ch.read_numbers(p)                                  # step 7 has not saved them yet
            ch.save_numbers(p, numbers)
            self.assertEqual(ch.read_numbers(p), numbers)

    def test_missing_numbers_stop_and_the_smoke_test_is_capped(self):
        with self.assertRaises(RuntimeError) as ctx:
            ch.parse_numbers(['rows=4', 'steps=2'])
        self.assertIn('warmup', str(ctx.exception))
        small = ch.smoke_numbers(NUMBERS)
        self.assertEqual((small['steps'], small['warmup'], small['ctc_warmup'], small['every']), (20, 2, 2, 10))
        tiny = ch.smoke_numbers(dict(NUMBERS, steps=1))
        self.assertEqual((tiny['steps'], tiny['warmup'], tiny['every']), (1, 1, 1))

    def test_pinned_versions_are_the_ones_of_the_training_image(self):
        plan = read(os.path.join(REPO, 'docs', 'PLAN-breeze-turbo-pilot.md'))
        for pkg, ver in (('transformers', '4.57.6'), ('peft', '0.21.0'), ('ctranslate2', '4.8.2')):
            self.assertIn(f'{pkg}=={ver}', ch.PINNED_PACKAGES)
            self.assertIn(f'{pkg} {ver}', plan)


class FakeGitHub:
    """urllib.request.urlopen for one release: the API answer, SHA256SUMS.txt and the assets."""

    def __init__(self, info, hf=True, bad_digest=False, error=None):
        self.info, self.error, self.urls = info, error, []
        self.files = {info['prefix'] + 'model.bin': b'ct2 weights', info['prefix'] + 'config.json': b'{}'}
        if hf:
            self.files.update({info['hf_prefix'] + 'model.safetensors': b'hf weights', info['hf_prefix'] + 'config.json': b'{}'})
        sums = {n: hashlib.sha256(d).hexdigest() for n, d in self.files.items()}
        if bad_digest:
            sums[info['hf_prefix'] + 'model.safetensors'] = '0' * 64
        self.files['SHA256SUMS.txt'] = ''.join(f'{d}  {n}\n' for n, d in sums.items()).encode()

    def __call__(self, request, timeout=None):
        self.urls.append(request.full_url)
        if self.error:
            raise self.error
        name = request.full_url.rsplit('/', 1)[1]
        body = json.dumps({'assets': [{'name': n, 'browser_download_url': 'https://dl/' + n} for n in self.files]}).encode() \
            if request.full_url.endswith('/releases/tags/' + self.info['tag']) else self.files[name]
        return contextlib.closing(io.BytesIO(body))


def round_entry(label):
    return {'key': f'whisper-turbo-zhtw-{label}', 'name': f'whisper-turbo-zhtw {label}',
            'tag': f'models-whisper-turbo-zhtw-{label}', 'prefix': f'ct2-whisper-turbo-zhtw-{label}-'}


class TheBaseIsTheNewestRound(unittest.TestCase):
    """#68: the base comes from the model list at run time, is digest-checked, and has no fallback."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = []
        self.repo = os.path.join(tmp.name, 'repo')                 # a clone whose model list the test decides
        self.tools = os.path.join(self.repo, 'tools', 'gpu-train')
        shutil.copytree(os.path.join(SKILL, 'scripts'), os.path.join(self.tools, ch.SKILL_SCRIPTS))
        self.publish('r9', 'r7.1')
        self.paths = ch.plan_paths('local', 'mine', home=os.path.join(tmp.name, 'home'))
        self.paths.make_dirs()

    def publish(self, *labels):
        write(os.path.join(self.repo, 'src', 'whisperwriter', 'ct2_catalogue.json'),
              json.dumps({'own': [round_entry(label) for label in labels]}))
        self.info = ch.load_skill(self.tools, 'newest_round').newest(self.repo)

    def fetch(self, net, kind='hf'):
        with unittest.mock.patch.object(urllib.request, 'urlopen', net):
            return ch.fetch_round(self.tools, self.paths, kind, log=self.logs.append)

    def test_the_first_round_of_the_list_is_fetched_whatever_its_name(self):
        for label in ('r9', 'r12'):
            with self.subTest(label=label):
                self.publish(label, 'r7.1')
                info, folder = self.fetch(FakeGitHub(self.info))
                self.assertEqual((info['round'], os.path.basename(folder)), (label, f'{label}-hf'))
                self.assertEqual(read(os.path.join(folder, 'model.safetensors')), 'hf weights')

    def test_the_real_list_gives_the_round_the_app_recommends(self):
        info = ch.base_round(TOOLS, self.paths, log=self.logs.append)
        own = json.loads(read(os.path.join(REPO, 'src', 'whisperwriter', 'ct2_catalogue.json')))['own'][0]
        self.assertEqual((info['key'], info['tag']), (own['key'], own['tag']))

    def test_a_round_without_hf_weights_stops_and_downloads_nothing(self):
        net = FakeGitHub(self.info, hf=False)
        with self.assertRaises(RuntimeError) as ctx:
            self.fetch(net)
        self.assertIn('不會改用更舊的一輪或原版 Whisper', str(ctx.exception))
        self.assertIn('publishes no hf weights', str(ctx.exception))
        self.assertEqual([u for u in net.urls if u.endswith(('.safetensors', '.bin'))], [])
        self.assertEqual(os.listdir(self.paths.base_dir), [])

    def test_a_wrong_digest_stops_and_is_not_taken_for_a_finished_download(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.fetch(FakeGitHub(self.info, bad_digest=True))
        self.assertIn('SHA-256', str(ctx.exception))
        net = FakeGitHub(self.info)
        self.fetch(net)
        self.assertTrue(net.urls)                                   # downloaded again, not skipped

    def test_a_network_failure_is_explained(self):
        limited = urllib.error.HTTPError('https://api', 403, 'rate limit exceeded', {}, None)
        self.addCleanup(limited.close)
        for error in (limited, urllib.error.URLError('no route')):
            with self.assertRaises(RuntimeError) as ctx:
                self.fetch(FakeGitHub(self.info, error=error))
            self.assertIn('GitHub', str(ctx.exception))

    def test_a_second_call_downloads_nothing_and_ct2_is_a_folder_of_its_own(self):
        _, first = self.fetch(FakeGitHub(self.info))
        net = FakeGitHub(self.info)
        self.assertEqual(self.fetch(net)[1], first)
        self.assertEqual(net.urls, [])
        _, ct2 = self.fetch(net, kind='ct2')
        self.assertEqual(sorted(os.listdir(ct2)), ['config.json', 'model.bin'])
        self.assertNotEqual(ct2, first)

    def test_a_run_that_started_keeps_its_round_and_a_fresh_one_takes_the_newer(self):
        """A LoRA fits only the weights it was trained on: resuming or merging on a newer round would corrupt it silently."""
        self.assertEqual(ch.base_round(self.tools, self.paths, self.logs.append)['round'], 'r9')
        self.publish('r10', 'r9')
        self.assertEqual(ch.base_round(self.tools, self.paths, self.logs.append)['round'], 'r10')     # nothing trained yet
        make_checkpoint(self.paths.checkpoint_dir, 6)
        self.publish('r11', 'r10')
        self.assertEqual(ch.base_round(self.tools, self.paths, self.logs.append)['round'], 'r10')
        self.assertTrue(any('r11' in line and 'RUN_NAME' in line for line in self.logs))
        other = ch.plan_paths('local', 'other', home=os.path.dirname(os.path.dirname(self.paths.persist)))
        self.assertEqual(ch.base_round(self.tools, other, self.logs.append)['round'], 'r11')

    def test_progress_without_a_recorded_round_is_refused(self):
        make_checkpoint(self.paths.checkpoint_dir, 100)             # e.g. a run of the older large-v3 notebook
        with self.assertRaises(RuntimeError) as ctx:
            ch.base_round(self.tools, self.paths, self.logs.append)
        self.assertIn('RUN_NAME', str(ctx.exception))

    def test_the_recorded_round_travels_with_the_mix(self):
        """mix/ is what the Hugging Face store and the Kaggle restore copy, so the record survives a disconnect there too."""
        self.assertEqual(os.path.dirname(self.paths.round_file), self.paths.mix_dir)
        self.assertIn('mix', ch.HF_SYNC_DIRS)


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

    def make_recordings(self, tmp, shared_audio=False, shared_name=False):
        """A user folder with two training clips and two evaluation clips."""
        def wav(path, value):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with wave.open(path, 'wb') as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
                w.writeframes(bytes([value, 0]) * 160)
        for i in (0, 1):
            wav(os.path.join(tmp, 'wav', f't{i}.wav'), 10 + i)
            wav(os.path.join(tmp, 'evalset', f'e{i}.wav'), 10 if shared_audio and i == 0 else 20 + i)
        write(os.path.join(tmp, 'user_set.jsonl'), ''.join(
            json.dumps({'audio': f't{i}.wav', 'text': SECRET, 'duration': 90.0}) + '\n' for i in (0, 1)))
        write(os.path.join(tmp, 'evalset', 'evalset.jsonl'), ''.join(
            json.dumps({'id': str(i), 'wav': f'e{i}.wav', 'ref': SECRET,
                        'source_wav': 't1.wav' if shared_name and i else f's{i}.wav'}) + '\n' for i in (0, 1)))

    def test_the_evaluation_set_is_required_and_must_not_overlap(self):
        for kw, problem in (({}, None), ({'shared_audio': True}, '1 training clips'), ({'shared_name': True}, '1 training clips')):
            with self.subTest(**kw), tempfile.TemporaryDirectory() as tmp:
                self.make_recordings(tmp, **kw)
                n, problems = ch.check_eval_set(tmp, TOOLS)
                self.assertEqual(n, 2)
                self.assertEqual(len(problems), 1 if problem else 0, problems)
                if problem:
                    self.assertIn(problem, problems[0])
                self.assertNotIn(SECRET, ' '.join(problems))
                self.assertEqual(ch.user_minutes(tmp), 3.0)
                shutil.rmtree(os.path.join(tmp, 'evalset'))
                n, problems = ch.check_eval_set(tmp, TOOLS)
                self.assertEqual(n, 0)
                self.assertIn('no held-out evaluation set', problems[0])

    def test_the_amount_of_data_is_judged_as_the_skill_does(self):
        self.assertIn('too little', ch.data_advice(5, TOOLS)[1])
        self.assertIn('borderline', ch.data_advice(20, TOOLS)[1])
        self.assertIn('enough', ch.data_advice(40, TOOLS)[1])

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


def score(verdict, diff=0.0):
    return {'clips': 50, 'cer_a': 5.0, 'cer_b': 5.0 + diff, 'diff': diff, 'ci95': [diff - 1, diff + 1], 'verdict': verdict}


SAME, BETTER, WORSE = 'no proven difference', 'B better', 'B WORSE'


class KeepOrReject(unittest.TestCase):
    """The advice of the training skill's step 6, from the scores of compare_models.py."""

    def judge(self, own, cv, *noisy):
        return ch.judge_comparison({'own': own, 'cv': cv, **{f'noisy{db}': r for db, r in zip((0, 5), noisy)}})

    def test_only_a_proven_improvement_is_a_reason_to_switch(self):
        self.assertEqual(self.judge(score(BETTER, -2), score(SAME))['keep'], 'new')
        self.assertEqual(self.judge(score(SAME, -1), score(BETTER, -1))['keep'], 'base')
        self.assertEqual(self.judge(score(WORSE, 2), score(SAME))['keep'], 'base')

    def test_a_larger_loss_in_noise_outweighs_the_gain(self):
        self.assertEqual(self.judge(score(BETTER, -2), score(SAME), score(WORSE, 3), score(SAME))['keep'], 'base')
        kept = self.judge(score(BETTER, -4), score(SAME), score(WORSE, 3), score(SAME))
        self.assertEqual(kept['keep'], 'new')
        self.assertTrue(any('less robust' in line for line in kept['en']))         # the trade is still named

    def test_a_worse_public_set_and_an_unmeasured_noise_check_are_said_plainly(self):
        out = self.judge(score(BETTER, -2), score(WORSE, 1))
        self.assertTrue(any('less general' in line for line in out['en']))
        self.assertTrue(any('NOT measured' in line for line in out['en']))
        self.assertFalse(any('NOT measured' in line for line in self.judge(score(BETTER, -2), score(SAME), score(SAME))['en']))

    def test_the_verdict_words_are_the_scripts_own(self):
        cm = ch.load_skill(TOOLS, 'compare_models')
        self.assertEqual((cm.verdict(-2, -1), cm.verdict(1, 2), cm.verdict(-1, 1)), (BETTER, WORSE, SAME))

    def test_the_table_names_every_set(self):
        lines = ch.format_comparison({'own': score(BETTER, -2), 'cv': score(SAME), 'noisy5': score(SAME)})
        self.assertEqual(len(lines), 3)
        self.assertIn('5.00 % → 3.00 %, -2.00 [-3.00, -1.00], B better', lines[0])
        self.assertIn('5 dB', lines[2])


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
                                                    'ggml_q8': 'ggml-r32-v3-q8_0.bin',
                                                    'ggml_q6k': 'ggml-r32-v3-q6_k.bin'})

    def test_install_text_says_for_whom_each_ggml_file_is(self):
        p = ch.plan_paths('colab', 'r1')
        files = ['/d/ggml-r1-q8_0.bin', '/d/ggml-r1-q6_k.bin', '/d/ggml-r1-f16.bin']
        lines = ch.install_text(p, 'b', '/x', files).splitlines()
        for path, words in zip(files, ('有獨立顯示卡的電腦用', '沒有獨立顯示卡的電腦用', '比較大')):
            at = lines.index('        ' + path)
            self.assertTrue(lines[at + 1].strip().startswith(words), lines[at + 1])
        text = '\n'.join(lines)
        self.assertIn('~/.config/WhisperNib-AppImage/models/', text)
        self.assertIn('模型路徑', text)

    def test_install_text_covers_both_platforms_and_both_languages(self):
        p = ch.plan_paths('colab', 'My Run'.replace(' ', '-'))
        text = ch.install_text(p, 'whisper-turbo-zhtw r9', '/content/drive/x/ct2',
                               ['/content/drive/x/ggml-a-q8_0.bin'])
        self.assertIn('%LOCALAPPDATA%\\WhisperNib\\models', text)
        self.assertIn('ggml-a-q8_0.bin', text)
        self.assertIn('whisper-profile my-run', text)
        self.assertIn('model_path: models/my-run-ct2', text)
        self.assertIn('Windows', text)
        self.assertIn('Linux', text)
        self.assertIn('NEWEST', text)
        self.assertIn('4 層 decoder', text)
        self.assertIn('LoRA fine-tune of whisper-turbo-zhtw r9', text)
        self.assertNotIn('large-v3 (', text)
        self.assertIn('no ggml file', ch.install_text(p, 'b', '/x', []))

    def test_profile_yaml_has_the_shape_of_the_shipped_profile(self):
        import yaml
        mine = yaml.safe_load(ch.profile_yaml('x', 'models/x-ct2', 'whisper-turbo-zhtw r9'))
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


# ---------------------------------------------------------------------------------------------
# #113: progress kept in a PRIVATE Hugging Face repo instead of Drive
# ---------------------------------------------------------------------------------------------
import fake_hf_hub  # noqa: E402  (tests/fake_hf_hub.py: an in-memory Hub; no network, no real token)

REPO_ID = 'tester/whisper-nib-ckpt'


class StoreNamesAndPaths(unittest.TestCase):
    def test_a_store_is_drive_or_huggingface_and_nothing_else(self):
        self.assertEqual(ch.CHECKPOINT_STORES, ('drive', 'huggingface'))
        for ok in ch.CHECKPOINT_STORES:
            self.assertEqual(ch.check_store_name(ok), ok)
        for bad in ('Drive', 'hf', '', None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ch.check_store_name(bad)
            with self.assertRaises(ValueError, msg=repr(bad)):
                ch.plan_paths('colab', 'r1', store=bad)

    def test_drive_stays_the_default(self):
        self.assertEqual(ch.plan_paths('colab', 'r1').persist, ch.plan_paths('colab', 'r1', store='drive').persist)
        self.assertTrue(ch.plan_paths('colab', 'r1').persist.startswith('/content/drive/MyDrive/'))

    def test_huggingface_on_colab_keeps_the_folder_off_drive_and_named_after_the_run(self):
        p = ch.plan_paths('colab', 'r32-v3', store='huggingface')
        self.assertEqual(p.persist, '/content/whisper-nib-train/r32-v3')
        self.assertEqual(os.path.basename(p.persist), p.run_name)         # HubStore relies on this to place the files
        self.assertEqual(p.checkpoint_dir, p.persist + '/checkpoints')
        self.assertEqual(p.work, '/content/work')

    def test_the_other_platforms_do_not_change(self):
        self.assertEqual(ch.plan_paths('kaggle', 'r1', store='huggingface').persist, ch.plan_paths('kaggle', 'r1').persist)
        self.assertEqual(ch.plan_paths('local', 'r1', home='/h', store='huggingface').persist, '/h/whisper-nib-train/r1')

    def test_folder_store_does_nothing(self):
        s = ch.FolderStore()
        self.assertEqual((s.name, s.label, s.where), ('drive', 'Drive', '雲端硬碟'))
        p = ch.plan_paths('local', 'x', home='/nonexistent-home-113')
        self.assertEqual((s.restore(p), s.sync(p), s.sync(p, strict=True), s.sync_outputs(p)), (None, False, False, False))

    def test_the_repo_name_is_checked(self):
        self.assertEqual(ch.check_hf_repo_id(' me/whisper-nib-ckpt '), 'me/whisper-nib-ckpt')
        for bad in ('', 'noslash', 'a/b/c', '/x', 'x/', 'me/with space', '../x/y', None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ch.check_hf_repo_id(bad)


class TokenHandling(unittest.TestCase):
    TOKEN = 'hf_ABCDEFGHIJKLMNOP0123456789'

    def test_mask_secret_removes_the_token_and_anything_token_shaped(self):
        text = f'401 Authorization: Bearer {self.TOKEN} and another hf_ZZZZZZZZZZZZ12345'
        masked = ch.mask_secret(text, self.TOKEN)
        self.assertNotIn(self.TOKEN, masked)
        self.assertNotIn('hf_ZZZ', masked)
        self.assertIn('***', masked)
        self.assertEqual(ch.mask_secret('a plain message'), 'a plain message')
        self.assertEqual(ch.mask_secret(None), '')
        self.assertEqual(ch.mask_secret('x', ''), 'x')               # an empty secret must not blank the text

    def test_the_masking_can_fail(self):
        """The control: a text that is NOT masked really contains the token (so the assertions above can fail)."""
        self.assertIn(self.TOKEN, f'Bearer {self.TOKEN}')

    def userdata(self, value):
        class Userdata:
            @staticmethod
            def get(name):
                if isinstance(value, Exception):
                    raise value
                return {ch.HF_TOKEN_SECRET: value}[name]
        return lambda name: Userdata if name == 'google.colab.userdata' else self.fail(name)

    def test_colab_secrets_are_read_under_the_name_HF_TOKEN(self):
        self.assertEqual(ch.HF_TOKEN_SECRET, 'HF_TOKEN')
        self.assertEqual(ch.read_hf_token({}, self.userdata(f' {self.TOKEN}\n')), self.TOKEN)

    def test_outside_colab_the_environment_variable_is_used(self):
        def no_colab(name):
            raise ModuleNotFoundError(name)
        self.assertEqual(ch.read_hf_token({'HF_TOKEN': self.TOKEN}, no_colab), self.TOKEN)
        with self.assertRaises(RuntimeError) as ctx:
            ch.read_hf_token({}, no_colab)
        self.assertIn('HF_TOKEN', str(ctx.exception))

    def test_a_missing_or_empty_secret_gets_the_bilingual_howto(self):
        for value in (KeyError('HF_TOKEN'), '', '  ', None, 12):
            with self.assertRaises(RuntimeError, msg=repr(value)) as ctx:
                ch.read_hf_token({}, self.userdata(value))
            text = str(ctx.exception)
            for words in ('Fine-grained', 'Secrets', '筆記本存取權', 'Notebook access', 'never printed', '不會被印出來'):
                self.assertIn(words, text)

    def test_the_colab_error_class_is_named_but_its_text_is_not_echoed(self):
        class NotebookAccessError(Exception):
            pass
        with self.assertRaises(RuntimeError) as ctx:
            ch.read_hf_token({}, self.userdata(NotebookAccessError(f'secret value {self.TOKEN}')))
        self.assertIn('NotebookAccessError', str(ctx.exception))
        self.assertNotIn(self.TOKEN, str(ctx.exception))
        self.assertTrue(ctx.exception.__suppress_context__)


def hub_store(hub=None, log=None, repo_id=REPO_ID, token=None):
    hub = hub or fake_hf_hub.FakeHub()
    store = ch.HubStore(repo_id, token or hub.token, hub=hub.module(), log=(log.append if log is not None else (lambda *_: None)))
    return store, hub


class HubStoreRepo(unittest.TestCase):
    def test_the_repo_is_created_private(self):
        hub = fake_hf_hub.FakeHub()
        logs = []
        ch.HubStore.from_environment(REPO_ID, environ={'HF_TOKEN': hub.token}, importer=lambda n: (_ for _ in ()).throw(ImportError(n)),
                                     hub=hub.module(), log=logs.append)
        self.assertEqual(hub.created, [(REPO_ID, True)])
        self.assertTrue(any('私人 repo' in line for line in logs))
        self.assertFalse(any(hub.token in line for line in logs))

    def test_an_existing_private_repo_is_used_as_it_is(self):
        store, hub = hub_store()
        hub.repos[REPO_ID] = {'private': True, 'files': {'keep.txt': b'x'}}
        store.ensure_private_repo()
        self.assertEqual((hub.created, list(hub.repos[REPO_ID]['files'])), ([], ['keep.txt']))

    def test_a_public_repo_is_refused_not_made_private(self):
        store, hub = hub_store()
        hub.repos[REPO_ID] = {'private': False, 'files': {}}
        with self.assertRaises(RuntimeError) as ctx:
            store.ensure_private_repo()
        self.assertIn('PUBLIC', str(ctx.exception))
        self.assertFalse(hub.repos[REPO_ID]['private'])             # the store never edits a repo it did not create

    def test_a_token_that_cannot_create_repos_still_works_for_an_existing_one(self):
        store, hub = hub_store()
        hub.repos[REPO_ID] = {'private': True, 'files': {}}
        hub.cannot_create = True
        store.ensure_private_repo()
        hub.repos.clear()
        with self.assertRaises(RuntimeError):
            store.ensure_private_repo()

    def test_a_wrong_token_is_masked_everywhere(self):
        wrong = 'hf_WRONGWRONGWRONG987654321'
        store, hub = hub_store(token=wrong)
        with self.assertRaises(RuntimeError) as ctx:
            store.ensure_private_repo()
        self.assertNotIn(wrong, str(ctx.exception))
        self.assertIn('***', str(ctx.exception))
        self.assertNotIn(wrong, repr(store))
        self.assertNotIn(wrong, ''.join(traceback.format_exception(ctx.exception)))


class HubStoreSync(unittest.TestCase):
    """restore / sync against the in-memory Hub, in a temporary 'Colab disk'."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = ch.plan_paths('local', 'r1', home=self.tmp.name)
        self.p.make_dirs()
        self.logs = []
        self.store, self.hub = hub_store(log=self.logs)
        self.hub.repos[REPO_ID] = {'private': True, 'files': {}}

    def ckpt(self, step, reason='periodic', **kw):
        make_checkpoint(self.p.checkpoint_dir, step, reason, **kw)
        write(os.path.join(self.p.checkpoint_dir, f'ckpt-{step}', 'adapter', 'adapter_model.safetensors'), f'weights {step}')

    def prune(self, step):
        shutil.rmtree(os.path.join(self.p.checkpoint_dir, f'ckpt-{step}'))

    def remote(self, prefix=''):
        return [f[len('r1/'):] for f in self.hub.files(REPO_ID, 'r1/' + prefix)]

    def test_sync_before_restore_is_refused_and_uploads_nothing(self):
        """A sync mirrors deletions: from a fresh empty disk it would erase the checkpoints that make resuming possible."""
        self.hub.repos[REPO_ID]['files']['r1/checkpoints/ckpt-300/trainer_state.pt'] = b'precious'
        with self.assertRaises(RuntimeError) as ctx:
            self.store.sync(self.p)
        self.assertIn('第 3 步', str(ctx.exception))
        self.assertEqual((self.hub.commits, list(self.hub.repos[REPO_ID]['files'])), ([], ['r1/checkpoints/ckpt-300/trainer_state.pt']))

    def test_restore_brings_back_the_resume_state_of_this_run_only(self):
        files = self.hub.repos[REPO_ID]['files']
        for rel in ('checkpoints/ckpt-300/meta.json', 'checkpoints/ckpt-300/trainer_state.pt', 'checkpoints/progress.json',
                    'models/r1/final/adapter_config.json', 'mix/train_mix.jsonl', 'vocab/hotwords.txt'):
            files['r1/' + rel] = json.dumps({'step': 300, 'reason': 'periodic'}).encode() if rel.endswith('meta.json') else b'x'
        files['r1-smoke/checkpoints/ckpt-20/meta.json'] = b'{}'            # another run in the same repo: not ours
        files['r1/outputs/model.bin'] = b'big'                              # results are not restored
        files['r1/logs/x.log'] = b'log'
        self.assertEqual(self.store.restore(self.p), 1)
        self.assertEqual([c[0] for c in ch.list_checkpoints(self.p.checkpoint_dir)], [300])
        self.assertTrue(os.path.isfile(self.p.hotwords_file))
        self.assertTrue(os.path.isfile(os.path.join(self.p.final_adapter, 'adapter_config.json')))
        self.assertFalse(os.path.exists(os.path.join(self.p.outputs_dir, 'model.bin')))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.p.persist), 'r1-smoke')))
        self.assertTrue(any('取回 1 個 checkpoint' in line for line in self.logs))

    def test_restore_does_not_replace_checkpoints_already_on_this_disk(self):
        self.ckpt(100)
        self.hub.repos[REPO_ID]['files']['r1/checkpoints/ckpt-100/trainer_state.pt'] = b'from the hub'
        self.assertEqual(self.store.restore(self.p), 1)
        self.assertEqual(read(os.path.join(self.p.checkpoint_dir, 'ckpt-100', 'trainer_state.pt')), 'x')

    def test_a_failed_restore_raises_and_keeps_sync_locked(self):
        store, _ = hub_store(hub=self.hub, token='hf_NOTTHETOKEN0123456789', log=self.logs)
        with self.assertRaises(RuntimeError) as ctx:
            store.restore(self.p)
        self.assertNotIn('hf_NOTTHETOKEN', str(ctx.exception))
        self.ckpt(100)
        with self.assertRaises(RuntimeError):
            store.sync(self.p)                                              # still locked: the repo's copy is not clobbered
        self.assertEqual(self.hub.commits, [])

    def test_sync_uploads_a_checkpoint_in_one_commit_and_not_the_one_being_written(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.ckpt(200, complete=False)                                      # ckpt-200.tmp: the trainer is still writing it
        write(os.path.join(self.p.checkpoint_dir, 'progress.json.tmp'), '{}')
        self.assertTrue(self.store.sync(self.p))
        self.assertEqual(len(self.hub.commits), 1)
        names = self.remote()
        self.assertIn('checkpoints/ckpt-100/trainer_state.pt', names)
        self.assertIn('checkpoints/ckpt-100/adapter/adapter_model.safetensors', names)
        self.assertEqual([n for n in names if '.tmp' in n], [])

    def test_a_quiet_look_makes_no_commit_and_progress_json_alone_does_not_either(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.store.sync(self.p)
        self.assertFalse(self.store.sync(self.p))
        write(self.p.progress_file, json.dumps({'step': 150, 'state': 'running'}))     # changes every minute
        self.assertFalse(self.store.sync(self.p))
        self.assertEqual(len(self.hub.commits), 1)
        # ...but the strict (final) sync does carry the last progress.json
        self.assertTrue(self.store.sync(self.p, strict=True))
        self.assertEqual(json.loads(self.hub.repos[REPO_ID]['files']['r1/checkpoints/progress.json'])['step'], 150)

    def test_what_the_trainer_prunes_is_deleted_from_the_repo_in_the_same_commit(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.ckpt(200)
        self.store.sync(self.p)
        self.assertEqual(self.hub.squashes, [])                              # nothing was deleted yet: nothing to squash
        self.ckpt(300)
        self.prune(100)                                                      # the trainer keeps two
        self.assertTrue(self.store.sync(self.p))
        steps = sorted({n.split('/')[1] for n in self.remote('checkpoints/ckpt-')})
        self.assertEqual(steps, ['ckpt-200', 'ckpt-300'])
        repo, added, deleted = self.hub.commits[-1]
        self.assertTrue(any('ckpt-300' in f for f in added))
        self.assertTrue(deleted and all('ckpt-100' in f for f in deleted))
        self.assertEqual(self.hub.squashes, [REPO_ID])

    def test_a_squash_that_fails_is_not_fatal(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.ckpt(200)
        self.store.sync(self.p)
        self.prune(100)
        self.ckpt(300)
        self.hub.fail_squash = True
        self.assertTrue(self.store.sync(self.p))
        self.assertTrue(any('沒有壓縮' in line for line in self.logs))
        self.assertEqual(sorted({n.split('/')[1] for n in self.remote('checkpoints/ckpt-')}), ['ckpt-200', 'ckpt-300'])

    def test_a_failed_upload_is_a_masked_warning_and_is_retried_by_the_next_look(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.hub.fail_uploads = 1
        self.assertFalse(self.store.sync(self.p))
        warning = ' '.join(self.logs)
        self.assertIn('同步到 Hugging Face 失敗', warning)
        self.assertNotIn(self.hub.token, warning)
        self.assertEqual(self.hub.commits, [])
        self.assertTrue(self.store.sync(self.p))                             # not remembered as done: tried again
        self.assertIn('checkpoints/ckpt-100/trainer_state.pt', self.remote())

    def test_a_strict_sync_raises_a_masked_error(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.hub.fail_uploads = 1
        with self.assertRaises(RuntimeError) as ctx:
            self.store.sync(self.p, strict=True)
        self.assertNotIn(self.hub.token, ''.join(traceback.format_exception(ctx.exception)))
        self.assertIn('ConnectionError', str(ctx.exception))

    def test_sync_after_a_restore_does_not_upload_what_was_just_downloaded(self):
        self.hub.repos[REPO_ID]['files']['r1/checkpoints/ckpt-300/meta.json'] = json.dumps({'step': 300, 'reason': 'periodic'}).encode()
        self.hub.repos[REPO_ID]['files']['r1/checkpoints/ckpt-300/trainer_state.pt'] = b'x'
        self.store.restore(self.p)
        self.assertFalse(self.store.sync(self.p))
        self.assertEqual(self.hub.commits, [])

    def test_outputs_are_added_without_deleting_anything_and_are_not_part_of_the_resume_state(self):
        self.store.restore(self.p)
        write(os.path.join(self.p.outputs_dir, 'a-ct2', 'model.bin'), 'ct2')
        self.assertTrue(self.store.sync_outputs(self.p))
        self.assertIn('outputs/a-ct2/model.bin', self.remote())
        shutil.rmtree(self.p.outputs_dir)                                    # gone locally (a new session): still in the repo
        os.makedirs(self.p.outputs_dir)
        write(os.path.join(self.p.outputs_dir, 'ggml.bin'), 'g')
        self.store.sync_outputs(self.p)
        self.assertEqual(sorted(n for n in self.remote('outputs/')), ['outputs/a-ct2/model.bin', 'outputs/ggml.bin'])
        self.assertEqual(self.hub.squashes, [])
        self.assertFalse([n for n in self.remote() if n.startswith('checkpoints/')])

    def test_the_persistent_folder_must_be_named_after_the_run(self):
        odd = ch.Paths('local', 'r1', self.tmp.name + '/w', self.tmp.name + '/not-r1')
        with self.assertRaises(RuntimeError):
            self.store.restore(odd)

    def test_a_second_run_in_the_same_repo_is_independent(self):
        self.store.restore(self.p)
        self.ckpt(100)
        self.store.sync(self.p)
        q = ch.plan_paths('local', 'r2', home=self.tmp.name)
        q.make_dirs()
        store2, _ = hub_store(hub=self.hub)
        store2.restore(q)
        make_checkpoint(q.checkpoint_dir, 20)
        store2.sync(q)
        self.assertIn('checkpoints/ckpt-100/trainer_state.pt', self.remote())     # r1 is untouched by r2's mirror
        self.assertTrue(self.hub.files(REPO_ID, 'r2/checkpoints/ckpt-20/'))


class RuntimeRestart(unittest.TestCase):
    """#113: a runtime restart forgets every variable and keeps the files; session() fills in what is missing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = self.tmp.name
        self.logs = []
        self.hub = fake_hf_hub.FakeHub()

    def settings(self, **extra):
        return dict({'CHECKPOINT_STORE': 'drive', 'HF_CHECKPOINT_REPO': '', 'RUN_NAME': 'r1', 'BATCH_SIZE': 8,
                     'GRAD_ACCUM': 4, 'SMOKE_TEST': None, 'MAKE_GGML_Q8': False}, **extra)

    def save(self, platform='local', **extra):
        return ch.save_settings(self.settings(PLATFORM=platform, **extra), home=self.home, log=self.logs.append)

    def session(self, ns, **kw):
        with unittest.mock.patch.dict(os.environ, {'HOME': self.home}):
            return ch.session(ns, log=self.logs.append, **kw)

    def test_the_settings_file_is_per_platform_and_holds_only_the_form_values(self):
        self.assertEqual(ch.settings_file('colab'), '/content/whisper-nib-settings.json')
        self.assertEqual(ch.settings_file('kaggle'), '/kaggle/temp/whisper-nib-settings.json')
        self.assertEqual(ch.settings_file('local', home='/h'), '/h/whisper-nib-work/settings.json')
        path = self.save(HF_TOKEN='hf_NOPE0123456789', store=object(), paths=object(), ch=object())
        saved = json.loads(read(path))
        self.assertEqual(set(saved), set(self.settings()))                      # no PLATFORM, no token, no objects
        self.assertEqual(saved['GRAD_ACCUM'], 4)
        self.assertNotIn('hf_NOPE', read(path))

    def test_settings_are_merged_step_by_step_and_a_broken_file_is_ignored(self):
        ch.save_settings({'CHECKPOINT_STORE': 'huggingface', 'PLATFORM': 'local'}, home=self.home)          # step 2
        ch.save_settings({'RUN_NAME': 'r9', 'BATCH_SIZE': 5, 'PLATFORM': 'local'}, home=self.home)           # step 3
        self.assertEqual(ch.load_settings('local', self.home), {'CHECKPOINT_STORE': 'huggingface', 'RUN_NAME': 'r9', 'BATCH_SIZE': 5})
        write(ch.settings_file('local', self.home), '{not json')
        self.assertEqual(ch.load_settings('local', self.home), {})
        write(ch.settings_file('local', self.home), json.dumps({'RUN_NAME': 'x', 'sneaky': 1}))
        self.assertEqual(ch.load_settings('local', self.home), {'RUN_NAME': 'x'})            # unknown names are dropped

    def test_a_settings_file_of_an_earlier_notebook_still_loads(self):
        old = self.settings(DOWNLOAD_Q8_IN_BROWSER=True, MAKE_GGML_F16=False)
        write(ch.settings_file('local', self.home), json.dumps(old))
        loaded = ch.load_settings('local', self.home)
        self.assertIs(loaded['DOWNLOAD_GGML_IN_BROWSER'], True)
        self.assertNotIn('DOWNLOAD_Q8_IN_BROWSER', loaded)
        ns = {'PLATFORM': 'local'}
        self.session(ns)
        self.assertIs(ns['DOWNLOAD_GGML_IN_BROWSER'], True)
        self.assertIs(ns['MAKE_GGML_Q6K'], False)          # the old form had no such box
        ch.save_settings(ns, home=self.home, log=self.logs.append)
        self.assertNotIn('DOWNLOAD_Q8', read(ch.settings_file('local', self.home)))

    def test_an_unwritable_settings_file_is_a_warning(self):
        blocker = os.path.join(self.home, 'file')
        write(blocker, 'x')
        logs = []
        self.assertIsNone(ch.save_settings({'RUN_NAME': 'r'}, platform='local', home=blocker, log=logs.append))
        self.assertTrue(any('沒辦法記住你的設定' in line for line in logs))

    def test_after_a_restart_session_fills_in_everything_that_is_missing(self):
        self.save()
        ns = {}
        s = self.session(ns)
        self.assertEqual((ns['PLATFORM'], ns['RUN_NAME'], ns['BATCH_SIZE'], ns['GRAD_ACCUM'], ns['MAKE_GGML_Q8']), ('local', 'r1', 8, 4, False))
        self.assertIsNone(ns['SMOKE_TEST'])                                                    # a saved None is still "set"
        self.assertEqual(ns['TOOLS'], TOOLS)
        self.assertIsInstance(ns['store'], ch.FolderStore)
        self.assertEqual(ns['paths'].persist, ch.plan_paths('local', 'r1', home=self.home).persist)
        self.assertEqual((s.platform, s.tools, s.store, s.paths), ('local', TOOLS, ns['store'], ns['paths']))

    def test_a_runtime_that_was_not_restarted_is_left_exactly_as_it_is(self):
        self.save(RUN_NAME='from-the-file')
        store, paths = object(), object()
        ns = {'PLATFORM': 'local', 'TOOLS': '/t', 'store': store, 'paths': paths, 'RUN_NAME': 'from-the-form', 'BATCH_SIZE': 1}
        self.session(ns)
        self.assertEqual((ns['store'], ns['paths'], ns['RUN_NAME'], ns['BATCH_SIZE'], ns['TOOLS']), (store, paths, 'from-the-form', 1, '/t'))
        self.assertEqual(ns['GRAD_ACCUM'], 4)                                               # only the missing ones come from the file

    def test_step_3_asks_for_no_paths_because_it_plans_its_own(self):
        self.save()
        ns = {}
        s = self.session(ns, paths=False)
        self.assertNotIn('paths', ns)
        self.assertIsNone(s.paths)
        self.assertIn('store', ns)

    def test_without_the_settings_of_step_2_or_3_it_says_which_step_to_run(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.session({})
        self.assertIn('第 2 步', str(ctx.exception))
        ch.save_settings({'CHECKPOINT_STORE': 'drive'}, platform='local', home=self.home)
        with self.assertRaises(RuntimeError) as ctx:
            self.session({})
        self.assertIn('第 3 步', str(ctx.exception))

    def test_drive_is_not_mounted_again_and_a_missing_mount_is_reported(self):
        ns = {'PLATFORM': 'colab', 'CHECKPOINT_STORE': 'drive', 'RUN_NAME': 'r1'}      # (the settings are in the namespace here)
        with self.assertRaises(RuntimeError) as ctx:
            ch.session(ns, log=self.logs.append, isdir=lambda p: False)
        self.assertIn('第 2 步', str(ctx.exception))
        s = ch.session(ns, log=self.logs.append, isdir=lambda p: p == '/content/drive/MyDrive')
        self.assertEqual(ns['paths'].persist, '/content/drive/MyDrive/whisper-nib-train/r1')
        self.assertIsInstance(s.store, ch.FolderStore)

    def test_a_hub_store_is_rebuilt_once_and_restores_before_anything_can_sync(self):
        key = self.hub.token
        ns = {'PLATFORM': 'local', 'CHECKPOINT_STORE': 'huggingface', 'HF_CHECKPOINT_REPO': REPO_ID, 'RUN_NAME': 'r1'}
        self.hub.repos[REPO_ID] = {'private': True, 'files': {
            'r1/checkpoints/ckpt-300/meta.json': json.dumps({'step': 300, 'reason': 'periodic'}).encode(),
            'r1/checkpoints/ckpt-300/trainer_state.pt': b'x'}}
        reads = []
        real = ch.HubStore.from_environment.__func__

        def from_environment(cls, repo_id, **kw):
            reads.append(repo_id)
            return real(cls, repo_id, environ={'HF_TOKEN': key}, importer=lambda n: (_ for _ in ()).throw(ImportError(n)),
                        hub=self.hub.module(), log=kw.get('log', print))

        with unittest.mock.patch.object(ch.HubStore, 'from_environment', classmethod(from_environment)):
            ch.save_settings(dict(ns), home=self.home)
            self.session(ns)
            self.assertEqual(reads, [REPO_ID])
            self.assertEqual([c[0] for c in ch.list_checkpoints(ns['paths'].checkpoint_dir)], [300])    # restored from the repo
            self.assertFalse(ns['store'].sync(ns['paths']))             # and a sync now has nothing to upload or delete
            self.session(ns)                                           # a second call rebuilds nothing, reads no token again
            self.assertEqual(reads, [REPO_ID])
        self.assertEqual(self.hub.commits, [])

    def test_the_user_recordings_paths_follow_the_folder(self):
        self.assertEqual(ch.user_set_paths(''), (None, None))
        self.assertEqual(ch.user_set_paths('  '), (None, None))
        self.assertEqual(ch.user_set_paths(' /content/mine '), ('/content/mine/user_set.jsonl', '/content/mine/wav'))


class WatchingAndTexts(unittest.TestCase):
    def test_tick_runs_at_every_look_including_the_one_after_the_trainer_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            ticks = []
            code = ch.run_and_watch(['x'], os.path.join(tmp, 'l.log'), os.path.join(tmp, 'p.json'), out=lambda *_: None,
                                    sleep=lambda _s: None, popen=lambda *a, **k: FakeProc([None, None, 0]),
                                    tick=lambda: ticks.append(1))
            self.assertEqual((code, len(ticks)), (0, 3))

    def test_a_failing_tick_stops_the_trainer_instead_of_leaving_it_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = FakeProc([None])

            def tick():
                raise RuntimeError('sync before restore')
            with self.assertRaises(RuntimeError):
                ch.run_and_watch(['x'], os.path.join(tmp, 'l.log'), os.path.join(tmp, 'p.json'), out=lambda *_: None,
                                 sleep=lambda _s: None, popen=lambda *a, **k: proc, tick=tick)
            self.assertTrue(proc.terminated)

    def test_resume_status_names_where_the_progress_was_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = ch.plan_paths('local', 'r1', home=tmp)
            make_checkpoint(p.checkpoint_dir, 900)
            self.assertIn('在 Drive 找到上次的進度：第 900 步', ch.resume_status(p)['zh'])
            self.assertIn('在 Hugging Face 找到上次的進度：第 900 步', ch.resume_status(p, where='Hugging Face')['zh'])

    def test_the_install_text_points_at_the_repo_when_the_results_are_there(self):
        p = ch.plan_paths('colab', 'r1', store='huggingface')
        store, _ = hub_store()
        text = ch.install_text(p, 'whisper-turbo-zhtw r9', p.persist + '/outputs/r1-ct2', [], store=store)
        self.assertIn(f'{REPO_ID}', text)
        self.assertIn('r1/outputs/', text)
        self.assertNotIn('from Google Drive', text)
        drive = ch.install_text(ch.plan_paths('colab', 'r1'), 'b', '/x', [])
        self.assertIn('from Google Drive', drive)
        self.assertEqual(drive, ch.install_text(ch.plan_paths('colab', 'r1'), 'b', '/x', [], store=ch.FolderStore()))


if __name__ == '__main__':
    unittest.main()
