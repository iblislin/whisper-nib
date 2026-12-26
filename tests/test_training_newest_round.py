# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#68: the training skill builds on the NEWEST recommended model round and never names one
(`scripts/newest_round.py`). What is pinned: the script reads the list of our rounds
(`tools/gpu-train/rounds.json`, newest first), which names the rounds of `models.ROUNDS`; a list
with another first entry gives another round (nothing is hard-coded); `fetch` writes the round's
CTranslate2 files under their bare names only after each SHA-256 matches the release's
SHA256SUMS.txt, and leaves no partial file when one does not; and no file of the skill pins a round
as the base to train on.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_training_newest_round
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
SKILL = os.path.join(REPO, 'tools', 'gpu-train', 'skill', 'whisper-personal-training')
sys.dont_write_bytecode = True

from whisperwriter import models  # noqa: E402


def read(*parts):
    with open(os.path.join(SKILL, *parts), encoding='utf-8') as f:
        return f.read()


def load():
    path = os.path.join(SKILL, 'scripts', 'newest_round.py')
    spec = importlib.util.spec_from_file_location('training_newest_round', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


newest_round = load()


def source_with(rounds):
    """A fake release source whose list of rounds has the given entries."""
    tmp = tempfile.TemporaryDirectory()
    folder = os.path.join(tmp.name, 'tools', 'gpu-train')
    os.makedirs(folder)
    with open(os.path.join(folder, 'rounds.json'), 'w', encoding='utf-8') as f:
        json.dump({'rounds': rounds}, f)
    return tmp


def entry(label):
    return {'key': f'whisper-turbo-zhtw-{label}', 'name': f'whisper-turbo-zhtw {label}',
            'tag': f'models-whisper-turbo-zhtw-{label}', 'prefix': f'ct2-whisper-turbo-zhtw-{label}-'}


class Resolution(unittest.TestCase):
    def test_it_names_the_round_the_app_names_newest(self):
        """A new round needs an entry in the app's list and in the skill's: this fails if one is forgotten."""
        info = newest_round.newest(REPO)
        self.assertEqual(info['tag'], models.NEWEST.tag)
        self.assertEqual(info['round'], models.NEWEST.key)
        self.assertTrue(info['prefix'].startswith('ct2-whisper-turbo-zhtw-'))

    def test_the_list_names_the_apps_rounds_in_the_apps_order(self):
        with open(os.path.join(REPO, newest_round.CATALOGUE), encoding='utf-8') as f:
            rounds = json.load(f)['rounds']
        # the list begins with r4: the round with the old file names was never in it. Nor is one that
        # is offered beside the recommended round (r8.1, #293): nobody trains on it without saying so
        self.assertEqual([(r['name'], r['tag']) for r in rounds],
                         [(r.name, r.tag) for r in models.ROUNDS
                          if r.key != models.LEGACY_ROUND and r.key not in models.BESIDE])

    def test_the_first_entry_wins_and_nothing_is_hard_coded(self):
        for labels in (['r9', 'r7.1', 'r6'], ['r7.1', 'r6'], ['r6']):
            with self.subTest(labels=labels):
                tmp = source_with([entry(label) for label in labels])
                self.addCleanup(tmp.cleanup)
                info = newest_round.newest(tmp.name)
                self.assertEqual(info['round'], labels[0])
                self.assertEqual(info['tag'], f'models-whisper-turbo-zhtw-{labels[0]}')

    def test_a_missing_or_empty_list_stops_with_a_message(self):
        tmp = source_with([])
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(newest_round.RoundError):
            newest_round.newest(tmp.name)
        with self.assertRaises(newest_round.RoundError):
            newest_round.newest(os.path.join(tmp.name, 'nowhere'))

    def test_the_hf_prefix_is_the_ct2_prefix_with_hf(self):
        self.assertEqual(newest_round.hf_prefix('ct2-whisper-turbo-zhtw-r7.1-'), 'hf-whisper-turbo-zhtw-r7.1-')
        self.assertEqual(newest_round.newest(REPO)['hf_prefix'], 'hf-' + newest_round.newest(REPO)['prefix'][4:])
        with self.assertRaises(newest_round.RoundError):
            newest_round.hf_prefix('ggml-whisper-turbo-zhtw-r7.1-')

    def test_show_prints_the_round_and_json(self):
        tmp = source_with([entry('r9')])
        self.addCleanup(tmp.cleanup)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(newest_round.main(['show', '--source', tmp.name]), 0)
        self.assertIn('round: r9', out.getvalue())
        self.assertIn('hf_prefix: hf-whisper-turbo-zhtw-r9-', out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(newest_round.main(['show', '--source', tmp.name, '--json']), 0)
        self.assertEqual(json.loads(out.getvalue())['tag'], 'models-whisper-turbo-zhtw-r9')


class FakeNet:
    """The GitHub API and the asset downloads, in memory: opener(url) -> a context-managed reader."""

    def __init__(self, files, sums_override=None):
        self.files = files                                   # asset name -> bytes
        sums = {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}
        sums.update(sums_override or {})
        self.sums = ''.join(f'{d}  {n}\n' for n, d in sums.items()).encode()
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if url.endswith('/releases/tags/models-whisper-turbo-zhtw-r9'):
            assets = [{'name': n, 'browser_download_url': f'https://dl/{n}'} for n in self.files]
            assets.append({'name': 'SHA256SUMS.txt', 'browser_download_url': 'https://dl/SHA256SUMS.txt'})
            body = json.dumps({'assets': assets}).encode()
        elif url == 'https://dl/SHA256SUMS.txt':
            body = self.sums
        else:
            body = self.files[url.rsplit('/', 1)[1]]
        return contextlib.closing(io.BytesIO(body))


PREFIX = 'ct2-whisper-turbo-zhtw-r9-'
HF = 'hf-whisper-turbo-zhtw-r9-'


def release_files(hf=True):
    files = {PREFIX + 'model.bin': b'weights', PREFIX + 'config.json': b'{}',
             'ggml-whisper-turbo-zhtw-r9-q8_0.bin': b'ggml', 'ATTRIBUTION.txt': b'a'}
    if hf:
        files.update({HF + 'model.safetensors': b'safe', HF + 'config.json': b'{"hf": 1}'})
    return files


class Fetch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = os.path.join(tmp.name, 'newest-ct2')
        self.info = entry('r9') | {'round': 'r9', 'hf_prefix': HF}

    def test_it_writes_the_hf_files_by_default_under_bare_names_with_mode_600(self):
        net = FakeNet(release_files())
        names = newest_round.fetch(self.info, self.out, opener=net)
        self.assertEqual(names, ['config.json', 'model.safetensors'])
        with open(os.path.join(self.out, 'config.json'), 'rb') as f:
            self.assertEqual(f.read(), b'{"hf": 1}')            # the hf- file, not the ct2- one
        self.assertEqual(os.stat(os.path.join(self.out, 'model.safetensors')).st_mode & 0o777, 0o600)

    def test_a_round_without_hf_assets_stops_and_falls_back_to_nothing(self):
        net = FakeNet(release_files(hf=False))
        with self.assertRaises(newest_round.RoundError) as caught:
            newest_round.fetch(self.info, self.out, opener=net)
        self.assertIn('publishes no hf weights', str(caught.exception))
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual([u for u in net.urls if not u.endswith(('SHA256SUMS.txt', 'r9'))], [])  # nothing downloaded

    def test_it_writes_the_ct2_files_under_bare_names_with_mode_600(self):
        net = FakeNet(release_files())
        names = newest_round.fetch(self.info, self.out, kind='ct2', opener=net)
        self.assertEqual(names, ['config.json', 'model.bin'])
        self.assertEqual(sorted(os.listdir(self.out)), ['config.json', 'model.bin'])   # no ggml, no .part
        with open(os.path.join(self.out, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), b'weights')
        self.assertEqual(os.stat(os.path.join(self.out, 'model.bin')).st_mode & 0o777, 0o600)

    def test_a_wrong_digest_stops_and_leaves_no_file_of_that_name(self):
        net = FakeNet(release_files(), {HF + 'model.safetensors': '0' * 64})
        with self.assertRaises(newest_round.RoundError):
            newest_round.fetch(self.info, self.out, opener=net)
        self.assertNotIn('model.safetensors', os.listdir(self.out))
        self.assertEqual([n for n in os.listdir(self.out) if n.endswith('.part')], [])

    def test_a_file_without_a_digest_stops_before_any_download(self):
        net = FakeNet(release_files())
        net.sums = net.sums.replace(b'config.json', b'other.json')
        with self.assertRaises(newest_round.RoundError):
            newest_round.fetch(self.info, self.out, opener=net)
        self.assertFalse(os.path.exists(self.out))
        self.assertNotIn('https://dl/' + HF + 'model.safetensors', net.urls)

    def test_a_release_without_weights_stops(self):
        for kind, weights in (('hf', HF + 'model.safetensors'), ('ct2', PREFIX + 'model.bin')):
            files = release_files()
            del files[weights]
            with self.subTest(kind=kind), self.assertRaises(newest_round.RoundError):
                newest_round.fetch(self.info, self.out, kind=kind, opener=FakeNet(files))

    def test_the_sums_parser_reads_two_space_and_star_forms(self):
        digest = 'a' * 64
        self.assertEqual(newest_round.parse_sums(f'{digest}  x.bin\n{digest} *y.bin\nnot a line\n'),
                         {'x.bin': digest, 'y.bin': digest})


class NothingIsPinned(unittest.TestCase):
    def text(self):
        parts = []
        for folder, _dirs, names in os.walk(SKILL):
            parts += [read(os.path.relpath(folder, SKILL), n) for n in names if n.endswith(('.md', '.sh'))]
        return '\n'.join(parts)

    def test_control_the_text_is_read(self):
        text = self.text()
        self.assertIn('newest_round.py', text)
        self.assertGreater(len(text), 10000)

    def test_no_round_is_named_as_the_base_to_train_or_compare_with(self):
        text = self.text()
        for pattern in (r'start from r\d', r'start-r\d', r'personal-r\d', r'--revision r\d',
                        r'Ask which released round', r'(?i)released r\d\b'):
            self.assertIsNone(re.search(pattern, text), pattern)

    def test_the_skill_says_it_takes_the_newest_round_and_reports_which(self):
        text = read('SKILL.md')
        for phrase in ('newest recommended round', 'newest_round.py show', 'report to the user which round'):
            self.assertIn(phrase, text)

    def test_the_personal_run_does_not_re_add_noise_and_the_check_measures_it(self):
        text = read('SKILL.md')
        run = read('references', 'training-run.md')
        self.assertIn('does not re-add noise', text)
        self.assertIn('noisy-speech check', text)
        self.assertIn('noisy-manifest', run)
        # control for the next assertion: the train command is there, and carries no noise option
        train = run[run.index('train_lora_r32.py'):run.index('>> "$W/logs/$RUN-stdout.log"')]
        self.assertIn('--lora-r 32', train)
        self.assertNotIn('--noise', train)
        self.assertIn('--base-model "$W/base"', train)                  # the fetched round, never the stock model
        self.assertNotIn('openai/whisper', train)
        self.assertIn('fetch --kind hf', run)


def load_mix():
    path = os.path.join(SKILL, 'scripts', 'build_personal_mix.py')
    spec = importlib.util.spec_from_file_location('training_build_personal_mix', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mix = load_mix()


class PersonalMix(unittest.TestCase):
    def clips(self, tmp, n, text=lambda i: f'句子{i}'):
        root = os.path.join(tmp, 'labeled')
        os.makedirs(root)
        rows = []
        for i in range(n):
            open(os.path.join(root, f'c{i:03d}.wav'), 'wb').close()
            rows.append({'audio': f'c{i:03d}.wav', 'text': text(i), 'duration': 3.0})
        manifest = os.path.join(tmp, 'user_set.jsonl')
        with open(manifest, 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
        return manifest, root

    def run_mix(self, tmp, n, copies=4, text=lambda i: f'句子{i}'):
        manifest, root = self.clips(tmp, n, text)
        out, dev = os.path.join(tmp, 'mix.jsonl'), os.path.join(tmp, 'dev.jsonl')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = mix.main(['--release', REPO, '--user-manifest', manifest, '--audio-root', root,
                             '--out-mix', out, '--out-dev', dev, '--copies', str(copies)])
        numbers = dict(w.split('=') for w in buf.getvalue().split()) if code == 0 else {}
        return code, out, dev, numbers

    def rows(self, path):
        with open(path, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_a_tenth_is_held_out_the_rest_is_copied_and_the_two_never_meet(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, dev, numbers = self.run_mix(tmp, 40)
            self.assertEqual(code, 0)
            train, held = self.rows(out), self.rows(dev)
            self.assertEqual(len(held), 4)
            self.assertEqual(len(train), 36 * 4)
            self.assertEqual({r['audio'] for r in train} & {r['audio'] for r in held}, set())
            self.assertEqual(len({r['audio'] for r in train}), 36)
            self.assertEqual(numbers['rows'], '144')
            for path in (out, dev):
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_the_same_clips_are_held_out_every_time(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            held_a = sorted(os.path.basename(r['audio']) for r in self.rows(self.run_mix(a, 40)[2]))
            held_b = sorted(os.path.basename(r['audio']) for r in self.rows(self.run_mix(b, 40)[2]))
            self.assertEqual(held_a, held_b)

    def test_labels_get_the_release_treatment(self):
        with tempfile.TemporaryDirectory() as tmp:
            _code, out, _dev, _n = self.run_mix(tmp, 12, text=lambda i: '你 好 world')
            self.assertEqual({r['text'] for r in self.rows(out)}, {'你好 world'})   # no space between CJK

    def test_too_few_clips_stop(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_mix(tmp, 9)[0], 2)

    def test_the_schedule_cuts_the_warm_ups_for_a_short_run_and_keeps_the_recipe_for_a_long_one(self):
        steps, warmup, ctc, every = mix.schedule(1100)          # 1.5 passes at batch 32
        self.assertEqual((steps, warmup, ctc, every), (52, 5, 5, 6))
        steps, warmup, ctc, every = mix.schedule(80000)
        self.assertEqual((steps, warmup, ctc), (3750, 200, 300))
        self.assertLess(mix.schedule(1)[0], 2)                  # never zero steps
        self.assertGreaterEqual(mix.schedule(1)[1], 1)


if __name__ == '__main__':
    unittest.main()
