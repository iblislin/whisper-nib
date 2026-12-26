# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#68: the training skill's GPU check (`scripts/detect_gpu.py`) and model comparison
(`scripts/compare_models.py`), with recorded tool output and made-up numbers: no GPU is touched.

GPU check: nvidia-smi, rocm-smi, lspci and PowerShell output are parsed; the verdicts follow the
maintainer's rules of 2026-12-19 (NVIDIA + CUDA with enough memory tested; AMD ROCm on Linux
experimental; Apple MPS and Intel XPU not runnable by the CUDA trainer; AMD on Windows, too little
memory and no GPU go elsewhere); the threshold is the estimate derived from r6's measured peak, an
"8 GB" card passes and a 6 GB one does not; a card in use reports its free memory.

Comparison: CER per set is pooled over clips, the paired bootstrap gives a 95 % interval and the
verdict says "better" or "WORSE" only when the interval leaves out 0; the app's own metric is used
(fillers optional); the evaluation-set manifest leaves withdrawn clips out and keeps the latest
version; the Common Voice sample is deterministic.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_training_gpu_and_compare
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, 'tools', 'gpu-train', 'skill', 'whisper-personal-training', 'scripts')
sys.dont_write_bytecode = True


def load(name):
    spec = importlib.util.spec_from_file_location(f'training_{name}', os.path.join(SCRIPTS, f'{name}.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gpu = load('detect_gpu')
compare = load('compare_models')


class Parsing(unittest.TestCase):
    def test_nvidia_smi(self):
        gpus = gpu.parse_nvidia('NVIDIA GeForce RTX 4070, 12282, 512, 560.35\n'
                                'Tesla V100-PCIE-16GB, 16384, 0, 550.1\n')
        self.assertEqual([(g['name'], g['memory_gb'], g['used_gb']) for g in gpus],
                         [('NVIDIA GeForce RTX 4070', 12.0, 0.5), ('Tesla V100-PCIE-16GB', 16.0, 0.0)])
        self.assertEqual(gpu.parse_nvidia(''), [])

    def test_rocm_smi(self):
        text = json.dumps({'card0': {'Card series': 'Radeon RX 7900 XTX',
                                     'VRAM Total Memory (B)': str(24 * 2**30),
                                     'VRAM Total Used Memory (B)': str(2**30)}})
        [card] = gpu.parse_rocm(text)
        self.assertEqual((card['vendor'], card['memory_gb'], card['backend']), ('AMD', 24.0, 'rocm'))
        self.assertEqual(gpu.parse_rocm('not json'), [])

    def test_lspci(self):
        text = ('00:02.0 VGA compatible controller [0300]: Intel Corporation Arc A770 [8086:56a0]\n'
                '01:00.0 VGA compatible controller [0300]: Advanced Micro Devices [1002:744c]\n'
                '02:00.0 Audio device [0403]: Something [10de:22bc]\n')
        self.assertEqual([g['vendor'] for g in gpu.parse_lspci(text)], ['Intel', 'AMD'])

    def test_windows_video_controllers(self):
        text = json.dumps([{'Name': 'AMD Radeon RX 6800', 'DriverVersion': '31.0'},
                           {'Name': 'Intel(R) Arc(TM) A750 Graphics', 'DriverVersion': '32.0'}])
        self.assertEqual([g['vendor'] for g in gpu.parse_windows(text)], ['AMD', 'Intel'])

    def test_apple_silicon(self):
        [chip] = gpu.apple_silicon('Darwin', 'arm64', str(32 * 2**30))
        self.assertEqual((chip['backend'], chip['memory_gb']), ('mps', 32.0))
        self.assertEqual(gpu.apple_silicon('Darwin', 'x86_64', '1'), [])


def nvidia(mem_gb, used_gb=0.0):
    return {'vendor': 'NVIDIA', 'name': 'x', 'backend': 'cuda', 'memory_gb': mem_gb,
            'used_gb': used_gb, 'driver': '1'}


class Verdicts(unittest.TestCase):
    def test_an_8_gb_card_passes_a_6_gb_one_does_not(self):
        """The threshold is the estimate from r6's measured 6.64 GB peak; an "8 GB" card reports
        about 7.9 GiB."""
        self.assertEqual(gpu.judge(nvidia(7.9), 'Linux')[0], gpu.TESTED)
        self.assertEqual(gpu.judge(nvidia(6.0), 'Linux')[0], gpu.TOO_SMALL)
        self.assertIn('certainly not enough', gpu.judge(nvidia(4.0), 'Linux')[1])
        self.assertGreater(gpu.MIN_GB, gpu.MEASURED_PEAK_GB)

    def test_a_card_in_use_says_how_much_is_free(self):
        _v, why = gpu.judge(nvidia(12.0, used_gb=6.0), 'Linux')
        self.assertIn('only 6.0 GB is free', why)
        _v, why = gpu.judge(nvidia(12.0, used_gb=1.0), 'Linux')
        self.assertNotIn('is free', why)                    # control

    def test_the_other_vendors(self):
        amd = {'vendor': 'AMD', 'name': 'x', 'backend': 'rocm', 'memory_gb': 16.0, 'used_gb': None}
        self.assertEqual(gpu.judge(amd, 'Linux')[0], gpu.EXPERIMENTAL)
        self.assertIn('EXPERIMENTAL', gpu.judge(amd, 'Linux')[1])
        self.assertEqual(gpu.judge(dict(amd, backend=None), 'Windows')[0], gpu.NOT_RUNNABLE)
        self.assertEqual(gpu.judge(dict(amd, backend=None), 'Linux')[0], gpu.NOT_RUNNABLE)
        for vendor in ('Apple', 'Intel'):
            verdict, why = gpu.judge({'vendor': vendor, 'name': 'x', 'backend': None,
                                      'memory_gb': 32.0}, 'Darwin')
            self.assertEqual(verdict, gpu.NOT_RUNNABLE)
            self.assertIn('torch.cuda', why)
        self.assertEqual(gpu.judge(dict(nvidia(12.0), backend=None), 'Windows')[0], gpu.NOT_RUNNABLE)

    def test_the_recommendation(self):
        self.assertEqual(gpu.recommend([])[0], gpu.NONE)
        tested = dict(nvidia(12.0), verdict=gpu.TESTED)
        experimental = {'verdict': gpu.EXPERIMENTAL}
        self.assertEqual(gpu.recommend([experimental, tested])[0], gpu.TESTED)
        self.assertEqual(gpu.recommend([experimental])[0], gpu.EXPERIMENTAL)
        self.assertEqual(gpu.recommend([{'verdict': gpu.TOO_SMALL}])[0], gpu.NOT_RUNNABLE)

    def test_the_printed_report_names_vulkan_and_leaves_the_choice_to_the_user(self):
        report = {'system': 'Linux', 'gpus': [dict(nvidia(12.0), verdict=gpu.TESTED, why='ok')],
                  'recommendation': (gpu.TESTED, 'ok')}
        out = io.StringIO()
        with mock.patch.object(gpu, 'detect', return_value=report), contextlib.redirect_stdout(out):
            gpu.main([])
        self.assertIn('Vulkan', out.getvalue())
        self.assertIn("The choice of where to train is the user's", out.getvalue())

    def test_a_missing_tool_is_none_not_an_error(self):
        self.assertIsNone(gpu.run(['no-such-tool-whispernib-68']))


class Scoring(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whisperwriter.evalset import metrics
        self.metric = metrics.cer

    def counts(self, pairs):
        refs = {str(i): r for i, (r, _a, _b) in enumerate(pairs)}
        a = {str(i): x for i, (_r, x, _b) in enumerate(pairs)}
        b = {str(i): y for i, (_r, _a, y) in enumerate(pairs)}
        return compare.clip_counts(refs, a, b, self.metric)

    def test_pooled_cer_counts_characters_over_clips(self):
        counts = self.counts([('一二三四', '一二三四', '一二三四'), ('五六', '五七', '五六')])
        self.assertEqual(counts, [(0, 0, 4), (1, 0, 2)])
        self.assertAlmostEqual(compare.pooled(counts, 0), 100 / 6)
        self.assertEqual(compare.pooled(counts, 1), 0.0)

    def test_a_clear_gain_is_better_a_clear_loss_is_worse(self):
        better = [(2, 0, 10)] * 30
        low, high = compare.paired_bootstrap(better)
        self.assertEqual(compare.verdict(low, high), 'B better')
        worse = [(0, 2, 10)] * 30
        self.assertEqual(compare.verdict(*compare.paired_bootstrap(worse)), 'B WORSE')

    def test_a_mixed_result_is_no_proven_difference(self):
        mixed = [(2, 0, 10), (0, 2, 10)] * 15
        self.assertEqual(compare.verdict(*compare.paired_bootstrap(mixed)), 'no proven difference')

    def test_the_bootstrap_is_deterministic(self):
        counts = [(i % 3, (i + 1) % 3, 10) for i in range(40)]
        self.assertEqual(compare.paired_bootstrap(counts), compare.paired_bootstrap(counts))

    def test_a_clip_without_both_hypotheses_is_left_out(self):
        counts = compare.clip_counts({'1': '一', '2': '二'}, {'1': '一'}, {'1': '一', '2': '二'},
                                     self.metric)
        self.assertEqual(len(counts), 1)

    def test_score_prints_numbers_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            def jsonl(name, rows):
                path = os.path.join(tmp, name)
                with open(path, 'w', encoding='utf-8') as f:
                    f.writelines(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
                return path
            manifest = jsonl('m.jsonl', [{'id': str(i), 'audio': 'x', 'text': '機密的參考句子'}
                                         for i in range(20)])
            a = jsonl('a.jsonl', [{'id': str(i), 'hyp': '機密的參考句'} for i in range(20)])
            b = jsonl('b.jsonl', [{'id': str(i), 'hyp': '機密的參考句子'} for i in range(20)])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = compare.main(['score', '--manifest', manifest, '--hyps-a', a, '--hyps-b', b,
                                     '--src', os.path.join(REPO, 'src'), '--fillers'])
        self.assertEqual(code, 0)
        result = json.loads(out.getvalue())
        self.assertEqual((result['clips'], result['verdict']), (20, 'B better'))
        self.assertTrue(result['fillers_removed'])
        self.assertNotIn('機密', out.getvalue())


class TheSourceOfARelease(unittest.TestCase):
    """#377: the skill reads the source of any release, and the package has two names over time."""
    CODE = ("import runpy, sys; script = runpy.run_path(sys.argv[1]); src = sys.argv[2]\n"
            "print(script['load_metrics'](src).HERE, script['release_module'](src, 'audio_clip').HERE)")

    def asked(self, *packages):
        """What a new process says that asks for two modules of a release that holds these packages."""
        with tempfile.TemporaryDirectory() as src:
            for package in packages:
                os.makedirs(os.path.join(src, package, 'evalset'))
                for name in ('__init__', 'audio_clip', 'evalset/__init__', 'evalset/metrics'):
                    with open(os.path.join(src, package, name + '.py'), 'w', encoding='utf-8') as f:
                        f.write('HERE = __name__\n')
            return subprocess.run([sys.executable, '-I', '-c', self.CODE, compare.__file__, src],
                                  capture_output=True, encoding='utf-8')

    def test_a_release_with_either_name(self):
        self.assertEqual(compare.PACKAGES, ('whispernib', 'whisperwriter'))
        for package in compare.PACKAGES:
            done = self.asked(package)
            self.assertEqual(done.stdout.split(), [f'{package}.evalset.metrics', f'{package}.audio_clip'], done.stderr)

    def test_the_new_name_where_both_are_there(self):
        self.assertEqual(self.asked(*compare.PACKAGES).stdout.split()[0].split('.')[0], compare.PACKAGES[0])

    def test_another_folder_is_named_and_refused(self):
        done = self.asked()
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertIn("is not the src/ folder of a release's source", done.stderr)


class Manifests(unittest.TestCase):
    def test_the_evaluation_set_manifest_keeps_the_latest_and_leaves_withdrawn_out(self):
        with tempfile.TemporaryDirectory() as rec:
            folder = os.path.join(rec, 'evalset')
            os.makedirs(folder)
            for name in ('a.wav', 'b.wav'):
                open(os.path.join(folder, name), 'wb').close()
            rows = [{'id': 'e1', 'wav': 'a.wav', 'ref': 'old'},
                    {'id': 'e1', 'wav': 'a.wav', 'ref': 'new', 'rev': 2},
                    {'id': 'e2', 'wav': 'b.wav', 'ref': 'x'},
                    {'id': 'e2', 'wav': 'b.wav', 'ref': 'x', 'rev': 2, 'withdrawn': True},
                    {'skipped': 'c.wav'}]
            with open(os.path.join(folder, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
                f.writelines(json.dumps(r) + '\n' for r in rows)
            got = compare.evalset_rows(folder)
            self.assertEqual([(cid, ref) for cid, _audio, ref in got], [('e1', 'new')])
            out = os.path.join(rec, 'own.jsonl')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(compare.main(['evalset-manifest', '--recordings', rec, '--out', out]), 0)
            self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)

    def test_the_noisy_manifest_mixes_at_the_asked_snr_and_keeps_text_and_ids(self):
        import numpy as np
        import soundfile as sf
        rng = np.random.default_rng(0)
        with tempfile.TemporaryDirectory() as tmp:
            speech = (0.1 * rng.standard_normal(16000)).astype(np.float32)     # no peak near 1: no rescale
            noise = (0.05 * rng.standard_normal(32000)).astype(np.float32)
            sf.write(os.path.join(tmp, 's.wav'), speech, 16000, subtype='PCM_16')
            sf.write(os.path.join(tmp, 'n.wav'), noise, 16000, subtype='PCM_16')
            manifest = os.path.join(tmp, 'own.jsonl')
            with open(manifest, 'w', encoding='utf-8') as f:
                f.write(json.dumps({'id': '0:e1', 'audio': os.path.join(tmp, 's.wav'), 'text': '句子'},
                                   ensure_ascii=False) + '\n')
            out = os.path.join(tmp, 'noisy0.jsonl')
            args = ['noisy-manifest', '--manifest', manifest, '--noise', os.path.join(tmp, 'n.wav'),
                    '--snr', '0', '--release', REPO, '--audio-dir', os.path.join(tmp, 'noisy'), '--out', out]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(compare.main(args), 0)
            row = compare._read_jsonl(out)[0]
            self.assertEqual((row['id'], row['text']), ('0:e1', '句子'))
            self.assertNotEqual(row['audio'], os.path.join(tmp, 's.wav'))      # the original is untouched
            mixed, rate = sf.read(row['audio'], dtype='float32')
            self.assertEqual((rate, len(mixed)), (16000, len(speech)))
            added = mixed - speech
            measured = 20 * np.log10(np.sqrt(np.mean(speech ** 2)) / np.sqrt(np.mean(added ** 2)))
            self.assertAlmostEqual(float(measured), 0.0, delta=0.5)            # 16-bit rounding only
            self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(row['audio']).st_mode & 0o777, 0o600)
            # #247: a noise file at another rate is brought to 16 kHz, not taken as 16 kHz: a 1 kHz
            # tone recorded at 48 kHz is still a 1 kHz tone in the mix
            tone = 0.2 * np.sin(2 * np.pi * 1000 * np.arange(96000) / 48000)
            sf.write(os.path.join(tmp, 'n48.flac'), tone, 48000, subtype='PCM_16')
            other = args[:4] + [os.path.join(tmp, 'n48.flac')] + args[5:]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(compare.main(other), 0)
            mixed, rate = sf.read(compare._read_jsonl(out)[0]['audio'], dtype='float32')
            added = np.abs(np.fft.rfft(mixed - speech))
            self.assertEqual((rate, int(np.argmax(added))), (16000, 1000))

    def test_the_common_voice_sample_is_deterministic_and_reads_bare_names_only(self):
        names = [f'common_voice_zh-TW_{i}.mp3' for i in range(50)]
        first = compare.sample_names(names, 10)
        self.assertEqual(first, compare.sample_names(list(reversed(names)), 10))
        self.assertEqual(len(first), 10)
        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, 'test.tsv')
            with open(tsv, 'w', encoding='utf-8') as f:
                f.write('client_id\tpath\tsentence\n')
                f.writelines(f'c\t{n}\t句子{i}\n' for i, n in enumerate(names))
            tar_path = os.path.join(tmp, 'test_0.tar')
            with tarfile.open(tar_path, 'w') as tar:
                for n in names:
                    data = n.encode()
                    info = tarfile.TarInfo(f'zh-TW_test_0/../../{n}')     # a hostile path
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            audio = os.path.join(tmp, 'audio')
            out = os.path.join(tmp, 'cv.jsonl')
            with contextlib.redirect_stdout(io.StringIO()):
                code = compare.main(['cv-test-manifest', '--tsv', tsv, '--tar', tar_path, '--n', '10',
                                     '--audio-dir', audio, '--out', out])
            self.assertEqual(code, 0)
            self.assertEqual(sorted(os.listdir(audio)), first)
            self.assertEqual(sorted(os.listdir(tmp)), sorted(['test.tsv', 'test_0.tar', 'audio',
                                                              'cv.jsonl']))


if __name__ == '__main__':
    unittest.main()
