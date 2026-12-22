# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#208: the preview adapter that came with a full package. The full MSI puts it in the models folder,
where the app always looked; the full portable zip keeps it in the program's own models\\ folder
beside its model, and models\\variant.txt there says `portable`.

Run:  python -m unittest tests.test_bundled_adapter
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
sys.dont_write_bytecode = True

from whisperwriter import models, whispercpp_preview  # noqa: E402

ADAPTER = models.adapter_asset(models.NEWEST.key)


def write(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


class PortablePackage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.program = os.path.join(tmp.name, 'WhisperNib')
        self.exe = os.path.join(self.program, 'WhisperNib.exe')
        self.packaged = os.path.join(self.program, 'models')
        self.env = {'LOCALAPPDATA': os.path.join(tmp.name, 'local'), 'APPDATA': tmp.name}
        self.model = os.path.join(self.packaged, models.BUNDLED_FILE)
        write(self.model)
        write(os.path.join(self.packaged, 'variant.txt'), b'portable\n')

    def adapter_beside_the_model(self):
        write(os.path.join(self.packaged, ADAPTER.file))

    def test_the_packaged_adapter_is_found(self):
        self.assertIsNone(models.find_adapter(ADAPTER, self.env, True, self.exe))
        self.adapter_beside_the_model()
        self.assertEqual(models.find_adapter(ADAPTER, self.env, True, self.exe),
                         os.path.join(self.packaged, ADAPTER.file))

    def test_an_adapter_of_the_models_folder_comes_first(self):
        self.adapter_beside_the_model()
        downloaded = os.path.join(models.models_dir(self.env), ADAPTER.file)
        write(downloaded)
        self.assertEqual(models.find_adapter(ADAPTER, self.env, True, self.exe), downloaded)

    def test_the_full_package_model_is_the_newest_q8_0(self):
        self.adapter_beside_the_model()
        self.assertEqual(models.catalogue_key(self.model, True, self.exe),
                         models.bundle_asset().key)

    def test_a_model_put_into_the_program_only_package_stays_unknown(self):
        self.assertIsNone(models.catalogue_key(self.model, True, self.exe))


class ThePreviewPlan(unittest.TestCase):
    """plan() takes no install dir of its own, so the module's is pointed at the package."""

    def test_the_unzipped_full_package_has_a_preview(self):
        from unittest import mock
        from whisperwriter import app_paths
        with tempfile.TemporaryDirectory() as tmp:
            packaged = os.path.join(tmp, 'models')
            model = os.path.join(packaged, models.BUNDLED_FILE)
            write(model)
            write(os.path.join(packaged, ADAPTER.file))
            write(os.path.join(packaged, 'variant.txt'), b'portable\n')
            env = {'LOCALAPPDATA': os.path.join(tmp, 'local'), 'APPDATA': tmp}
            with mock.patch.object(app_paths, 'install_dir', lambda *a, **k: tmp):
                plan = whispercpp_preview.plan(model, environ=env)
            self.assertIsNone(plan.reason)
            self.assertEqual((plan.model, plan.adapter), (model, os.path.join(packaged, ADAPTER.file)))


if __name__ == '__main__':
    unittest.main()
