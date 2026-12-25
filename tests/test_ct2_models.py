# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#54: the CT2 (faster-whisper) model catalogue and its downloads (ct2_models.py).

- the catalogue is pinned: every stock model has a 40-hex revision and every file a size and a
  64-hex SHA-256 (tools/ct2_catalogue.py wrote them); our own model is the first row;
- every size name an older configuration can hold (the old `local.model` dropdown, `large` and
  `turbo` included) resolves to a row, and a configured folder resolves to its row;
- a download writes the pinned files, checks each against its digest, and puts the folder in
  place in one rename; a wrong byte, a cancel or an HTTP error leaves no partial folder and an
  older folder untouched;
- the check of what is on disk: absent / verified / mismatch.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ct2_models
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True

from whisperwriter import ct2_models  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import updater  # noqa: E402
from ct2_support import FakeHuggingFace, make_spec  # noqa: E402

FILES = {'model.bin': b'W' * 70000, 'config.json': b'{"a": 1}', 'tokenizer.json': b'{}'}


class Catalogue(unittest.TestCase):
    def test_our_own_rounds_are_the_first_rows_then_the_original_sizes(self):
        rows = ct2_models.catalogue()
        own = ct2_models.own_models()
        self.assertEqual(rows[:len(own)], own)
        self.assertEqual({s.origin for s in own}, {ct2_models.WHISPERNIB})
        self.assertEqual(rows[0].key, ct2_models.own_model().key)
        stock = rows[len(own):]
        self.assertEqual([s.origin for s in stock], [ct2_models.OPENAI] * len(stock))
        self.assertEqual([s.key for s in stock][:2], ['tiny', 'tiny.en'])
        self.assertIn('large-v3-turbo', [s.key for s in stock])
        self.assertEqual(len(stock), 12)

    def test_every_stock_model_is_pinned_with_sizes_and_digests(self):
        for spec in ct2_models.stock_models():
            with self.subTest(model=spec.key):
                self.assertRegex(spec.revision, r'^[0-9a-f]{40}$')
                self.assertRegex(spec.repo, r'^[\w.-]+/[\w.-]+$')
                paths = [f.path for f in spec.files]
                self.assertIn('model.bin', paths)
                self.assertIn('config.json', paths)
                self.assertIn('tokenizer.json', paths)
                for f in spec.files:
                    self.assertGreater(f.size, 0, f.path)
                    self.assertRegex(f.sha256, r'^[0-9a-f]{64}$', f.path)
                self.assertEqual(spec.source, 'hf')

    def test_the_catalogue_file_is_what_the_tool_wrote(self):
        # the tool's control: a file that lists nothing would pass every test above vacuously
        self.assertGreater(sum(ct2_models.total_size(s) for s in ct2_models.stock_models()), 10 ** 10)

    def test_every_size_name_an_old_configuration_can_hold_has_a_row(self):
        old_dropdown = config_models.field_meta(('model_options', 'local', 'model'))
        names = config_models.Local.model_fields['model'].annotation.__args__
        self.assertIn('turbo', names)            # control: the Literal was read
        keys = {s.key for s in ct2_models.stock_models()}
        for name in names:
            self.assertIn(ct2_models.stock_key(name), keys, name)
        self.assertIs(old_dropdown.get('in_window'), False)

    def test_the_aliases_are_faster_whispers_own(self):
        self.assertEqual(ct2_models.stock_key('large'), 'large-v3')
        self.assertEqual(ct2_models.stock_key('turbo'), 'large-v3-turbo')
        self.assertEqual(ct2_models.stock_key('small.en'), 'small.en')


class Temp(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, 'models')
        patch = mock.patch.object(models, 'model_dirs', lambda environ=None: [self.dir])
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(models, 'models_dir', lambda environ=None: self.dir)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(ct2_models, 'CHUNK', 2048)     # see test_ct2_model_list.Case
        patch.start()
        self.addCleanup(patch.stop)
        self.hf = FakeHuggingFace()
        self.addCleanup(self.hf.close)
        self.spec = make_spec('tiny', FILES)
        self.hf.serve(self.spec, FILES)

    def folder(self, key='tiny'):
        return os.path.join(self.dir, ct2_models.SUBDIR, key)

    def put_model(self, key='tiny', data=b'W' * 70000):
        folder = self.folder(key)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'model.bin'), 'wb') as f:
            f.write(data)
        return folder

    def download(self, **kwargs):
        return ct2_models.download_stock(self.spec, ct2_models.ct2_root(), base=self.hf.base,
                                         **kwargs)


class WhereAModelIs(Temp):
    def test_a_configured_folder_resolves_to_its_row_and_a_custom_one_to_none(self):
        folder = self.folder('small')
        self.assertEqual(ct2_models.folder_key(folder), 'small')
        self.assertEqual(ct2_models.folder_key(os.path.join(folder, 'model.bin')), 'small')
        self.assertIsNone(ct2_models.folder_key(os.path.join(self.root, 'my-own-model')))
        self.assertIsNone(ct2_models.folder_key(None))

    def test_the_row_in_use_is_the_folder_else_the_stock_size_the_old_setting_names(self):
        self.assertEqual(ct2_models.in_use_key(self.folder('medium'), 'base'), 'medium')
        self.assertEqual(ct2_models.in_use_key(None, 'turbo'), 'large-v3-turbo')
        self.assertEqual(ct2_models.in_use_key('', 'base.en'), 'base.en')
        self.assertIsNone(ct2_models.in_use_key(os.path.join(self.root, 'mine'), 'base'))
        self.assertIsNone(ct2_models.in_use_key(None, 'not-a-size'))

    def test_a_folder_is_a_model_only_with_a_non_empty_model_bin(self):
        spec = ct2_models.spec_of('tiny')
        self.assertEqual(ct2_models.local_folders(spec), [])
        os.makedirs(self.folder())
        self.assertEqual(ct2_models.local_folders(spec), [])
        self.put_model(data=b'')
        self.assertEqual(ct2_models.local_folders(spec), [])
        folder = self.put_model()
        self.assertEqual(ct2_models.local_folders(spec), [folder])


class Check(Temp):
    def test_absent_verified_and_mismatch(self):
        digest = hashlib.sha256(b'W' * 70000).hexdigest()
        cache = models.DigestCache()
        spec = ct2_models.spec_of('tiny')
        self.assertEqual(ct2_models.check_local(spec, digest, cache).state, 'absent')
        folder = self.put_model()
        check = ct2_models.check_local(spec, digest, cache)
        self.assertEqual((check.state, check.path), ('verified', folder))
        self.put_model(data=b'X' * 70000)
        self.assertEqual(ct2_models.check_local(spec, digest, cache).state, 'mismatch')
        self.assertEqual(ct2_models.check_local(spec, None, cache).state, 'unverified')

    def test_a_stock_models_digest_is_the_one_written_down_ours_comes_from_the_release(self):
        spec = ct2_models.spec_of('tiny')
        weights = next(f for f in spec.files if f.path == 'model.bin')
        self.assertEqual(ct2_models.expected_digest(spec), weights.sha256)
        own = ct2_models.own_model()
        self.assertIsNone(ct2_models.expected_digest(own))
        self.assertEqual(ct2_models.expected_digest(
            own, {own.prefix + 'model.bin': 'ab' * 32}), 'ab' * 32)


class Download(Temp):
    def test_it_writes_the_pinned_files_checks_them_and_puts_the_folder_in_place(self):
        seen = []
        folder = self.download(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(folder, self.folder())
        for name, data in FILES.items():
            with open(os.path.join(folder, name), 'rb') as f:
                self.assertEqual(f.read(), data, name)
        self.assertEqual(sorted(os.listdir(os.path.dirname(folder))), ['tiny'])   # no .part
        total = sum(len(d) for d in FILES.values())
        self.assertEqual(seen[-1], (total, total))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))       # never backwards
        self.assertEqual(len(self.hf.requests), len(FILES))
        self.assertTrue(all(f'/{self.spec.revision}/' in r for r in self.hf.requests))  # pinned

    def test_a_wrong_byte_fails_and_leaves_nothing(self):
        self.hf.files[f'/{self.spec.repo}/resolve/{self.spec.revision}/model.bin'] = b'X' * 70000
        with self.assertRaises(updater.UpdateError):
            self.download()
        self.assertEqual(os.listdir(os.path.join(self.dir, ct2_models.SUBDIR)), [])

    def test_a_wrong_size_fails_even_with_a_right_start(self):
        self.hf.files[f'/{self.spec.repo}/resolve/{self.spec.revision}/model.bin'] = b'W' * 100
        with self.assertRaises(updater.UpdateError):
            self.download()
        self.assertEqual(os.listdir(os.path.join(self.dir, ct2_models.SUBDIR)), [])

    def test_an_http_error_fails_with_a_message_and_leaves_nothing(self):
        self.hf.status[f'/{self.spec.repo}/resolve/{self.spec.revision}/model.bin'] = 503
        with self.assertRaises(updater.UpdateError) as caught:
            self.download()
        self.assertIn('503', str(caught.exception))
        self.assertEqual(os.listdir(os.path.join(self.dir, ct2_models.SUBDIR)), [])

    def test_a_failed_download_leaves_an_existing_folder_as_it_was(self):
        old = self.put_model(data=b'OLD')
        self.hf.files[f'/{self.spec.repo}/resolve/{self.spec.revision}/model.bin'] = b'X' * 70000
        with self.assertRaises(updater.UpdateError):
            self.download()
        with open(os.path.join(old, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), b'OLD')

    def test_a_good_download_replaces_a_corrupt_folder_in_place(self):
        self.put_model(data=b'OLD')
        folder = self.download()
        with open(os.path.join(folder, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), FILES['model.bin'])
        self.assertEqual(sorted(os.listdir(os.path.dirname(folder))), ['tiny'])   # no .old

    def test_cancelling_stops_it_and_removes_the_partial_folder(self):
        self.hf.slow = True
        cancel = threading.Event()
        calls = []

        def progress(done, total):
            calls.append(done)
            if done > 8000:
                cancel.set()

        with self.assertRaises(updater.Cancelled):
            self.download(progress=progress, cancel=cancel)
        self.assertEqual(os.listdir(os.path.join(self.dir, ct2_models.SUBDIR)), [])
        self.assertLess(calls[-1], sum(len(d) for d in FILES.values()))      # it really stopped

    def test_not_enough_disk_space_is_refused_before_anything_is_requested(self):
        class Usage:
            free = 1000
        with self.assertRaises(updater.UpdateError):
            self.download(disk_usage=lambda folder: Usage)
        self.assertEqual(self.hf.requests, [])


class OurOwnModel(unittest.TestCase):
    def release(self, names):
        return {'assets': [{'name': n, 'size': 10, 'state': 'uploaded'} for n in names]}

    def test_which_release_and_which_assets_is_data_in_the_catalogue_file(self):
        own = ct2_models.own_model()
        self.assertEqual(ct2_models.catalogue()[0], own)
        self.assertEqual((own.origin, own.source), (ct2_models.WHISPERNIB, 'release'))
        data = ct2_models._read_catalogue()['own'][0]
        self.assertEqual((own.key, own.name, own.tag, own.prefix),
                         (data['key'], data['name'], data['tag'], data['prefix']))
        self.assertTrue(own.prefix.startswith('ct2-') and own.prefix.endswith('-'))
        self.assertIn(own.key.split('-')[-1], own.tag)        # the release of the same round
        # the round of #177: r7.1, one asset per file, no archive (r6 from #152, r4 until then)
        self.assertEqual((own.key, own.name, own.tag, own.prefix),
                         ('whisper-turbo-zhtw-r7.1', 'whisper-turbo-zhtw r7.1',
                          'models-whisper-turbo-zhtw-r7.1', 'ct2-whisper-turbo-zhtw-r7.1-'))

    def test_the_generator_and_the_written_file_name_the_same_round(self):
        # #152: tools/ct2_catalogue.py writes `own` from its OWN constant (it used to keep whatever
        # the file said), so the tool and src/whisperwriter/ct2_catalogue.json cannot drift apart
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'ct2_catalogue_tool', os.path.join(REPO, 'tools', 'ct2_catalogue.py'))
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.assertEqual(tool.OWN, ct2_models._read_catalogue()['own'])
        self.assertEqual(tool.OWN[0]['tag'], models.NEWEST.tag)    # the same round as the whisper.cpp list

    def test_r7_1_is_the_recommended_round_and_r6_and_r4_are_older(self):
        # #154: the `own` list is newest first, the first entry the only recommended one, and the
        # rounds are the whisper.cpp list's (same release tags, same order). Not in it: r8.1, which is
        # offered beside r7.1 (#293), because this list goes with its engine in 0.5.0 (#272)
        own = ct2_models.own_models()
        self.assertEqual([s.key for s in own],
                         ['whisper-turbo-zhtw-r7.1', 'whisper-turbo-zhtw-r6', 'whisper-turbo-zhtw-r4'])
        self.assertEqual([s.recommended for s in own], [True, False, False])
        self.assertEqual([s.tag for s in own],
                         [r.tag for r in models.ROUNDS if r.key not in models.BESIDE][:3])
        self.assertEqual([s.prefix for s in own],
                         ['ct2-whisper-turbo-zhtw-r7.1-', 'ct2-whisper-turbo-zhtw-r6-',
                          'ct2-whisper-turbo-zhtw-r4-'])
        self.assertEqual(len({s.key for s in ct2_models.catalogue()}), len(ct2_models.catalogue()))
        self.assertIs(ct2_models.spec_of('whisper-turbo-zhtw-r4'), own[2])

    def test_pointing_it_at_another_round_changes_the_release_the_assets_and_the_folder(self):
        r5 = ct2_models.Ct2Spec('whisper-turbo-zhtw-r5', 'zhtw r5', ct2_models.WHISPERNIB,
                                'release', None, None, (), True, 'models-r5', 'ct2-r5-')
        with mock.patch.object(ct2_models, '_OWN', [r5]):
            self.assertIs(ct2_models.own_model(), r5)
            self.assertEqual(ct2_models.catalogue()[0].key, 'whisper-turbo-zhtw-r5')
            found = ct2_models.own_assets(self.release(['ct2-r5-model.bin', 'ct2-r5-config.json',
                                                        'ct2-whisper-turbo-zhtw-r4-model.bin']))
            self.assertEqual(sorted(found), ['config.json', 'model.bin'])
            self.assertEqual(ct2_models.expected_digest(r5, {'ct2-r5-model.bin': 'cd' * 32}),
                             'cd' * 32)

    def test_its_files_are_the_release_assets_with_the_prefix_and_model_bin_is_required(self):
        p = ct2_models.own_model().prefix
        found = ct2_models.own_assets(self.release(
            [p + 'model.bin', p + 'config.json', 'ggml-x.bin', 'SHA256SUMS.txt']))
        self.assertEqual(sorted(found), ['config.json', 'model.bin'])
        self.assertEqual(ct2_models.own_assets(self.release([p + 'config.json'])), {})
        self.assertEqual(ct2_models.own_assets(self.release(['ggml-x.bin'])), {})
        self.assertEqual(ct2_models.own_assets(None), {})

    def test_it_is_downloaded_through_the_release_client_into_one_folder(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        calls = []

        class Client:
            def fetch_verified(self, asset, sums, final, need, progress=None, cancel=None,
                               disk_usage=None):
                calls.append(os.path.basename(final))
                with open(final, 'wb') as f:
                    f.write(b'x' * 10)
                if progress:
                    progress(10, 10)
                return final

        assets = {'model.bin': {'name': 'a-model.bin', 'size': 10},
                  'config.json': {'name': 'a-config.json', 'size': 10}}
        seen = []
        folder = ct2_models.download_own(Client(), assets, {'name': 'SHA256SUMS.txt'}, root,
                                         progress=lambda d, t: seen.append((d, t)))
        key = ct2_models.own_model().key
        self.assertEqual(folder, os.path.join(root, key))
        self.assertEqual(calls[0], 'model.bin')                  # the weights first
        self.assertEqual(sorted(os.listdir(folder)), ['config.json', 'model.bin'])
        self.assertEqual(seen[-1], (20, 20))
        self.assertEqual(os.listdir(root), [key])      # no .part


if __name__ == '__main__':
    unittest.main()
