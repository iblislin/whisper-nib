# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for notebooks/train_lora_colab.ipynb and docs/colab-training.md (#74).

Run:  PYTHONDONTWRITEBYTECODE=1 ~/venv/whisper-nib-314/bin/python -m unittest tests.test_colab_notebook -v

Standard library only (no nbformat in the application's venv): the JSON structure is checked by
hand here, and the full nbformat validation plus a rehearsal that EXECUTES the cells against fakes
is tools/gpu-train/test_notebook_rehearsal.py (needs numpy, soundfile, pyarrow).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import importlib.util
import json
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'gpu-train')
NOTEBOOK = os.path.join(REPO, 'notebooks', 'train_lora_colab.ipynb')
GUIDE = os.path.join(REPO, 'docs', 'colab-training.md')
LICENCES = os.path.join(REPO, 'docs', 'train-data-licences.md')


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def notebook():
    return json.loads(read(NOTEBOOK))


def source(cell):
    return ''.join(cell['source'])


# Glyphs that exist only in Simplified Chinese (a few that are also Traditional, such as 默 and 接,
# are deliberately not in the list: see CLAUDE.md "checking a text for Simplified").
SIMPLIFIED = '这说对个务设软载网络码错误连线储复终间确认为么开关过还进应许项点择现显须无帮阅释译构简类体级态览变称数据质'
# Mainland vocabulary written in Traditional glyphs: Taiwan says 程式, 軟體, 網路, 預設, 品質, 介面, 資訊, 檔案
MAINLAND_WORDS = ('程序', '軟件', '網絡', '默認', '質量', '接口', '信息', '文件夾', '硬盤', '內存', '視頻', '數據')


class NotebookIsCurrent(unittest.TestCase):
    def test_the_committed_notebook_is_what_the_generator_produces(self):
        gen = load('build_colab_notebook')
        self.assertEqual(read(NOTEBOOK), gen.render(),
                         'regenerate: python3 tools/gpu-train/build_colab_notebook.py')


class NotebookStructure(unittest.TestCase):
    def setUp(self):
        self.nb = notebook()
        self.cells = self.nb['cells']

    def test_it_is_an_nbformat_4_notebook_with_unique_ids_and_no_outputs(self):
        self.assertEqual((self.nb['nbformat'], self.nb['nbformat_minor']), (4, 5))
        ids = [c['id'] for c in self.cells]
        self.assertEqual(len(ids), len(set(ids)))
        for c in self.cells:
            self.assertRegex(c['id'], r'^[A-Za-z0-9_-]{1,64}$')
            self.assertIn(c['cell_type'], ('markdown', 'code'))
            self.assertIsInstance(c['source'], list)
            self.assertTrue(all(isinstance(s, str) for s in c['source']))
            if c['cell_type'] == 'code':
                self.assertEqual(c['outputs'], [], 'a committed notebook carries no outputs (no stale paths, no tokens)')
                self.assertIsNone(c['execution_count'])
            else:
                self.assertNotIn('outputs', c)
        self.assertEqual(self.nb['metadata']['accelerator'], 'GPU')
        self.assertEqual(self.nb['metadata']['colab']['gpuType'], 'T4')

    def test_every_code_cell_is_valid_python_and_uses_no_notebook_magic(self):
        n = 0
        for c in self.cells:
            if c['cell_type'] == 'code':
                n += 1
                src = source(c)
                ast.parse(src)
                for line in src.splitlines():
                    self.assertFalse(line.lstrip().startswith(('!', '%')), line)
        self.assertGreaterEqual(n, 11)

    def test_the_steps_are_in_order_one_to_twelve(self):
        titles = [re.match(r'#@title (\d+)\.', source(c)) for c in self.cells if c['cell_type'] == 'code']
        self.assertEqual([int(m.group(1)) for m in titles], list(range(1, 13)))
        headings = re.findall(r'^## 第 (\d+) 步', '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'markdown'),
                              re.M)
        self.assertEqual([int(h) for h in headings], list(range(1, 13)))

    def test_the_open_in_colab_badge_points_at_main(self):
        first = source(self.cells[0])
        self.assertIn('https://colab.research.google.com/assets/colab-badge.svg', first)
        self.assertIn('https://colab.research.google.com/github/iblislin/whisper-nib/blob/main/'
                      'notebooks/train_lora_colab.ipynb', first)

    def test_the_guide_has_the_same_badge(self):
        self.assertIn('colab.research.google.com/github/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb',
                      read(GUIDE))

    def test_every_helper_the_code_uses_exists(self):
        helpers = load('colab_helpers')
        used = set()
        for c in self.cells:
            if c['cell_type'] == 'code':
                for node in ast.walk(ast.parse(source(c))):
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'ch':
                        used.add(node.attr)
        self.assertGreaterEqual(len(used), 20)
        for name in used:
            self.assertTrue(hasattr(helpers, name), f'colab_helpers.{name} does not exist')

    def test_every_script_the_notebook_runs_is_in_the_repository(self):
        text = '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'code')
        scripts = set(re.findall(r'"([a-z0-9_]+\.(?:py|sh))"', text))
        self.assertTrue({'clean_labels.py', 'label_norm_r31.py'} <= scripts, scripts)
        for s in scripts:
            self.assertTrue(os.path.isfile(os.path.join(TOOLS, s)), s)

    def test_no_synthetic_speech_anywhere_in_the_notebook(self):
        """Decision of 2026-12-12: BreezyVoice speech (CosyVoice weights inside) is not used any more."""
        code = '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'code')
        for banned in ('synth4', 'BreezyVoice', 'fineweb', 'FineWeb'):
            self.assertNotIn(banned, code, banned)
        text = '\n'.join(source(c) for c in self.cells)
        self.assertIn('沒有合成語音', text)
        self.assertIn('docs/train-data-licences.md', text)         # where the reason is written down

    def test_the_cells_never_handle_a_credential_or_call_the_hub_s_write_api_themselves(self):
        """#74 promised that nothing is uploaded and no credential is asked for. #113 adds an OPTIONAL private Hugging Face
        store, so uploading now exists, but only inside colab_helpers.HubStore; no cell reads, passes or prints the token."""
        text = '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'code')
        for banned in ('push_to_hub', 'create_repo', 'upload_folder', 'upload_file', 'HfApi', 'login(', 'userdata', 'getpass',
                       'HF_TOKEN', 'password', 'token'):
            self.assertNotIn(banned, text, banned)

    def code_cells(self):
        """{step number: source} of the code cells."""
        out = {}
        for c in self.cells:
            m = re.match(r'#@title (\d+)\.', source(c)) if c['cell_type'] == 'code' else None
            if m:
                out[int(m.group(1))] = source(c)
        return out

    def test_every_cell_from_step_3_on_rebuilds_what_a_runtime_restart_forgets(self):
        """#113: step 4 may make Colab restart the runtime; that forgets every Python variable and keeps the files. A cell
        from step 3 on must therefore start by importing colab_helpers again and calling ch.session(globals()), and may read
        no name that only an EARLIER cell sets (apart from what session() fills in). Steps 1, 2 and 4 are exempt."""
        import builtins
        helpers = load('colab_helpers')
        provided = {'ch', 'PLATFORM', 'TOOLS', 'paths', 'store'} | set(helpers.SETTING_NAMES)
        cells = self.code_cells()
        for step in (3, 5, 6, 7, 8, 9, 10, 11, 12):
            src = cells[step]
            lines = src.splitlines()
            self.assertTrue(lines[0].startswith('#@title'))
            head = '\n'.join(lines[1:9])
            self.assertIn('import colab_helpers as ch', head, step)
            self.assertIn('ch.session(globals()' + (', paths=False)' if step == 3 else ')'), head, step)
            tree = ast.parse(src)
            stored, loaded = set(), set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    (stored if isinstance(node.ctx, (ast.Store, ast.Del)) else loaded).add(node.id)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    stored |= {(a.asname or a.name).split('.')[0] for a in node.names}
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    stored.add(node.name)
                elif isinstance(node, ast.arg):
                    stored.add(node.arg)
                elif isinstance(node, ast.ExceptHandler) and node.name:
                    stored.add(node.name)
            free = loaded - stored - set(dir(builtins)) - provided
            self.assertEqual(sorted(free), [], f'step {step} reads a name that only an earlier cell sets')

    def test_the_saved_settings_are_exactly_the_form_values_of_steps_2_and_3(self):
        helpers = load('colab_helpers')
        cells = self.code_cells()
        form = set()
        for step in (2, 3):
            form |= set(re.findall(r'^([A-Z][A-Z0-9_]+) = .*  #@param', cells[step], re.M))
        self.assertEqual(set(helpers.SETTING_NAMES), form)
        for step in (2, 3):
            self.assertIn('ch.save_settings(globals())', cells[step])

    def test_the_restart_helpers_never_write_a_token(self):
        helpers = load('colab_helpers')
        self.assertFalse([n for n in helpers.SETTING_NAMES if 'TOKEN' in n or 'SECRET' in n or 'PASS' in n])

    def test_drive_is_the_default_and_the_hub_is_only_reached_through_the_store(self):
        text = '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'code')
        self.assertIn('CHECKPOINT_STORE = "drive"  #@param ["drive", "huggingface"]', text)
        self.assertIn('HF_CHECKPOINT_REPO = ""  #@param {type:"string"}', text)
        step2 = next(source(c) for c in self.cells if c['cell_type'] == 'code' and source(c).startswith('#@title 2.'))
        self.assertEqual(step2.count('ch.HubStore.from_environment('), 1)
        branch = step2.split('if CHECKPOINT_STORE == "huggingface":')[1].split('elif PLATFORM == "colab":')[0]
        self.assertIn('HubStore.from_environment', branch)
        self.assertNotIn('drive.mount', branch)                      # the Hugging Face branch never mounts Drive
        self.assertEqual(step2.count('drive.mount('), 1)
        for c in self.cells:                                          # every cell that saves something goes through `store`
            s = source(c)
            if c['cell_type'] == 'code' and s.startswith(('#@title 3.', '#@title 7.', '#@title 8.', '#@title 9.', '#@title 10.')):
                self.assertIn('store.', s)
        self.assertIn('tick=lambda: store.sync(paths)', text)         # the watcher copies new checkpoints while training runs

    def test_the_destructive_calls_are_confined_to_the_notebook_s_own_scratch_directories(self):
        text = '\n'.join(source(c) for c in self.cells if c['cell_type'] == 'code')
        calls = re.findall(r'shutil\.rmtree\(([^\n]*)\)', text)
        self.assertTrue(calls)
        for call in calls:
            self.assertRegex(call, r'paths\.(work|merge_work)|ct2_final \+ "\.part"')
        self.assertNotIn('os.remove', text)


class TheBaseIsTheNewestRound(unittest.TestCase):
    """#68: the notebook fine-tunes the newest recommended round; no cell names a base of its own."""

    def setUp(self):
        self.cells = notebook()['cells']
        self.code = {}
        for c in self.cells:
            m = re.match(r'#@title (\d+)\.', source(c)) if c['cell_type'] == 'code' else None
            if m:
                self.code[int(m.group(1))] = source(c)

    def test_training_and_merging_take_the_base_from_the_lookup(self):
        for step, use in ((5, 'info, base_dir = ch.fetch_round(TOOLS, paths)'), (8, 'ch.train_command(TOOLS, paths, base_dir,'),
                          (9, 'ch.merge_command(TOOLS, paths, base_dir,'), (11, 'ch.fetch_round(TOOLS, paths, kind="ct2")')):
            self.assertIn(use, self.code[step], step)
        for step in (8, 9):
            body = self.code[step]
            self.assertIn('info, base_dir = ch.fetch_round(TOOLS, paths)', body, step)
            self.assertLess(body.index('ch.fetch_round('), body.index('base_dir,'), step)

    def test_no_cell_names_a_base_model_or_a_round(self):
        code = '\n'.join(self.code.values())
        self.assertGreater(len(code), 10000)                       # control: the cells were read
        for pattern in (r'large-v3', r'openai/whisper', r'BASE_MODEL', r'--base-model', r'zhtw-r\d', r'"r\d'):
            self.assertIsNone(re.search(pattern, code), pattern)
        text = '\n'.join(source(c) for c in self.cells)
        self.assertNotIn('whisper-large-v3', text)                 # the explanations do not say so either
        helpers = read(os.path.join(TOOLS, 'colab_helpers.py'))
        self.assertNotIn('openai/whisper-', helpers)

    def test_the_lookup_the_mix_and_the_scoring_are_not_copied(self):
        """The logic lives in the training skill's scripts; colab_helpers only calls them."""
        helpers = read(os.path.join(TOOLS, 'colab_helpers.py'))
        for name in ('newest_round', 'build_personal_mix', 'compare_models', 'check_data'):
            self.assertIn(f'"{name}"', helpers)
        for copied in ('ct2_catalogue.json', 'browser_download_url', 'def dev_split', 'def schedule', 'def paired_bootstrap'):
            self.assertNotIn(copied, helpers)

    def test_the_new_model_is_compared_before_it_is_installed(self):
        self.assertIn('ch.judge_comparison(', self.code[11])
        self.assertIn('ch.judge_comparison(', self.code[12])

    def test_the_upload_is_said_in_the_first_cell_in_both_languages(self):
        first = source(self.cells[0])
        self.assertIn('把你的錄音和文字上傳到 Google（Colab 與雲端硬碟）或 Kaggle', first)
        self.assertIn('UPLOADS your recordings and their text to Google (Colab and Drive) or Kaggle', first)


class ConversionWithoutGpu(unittest.TestCase):
    """Steps 9 to 12 run without a GPU once training has finished, so the free GPU quota goes to training only (#74)."""

    def setUp(self):
        self.code = {}
        for c in notebook()['cells']:
            m = re.match(r'#@title (\d+)\.', source(c)) if c['cell_type'] == 'code' else None
            if m:
                self.code[int(m.group(1))] = source(c)

    def test_step_1_tells_and_goes_on_instead_of_refusing(self):
        self.assertNotIn('raise', self.code[1])
        self.assertIn('ch.judge_gpu', self.code[1])

    def test_steps_3_and_8_stop_an_unfinished_training_without_a_gpu(self):
        for step in (3, 8):
            body = self.code[step]
            self.assertIn('ch.no_gpu_gate(', body, step)
            self.assertRegex(body, r'if blocked:[^\n]*\n\s+raise RuntimeError', step)

    def test_the_cpu_conversion_and_its_ram_are_explained(self):
        text = read(NOTEBOOK)
        self.assertIn('沒有 GPU 也可以', text)
        self.assertIn('Google 不公佈免費執行階段有多少 RAM', text)
        self.assertIn('does not publish how much RAM', text)

    def test_the_notebook_asks_for_a_t4_so_the_text_says_how_to_switch_to_cpu(self):
        """The metadata requests a T4, so "the default CPU runtime" would be wrong; the switch is spelled out (zh and en)."""
        text = read(NOTEBOOK)
        self.assertNotIn('預設的 CPU', text)
        self.assertNotIn('default CPU runtime', text)
        self.assertEqual(text.count('硬體加速器選 **「CPU」**'), 2)  # step 1 note and step 9 note
        self.assertGreaterEqual(text.count('Hardware accelerator → CPU'), 2)
        faq = read(os.path.join(REPO, 'docs', 'colab-training.md'))
        self.assertIn('硬體加速器選「CPU」', faq)


class LoadCheckDevice(unittest.TestCase):
    """merge_and_convert.sh checks the converted model on the CPU when there is no GPU (#74). The real Python runs
    the check, against fake ctranslate2 / faster_whisper modules that record how the model was loaded."""

    def setUp(self):
        import shutil
        import stat
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix='merge-check-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin, self.mods = os.path.join(self.tmp, 'bin'), os.path.join(self.tmp, 'mods')
        os.makedirs(self.bin)
        os.makedirs(self.mods)
        self.log = os.path.join(self.tmp, 'loads.txt')
        # python3: the merge step does nothing; the heredoc check ("python3 - <dir>") runs for real
        with open(os.path.join(self.bin, 'python3'), 'w') as f:
            f.write(f'#!/bin/sh\nif [ "$1" = "-" ]; then exec "{sys.executable}" "$@"; fi\n')
        with open(os.path.join(self.bin, 'ct2-transformers-converter'), 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        for name in ('python3', 'ct2-transformers-converter'):
            path = os.path.join(self.bin, name)
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        with open(os.path.join(self.mods, 'ctranslate2.py'), 'w') as f:
            f.write("import os\ndef get_cuda_device_count():\n    return int(os.environ['FAKE_CUDA_COUNT'])\n")
        with open(os.path.join(self.mods, 'faster_whisper.py'), 'w') as f:
            f.write("import os\nclass WhisperModel:\n    def __init__(self, path, device, compute_type):\n"
                    "        with open(os.environ['FAKE_LOAD_LOG'], 'a') as f:\n"
                    "            f.write(f'{device} {compute_type}\\n')\n")

    def check(self, cuda_count):
        import subprocess
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ['PATH'], PYTHONPATH=self.mods,
                   FAKE_CUDA_COUNT=str(cuda_count), FAKE_LOAD_LOG=self.log)
        out = subprocess.run(['bash', os.path.join(TOOLS, 'merge_and_convert.sh'), '/ad', '/merged', '/ct2'],
                             env=env, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
        self.assertIn('CT2 model loaded OK', out)       # the line step 9 of the notebook looks for
        with open(self.log) as f:
            return f.read().split()

    def test_no_gpu_loads_on_the_cpu_as_int8(self):
        self.assertEqual(self.check(0), ['cpu', 'int8'])

    def test_a_gpu_still_loads_on_cuda_as_float16(self):
        self.assertEqual(self.check(1), ['cuda', 'float16'])


class AcceptanceList(unittest.TestCase):
    """The first-time-user list of issue #74 (maintainer, 2026-12-12), item by item."""

    def setUp(self):
        self.nb_text = '\n'.join(source(c) for c in notebook()['cells'])
        self.guide = read(GUIDE)

    def test_each_item_is_explained_in_the_notebook(self):
        expect = {
            '1 what you need': ('Google 帳號', '免費版'),
            '2 open it, save a copy': ('Open In Colab', '儲存副本'),
            '3 switch to a GPU, check it, what if not': ('變更執行階段類型', 'T4 GPU', '沒拿到 GPU 怎麼辦'),
            '4 mount Drive: pop-up, why': ('允許', '為什麼需要', 'Mounted at /content/drive'),
            '5 data: public downloaded for you, own recordings, privacy': ('這一格直接下載', 'USER_RECORDINGS_DIR', '隱私',
                                                                          'user_set.jsonl'),
            '6 run: order, minutes per cell, progress': ('全部步驟與大約時間', '約多久', 'progress.json'),
            '7 after a disconnect, with a sample screen': ('斷線之後', '全部執行', '示意', '在 Drive 找到上次的進度'),
            '8 download CT2 and ggml, install the profile': ('CTranslate2', 'ggml', 'drive.google.com', '在 WhisperNib 裡'),
            '9 FAQ: usage limit, cannot connect to GPU, Drive full': ('無法連線到 GPU 後端', 'GPU 用量上限', '雲端硬碟空間不足'),
        }
        for item, words in expect.items():
            for w in words:
                self.assertIn(w, self.nb_text, f'{item}: {w!r} missing from the notebook')

    def test_each_item_is_in_the_guide_too(self):
        for w in ('Google 帳號', 'T4 GPU', '雲端硬碟', '斷線', 'ggml', 'CTranslate2', '無法連線到 GPU 後端',
                  'GPU 用量上限', '雲端硬碟空間不足', 'Kaggle', 'whisper-profile', '%LOCALAPPDATA%'):
            self.assertIn(w, self.guide, w)

    def test_both_places_to_keep_progress_are_documented_in_the_notebook_and_the_guide(self):
        """#113: Drive (whole-Drive access, simplest), a private Hugging Face repo with a one-repo token (least privilege),
        and the separate-Google-account mitigation with how to revoke the access afterwards."""
        for where, text in (('notebook', self.nb_text), ('guide', self.guide)):
            for w in ('CHECKPOINT_STORE', 'HF_CHECKPOINT_REPO', 'huggingface', 'Fine-grained', 'HF_TOKEN', 'Secrets',
                      'myaccount.google.com/permissions', '整個雲端硬碟', '私人'):
                self.assertIn(w, text, f'{where}: {w!r} is missing')
        for w in ('huggingface.co/settings/tokens', '另外申請一個只拿來訓練的 Google 帳號', '移除存取權', 'Private'):
            self.assertIn(w, self.guide, w)

    def test_chinese_first_and_english_second_in_every_explanatory_cell(self):
        for c in notebook()['cells']:
            if c['cell_type'] == 'markdown' and len(source(c)) > 200:
                t = source(c)
                cjk = re.search(r'[一-鿿]', t)
                latin = re.search(r'(?:[A-Za-z]{2,}[ ,]+){5}[A-Za-z]{2,}', t)      # an English sentence, not just names
                self.assertTrue(cjk and latin, f'not bilingual: {t[:60]!r}')
                self.assertLess(cjk.start(), latin.start() + 400, f'Chinese must come first: {t[:60]!r}')


class Language(unittest.TestCase):
    def texts(self):
        return {'notebook': ''.join(source(c) for c in notebook()['cells']), 'guide': read(GUIDE),
                'licences': read(LICENCES)}

    def test_no_simplified_glyphs(self):
        for name, text in self.texts().items():
            bad = sorted({ch for ch in text if ch in SIMPLIFIED})
            self.assertEqual(bad, [], f'{name}: Simplified glyphs {bad}')

    def test_taiwan_vocabulary_not_mainland(self):
        for name, text in self.texts().items():
            for word in MAINLAND_WORDS:
                self.assertNotIn(word, text, f'{name}: {word}')

    def test_the_simplified_check_can_fail(self):
        self.assertIn('这', SIMPLIFIED)       # the control: the list would catch a Simplified text
        self.assertTrue(any(ch in SIMPLIFIED for ch in '这个文件'))
        self.assertFalse(any(ch in SIMPLIFIED for ch in '這個檔案'))


if __name__ == '__main__':
    unittest.main()
