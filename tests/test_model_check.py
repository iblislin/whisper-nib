# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#62: a model that fails to load is verified and reported, never replaced.

src/whispernib/model_check.py answers, on a worker thread, "is the file that just failed to load the
release's file?": a catalogue model (by file name, or by the size the release lists) is hashed
and compared with the release's SHA256SUMS.txt; any other model gets the error text only.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_check

The GitHub side is test_models.FakeModelsRelease on 127.0.0.1 (the token is a fake string); the
engine failure is a made-up error; the files are written to temp directories.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from whispernib import model_check  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib import updater  # noqa: E402
from test_models import F16, Q8, SENTINEL, FakeModelsRelease  # noqa: E402

ERROR = RuntimeError('whisper-server exited with code 3221226505 while loading the model')


class Diagnose(unittest.TestCase):
    def setUp(self):
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.client = updater.Updater(SENTINEL, '0.2.1', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        self.cache = models.DigestCache()

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def diagnose(self, path, factory=None):
        factory = factory or (lambda: (self.client, 'enabled'))
        return model_check.diagnose(path, ERROR, factory, cache=self.cache)

    def test_a_truncated_catalogue_file_is_corrupt(self):
        path = self.write(Q8, self.gh.model[:1234])
        found = self.diagnose(path)
        self.assertEqual(found.kind, model_check.CORRUPT)
        self.assertEqual(found.name, Q8)
        self.assertEqual(found.spec.key, 'q8_0')
        self.assertEqual(found.path, path)

    def test_a_same_size_file_with_other_content_is_corrupt(self):
        path = self.write(Q8, b'X' * len(self.gh.model))
        self.assertEqual(self.diagnose(path).kind, model_check.CORRUPT)

    def test_a_same_size_file_under_another_name_is_matched_by_its_size(self):
        path = self.write('my-copy.bin', b'X' * len(self.gh.model))
        found = self.diagnose(path)
        self.assertEqual(found.kind, model_check.CORRUPT)
        self.assertEqual(found.spec.key, 'q8_0')
        self.assertEqual(found.name, 'my-copy.bin')

    def test_a_legacy_name_is_a_catalogue_name(self):
        path = self.write('ggml-breeze-turbo-r32-q8_0.bin', self.gh.model[:10])
        found = self.diagnose(path)
        self.assertEqual(found.kind, model_check.CORRUPT)
        self.assertEqual(found.spec.key, 'q8_0')

    def test_an_intact_catalogue_file_only_reports_the_error(self):
        path = self.write(Q8, self.gh.model)
        found = self.diagnose(path)
        self.assertEqual(found.kind, model_check.LOAD_FAILED)
        self.assertEqual(found.spec.key, 'q8_0')

    def test_a_model_that_is_not_in_the_catalogue_is_never_hashed(self):
        path = self.write('ggml-my-own.bin', b'Y' * 777)
        calls = []
        cache = models.DigestCache(hasher=lambda p, c: calls.append(p))
        found = model_check.diagnose(path, ERROR, lambda: (self.client, 'enabled'), cache=cache)
        self.assertEqual(found.kind, model_check.OTHER)
        self.assertIsNone(found.spec)
        self.assertEqual(calls, [])

    def test_no_sums_means_cannot_verify_for_a_catalogue_name(self):
        path = self.write(Q8, self.gh.model[:50])
        found = self.diagnose(path, factory=lambda: (None, 'update token absent'))
        self.assertEqual(found.kind, model_check.UNVERIFIED)
        self.assertEqual(found.spec.key, 'q8_0')

    def test_a_release_that_cannot_be_read_means_cannot_verify(self):
        self.gh.tag_status = 401
        path = self.write(Q8, self.gh.model[:50])
        self.assertEqual(self.diagnose(path).kind, model_check.UNVERIFIED)

    def test_no_client_and_no_catalogue_name_is_just_an_other_model(self):
        path = self.write('ggml-my-own.bin', b'Y' * 777)
        found = self.diagnose(path, factory=lambda: (None, 'update token absent'))
        self.assertEqual(found.kind, model_check.OTHER)

    def test_a_factory_that_raises_is_not_a_crash(self):
        def boom():
            raise OSError('no network')
        path = self.write(Q8, self.gh.model[:50])
        self.assertEqual(self.diagnose(path, factory=boom).kind, model_check.UNVERIFIED)

    def test_a_file_that_vanished_is_other(self):
        found = self.diagnose(os.path.join(self.dir, Q8))
        self.assertEqual(found.kind, model_check.OTHER)

    def test_an_error_that_is_not_the_files_asks_nobody(self):
        # the file is damaged, and the release could say so
        path, error = self.write(Q8, self.gh.model[:50]), RuntimeError('another cause')
        error.model_not_to_blame = True
        found = model_check.diagnose(path, error, lambda: self.fail('the release was asked'), cache=self.cache)
        self.assertEqual((found.kind, found.error), (model_check.OTHER, error))
        self.assertFalse(model_check.can_redownload(found))
        self.assertEqual(self.gh.seen, [])

    def test_the_token_never_reaches_the_diagnosis(self):
        path = self.write(Q8, self.gh.model[:50])
        self.assertNotIn(SENTINEL, repr(self.diagnose(path)))


class Wording(unittest.TestCase):
    def found(self, kind, name='ggml-x.bin'):
        spec = None if kind == model_check.OTHER else next(a for a in models.MODEL_ASSETS if a.key == 'q8_0')
        return model_check.Diagnosis(kind, name, '/m/' + name, spec, ERROR)

    def test_corrupt(self):
        self.assertEqual(model_check.failure_text(self.found(model_check.CORRUPT, Q8)),
                         f'模型檔 {Q8} 已損毀（檢查碼不符）')

    def test_load_failed_names_the_file_and_the_error(self):
        text = model_check.failure_text(self.found(model_check.LOAD_FAILED, Q8))
        self.assertTrue(text.startswith(f'無法載入 {Q8}：'))
        self.assertIn('3221226505', text)

    def test_unverified_says_so(self):
        text = model_check.failure_text(self.found(model_check.UNVERIFIED, Q8))
        self.assertTrue(text.startswith(f'無法載入 {Q8}：'))
        self.assertIn('無法驗證', text)

    def test_other_models_get_the_error_text_only(self):
        text = model_check.failure_text(self.found(model_check.OTHER))
        self.assertIn('3221226505', text)
        self.assertNotIn('損毀', text)

    def test_a_download_is_offered_for_a_catalogue_file_that_is_not_known_good(self):
        offered = {kind: model_check.can_redownload(self.found(kind)) for kind in (
            model_check.CORRUPT, model_check.UNVERIFIED, model_check.LOAD_FAILED,
            model_check.OTHER)}
        self.assertEqual(offered, {model_check.CORRUPT: True, model_check.UNVERIFIED: True,
                                   model_check.LOAD_FAILED: False, model_check.OTHER: False})


class FailingPath(unittest.TestCase):
    def test_the_api_has_no_model_file_to_blame(self):
        self.assertIsNone(model_check.failing_model_path(
            {'use_api': True, 'local': {'backend': 'whispercpp'}}))

    def test_the_configured_file_is_the_one(self):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, 'ggml-x.bin')
            with open(path, 'wb') as f:
                f.write(b'm')
            options = {'use_api': False, 'local': {'backend': 'whispercpp'},
                       'whispercpp': {'model_path': path}}
            self.assertEqual(model_check.failing_model_path(options), path)

    def test_no_model_at_all_is_none(self):
        with tempfile.TemporaryDirectory() as t:
            options = {'use_api': False, 'local': {'backend': 'whispercpp'}}
            self.assertIsNone(model_check.failing_model_path(
                options, environ={'LOCALAPPDATA': t}, frozen=False, executable=sys.executable))


if __name__ == '__main__':
    unittest.main()
