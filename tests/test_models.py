# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/models.py (rc.5 item 22): the models directory, the order a model is resolved in, the listing
of the models release, the verified download and the copy of the bundled model before an
upgrade to the app-only MSI.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_models

No test leaves this machine: the HTTP tests talk to http.server instances on 127.0.0.1, and the
token in every test is SENTINEL, which no log line, report or exception may contain.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from whisperwriter import models  # noqa: E402
from whisperwriter import updater  # noqa: E402

SENTINEL = 'github_pat_SENTINEL_0123456789abcdef'
Q8 = 'ggml-whisper-turbo-zhtw-r3.2-q8_0.bin'
F16 = 'ggml-whisper-turbo-zhtw-r3.2-f16.bin'
R71_Q8 = 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin'       # #177: the newest round
R71_Q6 = 'ggml-whisper-turbo-zhtw-r7.1-q6_k.bin'       # #272: added to the r7.1 release later
R71_F16 = 'ggml-whisper-turbo-zhtw-r7.1-f16.bin'
R71_TAG = 'models-whisper-turbo-zhtw-r7.1'
R6_Q8 = 'ggml-whisper-turbo-zhtw-r6-q8_0.bin'           # #152: the round before it, still listed
R6_F16 = 'ggml-whisper-turbo-zhtw-r6-f16.bin'
R6_TAG = 'models-whisper-turbo-zhtw-r6'
R4_Q8 = 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'           # #78: the round before it, still listed
R4_F16 = 'ggml-whisper-turbo-zhtw-r4-f16.bin'
R4_TAG = 'models-whisper-turbo-zhtw-r4'
# what the published release models-whisper-turbo-zhtw-r6 lists for the two ggml files
# (`gh release view models-whisper-turbo-zhtw-r6 --json assets`, 2026-12-17): size, sha256
R6_RELEASE = {
    R6_Q8: (874188075, '6594ae9ee3027fdace89d65f9f4aac3ba4072d8583c685c5f85ece59d744c368'),
    R6_F16: (1624555275, '57860c82ac41aa2d260a30bfb309b9cb7d18f8ef08784172036177a165709445'),
}
# the same for models-whisper-turbo-zhtw-r7.1 (`gh release view models-whisper-turbo-zhtw-r7.1
# --json assets`, 2026-12-21)
R71_RELEASE = {
    R71_Q8: (874188075, 'c4bbc345b1ee1ddbcd8e6697e43ce4afed3f59dc7c87c77e0b4029b98e71a46f'),
    R71_Q6: (680343215, '927a6dea630bba5104ab953070817fe02f3289afa02314b2d7b21295ad2ec2fc'),
    R71_F16: (1624555275, 'bb0ff89cf84b9e4e22db56c2cb870f48843e696ab2662380895781cefa27b39c'),
}
# #293: r8.1, offered beside r7.1. The files as they were made (size, sha256); not published yet, so
# the card is held against them and no release
R81_TAG = 'models-whisper-turbo-zhtw-r8.1'
R81_FILES = {
    'ggml-whisper-turbo-zhtw-r8.1-q8_0.bin':
        (874188075, 'cf1f8340a82cfce6a8c6fa5476ea89f7dc32cadde6e2c52ce22bd1aea2ac4049'),
    'ggml-whisper-turbo-zhtw-r8.1-q6_k.bin':
        (680343215, '9fc0b1899ef3493bc013baa1d8875cf27cca3dfc884ed50711e7ab9b98baf591'),
    'ggml-whisper-turbo-zhtw-r8.1-f16.bin':
        (1624555275, 'ccf69e2992db28869ab64796bcd98c02413e710c9afc38cdf7c6fe04a707ebf1'),
}
R32_TAG = 'models-whisper-turbo-zhtw-r3.2'
ASSET ={a.key: a for a in models.MODEL_ASSETS}          # 'q8_0' / 'f16' are the r3.2 rows
# #42: the names the same model had up to 0.2.0 (release models-r32), recognised for ever
OLD_Q8 = 'ggml-breeze-turbo-r32-q8_0.bin'
OLD_F16 = 'ggml-breeze-turbo-r32-f16.bin'
OLD_BUNDLED = 'ggml-breeze-turbo-r32.bin'


def touch(path, data=b'm', mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class Layout:
    """A frozen install dir, a LOCALAPPDATA and the environ pointing at them."""

    def __init__(self, testcase):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.install = os.path.join(self.root, 'Programs', 'WhisperWriter-zhTW')
        self.local = os.path.join(self.root, 'Local')
        self.appdata = os.path.join(self.root, 'Roaming')
        self.environ = {'LOCALAPPDATA': self.local, 'APPDATA': self.appdata}
        self.executable = os.path.join(self.install, 'WhisperWriter.exe')
        self.bundled = os.path.join(self.install, 'models', models.BUNDLED_FILE)
        self.dir = os.path.join(self.local, 'WhisperNib', 'models')         # a fresh computer (#44)
        self.legacy_dir = os.path.join(self.local, 'WhisperWriter', 'models')  # an upgraded one

    def resolve(self, configured=models.BUNDLED_RELATIVE):
        return models.resolve_model(configured, environ=self.environ, frozen=True,
                                    executable=self.executable)


class SharedConstant(unittest.TestCase):
    """The models release name and asset list: one constant, shared by CI and the app."""

    def test_the_release_and_the_asset_list(self):
        self.assertEqual(models.MODELS_TAG, R71_TAG)          # the newest round: what the MSI bundles
        self.assertEqual(models.BUNDLED_FILE, 'ggml-whisper-turbo-zhtw.bin')
        self.assertEqual(models.BUNDLED_RELATIVE, 'models/ggml-whisper-turbo-zhtw.bin')
        self.assertEqual([a.key for a in models.MODEL_ASSETS],
                         ['r7.1-q8_0', 'r7.1-q6_k', 'r7.1-f16', 'r8.1-q8_0', 'r8.1-q6_k', 'r8.1-f16',
                          'r6-q8_0', 'r6-f16', 'r4-q8_0', 'r4-f16', 'q8_0', 'f16'])
        self.assertEqual([a.file for a in models.MODEL_ASSETS],
                         [R71_Q8, R71_Q6, R71_F16, *R81_FILES, R6_Q8, R6_F16, R4_Q8, R4_F16, Q8, F16])
        self.assertEqual([a.key for a in models.MODEL_ASSETS if a.recommended], ['r7.1-q8_0'])
        self.assertEqual(models.VAD_FILE, 'ggml-silero-v6.0.0.bin')       # #306
        self.assertNotIn(models.VAD_FILE, models.EARLIER_VAD_FILES)
        for name in (models.VAD_FILE, *models.EARLIER_VAD_FILES):
            self.assertFalse(models.is_model_name(name))                  # never a speech model
        self.assertEqual(models.SUMS_FILE, 'SHA256SUMS.txt')

    def test_ci_takes_its_file_names_from_it(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        import ci
        # the full MSI bundles the NEWEST round: its files by variant
        self.assertEqual(ci.MODEL_NAME, {'q8_0': R71_Q8, 'q6_k': R71_Q6, 'f16': R71_F16})
        self.assertEqual(ci.VAD_NAME, models.VAD_FILE)
        self.assertEqual(ci.INSTALLED_MODEL_NAME, models.BUNDLED_FILE)

    def test_every_package_carries_the_same_vad_file(self):
        # #306: one pin (packaging/linux/pins.env) for the AppImage and the Windows packages, the
        # file that the AppImage check asks for, and the one that the tool makes again
        for folder in (('packaging', 'windows'), ('packaging', 'linux'), ('tools',)):
            sys.path.insert(0, os.path.join(REPO, *folder))
        import check_bundle
        import ci
        import make_vad_model
        tag, digest = ci.VAD_PIN
        self.assertTrue(tag.startswith('models-'), tag)
        self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertIn('models/' + models.VAD_FILE, check_bundle.REQUIRED)
        made = {f'ggml-silero-v{version}.bin': result
                for version, _original, result in make_vad_model.VERSIONS.values()}
        self.assertEqual(made[models.VAD_FILE], digest)
        # control: the file of before, as the legacy release records it
        self.assertEqual(made[models.EARLIER_VAD_FILES[0]],
                         ci.LEGACY_RELEASE[models.EARLIER_VAD_FILES[0]][1])

    def test_the_default_config_points_at_the_bundled_name(self):
        sys.path.insert(0, os.path.join(REPO, 'tools'))
        import make_windows_default_config as mk
        self.assertEqual(mk.MODEL_FILE, models.BUNDLED_RELATIVE)
        self.assertEqual(mk.VAD_MODEL_FILE, 'models/' + models.VAD_FILE)


class ModelsDirectory(unittest.TestCase):
    def test_windows_it_is_per_user_local_and_outside_the_install_dir(self):
        d = models.models_dir({'LOCALAPPDATA': 'C:\\Users\\u\\AppData\\Local', 'APPDATA': 'C:\\r'})
        self.assertEqual(d, os.path.join('C:\\Users\\u\\AppData\\Local', 'WhisperNib', 'models'))

    def test_elsewhere_it_is_under_the_apps_data_dir(self):
        from whisperwriter import app_paths
        env = {'APPDATA': '/home/u/.cfg'}
        self.assertEqual(models.models_dir(env), os.path.join(app_paths.user_data_dir(env), 'models'))
        self.assertEqual(os.path.dirname(models.models_dir({'APPDATA': '/x'})),
                         os.path.join('/x', 'WhisperNib'))

    def test_it_is_never_inside_the_install_dir(self):
        lay = Layout(self)
        self.assertFalse(models.models_dir(lay.environ).startswith(lay.install))


class Resolution(unittest.TestCase):
    """configured path -> models directory -> the model bundled by the full MSI."""

    def setUp(self):
        self.lay = Layout(self)

    def test_nothing_anywhere_is_no_model_not_an_error(self):
        choice = self.lay.resolve()
        self.assertIsNone(choice.path)
        self.assertIsNone(choice.source)
        self.assertEqual(self.lay.resolve('').source, None)
        self.assertEqual(self.lay.resolve(None).source, None)

    def test_the_bundled_model_alone(self):
        touch(self.lay.bundled)
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (self.lay.bundled, 'bundled'))

    def test_the_models_directory_beats_the_bundled_model(self):
        touch(self.lay.bundled)
        downloaded = touch(os.path.join(self.lay.dir, F16))
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (downloaded, 'models_dir'))

    def test_a_configured_path_beats_both(self):
        touch(self.lay.bundled)
        touch(os.path.join(self.lay.dir, Q8))
        mine = touch(os.path.join(self.lay.root, 'mine', 'ggml-mine.bin'))
        choice = self.lay.resolve(mine)
        self.assertEqual((choice.path, choice.source), (mine, 'configured'))

    def test_a_relative_configured_path_is_relative_to_the_install_dir(self):
        mine = touch(os.path.join(self.lay.install, 'extra', 'ggml-x.bin'))
        choice = self.lay.resolve('extra/ggml-x.bin')
        self.assertEqual((choice.path, choice.source), (os.path.normpath(mine), 'configured'))

    def test_the_default_config_path_is_not_a_configured_path(self):
        # the shipped default names the bundled file; it must not pin the choice to it
        touch(self.lay.bundled)
        downloaded = touch(os.path.join(self.lay.dir, Q8))
        self.assertEqual(self.lay.resolve(models.BUNDLED_RELATIVE).path, downloaded)
        self.assertEqual(self.lay.resolve(self.lay.bundled).path, downloaded)

    def test_a_configured_path_that_does_not_exist_falls_through(self):
        downloaded = touch(os.path.join(self.lay.dir, Q8))
        choice = self.lay.resolve(os.path.join(self.lay.root, 'gone', 'ggml-x.bin'))
        self.assertEqual((choice.path, choice.source), (downloaded, 'models_dir'))

    def test_a_configured_path_that_does_not_exist_and_nothing_else_is_no_model(self):
        self.assertIsNone(self.lay.resolve(os.path.join(self.lay.root, 'gone', 'x.bin')).path)

    def test_among_our_rounds_the_newest_round_wins_not_the_newest_file(self):
        # #158: a full MSI installed by hand leaves r6 with the build's file time; an r4
        # downloaded afterwards is the newer FILE but must not win
        r6 = touch(os.path.join(self.lay.dir, R6_Q8), mtime=1_000_000)
        touch(os.path.join(self.lay.dir, R4_Q8), mtime=2_000_000)
        touch(os.path.join(self.lay.dir, Q8), mtime=3_000_000)
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (r6, 'models_dir'))
        # within one round the newest file still decides
        r6_f16 = touch(os.path.join(self.lay.dir, R6_F16), mtime=4_000_000)
        self.assertEqual(self.lay.resolve().path, r6_f16)

    def test_a_chosen_file_keeps_winning_over_a_newer_round(self):
        touch(os.path.join(self.lay.dir, R6_Q8), mtime=1_000_000)
        r4 = touch(os.path.join(self.lay.dir, R4_Q8), mtime=2_000_000)
        choice = self.lay.resolve(r4)
        self.assertEqual((choice.path, choice.source), (r4, 'configured'))

    def test_another_model_that_is_the_newest_file_still_wins(self):
        touch(os.path.join(self.lay.dir, R6_Q8), mtime=1_000_000)
        mine = touch(os.path.join(self.lay.dir, 'ggml-large-v3.bin'), mtime=2_000_000)
        self.assertEqual(self.lay.resolve().path, mine)

    def test_the_newest_file_of_the_models_directory_wins(self):
        touch(os.path.join(self.lay.dir, Q8), mtime=1_000_000)
        newer = touch(os.path.join(self.lay.dir, F16), mtime=2_000_000)
        self.assertEqual(self.lay.resolve().path, newer)
        touch(os.path.join(self.lay.dir, Q8), mtime=3_000_000)
        self.assertEqual(self.lay.resolve().path, os.path.join(self.lay.dir, Q8))

    def test_what_is_not_a_model_is_ignored(self):
        touch(os.path.join(self.lay.dir, models.VAD_FILE))             # the VAD is not a model
        touch(os.path.join(self.lay.dir, Q8 + '.part'))                # a partial download
        touch(os.path.join(self.lay.dir, 'ci-marker.txt'))
        touch(os.path.join(self.lay.dir, 'ggml-empty.bin'), b'')       # a zero-byte file
        self.assertIsNone(self.lay.resolve().path)

    def test_a_directory_with_the_model_name_is_not_a_model(self):
        os.makedirs(os.path.join(self.lay.dir, Q8))
        self.assertIsNone(self.lay.resolve().path)


class NoModelState(unittest.TestCase):
    """model_missing(): the local whisper.cpp engine has no model; API mode is unaffected."""

    def setUp(self):
        self.lay = Layout(self)

    def options(self, use_api=False, backend='whispercpp', path=models.BUNDLED_RELATIVE):
        return {'use_api': use_api, 'local': {'backend': backend},
                'whispercpp': {'model_path': path}}

    def missing(self, options):
        return models.model_missing(options, environ=self.lay.environ, frozen=True,
                                    executable=self.lay.executable)

    def test_local_whispercpp_without_a_model_is_missing(self):
        self.assertTrue(self.missing(self.options()))

    def test_api_mode_never_needs_a_model(self):
        self.assertFalse(self.missing(self.options(use_api=True)))

    def test_other_backends_are_not_this_modules_business(self):
        self.assertFalse(self.missing(self.options(backend='ctranslate2')))

    def test_a_model_anywhere_ends_it(self):
        touch(os.path.join(self.lay.dir, Q8))
        self.assertFalse(self.missing(self.options()))

    def test_an_empty_section_is_missing(self):
        self.assertTrue(self.missing({'local': {'backend': 'whispercpp'}}))


class DefaultPathProblem(unittest.TestCase):
    """#158: the model path field with the shipped default and no bundled model says 「找不到這
    個檔案」 only when no model is in use at all."""

    def setUp(self):
        from unittest import mock
        from whisperwriter import app_paths
        self.app_paths = app_paths
        self.lay = Layout(self)
        for patcher in (mock.patch.object(sys, 'frozen', True, create=True),
                        mock.patch.object(sys, 'executable', self.lay.executable),
                        mock.patch.dict(os.environ, self.lay.environ)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_downloaded_model_in_use_is_no_problem(self):
        touch(os.path.join(self.lay.dir, R6_Q8))
        self.assertIsNone(self.app_paths.file_problem(models.BUNDLED_RELATIVE))
        self.assertIsNone(self.app_paths.file_problem(models.LEGACY_BUNDLED_RELATIVES[0]))

    def test_with_no_model_at_all_the_default_is_not_found(self):
        self.assertIsNotNone(self.app_paths.file_problem(models.BUNDLED_RELATIVE))

    def test_another_missing_file_is_still_not_found(self):
        touch(os.path.join(self.lay.dir, R6_Q8))
        self.assertIsNotNone(self.app_paths.file_problem(
            os.path.join(self.lay.root, 'gone', R4_Q8)))


class Listing(unittest.TestCase):
    """The models release as the GitHub API lists it."""

    @staticmethod
    def asset(aid, name, size, state='uploaded'):
        return {'id': aid, 'name': name, 'size': size, 'state': state}

    def release(self, *assets, tag=None):
        return {'tag_name': tag or models.MODELS_TAG, 'assets': list(assets)}

    def full(self):
        return self.release(self.asset(1, Q8, 833_000_000), self.asset(2, F16, 1_549_000_000),
                            self.asset(3, models.VAD_FILE, 885_000), self.asset(4, 'SHA256SUMS.txt', 300))

    def test_the_models_in_the_constants_order_with_size_and_description(self):
        listing = models.list_models(self.full())
        self.assertEqual([m.file for m in listing.models], [Q8, F16])
        self.assertEqual([m.size for m in listing.models], [833_000_000, 1_549_000_000])
        # the release of r3.2, an OLDER round: nothing in it is recommended any more (#78)
        self.assertEqual([m.recommended for m in listing.models], [False, False])
        self.assertEqual(listing.sums['id'], 4)
        self.assertTrue(all(m.description for m in listing.models))
        self.assertIn('舊', listing.models[0].description)         # marked as an older round
        self.assertIn('r7.1', listing.models[0].description)       # and says which one is newer

    def test_the_newest_round_lists_q8_0_recommended_and_f16_more_accurate(self):
        rel = self.release(self.asset(1, R71_Q8, 833_000_000), self.asset(2, R71_F16, 1_549_000_000),
                           self.asset(4, 'SHA256SUMS.txt', 300), tag=R71_TAG)
        listing = models.list_models(rel)
        self.assertEqual([m.file for m in listing.models], [R71_Q8, R71_F16])
        self.assertEqual([m.key for m in listing.models], ['r7.1-q8_0', 'r7.1-f16'])
        self.assertEqual([m.recommended for m in listing.models], [True, False])
        self.assertIn('建議', listing.models[0].description)       # q8_0 is the recommended one
        self.assertIn('準確', listing.models[1].description)       # f16 is more accurate
        self.assertNotIn('舊', listing.models[0].description)

    def test_each_model_carries_the_sums_of_its_own_release(self):
        rel = self.release(self.asset(1, R71_Q8, 5), self.asset(9, 'SHA256SUMS.txt', 3), tag=R71_TAG)
        self.assertEqual([m.sums['id'] for m in models.list_models(rel).models], [9])

    def test_q6_k_is_listed_between_q8_0_and_f16_and_says_whom_it_is_for(self):
        # #272
        rel = self.release(self.asset(1, R71_Q8, 874), self.asset(2, R71_F16, 1624),
                           self.asset(3, R71_Q6, 680), self.asset(4, 'SHA256SUMS.txt', 300),
                           tag=R71_TAG)
        listing = models.list_models(rel)
        self.assertEqual([m.key for m in listing.models], ['r7.1-q8_0', 'r7.1-q6_k', 'r7.1-f16'])
        q6 = listing.models[1]
        self.assertFalse(q6.recommended)
        self.assertIn('沒有獨立顯示卡', q6.description)
        self.assertEqual(models.short_name(q6.spec), 'r7.1 q6_k')
        self.assertEqual(models.catalogue_key('/m/' + R71_Q6), 'r7.1-q6_k')

    def test_q6_k_is_recommended_only_where_there_is_no_discrete_card(self):
        # #272
        self.addCleanup(models.note_server_device, False)
        cpu, gpu = {'whispercpp': {'device': 'cpu'}}, {'whispercpp': {'device': 'gpu'}}
        for options in (None, {}, gpu):
            self.assertEqual(models.recommended_asset(options).key, 'r7.1-q8_0', options)
        self.assertEqual(models.recommended_asset(cpu).key, 'r7.1-q6_k')
        models.note_server_device(True)
        self.assertEqual(models.recommended_asset(gpu).key, 'r7.1-q6_k')
        models.note_server_device(False)
        # a release that does not carry it: q8_0 stays
        rel = self.release(self.asset(1, R71_Q8, 874), self.asset(4, 'SHA256SUMS.txt', 300),
                           tag=R71_TAG)
        self.assertEqual(models.recommended_asset(cpu, models.list_models(rel)).key, 'r7.1-q8_0')

    def test_the_word_recommended_follows_the_device(self):
        rel = self.release(self.asset(1, R71_Q8, 874), self.asset(3, R71_Q6, 680),
                           self.asset(4, 'SHA256SUMS.txt', 300), tag=R71_TAG)
        q8, q6 = models.list_models(rel).models
        cpu = {'whispercpp': {'device': 'cpu'}}
        self.assertEqual(['建議' in m.describe() for m in (q8, q6)], [True, False])
        self.assertEqual(['建議' in m.describe(cpu) for m in (q8, q6)], [False, True])
        # what the program knows, no claim about the hardware: a card may be set aside
        said = q6.describe(cpu)
        self.assertIn('處理器或內建顯示晶片轉寫', said)
        self.assertNotIn('沒有', said)

    def test_a_release_without_q6_k_still_lists_the_others(self):
        # #272: r7.1 before the file is uploaded
        rel = self.release(self.asset(1, R71_Q8, 874), self.asset(2, R71_F16, 1624),
                           self.asset(4, 'SHA256SUMS.txt', 300), tag=R71_TAG)
        listing = models.list_models(rel, models.assets_of('r7.1'))
        self.assertEqual([m.key for m in listing.models], ['r7.1-q8_0', 'r7.1-f16'])

    def test_the_vad_and_the_sums_are_not_offered_as_models(self):
        names = [m.file for m in models.list_models(self.full()).models]
        self.assertNotIn(models.VAD_FILE, names)
        self.assertNotIn('SHA256SUMS.txt', names)

    def test_an_asset_that_is_not_in_the_constant_is_not_offered(self):
        rel = self.release(self.asset(1, Q8, 5), self.asset(2, 'ggml-surprise.bin', 9),
                           self.asset(4, 'SHA256SUMS.txt', 3))
        self.assertEqual([m.file for m in models.list_models(rel).models], [Q8])

    def test_an_asset_still_uploading_is_not_offered(self):
        rel = self.release(self.asset(1, Q8, 5, state='starter'), self.asset(2, F16, 7),
                           self.asset(4, 'SHA256SUMS.txt', 3))
        self.assertEqual([m.file for m in models.list_models(rel).models], [F16])

    def test_without_the_sums_nothing_can_be_verified_so_nothing_is_offered(self):
        with self.assertRaises(updater.UpdateError) as cm:
            models.list_models(self.release(self.asset(1, Q8, 5)))
        self.assertIn('SHA256SUMS.txt', str(cm.exception))

    def test_a_release_with_no_model_is_an_error(self):
        with self.assertRaises(updater.UpdateError):
            models.list_models(self.release(self.asset(4, 'SHA256SUMS.txt', 3)))

    def test_the_wrong_shape_is_an_error(self):
        for bad in (None, [], 'x', {'assets': 'x'}):
            with self.subTest(bad=bad), self.assertRaises(updater.UpdateError):
                models.list_models(bad)

    def test_installed_is_what_the_models_directory_holds(self):
        lay = Layout(self)
        touch(os.path.join(lay.dir, F16))
        listing = models.list_models(self.full())
        self.assertEqual([models.is_installed(m, lay.environ) for m in listing.models], [False, True])


# --- a local stand-in for api.github.com's models release ------------------------------------

class FakeModelsRelease:
    """/repos/<repo>/releases/tags/models-r32 and /releases/assets/<id> (302 to another host,
    like GitHub's object storage). Records the Authorization header each request carried."""

    HOLD_LIMIT_S = 20.0

    def __init__(self, model_bytes=b'Q' * 5000, sums_ok=True, tag_status=200):
        self.model = model_bytes
        self.hold = None            # an Event: the model's bytes stop after `hold_after` until set (#185)
        self.hold_after = updater.CHUNK
        self.hold_expired = False   # nobody set `hold` within HOLD_LIMIT_S (#259)
        self.tag_status = tag_status
        self.seen = []
        # #233: every answer carries an ETag (a hash of the body), and a request whose
        # If-None-Match names it gets a 304; `conditional` is (path, If-None-Match) per request
        self.conditional = []
        self.not_modified = 0
        self.served = 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.seen.append((self.path, self.headers.get('Authorization')))
                outer.conditional.append((self.path, self.headers.get('If-None-Match')))
                outer.route(self)

        self.api = http.server.HTTPServer(('127.0.0.1', 0), H)
        self.storage = http.server.HTTPServer(('127.0.0.1', 0), H)
        for s in (self.api, self.storage):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.api.server_address[1]}'
        digest = hashlib.sha256(self.model).hexdigest() if sums_ok else '0' * 64
        self.sums = (f'{digest}  {Q8}\n{"1" * 64}  {F16}\n').encode()
        # it serves ONE round's release (r3.2's: Q8 / F16); the newest round's tag is a 404, as
        # when that round is not published, which fetch_listing must tolerate (#78)
        self.release = {'tag_name': R32_TAG, 'assets': [
            {'id': 1, 'name': Q8, 'size': len(self.model), 'state': 'uploaded'},
            {'id': 2, 'name': F16, 'size': 10 ** 9, 'state': 'uploaded'},
            {'id': 3, 'name': models.VAD_FILE, 'size': 5, 'state': 'uploaded'},
            {'id': 4, 'name': 'SHA256SUMS.txt', 'size': len(self.sums), 'state': 'uploaded'}]}

    def close(self):
        for s in (self.api, self.storage):
            s.shutdown()
            s.server_close()
        if self.hold_expired:
            self.hold_expired = False       # said once, however often it is closed
            raise AssertionError(f'the held download waited {self.HOLD_LIMIT_S:g} s for the test to '
                                 'let it go on, and was cut off: the test\'s own thread was held up '
                                 'that long, or never opened the gate')

    def route(self, h):
        prefix = f'/repos/{updater.SOURCES[0].repo}/releases/'
        if h.path.startswith(prefix + 'tags/'):
            if self.tag_status != 200:
                h.send_response(self.tag_status)
                h.end_headers()
            elif h.path == prefix + f'tags/{self.release["tag_name"]}':
                self._send_tagged(h, json.dumps(self.release).encode())
            else:
                h.send_response(404)
                h.end_headers()
        elif h.path.startswith(prefix + 'assets/'):
            aid = h.path.rsplit('/', 1)[1]
            h.send_response(302)
            h.send_header('Location', f'http://localhost:{self.storage.server_address[1]}/blob/{aid}')
            h.end_headers()
        elif h.path == '/blob/1':
            self.served += 1
            if self.hold is None:
                self._send(h, self.model)
            else:
                self._send_held(h)
        elif h.path == '/blob/4':
            self._send_tagged(h, self.sums)
        else:
            h.send_response(404)
            h.end_headers()

    def _send_tagged(self, h, body):
        """`body` with its ETag, or a 304 when the request already names it (#233)."""
        etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'
        if h.headers.get('If-None-Match') == etag:
            self.not_modified += 1
            h.send_response(304)
            h.send_header('ETag', etag)
            h.end_headers()
            return
        h.send_response(200)
        h.send_header('Content-Length', str(len(body)))
        h.send_header('ETag', etag)
        h.end_headers()
        h.wfile.write(body)

    def _send_held(self, h):
        """The model's bytes up to `hold_after`, then nothing until `hold` is set: a download
        that CANNOT end before the test lets it (#185). Over localhost a few hundred KB arrive
        in milliseconds, so "big enough that it is still running" was a race between the worker
        and the test's next line. The limit is a fault's way out, not a delay anyone waits: the
        gate never opens by itself (#259: it did after 20 s, so a test whose own thread was held
        up that long saw the download END and nothing said why)."""
        h.send_response(200)
        h.send_header('Content-Length', str(len(self.model)))
        h.end_headers()
        try:
            h.wfile.write(self.model[:self.hold_after])
            h.wfile.flush()
            if self.hold.wait(self.HOLD_LIMIT_S):
                h.wfile.write(self.model[self.hold_after:])
            else:
                self.hold_expired = True    # the rest is not sent; close() fails the test
        except (BrokenPipeError, ConnectionResetError):
            pass                    # the client cancelled and hung up: that is the point

    @staticmethod
    def _send(h, body):
        h.send_response(200)
        h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        h.wfile.write(body)


def plenty(_):
    return SimpleNamespace(free=10 ** 12)


class Download(unittest.TestCase):
    def setUp(self):
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        self.lay = Layout(self)
        self.logged = []
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=self.logged.append,
                                      api_base=self.gh.base)
        # #274: a broken connection is taken up again (tests/test_resume_download.py), without a wait
        patcher = mock.patch('whisperwriter.resumable._wait')
        patcher.start()
        self.addCleanup(patcher.stop)

    def listing(self):
        return models.fetch_listing(self.client)

    def q8(self):
        return self.listing().models[0]

    def run_download(self, remote=None, **kw):
        kw.setdefault('disk_usage', plenty)
        return models.download_model(self.client, self.listing(), remote or self.q8(),
                                     self.lay.dir, **kw)

    def models_dir_files(self):
        return sorted(os.listdir(self.lay.dir)) if os.path.isdir(self.lay.dir) else []

    def test_a_held_download_that_nobody_lets_go_on_fails_and_says_why(self):
        # #259: the gate used to open by itself after its limit, and the download then ended well
        gh = FakeModelsRelease(model_bytes=b'Q' * 5000)
        self.addCleanup(gh.close)
        gh.hold, gh.hold_after, gh.HOLD_LIMIT_S = threading.Event(), 100, 0.05
        client = updater.Updater(SENTINEL, '0.2.0', 'app', log=self.logged.append, api_base=gh.base)
        listing = models.fetch_listing(client)
        with self.assertRaises(Exception):
            models.download_model(client, listing, listing.models[0], self.lay.dir, disk_usage=plenty)
        self.assertNotIn(Q8, self.models_dir_files(), 'the rest was not sent')
        with self.assertRaisesRegex(AssertionError, 'held download waited 0.05 s'):
            gh.close()

    def test_the_listing_comes_from_the_models_release_without_a_token(self):
        listing = self.listing()
        self.assertEqual([m.file for m in listing.models], [Q8, F16])
        paths = [p for p, _ in self.gh.seen]
        prefix = f'/repos/{updater.SOURCES[0].repo}/releases/tags/'
        self.assertEqual(paths[:5], [prefix + R71_TAG, prefix + R81_TAG, prefix + R6_TAG, prefix + R4_TAG,
                                     prefix + R32_TAG], 'every round, the recommended one first')
        self.assertTrue(all(auth is None for _, auth in self.gh.seen[:5]),
                        'the shipped source is tokenless (#44), so no Authorization header')

    def test_success_verifies_the_sha256_then_renames_atomically(self):
        seen_part = []
        progress = []

        def on_progress(done, total):
            progress.append((done, total))
            seen_part.append(sorted(os.listdir(self.lay.dir)))

        final = self.run_download(progress=on_progress)
        self.assertEqual(final, os.path.join(self.lay.dir, Q8))
        with open(final, 'rb') as f:
            self.assertEqual(f.read(), self.gh.model)
        self.assertEqual(self.models_dir_files(), [Q8], 'no partial file is left')
        self.assertTrue(seen_part and all(name.startswith(Q8 + '.part')      # with note and lock
                                          for files in seen_part for name in files),
                        'while it downloads the bytes sit in a temp file, not under the model name')
        self.assertEqual(progress[-1], (len(self.gh.model), len(self.gh.model)))

    def test_an_old_name_asset_downloads_verified_under_the_new_name(self):
        # #42: a release listing the model under its old name (the legacy release models-r32)
        self.gh.release['assets'][0]['name'] = OLD_Q8
        self.gh.release['assets'][1]['name'] = OLD_F16
        self.gh.sums = self.gh.sums.replace(Q8.encode(), OLD_Q8.encode()).replace(
            F16.encode(), OLD_F16.encode())
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        final = self.run_download()
        self.assertEqual(final, os.path.join(self.lay.dir, Q8))
        self.assertEqual(self.models_dir_files(), [Q8])

    def test_the_download_is_what_the_resolution_then_picks(self):
        final = self.run_download()
        self.assertEqual(self.lay.resolve().path, final)

    def test_a_redownload_replaces_the_old_file_atomically(self):
        touch(os.path.join(self.lay.dir, Q8), b'old')
        self.run_download()
        with open(os.path.join(self.lay.dir, Q8), 'rb') as f:
            self.assertEqual(f.read(), self.gh.model)

    def test_a_sha256_mismatch_leaves_no_file_at_all(self):
        self.gh.close()
        self.gh = FakeModelsRelease(sums_ok=False)
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=self.logged.append,
                                      api_base=self.gh.base)
        touch(os.path.join(self.lay.dir, F16), b'keep')       # another model stays untouched
        with self.assertRaises(updater.UpdateError) as cm:
            self.run_download()
        self.assertIn('SHA-256', str(cm.exception))
        self.assertEqual(self.models_dir_files(), [F16])

    def test_a_cancel_before_the_first_byte_leaves_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(updater.Cancelled):
            self.run_download(cancel=cancel)
        self.assertEqual(self.models_dir_files(), [])

    def test_a_cancel_mid_download_leaves_nothing(self):
        self.gh.model = b'Q' * (3 * updater.CHUNK)
        self.gh.release['assets'][0]['size'] = len(self.gh.model)
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        cancel = threading.Event()
        with self.assertRaises(updater.Cancelled):
            self.run_download(cancel=cancel, progress=lambda d, t: cancel.set())
        self.assertEqual(self.models_dir_files(), [])

    def test_a_cancel_keeps_a_model_that_was_already_there(self):
        touch(os.path.join(self.lay.dir, Q8), b'old')
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(updater.Cancelled):
            self.run_download(cancel=cancel)
        with open(os.path.join(self.lay.dir, Q8), 'rb') as f:
            self.assertEqual(f.read(), b'old')

    def test_a_network_error_leaves_nothing_and_does_not_name_the_token(self):
        remote = self.q8()
        self.gh.close()                      # the server is gone: connection refused
        with self.assertRaises(updater.UpdateError) as cm:
            models.download_model(self.client, self.listing_from(remote), remote, self.lay.dir,
                                  disk_usage=plenty)
        self.assertNotIn(SENTINEL, str(cm.exception))
        self.assertEqual(self.models_dir_files(), [])

    def listing_from(self, remote):
        return models.Listing([remote], {'id': 4, 'name': 'SHA256SUMS.txt', 'size': 1})

    def test_a_host_that_always_breaks_and_knows_no_ranges_leaves_nothing(self):
        class Broken:
            status = 200
            headers = {'Content-Length': '100'}

            def __init__(self):
                self.n = 0

            def read(self, _n):
                self.n += 1
                if self.n == 1:
                    return b'x' * 10
                raise ConnectionResetError('reset')

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_open = self.client.open_asset
        self.client.open_asset = lambda asset, extra=None: (
            Broken() if asset['name'] == Q8 else real_open(asset))
        remote = models.RemoteModel(ASSET['q8_0'], {'id': 1, 'name': Q8, 'size': 100}, 100)
        with self.assertRaises(updater.UpdateError) as cm:
            models.download_model(self.client, self.listing(), remote, self.lay.dir, disk_usage=plenty)
        self.assertIn('reset', str(cm.exception))
        self.assertEqual(self.models_dir_files(), [])

    def test_a_short_download_is_refused(self):
        remote = models.RemoteModel(ASSET['q8_0'],
                                    {'id': 1, 'name': Q8, 'size': len(self.gh.model) + 7},
                                    len(self.gh.model) + 7)
        with self.assertRaises(updater.UpdateError):
            models.download_model(self.client, self.listing(), remote, self.lay.dir, disk_usage=plenty)
        self.assertEqual(self.models_dir_files(), [])

    def test_not_enough_disk_downloads_nothing(self):
        listing = self.listing()
        before = len(self.gh.seen)
        with self.assertRaises(updater.UpdateError) as cm:
            models.download_model(self.client, listing, listing.models[0], self.lay.dir,
                                  disk_usage=lambda _: SimpleNamespace(free=1000))
        self.assertIn('磁碟空間不足', str(cm.exception))
        self.assertEqual(len(self.gh.seen), before, 'no request after the disk check failed')
        self.assertEqual(self.models_dir_files(), [])

    def test_a_stale_partial_file_from_an_earlier_run_is_removed(self):
        touch(os.path.join(self.lay.dir, F16 + '.part'), b'half')
        self.run_download()
        self.assertEqual(self.models_dir_files(), [Q8])

    def test_the_sums_must_list_the_model(self):
        self.gh.sums = f'{"0" * 64}  something-else.bin\n'.encode()
        with self.assertRaises(updater.UpdateError) as cm:
            self.run_download()
        self.assertIn(Q8, str(cm.exception))
        self.assertEqual(self.models_dir_files(), [])

    def test_http_failure_of_the_listing_is_reported_without_the_token(self):
        self.gh.tag_status = 401
        with self.assertRaises(updater.UpdateError) as cm:
            self.listing()
        self.assertIn('401', str(cm.exception))
        self.assertNotIn(SENTINEL, str(cm.exception))

    def test_the_redirect_target_never_sees_the_token(self):
        self.run_download()
        blobs = [s for s in self.gh.seen if s[0].startswith('/blob/')]
        self.assertEqual(len(blobs), 2)                    # the model and the sums
        self.assertTrue(all(auth is None for _, auth in blobs))

    def test_the_token_is_never_logged_or_printed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            client = updater.Updater(SENTINEL, '0.2.0', 'app', api_base=self.gh.base)   # log=print
            listing = models.fetch_listing(client)
            models.download_model(client, listing, listing.models[0], self.lay.dir, disk_usage=plenty)
            print(repr(client), repr(listing.models[0]), repr(listing))
        text = out.getvalue()
        self.assertIn(Q8, text, 'control: the log was captured')
        self.assertNotIn(SENTINEL, text)


class BundledModelCopy(unittest.TestCase):
    """Before the app-only MSI replaces a full install, the model in use is copied to the models
    directory, so the upgrade never leaves the user without one."""

    def setUp(self):
        self.lay = Layout(self)

    def preserve(self, configured=models.BUNDLED_RELATIVE, disk_usage=plenty):
        return models.preserve_bundled_model(
            configured, environ=self.lay.environ, frozen=True, executable=self.lay.executable,
            disk_usage=disk_usage, log=lambda m: None)

    def bundle(self, data=b'bundled-model', variant='q8_0'):
        touch(self.lay.bundled, data)
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), (variant + '\n').encode())

    def test_the_bundled_model_in_use_is_copied_under_its_catalogue_name(self):
        # the file under the variant-neutral name is the NEWEST round's (#78)
        self.bundle(b'bundled-model', 'q8_0')
        copied = self.preserve()
        self.assertEqual(copied, os.path.join(self.lay.dir, R71_Q8))
        with open(copied, 'rb') as f:
            self.assertEqual(f.read(), b'bundled-model')
        self.assertTrue(os.path.isfile(self.lay.bundled), 'a copy, not a move')
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [R71_Q8], 'no temp file is left')

    def test_an_rc5_install_copies_its_legacy_named_file_as_the_r3_2_model(self):
        # the file under a legacy name is what an rc.5 install left: r3.2, whatever the newest is
        touch(os.path.join(self.lay.install, 'models', OLD_BUNDLED), b'rc5-model')
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        self.assertEqual(self.preserve(), os.path.join(self.lay.dir, Q8))

    def test_the_f16_full_install_keeps_its_f16(self):
        self.bundle(b'f16-model', 'f16')
        self.assertEqual(self.preserve(), os.path.join(self.lay.dir, R71_F16))

    def test_the_f16_copy_has_the_f16_bytes_and_survives_the_app_only_msi(self):
        # the f16 transition (rc.5 item 22): an f16 install updated by the new updater to the
        # app-only MSI. The MSI removes the bundled file; the copy is what is left, and the
        # model in use afterwards, with no q8_0 file invented next to it.
        self.bundle(b'f16-model-bytes', 'f16')
        copied = self.preserve()
        with open(copied, 'rb') as f:
            self.assertEqual(f.read(), b'f16-model-bytes')
        self.assertTrue(os.path.isfile(self.lay.bundled), 'a copy, not a move')
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [R71_F16])
        os.remove(self.lay.bundled)                                  # what the app-only MSI does
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (copied, 'models_dir'))

    def test_with_a_model_already_in_the_models_folder_the_bundled_f16_is_not_in_use(self):
        self.bundle(b'f16-model-bytes', 'f16')
        touch(os.path.join(self.lay.dir, Q8), b'q8')
        # the models folder outranks the bundled model, so the user is not left without one
        # and nothing is copied
        self.assertIsNone(self.preserve())
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [Q8])

    def test_after_the_copy_the_model_in_use_is_the_copy(self):
        self.bundle()
        copied = self.preserve()
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (copied, 'models_dir'))
        os.remove(self.lay.bundled)             # what the app-only MSI does
        self.assertEqual(self.lay.resolve().path, copied)

    def test_nothing_is_copied_when_the_model_in_use_is_not_the_bundled_one(self):
        self.bundle()
        touch(os.path.join(self.lay.dir, F16))
        self.assertIsNone(self.preserve())
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [F16])
        mine = touch(os.path.join(self.lay.root, 'mine', 'ggml-mine.bin'))
        os.remove(os.path.join(self.lay.dir, F16))
        self.assertIsNone(self.preserve(mine))
        self.assertFalse(os.path.exists(self.lay.dir) and os.listdir(self.lay.dir))

    def test_an_app_only_install_has_nothing_to_copy(self):
        self.assertIsNone(self.preserve())

    def test_a_copy_that_is_already_there_is_not_made_again(self):
        self.bundle(b'same')
        first = self.preserve()
        stamp = os.path.getmtime(first)
        os.utime(first, (stamp - 100, stamp - 100))
        self.preserve()
        self.assertAlmostEqual(os.path.getmtime(first), stamp - 100, delta=1)

    def test_not_enough_disk_stops_the_upgrade_with_a_reason(self):
        self.bundle()
        with self.assertRaises(updater.UpdateError) as cm:
            self.preserve(disk_usage=lambda _: SimpleNamespace(free=10))
        self.assertIn('磁碟空間不足', str(cm.exception))
        self.assertFalse(os.path.exists(self.lay.dir) and os.listdir(self.lay.dir))

    def test_a_failed_copy_leaves_no_partial_file(self):
        self.bundle()
        import shutil
        real = shutil.copyfile

        def broken(src, dst, **kw):
            real(src, dst, **kw)
            raise OSError('disk full')

        shutil.copyfile, previous = broken, shutil.copyfile
        try:
            with self.assertRaises(updater.UpdateError):
                self.preserve()
        finally:
            shutil.copyfile = previous
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [])

    def test_an_unknown_variant_is_kept_under_the_neutral_name(self):
        touch(self.lay.bundled, b'x')                 # no variant.txt
        copied = self.preserve()
        self.assertEqual(copied, os.path.join(self.lay.dir, models.BUNDLED_FILE))
        self.assertEqual(self.lay.resolve().path, copied)


class VerifyingLocalFiles(unittest.TestCase):
    """rc.6 item 16, the file side: local candidates, the digest cache and the verdict."""

    def setUp(self):
        self.lay = Layout(self)
        self.remote = models.RemoteModel(ASSET['q8_0'], {'name': Q8}, 5)
        self.f16 = models.RemoteModel(ASSET['f16'], {'name': F16}, 5)

    def candidates(self, remote=None):
        return models.local_candidates(remote or self.remote, self.lay.environ, True,
                                       self.lay.executable)

    def test_the_candidates_are_the_models_dir_file_and_the_bundled_one_of_that_variant(self):
        self.assertEqual(self.candidates(), [])
        touch(os.path.join(self.lay.dir, Q8))
        self.assertEqual(self.candidates(), [os.path.join(self.lay.dir, Q8)])
        touch(self.lay.bundled)
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        # the file under the neutral name is the newest round's, so it is r3.2's candidate no more
        self.assertEqual(self.candidates(), [os.path.join(self.lay.dir, Q8)])
        r71_q8 = models.RemoteModel(ASSET['r7.1-q8_0'], {'name': R71_Q8}, 5)
        r71_f16 = models.RemoteModel(ASSET['r7.1-f16'], {'name': R71_F16}, 5)
        self.assertEqual(self.candidates(r71_q8), [self.lay.bundled])
        self.assertEqual(self.candidates(r71_f16), [])           # the bundled one is q8_0, not f16
        self.assertEqual(self.candidates(self.f16), [])

    def test_an_empty_file_is_not_a_candidate(self):
        touch(os.path.join(self.lay.dir, Q8), b'')
        self.assertEqual(self.candidates(), [])

    def test_a_folder_or_an_impossible_name_is_no_model_file(self):
        os.makedirs(os.path.join(self.lay.dir, Q8))
        touch(os.path.join(self.lay.dir, Q8, 'inside'), b'x')
        self.assertEqual(self.candidates(), [])
        self.assertFalse(models._is_model_file('a\0b'))
        self.assertFalse(models._is_model_file(os.path.join(self.lay.dir, 'gone')))

    def looks(self, act):
        """(what `act` returned, {path: how often the disk was asked about it})."""
        asked, real_stat, real_open = {}, os.stat, open

        def counting(real):
            def call(path, *args, **kwargs):
                asked[str(path)] = asked.get(str(path), 0) + 1
                return real(path, *args, **kwargs)
            return call
        with mock.patch.object(os, 'stat', counting(real_stat)), \
                mock.patch.object(models, 'open', counting(real_open), create=True):
            found = act()
        return found, asked

    def test_the_disk_is_asked_once_about_each_name(self):
        """#337: a virus scanner may look at each question, and the model page asks for every row."""
        variant = touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        path = touch(os.path.join(self.lay.dir, Q8))
        found, asked = self.looks(self.candidates)
        self.assertEqual(found, [path])
        self.assertEqual(asked[path], 1)
        self.assertEqual({name: n for name, n in asked.items() if n > 1}, {})
        self.assertNotIn(variant, asked)        # it says something about a bundled file only
        touch(self.lay.bundled)
        r71_q8 = models.RemoteModel(ASSET['r7.1-q8_0'], {'name': R71_Q8}, 5)
        found, asked = self.looks(lambda: self.candidates(r71_q8))
        self.assertEqual(found, [self.lay.bundled])
        self.assertEqual(asked[variant], 1)

    def test_sha256_file_and_a_cancel_between_blocks(self):
        path = touch(os.path.join(self.lay.root, 'f.bin'), b'abc' * 100)
        self.assertEqual(models.sha256_file(path), hashlib.sha256(b'abc' * 100).hexdigest())
        event = threading.Event()
        event.set()
        self.assertIsNone(models.sha256_file(path, event))

    def test_the_cache_is_keyed_by_path_size_and_modification_time(self):
        calls = []

        def hasher(path, cancel=None):
            calls.append(path)
            return models.sha256_file(path, cancel)
        cache = models.DigestCache(hasher=hasher)
        path = touch(os.path.join(self.lay.root, 'f.bin'), b'abc', mtime=1_000_000)
        first = cache.digest(path)
        self.assertEqual(first, hashlib.sha256(b'abc').hexdigest())
        self.assertEqual(cache.digest(path), first)
        self.assertEqual(len(calls), 1)
        touch(path, b'abd', mtime=1_000_000)                     # same size and time, other bytes
        self.assertEqual(cache.digest(path), first)              # (the key is what it is)
        touch(path, b'abd', mtime=1_000_001)                     # a new time
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abd').hexdigest())
        touch(path, b'abdd', mtime=1_000_001)                    # a new size
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abdd').hexdigest())
        self.assertEqual(len(calls), 3)
        other = touch(os.path.join(self.lay.root, 'g.bin'), b'abc', mtime=1_000_000)
        cache.digest(other)                                      # another path
        self.assertEqual(len(calls), 4)

    def test_a_cancelled_hash_is_not_cached(self):
        cache = models.DigestCache()
        path = touch(os.path.join(self.lay.root, 'f.bin'), b'abc')
        event = threading.Event()
        event.set()
        self.assertIsNone(cache.digest(path, event))
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abc').hexdigest())

    def test_a_vanished_file_has_no_digest(self):
        self.assertIsNone(models.DigestCache().digest(os.path.join(self.lay.root, 'gone.bin')))

    def verdict(self, expected, cache=None):
        return models.check_local(self.remote, expected, cache or models.DigestCache(),
                                  environ=self.lay.environ, frozen=True,
                                  executable=self.lay.executable)

    def test_the_verdicts(self):
        good = hashlib.sha256(b'model').hexdigest()
        self.assertEqual(self.verdict({Q8: good}).state, 'absent')
        path = touch(os.path.join(self.lay.dir, Q8), b'model')
        self.assertEqual(self.verdict({Q8: good}), models.LocalCheck('verified', path))
        self.assertEqual(self.verdict({Q8: '0' * 64}).state, 'mismatch')
        self.assertEqual(self.verdict({F16: good}).state, 'unverified')     # the release lists no such file
        self.assertEqual(self.verdict(None).state, 'unverified')            # no sums at all

    def test_one_verified_candidate_is_enough_and_a_mismatch_needs_all_to_differ(self):
        good = hashlib.sha256(b'model').hexdigest()
        rc5 = os.path.join(self.lay.install, 'models', OLD_BUNDLED)     # r3.2's bundled file
        touch(os.path.join(self.lay.dir, Q8), b'damaged')
        touch(rc5, b'model')
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        verdict = self.verdict({Q8: good})
        self.assertEqual((verdict.state, verdict.path), ('verified', rc5))
        touch(rc5, b'damaged too')
        self.assertEqual(self.verdict({Q8: good}).state, 'mismatch')

    def test_the_expected_digests_come_from_the_releases_sums_file(self):
        sums = f'{"a" * 64}  {Q8}\n{"b" * 64} *{F16}\n'.encode()

        class Client:
            def open_asset(self, asset):
                assert asset == {'name': 'SHA256SUMS.txt'}
                return io.BytesIO(sums)
        listing = models.Listing([self.remote], {'name': 'SHA256SUMS.txt'})
        self.assertEqual(models.fetch_expected(Client(), listing), {Q8: 'a' * 64, F16: 'b' * 64})


class LegacyNames(unittest.TestCase):
    """#42: the model was breeze-turbo r3.2 up to 0.2.0. Its old file names, the old default
    config value and the old release are recognised for ever; a new install only shows the new
    names (docs/model-rename-design.md, the test plan)."""

    def setUp(self):
        self.lay = Layout(self)
        self.q8 = models.RemoteModel(ASSET['q8_0'], {'name': Q8}, 5)
        self.f16 = models.RemoteModel(ASSET['f16'], {'name': F16}, 5)
        self.old_bundled = os.path.join(self.lay.install, 'models', OLD_BUNDLED)

    def candidates(self, remote):
        return models.local_candidates(remote, self.lay.environ, True, self.lay.executable)

    def check(self, remote, expected):
        return models.check_local(remote, expected, models.DigestCache(), environ=self.lay.environ,
                                  frozen=True, executable=self.lay.executable)

    # -- the constants: new names for new installs, the old ones only in LEGACY_* ----------------

    def test_the_legacy_constants_are_the_names_0_2_0_carries(self):
        self.assertEqual(models.LEGACY_MODELS_TAG, 'models-r32')
        self.assertEqual(models.LEGACY_FILES, {'q8_0': (OLD_Q8,), 'f16': (OLD_F16,)})
        self.assertEqual(models.LEGACY_BUNDLED_FILES, (OLD_BUNDLED,))
        self.assertEqual(models.LEGACY_BUNDLED_RELATIVES, ('models/' + OLD_BUNDLED,))
        self.assertEqual(models.asset_names(ASSET['q8_0']), (Q8, OLD_Q8))
        self.assertEqual(models.asset_names(ASSET['f16']), (F16, OLD_F16))
        # a later round never had another name
        self.assertEqual(models.asset_names(ASSET['r7.1-q8_0']), (R71_Q8,))
        self.assertEqual(models.asset_names(ASSET['r7.1-f16']), (R71_F16,))
        self.assertEqual(models.asset_names(ASSET['r6-q8_0']), (R6_Q8,))
        self.assertEqual(models.asset_names(ASSET['r6-f16']), (R6_F16,))
        self.assertEqual(models.asset_names(ASSET['r4-q8_0']), (R4_Q8,))
        self.assertEqual(models.asset_names(ASSET['r4-f16']), (R4_F16,))

    def test_what_a_new_install_sees_carries_only_the_new_name(self):
        shown = [models.MODELS_TAG, models.BUNDLED_FILE, models.BUNDLED_RELATIVE] + [
            a.file for a in models.MODEL_ASSETS]
        self.assertEqual(sum('whisper-turbo-zhtw' in s for s in shown), 15)     # positive: N = all
        self.assertFalse([s for s in shown if 'breeze' in s])
        self.assertNotEqual(models.MODELS_TAG, models.LEGACY_MODELS_TAG)

    # -- resolution: an old-name file loads, an old default config is "not set" -----------------

    def test_an_old_name_file_in_the_models_dir_is_the_model_in_use(self):
        old = touch(os.path.join(self.lay.dir, OLD_Q8))
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (old, 'models_dir'))

    def test_the_old_default_config_value_is_not_a_configured_path(self):
        # 0.2.0's first run wrote model_path: models/ggml-breeze-turbo-r32.bin; it stays in the
        # user's config (no upgrade step) and must not pin the choice
        old_default = models.LEGACY_BUNDLED_RELATIVES[0]
        downloaded = touch(os.path.join(self.lay.dir, OLD_Q8))
        self.assertEqual(self.lay.resolve(old_default).path, downloaded)
        touch(self.old_bundled)                              # an rc.5 install dir holds that file
        self.assertEqual(self.lay.resolve(old_default).path, downloaded)
        self.assertEqual(self.lay.resolve(self.old_bundled).path, downloaded)
        os.remove(downloaded)
        self.assertEqual(self.lay.resolve(old_default).source, 'bundled')

    def test_an_absolute_path_to_an_old_name_file_is_a_configured_path(self):
        mine = touch(os.path.join(self.lay.root, 'elsewhere', OLD_Q8))
        touch(os.path.join(self.lay.dir, Q8))
        choice = self.lay.resolve(mine)
        self.assertEqual((choice.path, choice.source), (mine, 'configured'))

    def test_an_rc5_install_dir_with_the_old_bundled_name_is_the_bundled_model(self):
        touch(self.old_bundled)
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        self.assertEqual(models.bundled_model_path(True, self.lay.executable), self.old_bundled)
        choice = self.lay.resolve()
        self.assertEqual((choice.path, choice.source), (self.old_bundled, 'bundled'))
        self.assertEqual(self.candidates(self.q8), [self.old_bundled])
        self.assertEqual(self.candidates(self.f16), [])

    def test_without_any_bundled_file_the_bundled_path_is_the_new_name(self):
        self.assertEqual(models.bundled_model_path(True, self.lay.executable), self.lay.bundled)
        self.assertEqual(models.bundled_model_paths(True, self.lay.executable),
                         [self.lay.bundled, self.old_bundled])

    # -- the download window: already there, verified, never downloaded again --------------------

    def test_an_old_name_file_is_installed_and_a_candidate(self):
        listing = models.list_models(Listing().full())
        self.assertEqual([models.is_installed(m, self.lay.environ) for m in listing.models],
                         [False, False])
        old = touch(os.path.join(self.lay.dir, OLD_Q8))
        self.assertEqual([models.is_installed(m, self.lay.environ) for m in listing.models],
                         [True, False])
        self.assertEqual(self.candidates(self.q8), [old])
        self.assertEqual(self.candidates(self.f16), [])

    def test_an_old_name_file_verifies_against_the_new_sums(self):
        good = hashlib.sha256(b'model').hexdigest()
        old = touch(os.path.join(self.lay.dir, OLD_Q8), b'model')
        self.assertEqual(self.check(self.q8, {Q8: good}), models.LocalCheck('verified', old))
        self.assertEqual(self.check(self.q8, {Q8: '0' * 64}).state, 'mismatch')

    def test_the_old_release_sums_verify_too(self):
        # a SHA256SUMS.txt listing only the old names (the legacy release) still verifies
        good = hashlib.sha256(b'model').hexdigest()
        new = touch(os.path.join(self.lay.dir, Q8), b'model')
        self.assertEqual(self.check(self.q8, {OLD_Q8: good}), models.LocalCheck('verified', new))

    def test_both_names_present_load_the_newest_and_list_each_model_once(self):
        old = touch(os.path.join(self.lay.dir, OLD_Q8), b'model', mtime=1_000_000)
        new = touch(os.path.join(self.lay.dir, Q8), b'model', mtime=2_000_000)
        self.assertEqual(self.lay.resolve().path, new)
        touch(old, b'model', mtime=3_000_000)
        self.assertEqual(self.lay.resolve().path, old)
        self.assertEqual(self.candidates(self.q8), [new, old])
        listing = models.list_models(Listing().full())
        self.assertEqual([m.file for m in listing.models], [Q8, F16])
        good = hashlib.sha256(b'model').hexdigest()
        self.assertEqual(self.check(self.q8, {Q8: good}), models.LocalCheck('verified', new))

    # -- the old release is still understood ------------------------------------------------------

    def legacy_release(self):
        """The release models-r32 as GitHub lists it (2026-12-07)."""
        return {'tag_name': models.LEGACY_MODELS_TAG, 'assets': [
            {'id': 1, 'name': OLD_F16, 'size': 1624555275, 'state': 'uploaded'},
            {'id': 2, 'name': OLD_Q8, 'size': 874188075, 'state': 'uploaded'},
            {'id': 3, 'name': models.VAD_FILE, 'size': 885098, 'state': 'uploaded'},
            {'id': 4, 'name': 'SHA256SUMS.txt', 'size': 282, 'state': 'uploaded'}]}

    def test_the_old_release_lists_both_models_under_their_new_names(self):
        listing = models.list_models(self.legacy_release())
        self.assertEqual([m.key for m in listing.models], ['q8_0', 'f16'])
        self.assertEqual([m.file for m in listing.models], [Q8, F16])          # saved as
        self.assertEqual([m.asset['name'] for m in listing.models], [OLD_Q8, OLD_F16])  # fetched as
        self.assertEqual([m.size for m in listing.models], [874188075, 1624555275])

    def test_a_release_with_both_names_offers_the_new_asset(self):
        rel = self.legacy_release()
        rel['assets'].append({'id': 5, 'name': Q8, 'size': 874188075, 'state': 'uploaded'})
        q8 = models.list_models(rel).models[0]
        self.assertEqual(q8.asset['name'], Q8)

    # -- the copy before the app-only MSI ---------------------------------------------------------

    def preserve(self):
        return models.preserve_bundled_model(
            models.BUNDLED_RELATIVE, environ=self.lay.environ, frozen=True,
            executable=self.lay.executable, disk_usage=plenty, log=lambda m: None)

    def test_an_rc5_old_name_bundled_model_is_copied_under_the_new_name(self):
        touch(self.old_bundled, b'bundled')
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        copied = self.preserve()
        self.assertEqual(copied, os.path.join(self.lay.dir, Q8))
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [Q8])

    def test_a_same_size_old_name_copy_is_kept_and_not_copied_again(self):
        # The models folder outranks the bundled file, so resolve_model never reports 'bundled'
        # while a model sits there; the rule "a same-size copy under ANY name counts" is checked
        # by pinning the choice to the bundled model (the guard against a second 0.8 GB copy).
        from unittest import mock
        touch(self.old_bundled, b'bundled')          # an rc.5 install: the r3.2 model
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')
        old = touch(os.path.join(self.lay.dir, OLD_Q8), b'bundled')
        with mock.patch.object(models, 'resolve_model',
                               return_value=models.ModelChoice(self.old_bundled, 'bundled')):
            kept = self.preserve()
        self.assertEqual(kept, old)
        self.assertEqual(sorted(os.listdir(self.lay.dir)), [OLD_Q8], 'no second 0.8 GB copy')
        touch(old, b'other size')                    # a different file under the old name
        with mock.patch.object(models, 'resolve_model',
                               return_value=models.ModelChoice(self.old_bundled, 'bundled')):
            copied = self.preserve()
        self.assertEqual(copied, os.path.join(self.lay.dir, Q8))


class ModelDirsAcrossTheRename(unittest.TestCase):
    """#44 A14: `model_dirs()` is the one answer to "where can a model be". With the new folder
    name WhisperNib (step 3; pinned by the patch below) a model in either folder is found;
    downloads and the bundled-model copy write only to the first."""

    def setUp(self):
        from unittest import mock
        self.lay = Layout(self)
        self.old = self.lay.legacy_dir                           # Local\WhisperWriter\models
        self.new = os.path.join(self.lay.local, 'WhisperNib', 'models')
        self.q8 = models.RemoteModel(ASSET['q8_0'], {'name': Q8}, 5)
        from whisperwriter import app_paths
        patch = mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', 'WhisperNib')
        patch.start()
        self.addCleanup(patch.stop)

    def resolve(self):
        return self.lay.resolve(None)

    def test_with_equal_names_there_is_one_folder(self):
        from unittest import mock
        from whisperwriter import app_paths
        with mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', app_paths.LEGACY_APP_DIR_NAME):
            self.assertEqual(models.model_dirs(self.lay.environ), [self.old])
            self.assertEqual(models.models_dir(self.lay.environ), self.old)

    def test_the_order_is_the_one_in_use_then_the_other(self):
        self.assertEqual(models.model_dirs(self.lay.environ), [self.new, self.old], 'a fresh computer')
        touch(os.path.join(self.old, Q8))
        self.assertEqual(models.model_dirs(self.lay.environ), [self.old, self.new], 'an upgrade')
        self.assertEqual(models.models_dir(self.lay.environ), self.old)

    def test_without_localappdata_the_folders_are_under_the_data_dir_candidates(self):
        env = {'APPDATA': self.lay.appdata}
        self.assertEqual(models.model_dirs(env), [os.path.join(self.lay.appdata, 'WhisperNib', 'models'),
                                                  os.path.join(self.lay.appdata, 'WhisperWriter', 'models')])

    def test_a_model_in_the_other_folder_is_the_model_in_use(self):
        touch(os.path.join(self.old, Q8))
        touch(os.path.join(self.new, 'ggml-zz.bin'), mtime=1)           # older, and in the second folder
        self.assertEqual((self.resolve().path, self.resolve().source),
                         (os.path.join(self.old, Q8), 'models_dir'))
        os.utime(os.path.join(self.new, 'ggml-zz.bin'), (2 ** 31 - 1, 2 ** 31 - 1))
        self.assertEqual(self.resolve().path, os.path.join(self.new, 'ggml-zz.bin'),
                         'the newest of both folders wins')

    def test_only_the_new_folder_having_a_model_is_found_too(self):
        touch(os.path.join(self.new, Q8))
        self.assertEqual(self.resolve().path, os.path.join(self.new, Q8))

    def test_installed_and_the_local_candidates_look_in_both(self):
        self.assertFalse(models.is_installed(self.q8, self.lay.environ))
        touch(os.path.join(self.old, OLD_Q8))                     # legacy file name, legacy folder
        self.assertTrue(models.is_installed(self.q8, self.lay.environ))
        touch(os.path.join(self.new, Q8))
        self.assertEqual(models.local_candidates(self.q8, self.lay.environ, True, self.lay.executable),
                         [os.path.join(self.old, Q8) if os.path.isfile(os.path.join(self.old, Q8))
                          else os.path.join(self.old, OLD_Q8), os.path.join(self.new, Q8)])

    def test_a_download_goes_to_the_first_folder_only(self):
        from unittest import mock
        touch(os.path.join(self.old, OLD_Q8))                     # the folder in use is the legacy one
        seen = {}

        def fetch_resumable(asset, sums, final, slack, **kw):
            seen['final'] = final
            return final
        client = mock.Mock(fetch_resumable=fetch_resumable)
        listing = mock.Mock(sums={'name': 'SHA256SUMS.txt'})
        with mock.patch.dict(os.environ, self.lay.environ):      # download_model() asks models_dir()
            models.download_model(client, listing, self.q8, disk_usage=plenty)
        self.assertEqual(os.path.dirname(seen['final']), self.old)
        self.assertFalse(os.path.exists(self.new), 'the other folder is not even created')

    def test_the_bundled_copy_is_written_to_the_first_and_found_in_either(self):
        bundled = touch(os.path.join(self.lay.install, 'models', OLD_BUNDLED), b'bundled-model')
        touch(os.path.join(self.lay.install, 'models', 'variant.txt'), b'q8_0\n')   # rc.5: r3.2

        from unittest import mock

        def preserve():
            # a copy already in a folder makes resolve_model pick it, so pin "the bundled one is in use"
            with mock.patch.object(models, 'resolve_model',
                                   return_value=models.ModelChoice(bundled, 'bundled')):
                return models.preserve_bundled_model(
                    models.BUNDLED_RELATIVE, environ=self.lay.environ, frozen=True,
                    executable=self.lay.executable, disk_usage=plenty, log=lambda m: None)
        self.assertEqual(preserve(), os.path.join(self.new, Q8), 'a fresh computer: the new folder')
        os.remove(os.path.join(self.new, Q8))

        # the legacy folder is in use and already holds the copy: kept, nothing written elsewhere
        touch(os.path.join(self.old, Q8), b'bundled-model')
        self.assertEqual(preserve(), os.path.join(self.old, Q8))
        self.assertFalse(os.path.exists(os.path.join(self.new, Q8)))

        # the legacy folder is in use, the copy sits in the other one: it counts, no second copy
        os.remove(os.path.join(self.old, Q8))
        touch(os.path.join(self.old, 'keep.txt'))                 # the folder stays "in use" (has models/)
        touch(os.path.join(self.new, Q8), b'bundled-model')
        self.assertEqual(models.model_dirs(self.lay.environ)[0], self.old)
        self.assertEqual(preserve(), os.path.join(self.new, Q8))
        self.assertEqual(os.listdir(self.old), ['keep.txt'])

        # the legacy folder is in use and has no copy: written there, to the first folder only
        os.remove(os.path.join(self.new, Q8))
        self.assertEqual(preserve(), os.path.join(self.old, Q8))
        self.assertFalse(os.path.exists(os.path.join(self.new, Q8)))


class Rounds(unittest.TestCase):
    """#78: several rounds of the model are listed at once, each from its own release."""

    SUMS = {R71_TAG: {'id': 71, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'},
            R6_TAG: {'id': 61, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'},
            R4_TAG: {'id': 41, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'},
            R32_TAG: {'id': 32, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'}}
    FILES = {R71_TAG: (R71_Q8, R71_F16), R6_TAG: (R6_Q8, R6_F16), R4_TAG: (R4_Q8, R4_F16), R32_TAG: (Q8, F16)}

    @classmethod
    def release(cls, tag):
        assets = [{'id': i * 10 + n, 'name': name, 'size': 100 + n, 'state': 'uploaded'}
                  for i, names in ((1, cls.FILES[tag]),) for n, name in enumerate(names)]
        return {'tag_name': tag, 'assets': assets + [cls.SUMS[tag]]}

    class Client:
        """Answers release_by_tag from a dict of releases (or an exception per tag) and
        open_asset from {asset id: bytes}."""

        def __init__(self, releases, sums_text=None):
            self.releases = releases
            self.asked = []
            self.sums_text = sums_text or {}

        def release_by_tag(self, tag):
            self.asked.append(tag)
            got = self.releases[tag]
            if isinstance(got, Exception):
                raise got
            return got

        def open_asset(self, asset):
            return io.BytesIO(self.sums_text[asset['id']].encode())

    def client(self, **overrides):
        releases = {tag: self.release(tag) for tag in (R71_TAG, R6_TAG, R4_TAG, R32_TAG)}
        releases[R81_TAG] = updater.UpdateError('404')          # as long as it is not published (#293)
        releases.update(overrides)
        return self.Client(releases)

    def test_r8_1_stands_beside_the_recommended_round_and_never_takes_its_place(self):
        # #293, the maintainer 2026-12-26: r8.1 is one more model to choose, the default stays r7.1
        self.assertEqual(models.BESIDE, ('r8.1',))
        self.assertEqual(models.NEWEST.key, 'r7.1')
        self.assertEqual(models.MODELS_TAG, R71_TAG)
        for options in (None, {'whispercpp': {'device': 'cpu'}}):
            self.assertEqual(models.recommended_asset(options).round, 'r7.1')
        for spec in models.assets_of('r8.1'):
            self.assertTrue(models.is_beside(spec))
            self.assertFalse(models.is_newest(spec) or spec.recommended)
            about = models.RemoteModel(spec, None, 0).description
            self.assertIn('r7.1', about)
            self.assertIn('同音', about)            # its weakness is told where it is chosen
            self.assertNotIn('舊', about)
        self.assertFalse(models.is_beside(ASSET['r7.1-q8_0']) or models.is_beside(ASSET['r6-q8_0']))

    def test_with_no_path_set_r8_1_is_used_only_where_r7_1_is_not(self):
        lay = Layout(self)
        r81 = touch(os.path.join(lay.dir, next(iter(R81_FILES))), mtime=300)
        old = touch(os.path.join(lay.dir, R6_Q8), mtime=400)
        self.assertEqual(lay.resolve().path, r81, 'control: it goes before an older round')
        r71 = touch(os.path.join(lay.dir, R71_Q8), mtime=100)
        self.assertEqual(lay.resolve().path, r71)
        self.assertEqual(lay.resolve(r81).path, r81, 'chosen by the user')
        self.assertTrue(os.path.exists(old))

    def test_r8_1_is_listed_from_its_own_release_once_it_is_published(self):
        with contextlib.redirect_stdout(io.StringIO()):
            before = models.fetch_listing(self.client())
        self.assertNotIn('r8.1', {m.spec.round for m in before.models})
        sums = {'id': 81, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'}
        release = {'tag_name': R81_TAG, 'assets': [sums, *(
            {'id': 810 + n, 'name': name, 'size': size, 'state': 'uploaded'}
            for n, (name, (size, _digest)) in enumerate(R81_FILES.items()))]}
        after = [m for m in models.fetch_listing(self.client(**{R81_TAG: release})).models
                 if m.spec.round == 'r8.1']
        self.assertEqual([(m.file, m.size, m.sums['id']) for m in after],
                         [(name, size, 81) for name, (size, _digest) in R81_FILES.items()])

    def test_the_r8_1_card_quotes_the_files_that_were_made(self):
        with open(os.path.join(REPO, 'docs', 'models', 'whisper-turbo-zhtw-r8.1.md'),
                  encoding='utf-8') as f:
            card = f.read()
        for name, (size, digest) in R81_FILES.items():
            row = next(line for line in card.splitlines() if f'`{name}`' in line)
            self.assertIn(f'{size:,}', row, name)
            self.assertIn(digest, row, name)

    def test_the_rounds_are_the_newest_first_and_each_names_its_release_and_card(self):
        self.assertEqual([r.key for r in models.ROUNDS], ['r7.1', 'r8.1', 'r6', 'r4', 'r3.2'])
        self.assertEqual([r.tag for r in models.ROUNDS], [R71_TAG, R81_TAG, R6_TAG, R4_TAG, R32_TAG])
        for rnd in models.ROUNDS:
            self.assertEqual(rnd.card,
                             'https://github.com/iblislin/whisper-nib/blob/main/docs/models/'
                             f'whisper-turbo-zhtw-{rnd.key}.md')
            self.assertTrue(os.path.isfile(os.path.join(
                REPO, 'docs', 'models', f'whisper-turbo-zhtw-{rnd.key}.md')),
                'the link points at a real file')
        self.assertIs(models.NEWEST, models.ROUNDS[0])
        self.assertEqual(models.MODELS_TAG, models.NEWEST.tag)

    def test_the_old_tag_and_the_r3_2_file_names_are_never_dropped(self):
        # compatibility: docs/model-rename-design.md. Every name any shipped binary reads stays.
        self.assertEqual(models.LEGACY_MODELS_TAG, 'models-r32')
        self.assertIn(R32_TAG, [r.tag for r in models.ROUNDS])
        self.assertIn(Q8, [a.file for a in models.MODEL_ASSETS])
        self.assertIn(F16, [a.file for a in models.MODEL_ASSETS])
        self.assertEqual(models.LEGACY_FILES, {'q8_0': (OLD_Q8,), 'f16': (OLD_F16,)})

    def test_only_the_newest_rounds_q8_0_is_recommended(self):
        recommended = [a.key for a in models.MODEL_ASSETS if a.recommended]
        self.assertEqual(recommended, ['r7.1-q8_0'])
        self.assertTrue(models.is_newest(ASSET['r7.1-f16']))
        self.assertFalse(models.is_newest(ASSET['r6-q8_0']))      # r6 is an older round now (#177)
        self.assertFalse(models.is_newest(ASSET['r4-q8_0']))      # r4 is an older round now
        self.assertFalse(models.is_newest(ASSET['r4-f16']))
        self.assertFalse(models.is_newest(ASSET['q8_0']))

    def test_the_listing_has_every_round_newest_first(self):
        client = self.client()
        listing = models.fetch_listing(client)
        self.assertEqual(client.asked, [R71_TAG, R81_TAG, R6_TAG, R4_TAG, R32_TAG,
                                        R71_TAG + '-blockcausal1-v2', R6_TAG + '-blockcausal1'])
        self.assertEqual(listing.adapters, (), 'these releases are not published here')
        self.assertEqual([m.file for m in listing.models],
                         [R71_Q8, R71_F16, R6_Q8, R6_F16, R4_Q8, R4_F16, Q8, F16])
        self.assertEqual([m.key for m in listing.models],
                         ['r7.1-q8_0', 'r7.1-f16', 'r6-q8_0', 'r6-f16', 'r4-q8_0', 'r4-f16',
                          'q8_0', 'f16'])
        self.assertEqual([m.recommended for m in listing.models],
                         [True, False, False, False, False, False, False, False])
        # every model carries the sums of ITS release; the listing's is the newest round's
        self.assertEqual([m.sums['id'] for m in listing.models], [71, 71, 61, 61, 41, 41, 32, 32])
        self.assertEqual(listing.sums['id'], 71)

    def test_the_preview_adapters_are_listed_with_their_own_release_and_sums(self):
        # #235: names, tags and sizes as published on 2026-12-22; #308: r7.1's second file, which
        # lists q6_k too, under a name and a tag of its own, and the first one's published digest
        self.assertEqual([(a.key, a.round, a.tag, a.file, a.size) for a in models.ADAPTER_ASSETS], [
            ('r7.1-preview', 'r7.1', 'models-whisper-turbo-zhtw-r7.1-blockcausal1-v2',
             'whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf', 47217472),
            ('r6-preview', 'r6', 'models-whisper-turbo-zhtw-r6-blockcausal1',
             'whisper-turbo-zhtw-r6-blockcausal1-adapter.gguf', 47217376)])
        self.assertEqual([tuple(o) for a in models.ADAPTER_ASSETS for o in a.older], [
            ('whisper-turbo-zhtw-r7.1-blockcausal1-adapter.gguf',
             '4c9115cfe37f00c6f2d01d93689496b2a8bb708f8c9d8a0a6d916c3bbec81678', ('f16', 'q8_0'))])
        releases = {}
        for n, spec in enumerate(models.ADAPTER_ASSETS):
            releases[spec.tag] = {'tag_name': spec.tag, 'assets': [
                {'id': 80 + n, 'name': spec.file, 'size': 40 + n, 'state': 'uploaded'},
                {'id': 90 + n, 'name': 'SHA256SUMS.txt', 'size': 3, 'state': 'uploaded'}]}
        client = self.client(**releases)
        listing = models.fetch_listing(client)
        self.assertEqual([(m.key, m.size, m.sums['id']) for m in listing.adapters],
                         [('r7.1-preview', 40, 90), ('r6-preview', 41, 91)])
        self.assertEqual(len(listing.models), 8)
        self.assertEqual(listing.files, [*listing.models, *listing.adapters])
        client.sums_text = {i: '' for i in (71, 61, 41, 32)}
        client.sums_text.update({90: f'{"a" * 64}  {models.ADAPTER_ASSETS[0].file}\n', 91: ''})
        self.assertEqual(models.fetch_expected(client, listing),
                         {models.ADAPTER_ASSETS[0].file: 'a' * 64})

    def test_r6_and_r4_are_older_rounds_that_stay_downloadable_and_say_which_is_newer(self):
        # #152: r4 was the newest and recommended; #177: so was r6. Each keeps its release, files
        # and sums, is no longer recommended, and its rows are described as an older round
        listing = models.fetch_listing(self.client())
        for rnd, files in (('r6', [R6_Q8, R6_F16]), ('r4', [R4_Q8, R4_F16])):
            with self.subTest(round=rnd):
                rows = [m for m in listing.models if m.spec.round == rnd]
                self.assertEqual([m.file for m in rows], files)
                self.assertEqual([m.recommended for m in rows], [False, False])
                for m in rows:
                    self.assertIn('舊', m.description)
                    self.assertIn('r7.1', m.description)
        self.assertEqual([r.key for r in models.ROUNDS
                          if r.key != models.NEWEST.key and r.key not in models.BESIDE],
                         ['r6', 'r4', 'r3.2'])

    def test_the_r6_entries_equal_the_published_release(self):
        # names, sizes and SHA-256 of the files of models-whisper-turbo-zhtw-r6: the app reads sizes
        # and sums from the release at run time, so what is pinned here is that the names are
        # exactly the release's, and (below) that the model card quotes the same size and digest
        self.assertEqual([a.file for a in models.assets_of('r6')], list(R6_RELEASE))
        with open(os.path.join(REPO, 'docs', 'models', 'whisper-turbo-zhtw-r6.md'),
                  encoding='utf-8') as f:
            card = f.read()
        for name, (size, digest) in R6_RELEASE.items():
            row = next(line for line in card.splitlines() if f'`{name}`' in line)
            self.assertIn(f'{size:,}', row, name)
            self.assertIn(digest, row, name)

    def test_the_r7_1_entries_equal_the_published_release(self):
        # #177: as above, for models-whisper-turbo-zhtw-r7.1
        self.assertEqual([a.file for a in models.assets_of('r7.1')], list(R71_RELEASE))
        with open(os.path.join(REPO, 'docs', 'models', 'whisper-turbo-zhtw-r7.1.md'),
                  encoding='utf-8') as f:
            card = f.read()
        for name, (size, digest) in R71_RELEASE.items():
            row = next(line for line in card.splitlines() if f'`{name}`' in line)
            self.assertIn(f'{size:,}', row, name)
            self.assertIn(digest, row, name)

    def test_a_round_whose_release_cannot_be_read_is_left_out_not_fatal(self):
        for broken in (R71_TAG, R6_TAG, R4_TAG, R32_TAG):
            with self.subTest(broken=broken), contextlib.redirect_stdout(io.StringIO()):
                others = [t for t in (R71_TAG, R6_TAG, R4_TAG, R32_TAG) if t != broken]
                listing = models.fetch_listing(self.client(**{broken: updater.UpdateError('404')}))
                self.assertEqual([m.file for m in listing.models],
                                 [f for t in others for f in self.FILES[t]])

    def test_with_no_release_readable_it_is_an_error_naming_the_newest_first(self):
        client = self.client(**{R71_TAG: updater.UpdateError('r7.1 is gone'),
                                R6_TAG: updater.UpdateError('r6 is gone'),
                                R4_TAG: updater.UpdateError('r4 is gone'),
                                R32_TAG: updater.UpdateError('r3.2 is gone')})
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(updater.UpdateError) as cm:
            models.fetch_listing(client)
        self.assertIn('r7.1 is gone', str(cm.exception))

    def test_a_round_never_lists_another_rounds_file_under_its_name(self):
        # asked for r6's files, the releases of r4 and r3.2 list none of them (and vice versa)
        with self.assertRaises(updater.UpdateError):
            models.list_models(self.release(R4_TAG), models.assets_of('r6'))
        with self.assertRaises(updater.UpdateError):
            models.list_models(self.release(R32_TAG), models.assets_of('r4'))
        with self.assertRaises(updater.UpdateError):
            models.list_models(self.release(R6_TAG), models.assets_of('r4'))
        with self.assertRaises(updater.UpdateError):
            models.list_models(self.release(R6_TAG), models.assets_of('r3.2'))
        both = models.list_models(self.release(R6_TAG), models.assets_of('r6'))
        self.assertEqual([m.file for m in both.models], [R6_Q8, R6_F16])
        old = models.list_models(self.release(R4_TAG), models.assets_of('r4'))
        self.assertEqual([m.file for m in old.models], [R4_Q8, R4_F16])

    def test_the_expected_digests_are_the_union_of_every_releases_sums(self):
        client = self.Client({}, {71: f'{"7" * 64}  {R71_Q8}\n', 61: f'{"6" * 64}  {R6_Q8}\n',
                                  41: f'{"4" * 64}  {R4_Q8}\n', 32: f'{"3" * 64}  {Q8}\n'})
        client.releases = {tag: self.release(tag) for tag in (R71_TAG, R6_TAG, R4_TAG, R32_TAG)}
        listing = models.fetch_listing(client)
        self.assertEqual(models.fetch_expected(client, listing),
                         {R71_Q8: '7' * 64, R6_Q8: '6' * 64, R4_Q8: '4' * 64, Q8: '3' * 64})

    def test_a_download_is_verified_against_the_sums_of_the_models_own_release(self):
        seen = {}

        class Recording:
            def fetch_resumable(self, asset, sums, final, slack, **kw):
                seen.update(asset=asset['name'], sums=sums['id'], final=final)
                return final
        listing = models.fetch_listing(self.client())
        lay = Layout(self)
        for remote, sums_id in ((listing.models[0], 71), (listing.models[2], 61),
                                (listing.models[4], 41), (listing.models[6], 32)):
            seen.clear()
            models.download_model(Recording(), listing, remote, lay.dir)
            self.assertEqual((seen['asset'], seen['sums']), (remote.file, sums_id))

    def test_an_r3_2_file_already_downloaded_is_still_recognised(self):
        lay = Layout(self)
        old = touch(os.path.join(lay.dir, OLD_Q8))          # downloaded by 0.2.0, under its old name
        new = touch(os.path.join(lay.dir, F16))
        listing = models.fetch_listing(self.client())
        installed = {m.key: models.is_installed(m, lay.environ) for m in listing.models}
        self.assertEqual(installed, {'r7.1-q8_0': False, 'r7.1-f16': False,
                                     'r6-q8_0': False, 'r6-f16': False, 'r4-q8_0': False,
                                     'r4-f16': False, 'q8_0': True, 'f16': True})
        self.assertEqual(models.catalogue_key(old), 'q8_0')
        self.assertEqual(models.catalogue_key(new), 'f16')

    def test_the_catalogue_key_of_a_path_is_the_round_it_belongs_to(self):
        self.assertEqual(models.catalogue_key('/m/' + R71_Q8), 'r7.1-q8_0')
        self.assertEqual(models.catalogue_key('/m/' + R71_F16), 'r7.1-f16')
        self.assertEqual(models.catalogue_key('/m/' + R6_Q8), 'r6-q8_0')
        self.assertEqual(models.catalogue_key('/m/' + R6_F16), 'r6-f16')
        self.assertEqual(models.catalogue_key('/m/' + R4_Q8), 'r4-q8_0')
        self.assertEqual(models.catalogue_key('/m/' + R4_F16), 'r4-f16')
        self.assertEqual(models.catalogue_key('/m/' + Q8), 'q8_0')
        self.assertEqual(models.catalogue_key('/m/' + OLD_F16), 'f16')

    def test_a_downloaded_r4_does_not_make_the_r6_or_r3_2_row_installed(self):
        lay = Layout(self)
        touch(os.path.join(lay.dir, R4_Q8))
        listing = models.fetch_listing(self.client())
        installed = {m.key: models.is_installed(m, lay.environ) for m in listing.models}
        self.assertEqual(installed, {'r7.1-q8_0': False, 'r7.1-f16': False,
                                     'r6-q8_0': False, 'r6-f16': False, 'r4-q8_0': True,
                                     'r4-f16': False, 'q8_0': False, 'f16': False})

    def test_the_full_msi_bundles_the_newest_round_by_variant(self):
        self.assertEqual(models.bundle_asset().file, R71_Q8)
        self.assertEqual(models.bundle_asset('f16').file, R71_F16)
        self.assertIsNone(models.bundle_asset('app'))


if __name__ == '__main__':
    unittest.main()
