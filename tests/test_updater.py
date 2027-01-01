# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The in-app updater (src/whispernib/updater.py, src/whispernib/update_ui.py) and its CI steps (packaging/windows/ci.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_updater

No test leaves this machine: the HTTP tests talk to http.server instances on 127.0.0.1.
The token in every test is SENTINEL, and the logging tests assert it never shows up.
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
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

from updater_support import FullDisk, end_controller, worker_ends  # noqa: E402
from wait_support import assert_within, wait_for  # noqa: E402
import fake_app_audio  # noqa: E402
import fake_font_check  # noqa: E402
from whispernib import updater  # noqa: E402


def read_repo_file(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


SENTINEL = 'github_pat_SENTINEL_0123456789abcdef'
# The token machinery (Authorization header, redirect stripping, retry without it) is exercised
# against a source that is to get a token; the shipped SOURCES has none (#44).
TOKEN_SOURCES = [updater.Source('iblislin/whisper-nib', True)]


def asset(aid, name, size=10, state='uploaded'):
    return {'id': aid, 'name': name, 'size': size, 'state': state,
            'url': f'https://api.github.com/repos/x/y/releases/assets/{aid}'}


def release(tag, *assets, draft=False):
    return {'tag_name': tag, 'draft': draft, 'prerelease': True,
            'html_url': f'https://github.com/x/y/releases/tag/{tag}', 'assets': list(assets)}


def full_release(version, aid=100, variants=('q8_0', 'f16')):
    items = [asset(aid + i, updater.msi_asset_name(version, v)) for i, v in enumerate(variants)]
    items.append(asset(aid + 9, 'SHA256SUMS.txt'))
    return release(f'win-v{version}', *items)


class Versions(unittest.TestCase):
    def test_tags(self):
        self.assertEqual(updater.tag_version('win-v0.1.3'), (0, 1, 3))
        # 'v0.1.3' is a release tag since #32 (NeutralTags below); it is no longer in this list
        for tag in ('models-r32', 'v0.1', 'win-v0.1', 'win-v0.1.3-rc1', 'win-v0.1.3 ', None, ''):
            self.assertIsNone(updater.tag_version(tag), tag)

    def test_the_models_release_tags_are_never_an_app_release(self):
        # #42: the new models release must be skipped by every updater, on both channels; the
        # regex is the one 0.2.0 ships, so this is also what installed 0.2.0 does
        from whispernib import models
        for tag in (models.MODELS_TAG, models.LEGACY_MODELS_TAG, 'models-whisper-turbo-zhtw-r3.2'):
            for channel in ('stable', 'beta'):
                with self.subTest(tag=tag, channel=channel):
                    self.assertIsNone(updater.tag_version(tag, channel))

    def test_asset_name_is_what_the_workflow_uploads(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            workflow = f.read()
        # #44 step 3: the workflow builds the renamed MSIs; the updater looks for that name first
        self.assertIn('out/WhisperNib-$env:VERSION-q8_0.msi', workflow)
        self.assertEqual(updater.renamed_msi_asset_name('0.2.2', 'q8_0'), 'WhisperNib-0.2.2-q8_0.msi')
        self.assertEqual(updater.msi_asset_names('0.2.2', 'app')[0], 'WhisperNib-0.2.2-app.msi')
        # the old name is what installed 0.1.3-0.2.1 updaters look for (the app MSI's copy, Q6)
        self.assertEqual(updater.msi_asset_name('0.1.3', 'q8_0'), 'WhisperWriter-zhTW-0.1.3-q8_0.msi')


class Channels(unittest.TestCase):
    """updates.channel: stable | beta, and -rc tags (win-vX.Y.Z-rc.N)."""

    RC_TAGS = ('win-v0.2.0-rc.1', 'win-v0.2.0-rc.0', 'win-v10.20.30-rc.12')

    def test_the_released_stable_regex_is_unchanged_and_rejects_rc(self):
        # 0.1.3 / 0.1.4 builds carry exactly this pattern; it is why they ignore rc tags.
        self.assertEqual(updater.TAG_RE.pattern, r'^win-v(\d+)\.(\d+)\.(\d+)$')
        for tag in self.RC_TAGS + ('win-v0.2.0-rc', 'win-v0.2.0-rc.', 'win-v0.2.0-beta.1'):
            self.assertIsNone(updater.TAG_RE.match(tag), tag)
        self.assertIsNotNone(updater.TAG_RE.match('win-v0.1.4'))

    def test_tag_parsing_matrix(self):
        self.assertEqual(updater.tag_version('win-v0.2.0-rc.1', 'beta'), (0, 2, 0, 1))
        self.assertEqual(updater.tag_version('win-v10.20.30-rc.12', 'beta'), (10, 20, 30, 12))
        self.assertEqual(updater.tag_version('win-v0.2.0-rc.0', 'beta'), (0, 2, 0, 0))
        self.assertEqual(updater.tag_version('win-v0.2.0', 'beta'), (0, 2, 0))
        for tag in self.RC_TAGS:
            self.assertIsNone(updater.tag_version(tag), 'the default channel is stable')
            self.assertIsNone(updater.tag_version(tag, 'stable'), tag)
        for tag in ('win-v0.2.0-rc', 'win-v0.2.0-rc.x', 'win-v0.2.0-rc.1.2', 'win-v0.2.0-beta.1',
                    'win-v0.2.0-rc.1 ', 'win-v0.2-rc.1', 'v0.2-rc.1', 'models-r32', '', None):
            self.assertIsNone(updater.tag_version(tag, 'beta'), tag)

    def test_unknown_channel_is_stable(self):
        for value in (None, '', 'nightly', 'BETA', True):
            self.assertEqual(updater.normalize_channel(value), 'stable', value)
            self.assertIsNone(updater.tag_version('win-v0.2.0-rc.1', value), value)
        self.assertEqual(updater.normalize_channel('beta'), 'beta')

    def test_installed_version_parsing(self):
        self.assertEqual(updater.parse_version('0.2.0-rc.1'), (0, 2, 0, 1))
        self.assertEqual(updater.parse_version('0.1.4'), (0, 1, 4))
        for text in ('0.2.0-rc', '0.2.0-rc.1-x', 'v0.2.0', '0.2', None, ''):
            self.assertIsNone(updater.parse_version(text), text)
        self.assertEqual(updater.version_str((0, 2, 0, 1)), '0.2.0-rc.1')
        self.assertEqual(updater.version_str((0, 2, 0)), '0.2.0')

    def test_semver_precedence(self):
        ordered = ['0.1.4', '0.2.0-rc.0', '0.2.0-rc.1', '0.2.0-rc.2', '0.2.0-rc.10', '0.2.0',
                   '0.2.1-rc.1', '0.2.1', '0.10.0-rc.1', '0.10.0']
        keys = [updater.version_key(updater.parse_version(v)) for v in ordered]
        self.assertEqual(keys, sorted(keys), 'the list is in precedence order')
        self.assertEqual(len(set(keys)), len(keys))
        # and pairwise, so a sort that happens to agree cannot hide a wrong comparison
        for i, lo in enumerate(ordered):
            for hi in ordered[i + 1:]:
                self.assertLess(updater.version_key(updater.parse_version(lo)),
                                updater.version_key(updater.parse_version(hi)), f'{lo} < {hi}')

    def rels(self, *versions):
        return [full_release(v, 100 + 10 * i) for i, v in enumerate(versions)]

    def test_stable_channel_ignores_rc_releases(self):
        rels = self.rels('0.2.0-rc.2', '0.2.0-rc.1', '0.1.4')
        self.assertIsNone(updater.pick_update(rels, '0.1.4', 'q8_0'))
        self.assertIsNone(updater.pick_update(rels, '0.1.4', 'q8_0', 'stable'))
        self.assertEqual(updater.pick_update(rels, '0.1.3', 'q8_0').version, '0.1.4')
        self.assertEqual(updater.pick_update(rels, '0.1.3', 'q8_0', 'nonsense').version, '0.1.4',
                         'an unknown channel behaves as stable')

    def test_beta_picks_the_newest_including_rc(self):
        rels = self.rels('0.1.4', '0.2.0-rc.1', '0.2.0-rc.2', '0.1.9')
        up = updater.pick_update(rels, '0.1.4', 'q8_0', 'beta')
        self.assertEqual(up.version, '0.2.0-rc.2')
        self.assertEqual(up.tag, 'win-v0.2.0-rc.2')
        self.assertEqual(up.msi['name'], 'WhisperWriter-zhTW-0.2.0-rc.2-q8_0.msi')
        self.assertEqual(updater.pick_update(rels, '0.2.0-rc.1', 'q8_0', 'beta').version, '0.2.0-rc.2')
        self.assertIsNone(updater.pick_update(rels, '0.2.0-rc.2', 'q8_0', 'beta'))

    def test_beta_prefers_the_final_release_over_its_rcs(self):
        rels = self.rels('0.2.0-rc.3', '0.2.0', '0.2.0-rc.1')
        self.assertEqual(updater.pick_update(rels, '0.1.4', 'f16', 'beta').version, '0.2.0')
        self.assertEqual(updater.pick_update(rels, '0.2.0-rc.3', 'f16', 'beta').version, '0.2.0')
        self.assertIsNone(updater.pick_update(rels, '0.2.0', 'f16', 'beta'))

    def test_beta_rc_is_above_the_previous_stable(self):
        rels = self.rels('0.2.0-rc.1')
        self.assertEqual(updater.pick_update(rels, '0.1.4', 'q8_0', 'beta').version, '0.2.0-rc.1')
        self.assertIsNone(updater.pick_update(rels, '0.2.0', 'q8_0', 'beta'),
                          'an installed final is never offered its own rc')

    def test_rc_installed_on_stable_gets_the_final_and_nothing_older(self):
        rels = self.rels('0.2.0', '0.2.0-rc.2', '0.1.4', '0.1.9')
        up = updater.pick_update(rels, '0.2.0-rc.1', 'q8_0', 'stable')
        self.assertEqual(up.version, '0.2.0')
        self.assertEqual(up.msi['name'], 'WhisperWriter-zhTW-0.2.0-q8_0.msi')
        # before the final exists: nothing (not 0.1.9, not rc.2)
        self.assertIsNone(updater.pick_update(self.rels('0.2.0-rc.2', '0.1.4', '0.1.9'),
                                              '0.2.0-rc.1', 'q8_0', 'stable'))
        # a stable release beyond the rc's own x.y.z is offered too
        self.assertEqual(updater.pick_update(self.rels('0.2.1', '0.2.0'), '0.2.0-rc.1', 'q8_0').version, '0.2.1')

    def test_rc_asset_is_matched_by_full_version_name_and_variant(self):
        rels = [full_release('0.2.0-rc.1', 10, variants=('q8_0',))]
        self.assertEqual(updater.pick_update(rels, '0.1.4', 'q8_0', 'beta').version, '0.2.0-rc.1')
        with self.assertRaises(updater.UpdateError):     # complete release, no f16 MSI: an error (#48)
            updater.pick_update(rels, '0.1.4', 'f16', 'beta')
        wrong_name = release('win-v0.2.0-rc.1', asset(1, updater.msi_asset_name('0.2.0', 'q8_0')),
                             asset(2, 'SHA256SUMS.txt'))
        # a complete release whose only MSI is for another version holds no MSI of its own (#48)
        with self.assertRaises(updater.UpdateError):
            updater.pick_update([wrong_name], '0.1.4', 'q8_0', 'beta')

    def test_drafts_are_skipped_on_beta_too(self):
        rels = [dict(full_release('0.2.0-rc.1', 10), draft=True), full_release('0.1.4', 20)]
        self.assertIsNone(updater.pick_update(rels, '0.1.4', 'q8_0', 'beta'))

    def test_updater_check_uses_its_channel(self):
        rels = self.rels('0.2.0-rc.1', '0.1.4')
        for channel, tags, chosen in (('stable', ['win-v0.1.4'], None),
                                      ('beta', ['win-v0.2.0-rc.1', 'win-v0.1.4'], '0.2.0-rc.1')):
            upd = updater.Updater(SENTINEL, '0.1.4', 'q8_0', log=lambda m: None, channel=channel)
            upd.list_releases = lambda rels=rels: rels
            update, seen = upd.check()
            self.assertEqual(seen, tags, channel)
            self.assertEqual(update.version if update else None, chosen, channel)
        self.assertEqual(updater.Updater(SENTINEL, '0.1.4', 'q8_0').channel, 'stable')
        self.assertEqual(updater.Updater(SENTINEL, '0.1.4', 'q8_0', channel='x').channel, 'stable')

    def test_workflow_and_ci_accept_rc_and_keep_the_msi_version_numeric(self):
        import re
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            workflow = f.read()
        # the tag trigger already matches rc tags
        self.assertIn("- 'win-v*'", workflow)
        check = re.search(r"\$version -notmatch '([^']+)'", workflow).group(1)
        strip = re.search(r"\$msiVersion = \$version -replace '([^']+)', ''", workflow).group(1)
        for v in ('0.2.0', '0.2.0-rc.0', '0.2.0-rc.1', '10.0.12-rc.30'):
            self.assertIsNotNone(re.match(check, v), v)
        for v in ('v0.2.0', '0.2', '0.2.0-rc', '0.2.0-rc.', '0.2.0-beta.1', '0.2.0-rc.1-x', '0.2.0.1'):
            self.assertIsNone(re.match(check, v), v)
        self.assertEqual(re.sub(strip, '', '0.2.0-rc.1'), '0.2.0')
        self.assertEqual(re.sub(strip, '', '0.2.0-rc.0'), '0.2.0')
        self.assertEqual(re.sub(strip, '', '0.2.0'), '0.2.0')
        self.assertEqual(workflow.count('-d Version=$env:MSI_VERSION'), 3)      # q8_0, app, f16
        self.assertNotIn('-d Version=$env:VERSION', workflow)
        # asset names and build-info keep the full version
        self.assertIn('out/WhisperNib-$env:VERSION-q8_0.msi', workflow)
        self.assertIn('--version $env:VERSION --commit $env:COMMIT --out build/cfg/build-info.json', workflow)
        with open(os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs'), encoding='utf-8') as f:
            wxs = f.read()
        self.assertIn('AllowSameVersionUpgrades="yes"', wxs)
        self.assertIn('Version="$(var.Version)"', wxs)


class PickUpdate(unittest.TestCase):
    def test_highest_newer_numeric_not_lexical(self):
        rels = [full_release('0.1.9', 10), full_release('0.1.10', 20), full_release('0.1.2', 30)]
        up = updater.pick_update(rels, '0.1.2', 'q8_0')
        self.assertEqual(up.version, '0.1.10')
        self.assertEqual(up.msi['name'], 'WhisperWriter-zhTW-0.1.10-q8_0.msi')
        self.assertEqual(up.sums['name'], 'SHA256SUMS.txt')

    def test_ignores_models_release_drafts_and_other_tags(self):
        rels = [release('models-r32', asset(1, 'ggml-breeze-turbo-r32-f16.bin'), asset(2, 'SHA256SUMS.txt')),
                dict(full_release('0.9.0', 40), draft=True),
                dict(full_release('0.8.0', 50), tag_name='v0.8.0-beta'),    # a v tag, but not a release one (#32)
                full_release('0.1.3', 60)]
        self.assertEqual(updater.pick_update(rels, '0.1.2', 'q8_0').version, '0.1.3')

    def test_up_to_date_and_older(self):
        rels = [full_release('0.1.2'), full_release('0.1.1', 200)]
        self.assertIsNone(updater.pick_update(rels, '0.1.2', 'q8_0'))
        self.assertIsNone(updater.pick_update(rels, '0.2.0', 'q8_0'))
        self.assertIsNone(updater.pick_update([], '0.1.2', 'q8_0'))

    def test_variant_must_match_the_installed_one(self):
        rels = [full_release('0.1.4', 10, variants=('q8_0',)), full_release('0.1.3', 20)]
        self.assertEqual(updater.pick_update(rels, '0.1.2', 'f16').version, '0.1.3',
                         '0.1.4 has no f16 MSI, so an f16 install is offered 0.1.3')
        self.assertEqual(updater.pick_update(rels, '0.1.2', 'f16').msi['name'],
                         'WhisperWriter-zhTW-0.1.3-f16.msi')
        self.assertEqual(updater.pick_update(rels, '0.1.2', 'q8_0').version, '0.1.4')
        self.assertIsNone(updater.pick_update(rels, '0.1.2', 'unknown'))

    def test_release_without_sums_or_still_uploading_is_skipped(self):
        no_sums = release('win-v0.1.5', asset(1, updater.msi_asset_name('0.1.5', 'q8_0')))
        uploading = release('win-v0.1.6', asset(2, updater.msi_asset_name('0.1.6', 'q8_0'), state='starter'),
                            asset(3, 'SHA256SUMS.txt'))
        rels = [no_sums, uploading, full_release('0.1.3')]
        self.assertEqual(updater.pick_update(rels, '0.1.2', 'q8_0').version, '0.1.3')

    def test_unparseable_installed_version(self):
        self.assertIsNone(updater.pick_update([full_release('0.1.3')], 'dev', 'q8_0'))


OLD = updater.msi_asset_name
NEW = updater.renamed_msi_asset_name


def app_release(version, names, aid=100, sums=True):
    items = [asset(aid + i, n) for i, n in enumerate(names)]
    if sums:
        items.append(asset(aid + 9, 'SHA256SUMS.txt'))
    return release(f'win-v{version}', *items)


class RenamedAsset(unittest.TestCase):
    """#48: the updater accepts WhisperWriter-zhTW-<v>-app.msi and WhisperNib-<v>-app.msi."""

    def test_names(self):
        self.assertEqual(NEW('0.2.2', 'app'), 'WhisperNib-0.2.2-app.msi')
        self.assertEqual(updater.msi_asset_names('0.2.2', 'app'),
                         ('WhisperNib-0.2.2-app.msi', 'WhisperWriter-zhTW-0.2.2-app.msi'))

    def test_only_the_old_name(self):
        up = updater.pick_update([app_release('0.2.2', [OLD('0.2.2', 'app')])], '0.2.0', 'app')
        self.assertEqual(up.msi['name'], 'WhisperWriter-zhTW-0.2.2-app.msi')

    def test_only_the_new_name(self):
        up = updater.pick_update([app_release('0.2.2', [NEW('0.2.2', 'app')])], '0.2.0', 'app')
        self.assertEqual(up.msi['name'], 'WhisperNib-0.2.2-app.msi')

    def test_both_names_choose_the_new_one_whatever_the_listing_order(self):
        for names in ([OLD('0.2.2', 'app'), NEW('0.2.2', 'app')], [NEW('0.2.2', 'app'), OLD('0.2.2', 'app')]):
            up = updater.pick_update([app_release('0.2.2', names)], '0.2.0', 'app')
            self.assertEqual(up.msi['name'], 'WhisperNib-0.2.2-app.msi')
            self.assertEqual(up.sums['name'], 'SHA256SUMS.txt')

    def test_neither_name_is_an_error_not_up_to_date(self):
        rels = [app_release('0.2.2', [OLD('0.2.2', 'q8_0'), NEW('0.2.2', 'f16')])]
        with self.assertRaises(updater.UpdateError) as cm:
            updater.pick_update(rels, '0.2.0', 'app')
        msg = str(cm.exception)
        self.assertIn('win-v0.2.2', msg)
        self.assertIn('WhisperNib-0.2.2-app.msi', msg)
        self.assertIn('WhisperWriter-zhTW-0.2.2-app.msi', msg)

    def test_the_error_reaches_check_and_the_report(self):
        upd = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None)
        upd.list_releases = lambda: [app_release('0.2.2', [OLD('0.2.2', 'q8_0')])]
        with self.assertRaises(updater.UpdateError):
            upd.check()

    def test_other_variants_and_full_msis_with_either_prefix_are_not_picked(self):
        others = [OLD('0.2.2', 'q8_0'), NEW('0.2.2', 'q8_0'), OLD('0.2.2', 'f16'), NEW('0.2.2', 'f16'),
                  'WhisperNib-0.2.2-app.msi.sig', 'WhisperNib-0.2.2-app-x.msi', 'xWhisperNib-0.2.2-app.msi',
                  'WhisperNib-0.2.1-app.msi', 'WhisperNib-0.2.2-rc.1-app.msi', 'whispernib-0.2.2-app.msi']
        for variant in ('app', 'q8_0'):
            with self.subTest(variant=variant):
                rels = [app_release('0.2.2', others)]
                if variant == 'app':
                    with self.assertRaises(updater.UpdateError):
                        updater.pick_update(rels, '0.2.0', 'app')
                else:   # q8_0 is present (full MSI) and is taken only for a q8_0 install
                    self.assertEqual(updater.pick_update(rels, '0.2.0', 'q8_0').msi['name'],
                                     'WhisperNib-0.2.2-q8_0.msi')

    def test_a_full_msi_does_not_shadow_the_app_msi(self):
        names = [NEW('0.2.2', 'q8_0'), OLD('0.2.2', 'app'), NEW('0.2.2', 'f16')]
        up = updater.pick_update([app_release('0.2.2', names)], '0.2.0', 'app')
        self.assertEqual(up.msi['name'], 'WhisperWriter-zhTW-0.2.2-app.msi')

    def test_the_name_carries_the_releases_own_version(self):
        # an rc keeps its full version in the name; a bare x.y.z name does not match an rc release
        rc = app_release('0.2.2-rc.1', [NEW('0.2.2-rc.1', 'app')])
        self.assertEqual(updater.pick_update([rc], '0.2.0', 'app', 'beta').msi['name'],
                         'WhisperNib-0.2.2-rc.1-app.msi')
        bare = app_release('0.2.2-rc.1', [NEW('0.2.2', 'app')])
        with self.assertRaises(updater.UpdateError):
            updater.pick_update([bare], '0.2.0', 'app', 'beta')

    def test_a_valid_release_wins_over_a_broken_newer_one(self):
        rels = [app_release('0.2.3', [OLD('0.2.3', 'q8_0')], 10),
                app_release('0.2.2', [NEW('0.2.2', 'app')], 40)]
        self.assertEqual(updater.pick_update(rels, '0.2.0', 'app').version, '0.2.2')

    def test_a_release_still_uploading_or_without_sums_is_not_an_error(self):
        uploading = release('win-v0.2.2', asset(1, NEW('0.2.2', 'app'), state='starter'),
                            asset(2, 'SHA256SUMS.txt'))
        no_sums = app_release('0.2.3', [NEW('0.2.3', 'app')], sums=False)
        self.assertIsNone(updater.pick_update([uploading, no_sums], '0.2.0', 'app'))

    def test_nothing_newer_and_no_releases_are_still_up_to_date(self):
        self.assertIsNone(updater.pick_update([], '0.2.0', 'app'))
        broken_but_old = app_release('0.1.9', [OLD('0.1.9', 'q8_0')])
        self.assertIsNone(updater.pick_update([broken_but_old], '0.2.0', 'app'))


def tagged(tag, version, names, aid=100, sums=True):
    """A release under any tag name, with the given MSI names and (by default) SHA256SUMS.txt."""
    items = [asset(aid + i, n) for i, n in enumerate(names)]
    if sums:
        items.append(asset(aid + 9, 'SHA256SUMS.txt'))
    return release(tag, *items)


def both_app_names(version):
    return [NEW(version, 'app'), OLD(version, 'app')]


class NeutralTags(unittest.TestCase):
    """#32: vX.Y.Z / vX.Y.Z-rc.N are release tags too, next to win-vX.Y.Z (same rules, same assets)."""

    def test_a_v_tag_is_a_version_and_an_rc_only_on_beta(self):
        self.assertEqual(updater.tag_version('v0.3.0'), (0, 3, 0))
        self.assertEqual(updater.tag_version('v0.3.0', 'beta'), (0, 3, 0))
        self.assertEqual(updater.tag_version('v10.20.30'), (10, 20, 30))
        self.assertEqual(updater.tag_version('v0.3.0-rc.1', 'beta'), (0, 3, 0, 1))
        self.assertEqual(updater.tag_version('v10.20.30-rc.12', 'beta'), (10, 20, 30, 12))
        self.assertIsNone(updater.tag_version('v0.3.0-rc.1'))
        self.assertIsNone(updater.tag_version('v0.3.0-rc.1', 'stable'))
        self.assertIsNone(updater.tag_version('v0.3.0-rc.1', 'nonsense'))

    def test_other_tags_are_still_ignored_on_both_channels(self):
        # models-r32, a v tag without a patch number, a -beta suffix, and the odd tags this
        # repository already carries (v.1.0.1, v1.0.0 is a real vX.Y.Z and is not in this list)
        for tag in ('models-r32', 'models-whisper-turbo-zhtw-r3.2', 'v1.0', 'v0.3', 'v1', 'v0.3.0-beta',
                    'v0.3.0-beta.1', 'v0.3.0-rc', 'v0.3.0-rc.', 'v0.3.0-rc.x', 'v0.3.0-rc.1.2',
                    'v0.3.0.1', 'v.1.0.1', 'V0.3.0', 'vv0.3.0', 'v0.3.0 ', ' v0.3.0', 'xv0.3.0',
                    'win-v0.3', 'win-win-v0.3.0', 'win-0.3.0', '0.3.0', 'v-0.3.0', 'v0.3.0-rc.1-x'):
            for channel in ('stable', 'beta'):
                with self.subTest(tag=tag, channel=channel):
                    self.assertIsNone(updater.tag_version(tag, channel))

    def test_the_regexes_of_the_released_builds_are_still_there_untouched(self):
        # 0.1.3 / 0.1.4 carry TAG_RE and 0.2.0+ carry both (test_the_released_stable_regex_...):
        # the new accept-rule is separate constants, never an edit of these two
        self.assertEqual(updater.TAG_RE.pattern, r'^win-v(\d+)\.(\d+)\.(\d+)$')
        self.assertEqual(updater.RC_TAG_RE.pattern, r'^win-v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')

    def test_a_final_v_release_is_offered_with_the_usual_asset_names(self):
        rels = [tagged('v0.3.0', '0.3.0', both_app_names('0.3.0'))]
        up = updater.pick_update(rels, '0.2.4', 'app')
        self.assertEqual((up.version, up.tag), ('0.3.0', 'v0.3.0'))
        self.assertEqual(up.msi['name'], 'WhisperNib-0.3.0-app.msi')
        self.assertEqual(up.sums['name'], 'SHA256SUMS.txt')
        # the old asset name alone is still found (the rule of #48 is unchanged)
        only_old = [tagged('v0.3.0', '0.3.0', [OLD('0.3.0', 'app')])]
        self.assertEqual(updater.pick_update(only_old, '0.2.4', 'app').msi['name'],
                         'WhisperWriter-zhTW-0.3.0-app.msi')

    def test_a_v_rc_is_offered_on_beta_and_never_on_stable(self):
        rels = [tagged('v0.3.0-rc.1', '0.3.0-rc.1', both_app_names('0.3.0-rc.1'))]
        up = updater.pick_update(rels, '0.2.4', 'app', 'beta')
        self.assertEqual((up.version, up.tag), ('0.3.0-rc.1', 'v0.3.0-rc.1'))
        self.assertEqual(up.msi['name'], 'WhisperNib-0.3.0-rc.1-app.msi')
        self.assertIsNone(updater.pick_update(rels, '0.2.4', 'app'))
        self.assertIsNone(updater.pick_update(rels, '0.2.4', 'app', 'stable'))

    def test_an_installed_rc_gets_the_v_final_and_the_final_beats_its_rcs(self):
        rels = [tagged('v0.3.0-rc.2', '0.3.0-rc.2', both_app_names('0.3.0-rc.2'), 10),
                tagged('v0.3.0', '0.3.0', both_app_names('0.3.0'), 40),
                tagged('v0.3.0-rc.1', '0.3.0-rc.1', both_app_names('0.3.0-rc.1'), 70)]
        self.assertEqual(updater.pick_update(rels, '0.3.0-rc.1', 'app').version, '0.3.0')
        self.assertEqual(updater.pick_update(rels, '0.2.4', 'app', 'beta').version, '0.3.0')
        self.assertIsNone(updater.pick_update(rels, '0.3.0', 'app', 'beta'))

    def test_a_v_release_with_the_other_variants_only_is_an_error_like_a_win_v_one(self):
        rels = [tagged('v0.3.0', '0.3.0', [NEW('0.3.0', 'q8_0')])]
        with self.assertRaises(updater.UpdateError) as cm:
            updater.pick_update(rels, '0.2.4', 'app')
        self.assertIn('v0.3.0', str(cm.exception))

    def test_ordering_across_the_two_prefixes(self):
        order = ['win-v0.2.4', 'v0.3.0-rc.1', 'v0.3.0']
        versions = [updater.tag_version(t, 'beta') for t in order]
        self.assertEqual(updater.version_key(versions[0]) < updater.version_key(versions[1])
                         < updater.version_key(versions[2]), True)
        by_tag = {t: tagged(t, updater.version_str(updater.tag_version(t, 'beta')),
                            both_app_names(updater.version_str(updater.tag_version(t, 'beta'))), 10 * i)
                  for i, t in enumerate(order)}
        rels = list(by_tag.values())
        # on beta from the oldest, the newest wins, whatever the order of the list
        for listing in (rels, rels[::-1], [rels[1], rels[0], rels[2]]):
            self.assertEqual(updater.pick_update(listing, '0.2.3', 'app', 'beta').tag, 'v0.3.0')
        # stable skips the rc and still offers the final
        self.assertEqual(updater.pick_update(rels, '0.2.3', 'app').tag, 'v0.3.0')
        # without the final, beta is offered the v rc above the win-v final, stable nothing
        no_final = [by_tag['win-v0.2.4'], by_tag['v0.3.0-rc.1']]
        self.assertEqual(updater.pick_update(no_final, '0.2.3', 'app', 'beta').tag, 'v0.3.0-rc.1')
        self.assertEqual(updater.pick_update(no_final, '0.2.3', 'app').tag, 'win-v0.2.4')
        self.assertIsNone(updater.pick_update(no_final, '0.2.4', 'app'))
        self.assertEqual(updater.pick_update(no_final, '0.2.4', 'app', 'beta').tag, 'v0.3.0-rc.1')

    def test_a_win_v_rc_and_a_v_rc_of_different_numbers_order_by_number_not_by_prefix(self):
        rels = [tagged('win-v0.3.0-rc.2', '0.3.0-rc.2', both_app_names('0.3.0-rc.2'), 10),
                tagged('v0.3.0-rc.1', '0.3.0-rc.1', both_app_names('0.3.0-rc.1'), 40)]
        for listing in (rels, rels[::-1]):
            self.assertEqual(updater.pick_update(listing, '0.2.4', 'app', 'beta').tag, 'win-v0.3.0-rc.2')
        rels = [tagged('win-v0.3.0-rc.1', '0.3.0-rc.1', both_app_names('0.3.0-rc.1'), 10),
                tagged('v0.3.0-rc.2', '0.3.0-rc.2', both_app_names('0.3.0-rc.2'), 40)]
        for listing in (rels, rels[::-1]):
            self.assertEqual(updater.pick_update(listing, '0.2.4', 'app', 'beta').tag, 'v0.3.0-rc.2')

    def pair(self, version='0.3.0', v_names=None, mirror_names=None, v_sums=True, mirror_sums=True):
        v_names = both_app_names(version) if v_names is None else v_names
        mirror_names = both_app_names(version) if mirror_names is None else mirror_names
        return (tagged(f'v{version}', version, v_names, 10, v_sums),
                tagged(f'win-v{version}', version, mirror_names, 40, mirror_sums))

    def test_both_tags_of_one_version_are_one_offer_from_the_v_release(self):
        v, mirror = self.pair()
        for listing in ([v, mirror], [mirror, v]):
            with self.subTest(first=listing[0]['tag_name']):
                up = updater.pick_update(listing, '0.2.4', 'app')
                self.assertEqual((up.version, up.tag), ('0.3.0', 'v0.3.0'))
                self.assertEqual(up.msi['id'], 10)       # the v release's own asset, not the mirror's
                self.assertEqual(up.sums['id'], 19)
                self.assertEqual(up.html_url, 'https://github.com/x/y/releases/tag/v0.3.0')

    def test_a_version_that_has_both_tags_is_not_offered_to_the_installed_version(self):
        v, mirror = self.pair()
        for listing in ([v, mirror], [mirror, v]):
            for channel in ('stable', 'beta'):
                self.assertIsNone(updater.pick_update(listing, '0.3.0', 'app', channel))
                self.assertIsNone(updater.pick_update(listing, '0.3.1', 'app', channel))

    def test_the_answer_does_not_flip_with_the_order_the_api_lists_the_releases(self):
        v, mirror = self.pair()
        older = tagged('win-v0.2.4', '0.2.4', both_app_names('0.2.4'), 70)
        seen = set()
        for listing in ([v, mirror, older], [mirror, v, older], [older, mirror, v], [older, v, mirror],
                        [mirror, older, v], [v, older, mirror]):
            up = updater.pick_update(listing, '0.2.3', 'app')
            seen.add((up.version, up.tag, up.msi['id']))
        self.assertEqual(seen, {('0.3.0', 'v0.3.0', 10)})

    def test_both_tags_of_an_rc_are_one_offer_on_beta(self):
        v, mirror = self.pair('0.3.0-rc.1')
        for listing in ([v, mirror], [mirror, v]):
            up = updater.pick_update(listing, '0.2.4', 'app', 'beta')
            self.assertEqual((up.version, up.tag), ('0.3.0-rc.1', 'v0.3.0-rc.1'))
            self.assertIsNone(updater.pick_update(listing, '0.3.0-rc.1', 'app', 'beta'))
            self.assertIsNone(updater.pick_update(listing, '0.2.4', 'app', 'stable'))

    def test_the_mirror_is_taken_when_the_v_release_cannot_be_used(self):
        # the v release is still being published (no sums yet), a draft, or holds no app MSI
        # for this install: the mirror carries what the old updaters need, which is enough
        for label, v_kwargs in (('no sums', dict(v_sums=False)),
                                ('no app msi', dict(v_names=[NEW('0.3.0', 'q8_0')]))):
            v, mirror = self.pair(**v_kwargs)
            for listing in ([v, mirror], [mirror, v]):
                with self.subTest(label, first=listing[0]['tag_name']):
                    up = updater.pick_update(listing, '0.2.4', 'app')
                    self.assertEqual((up.tag, up.msi['id']), ('win-v0.3.0', 40))
        v, mirror = self.pair()
        v['draft'] = True
        self.assertEqual(updater.pick_update([v, mirror], '0.2.4', 'app').tag, 'win-v0.3.0')

    def test_a_broken_v_release_does_not_raise_while_the_mirror_is_good(self):
        v, mirror = self.pair(v_names=[NEW('0.3.0', 'q8_0')])
        self.assertEqual(updater.pick_update([v, mirror], '0.2.4', 'app').tag, 'win-v0.3.0')

    def test_two_broken_releases_of_one_version_name_the_v_release_whatever_the_order(self):
        v, mirror = self.pair(v_names=[NEW('0.3.0', 'q8_0')], mirror_names=[OLD('0.3.0', 'q8_0')])
        for listing in ([v, mirror], [mirror, v]):
            with self.assertRaises(updater.UpdateError) as cm:
                updater.pick_update(listing, '0.2.4', 'app')
            self.assertIn('v0.3.0', str(cm.exception))
            self.assertNotIn('win-v0.3.0', str(cm.exception))

    def test_a_newer_mirror_only_version_beats_an_older_pair(self):
        v, mirror = self.pair('0.3.0')
        newer = tagged('win-v0.3.1', '0.3.1', both_app_names('0.3.1'), 70)
        for listing in ([v, mirror, newer], [newer, mirror, v]):
            self.assertEqual(updater.pick_update(listing, '0.2.4', 'app').tag, 'win-v0.3.1')

    def test_check_lists_the_tags_it_sees_on_both_prefixes(self):
        v, mirror = self.pair()
        upd = updater.Updater(SENTINEL, '0.2.4', 'app', log=lambda m: None)
        upd.list_releases = lambda: [mirror, v, release('models-r32')]
        update, seen = upd.check()
        self.assertEqual(update.tag, 'v0.3.0')
        self.assertEqual(sorted(seen), ['v0.3.0', 'win-v0.3.0'])

    def test_checksum_lookup_is_by_the_chosen_name(self):
        data = b'msi bytes'
        digest = hashlib.sha256(data).hexdigest()
        both = f'{digest}  {NEW("0.2.2", "app")}\n{digest}  {OLD("0.2.2", "app")}\n'
        only_old = f'{digest}  {OLD("0.2.2", "app")}\n'
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'x.msi')
            with open(path, 'wb') as f:
                f.write(data)
            for name in (NEW('0.2.2', 'app'), OLD('0.2.2', 'app')):
                updater.verify_sha256(path, both, name)      # listed under both names: either passes
            updater.verify_sha256(path, only_old, OLD('0.2.2', 'app'))
            with self.assertRaises(updater.UpdateError) as cm:      # the new name is not listed
                updater.verify_sha256(path, only_old, NEW('0.2.2', 'app'))
            self.assertIn(NEW('0.2.2', 'app'), str(cm.exception))

    def test_download_verifies_the_new_name(self):
        data = b'M' * 64
        digest = hashlib.sha256(data).hexdigest()
        name = NEW('0.2.2', 'app')
        msi = asset(1, name, size=len(data))
        sums = asset(2, 'SHA256SUMS.txt')
        upd = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None)
        upd._sums_text = lambda a: f'{digest}  {name}\n'
        upd.open_asset = lambda a: _Reply(data)
        with tempfile.TemporaryDirectory() as d:
            final = upd.fetch_verified(msi, sums, os.path.join(d, name), need=0,
                                       disk_usage=lambda p: SimpleNamespace(free=10 ** 12))
            with open(final, 'rb') as f:
                self.assertEqual(f.read(), data)
            upd._sums_text = lambda a: f'{digest}  {OLD("0.2.2", "app")}\n'     # only the other name listed
            with self.assertRaises(updater.UpdateError):
                upd.fetch_verified(msi, sums, os.path.join(d, 'y.msi'), need=0,
                                   disk_usage=lambda p: SimpleNamespace(free=10 ** 12))
            self.assertEqual(os.listdir(d), [name])


class _Reply(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Checksums(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'a.msi')
        with open(self.path, 'wb') as f:
            f.write(b'msi bytes')
        self.digest = hashlib.sha256(b'msi bytes').hexdigest()

    def test_match(self):
        sums = f'{self.digest.upper()}  a.msi\n00  other.msi\n'
        self.assertEqual(updater.verify_sha256(self.path, sums, 'a.msi'), self.digest)

    def test_star_form(self):
        self.assertEqual(updater.verify_sha256(self.path, f'{self.digest} *a.msi', 'a.msi'), self.digest)

    def test_mismatch_and_missing(self):
        with self.assertRaises(updater.UpdateError):
            updater.verify_sha256(self.path, f'{"0" * 64}  a.msi', 'a.msi')
        with self.assertRaises(updater.UpdateError):
            updater.verify_sha256(self.path, f'{self.digest}  b.msi', 'a.msi')

    def test_same_parser_as_ci(self):
        import ci
        text = 'AB  a.bin\ncd *b.bin\n\n# comment\n'
        self.assertEqual(updater.parse_sums(text), ci.parse_sums(text))


class RedirectHeaders(unittest.TestCase):
    H = {'Authorization': 'Bearer x', 'Accept': 'application/octet-stream', 'User-Agent': 'u'}

    def test_leaving_api_github_drops_authorization(self):
        for target in ('https://objects.githubusercontent.com/github-production-release-asset/1?sig=x',
                       'https://release-assets.githubusercontent.com/x',
                       'https://api.github.com.evil.example/x',
                       'http://api.github.com/x',        # downgrade to http
                       'https://localhost/x'):
            got = updater.redirect_headers('https://api.github.com/repos/x/y/releases/assets/1', target, self.H)
            self.assertNotIn('Authorization', got, target)
            self.assertEqual(got['Accept'], 'application/octet-stream', 'other headers kept')

    def test_staying_on_api_github_keeps_it(self):
        got = updater.redirect_headers('https://api.github.com/a', 'https://API.github.com/b', self.H)
        self.assertEqual(got['Authorization'], 'Bearer x')


# --- a local stand-in for api.github.com -----------------------------------------------------

class FakeGitHub:
    """
    127.0.0.1: /repos/<repo>/releases and /releases/assets/<id> (302 to `localhost`, a
    different host name, like GitHub's redirect to its object storage). Records the
    Authorization header every request arrived with.
    """

    def __init__(self, msi_bytes=b'M' * 3000, list_status=200):
        self.msi = msi_bytes
        self.list_status = list_status
        self.seen = []            # (host:port, path, Authorization or None)
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.seen.append((self.headers.get('Host'), self.path, self.headers.get('Authorization')))
                outer.route(self)

        self.api = http.server.HTTPServer(('127.0.0.1', 0), H)
        self.storage = http.server.HTTPServer(('127.0.0.1', 0), H)
        for s in (self.api, self.storage):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.api.server_address[1]}'
        self.sums = f'{hashlib.sha256(self.msi).hexdigest()}  WhisperWriter-zhTW-0.1.3-q8_0.msi\n'.encode()
        self.releases = [
            release('models-r32', asset(1, 'ggml-breeze-turbo-r32-q8_0.bin')),
            release('win-v0.1.3', asset(11, 'WhisperWriter-zhTW-0.1.3-q8_0.msi', len(self.msi)),
                    asset(12, 'WhisperWriter-zhTW-0.1.3-f16.msi', 99), asset(13, 'SHA256SUMS.txt', len(self.sums))),
            full_release('0.1.2', 20),
        ]

    def close(self):
        for s in (self.api, self.storage):
            s.shutdown()
            s.server_close()

    def route(self, h):
        path = h.path
        if path.startswith('/repos/iblislin/whisper-nib/releases?'):
            if self.list_status != 200:
                h.send_response(self.list_status)
                h.end_headers()
                h.wfile.write(b'{"message": "Bad credentials"}')
                return
            self._send(h, json.dumps(self.releases).encode(), 'application/json')
        elif path.startswith('/repos/iblislin/whisper-nib/releases/assets/'):
            aid = path.rsplit('/', 1)[1]
            h.send_response(302)
            h.send_header('Location', f'http://localhost:{self.storage.server_address[1]}/blob/{aid}?sig=abc')
            h.end_headers()
        elif path.startswith('/blob/11'):
            self._send(h, self.msi, 'application/octet-stream')
        elif path.startswith('/blob/13'):
            self._send(h, self.sums, 'application/octet-stream')
        else:
            h.send_response(404)
            h.end_headers()

    @staticmethod
    def _send(h, body, ctype):
        h.send_response(200)
        h.send_header('Content-Type', ctype)
        h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        h.wfile.write(body)


class AgainstFakeGitHub(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.addCleanup(self.gh.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, 'updates')
        self.logged = []
        self.upd = updater.Updater(SENTINEL, '0.1.2', 'q8_0', sources=TOKEN_SOURCES, log=self.logged.append, api_base=self.gh.base)

    def plenty_of_disk(self, _):
        return SimpleNamespace(free=10 ** 12)

    def test_check_picks_0_1_3(self):
        update, tags = self.upd.check()
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(tags, ['win-v0.1.3', 'win-v0.1.2'])
        self.assertEqual(self.gh.seen[0][2], f'Bearer {SENTINEL}', 'control: the API request carries the token')

    def test_download_redirect_strips_token_and_verifies(self):
        update, _ = self.upd.check()
        os.makedirs(self.dest)
        for old in ('WhisperWriter-zhTW-0.1.1-q8_0.msi', 'x.msi.part', 'keep.txt'):
            with open(os.path.join(self.dest, old), 'wb') as f:
                f.write(b'old')
        progress = []
        path = self.upd.download(update, self.dest, progress=lambda d, t: progress.append((d, t)),
                                 disk_usage=self.plenty_of_disk)
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), self.gh.msi)
        self.assertEqual(sorted(os.listdir(self.dest)), ['WhisperWriter-zhTW-0.1.3-q8_0.msi', 'keep.txt'],
                         'only the newest MSI is kept')
        self.assertEqual(progress[-1], (len(self.gh.msi), len(self.gh.msi)))
        api_port = str(self.gh.api.server_address[1])
        asset_reqs = [s for s in self.gh.seen if '/releases/assets/' in s[1]]
        blob_reqs = [s for s in self.gh.seen if s[1].startswith('/blob/')]
        self.assertEqual(len(asset_reqs), 2)
        self.assertEqual(len(blob_reqs), 2)
        for host, _, auth in asset_reqs:
            self.assertTrue(host.endswith(api_port))
            self.assertEqual(auth, f'Bearer {SENTINEL}')
        for host, _, auth in blob_reqs:
            self.assertTrue(host.startswith('localhost:'))
            self.assertIsNone(auth, 'the redirect target never sees the token')

    def test_plain_urllib_would_have_leaked_it(self):
        """The reason open_url follows redirects itself (measured, not assumed)."""
        import urllib.request
        req = urllib.request.Request(f'{self.gh.base}/repos/iblislin/whisper-nib/releases/assets/13',
                                     headers={'Authorization': f'Bearer {SENTINEL}'})
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10).read()
        self.assertEqual(self.gh.seen[-1][2], f'Bearer {SENTINEL}')

    def test_a_fast_download_is_reported_at_its_start_and_its_end_only(self):
        self.gh.msi = b'M' * (9 * updater.CHUNK + 5)
        self.gh.releases[1]['assets'][0]['size'] = size = len(self.gh.msi)
        self.gh.sums = f'{hashlib.sha256(self.gh.msi).hexdigest()}  WhisperWriter-zhTW-0.1.3-q8_0.msi\n'.encode()
        update, _ = self.upd.check()
        seen = []
        with mock.patch.object(updater, 'REPORT_INTERVAL_S', 3600):
            self.upd.download(update, self.dest, disk_usage=self.plenty_of_disk,
                              progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(seen, [(updater.CHUNK, size), (size, size)])

    def test_a_download_that_stops_early_says_how_far_it_came(self):
        # in the page's megabytes (#143); the exact bytes are in the log
        update, _ = self.upd.check()
        update.msi = dict(update.msi, size=109_800_000)
        with self.assertRaisesRegex(updater.UpdateError, '下載不完整：0.0 / 109.8 MB'):
            self.upd.download(update, self.dest, disk_usage=self.plenty_of_disk)
        self.assertTrue([m for m in self.logged if f'{len(self.gh.msi)} of 109800000 bytes' in m], self.logged)
        self.assertEqual(os.listdir(self.dest), [])

    def test_checksum_mismatch_leaves_nothing(self):
        self.gh.sums = f'{"0" * 64}  WhisperWriter-zhTW-0.1.3-q8_0.msi\n'.encode()
        update, _ = self.upd.check()
        with self.assertRaises(updater.UpdateError):
            self.upd.download(update, self.dest, disk_usage=self.plenty_of_disk)
        self.assertEqual(os.listdir(self.dest), [])

    def test_cancel_leaves_nothing(self):
        update, _ = self.upd.check()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(updater.Cancelled):
            self.upd.download(update, self.dest, cancel=cancel, disk_usage=self.plenty_of_disk)
        self.assertEqual(os.listdir(self.dest), [])

    def test_cancel_mid_download(self):
        self.gh.msi = b'M' * (3 * updater.CHUNK)
        self.gh.releases[1]['assets'][0]['size'] = len(self.gh.msi)
        self.gh.sums = f'{hashlib.sha256(self.gh.msi).hexdigest()}  WhisperWriter-zhTW-0.1.3-q8_0.msi\n'.encode()
        update, _ = self.upd.check()
        cancel = threading.Event()
        with self.assertRaises(updater.Cancelled):
            self.upd.download(update, self.dest, cancel=cancel, disk_usage=self.plenty_of_disk,
                              progress=lambda d, t: cancel.set())
        self.assertEqual(os.listdir(self.dest), [])

    def test_not_enough_disk_downloads_nothing(self):
        update, _ = self.upd.check()
        n = len(self.gh.seen)
        with self.assertRaises(updater.UpdateError) as cm:
            self.upd.download(update, self.dest, disk_usage=lambda _: SimpleNamespace(free=1000))
        self.assertIn('磁碟空間不足', str(cm.exception))
        self.assertEqual(len(self.gh.seen), n, 'no request after the disk check failed')

    def test_http_error_is_reported_without_the_token(self):
        self.gh.list_status = 401
        with self.assertRaises(updater.UpdateError) as cm:
            self.upd.check()
        self.assertIn('401', str(cm.exception))
        self.assertNotIn(SENTINEL, str(cm.exception))

    def test_token_never_logged(self):
        """Every path, success and failure, with stdout/stderr captured as well."""
        out = io.StringIO()
        errors = []
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            upd = updater.Updater(SENTINEL, '0.1.2', 'q8_0', sources=TOKEN_SOURCES, api_base=self.gh.base)   # log=print
            update, _ = upd.check()
            upd.download(update, self.dest, disk_usage=self.plenty_of_disk)
            print(repr(upd), repr(update))
            self.gh.list_status = 401
            try:
                upd.check()
            except updater.UpdateError as e:
                errors.append(str(e))
            dead = updater.Updater(SENTINEL, '0.1.2', 'q8_0', sources=TOKEN_SOURCES, api_base='http://127.0.0.1:9')
            try:
                dead.check()
            except updater.UpdateError as e:
                errors.append(str(e))
            done = threading.Event()
            updater.Worker(lambda: 1 / 0, lambda r, e: (errors.append(str(e)), done.set())).start()
            done.wait(5)
        text = out.getvalue() + '\n'.join(errors)
        self.assertIn('updater: checking', text, 'control: the log was captured')
        self.assertEqual(len(errors), 3)
        self.assertNotIn(SENTINEL, text)


class RejectingGitHub(FakeGitHub):
    """
    FakeGitHub whose API host answers `token_status` to a request that carries Authorization
    and `anon_status` to one that does not (None: the normal route); the storage host never
    looks at the header.
    """

    def __init__(self, token_status=None, anon_status=None, **kw):
        super().__init__(**kw)
        self.token_status = token_status
        self.anon_status = anon_status

    def route(self, h):
        if h.server is self.api:
            status = self.token_status if h.headers.get('Authorization') else self.anon_status
            if status is not None:
                h.send_response(status)
                h.send_header('Content-Length', '0')
                h.end_headers()
                return
        super().route(h)


class TokenRejected(unittest.TestCase):
    """Issue #39: a 401/403 on a request that carried the token is retried once without it."""

    def start(self, **kw):
        self.gh = RejectingGitHub(**kw)
        self.addCleanup(self.gh.close)
        self.logged = []
        self.upd = updater.Updater(SENTINEL, '0.1.2', 'q8_0', sources=TOKEN_SOURCES, log=self.logged.append,
                                   api_base=self.gh.base)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def api_auths(self, prefix):
        return [auth for host, path, auth in self.gh.seen
                if path.startswith(prefix) and host.endswith(str(self.gh.api.server_address[1]))]

    def fallback_lines(self):
        return [m for m in self.logged if 'update token rejected' in m]

    def test_200_is_not_retried(self):
        self.start()
        update, _ = self.upd.check()
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(self.api_auths('/repos/'), [f'Bearer {SENTINEL}'], 'one request, with the token')
        self.assertEqual(self.fallback_lines(), [])

    def test_401_then_200_uses_the_tokenless_answer(self):
        self.start(token_status=401)
        update, tags = self.upd.check()
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(tags, ['win-v0.1.3', 'win-v0.1.2'])
        self.assertEqual(self.api_auths('/repos/'), [f'Bearer {SENTINEL}', None],
                         'first with the token, then once without any Authorization header')
        self.assertEqual(self.fallback_lines(), ['updater: update token rejected (401); retrying without it'])

    def test_403_then_200(self):
        self.start(token_status=403)
        update, _ = self.upd.check()
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(self.api_auths('/repos/'), [f'Bearer {SENTINEL}', None])
        self.assertEqual(self.fallback_lines(), ['updater: update token rejected (403); retrying without it'])

    def test_401_then_404_is_the_existing_error(self):
        self.start(token_status=401, anon_status=404)
        with self.assertRaises(updater.UpdateError) as cm:
            self.upd.check()
        self.assertIn('404', str(cm.exception), 'the token-less answer is the error shown')
        self.assertNotIn(SENTINEL, str(cm.exception))
        self.assertEqual(len(self.api_auths('/repos/')), 2, 'retried once, not more')

    def test_401_both_ways_is_the_existing_error(self):
        self.start(token_status=401, anon_status=401)
        with self.assertRaises(updater.UpdateError) as cm:
            self.upd.check()
        self.assertIn('401', str(cm.exception))
        self.assertEqual(len(self.api_auths('/repos/')), 2)

    def test_other_statuses_are_not_retried(self):
        for status in (404, 500):
            with self.subTest(status=status):
                self.start(token_status=status)
                with self.assertRaises(updater.UpdateError):
                    self.upd.check()
                self.assertEqual(self.api_auths('/repos/'), [f'Bearer {SENTINEL}'])
                self.assertEqual(self.fallback_lines(), [])

    def test_asset_download_retries_without_the_token_and_the_redirect_has_none(self):
        self.start()
        update, _ = self.upd.check()        # a normal check first, with the token
        self.gh.token_status = 401          # the token expires before the download
        self.gh.seen.clear()
        del self.logged[:]
        path = self.upd.download(update, os.path.join(self.tmp.name, 'updates'),
                                 disk_usage=lambda _: SimpleNamespace(free=10 ** 12))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), self.gh.msi)
        # SHA256SUMS.txt and the MSI each: 401 with the token, then the token-less 302 -> blob
        self.assertEqual(self.api_auths('/repos/'), [f'Bearer {SENTINEL}', None] * 2)
        blob = [auth for _, p, auth in self.gh.seen if p.startswith('/blob/')]
        self.assertEqual(blob, [None, None], 'the redirect target never sees a token')
        self.assertEqual(len(self.fallback_lines()), 2)

    def test_a_rejection_on_the_redirect_target_is_not_a_token_fallback(self):
        """The storage host never gets the token, so its 403 says nothing about the token."""
        self.start()
        update, _ = self.upd.check()
        self.gh.seen.clear()
        del self.logged[:]
        orig = self.gh.route

        def route(h):
            if h.path.startswith('/blob/'):
                h.send_response(403)
                h.send_header('Content-Length', '0')
                h.end_headers()
                return
            orig(h)
        self.gh.route = route
        with self.assertRaises(updater.UpdateError):
            self.upd.open_asset(update.msi)
        self.assertEqual(self.fallback_lines(), [])
        self.assertEqual(len([1 for _, p, _ in self.gh.seen if p.startswith('/blob/')]), 1)

    def test_the_log_never_holds_the_token(self):
        for status in (401, 403):
            self.start(token_status=status)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                upd = updater.Updater(SENTINEL, '0.1.2', 'q8_0', sources=TOKEN_SOURCES, api_base=self.gh.base)  # log=print
                upd.check()
            text = out.getvalue()
            self.assertIn('update token rejected', text, 'control: the fallback line was captured')
            self.assertNotIn(SENTINEL, text)
            self.assertNotIn(SENTINEL, '\n'.join(self.logged))


# --- availability, build facts ---------------------------------------------------------------

class Availability(unittest.TestCase):
    def test_reasons(self):
        info = {'version': '0.1.3'}
        self.assertEqual(updater.availability(False, info, 'q8_0'), (False, 'not a frozen build'))
        self.assertEqual(updater.availability(True, {}, 'q8_0'), (False, 'build version unknown'))
        self.assertEqual(updater.availability(True, info, None), (False, 'installed variant unknown'))
        self.assertEqual(updater.availability(True, info, 'f16'), (True, 'enabled'),
                         'no token is needed (#44)')

    def make_bundle(self, token):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        internal = os.path.join(tmp.name, '_internal')
        os.makedirs(os.path.join(tmp.name, 'models'))
        os.makedirs(internal)
        with open(os.path.join(internal, 'build-info.json'), 'w', encoding='utf-8') as f:
            json.dump({'version': '0.1.3', 'commit': 'abc'}, f)
        with open(os.path.join(tmp.name, 'models', 'variant.txt'), 'w', encoding='utf-8') as f:
            f.write('f16\n')
        if token is not None:
            with open(os.path.join(internal, 'update-token'), 'w', encoding='utf-8') as f:
                f.write(token + '\n')
        return tmp.name, internal

    def from_env(self, token):
        install, internal = self.make_bundle(token)
        logged = []
        with mock.patch('whispernib.app_paths.bundle_dir', return_value=internal), \
                mock.patch('whispernib.app_paths.install_dir', return_value=install):
            upd, reason = updater.from_environment(log=logged.append, frozen=True)
            state = updater.token_state(frozen=True)
        return upd, reason, logged, state

    def test_no_token_file_is_the_normal_build(self):
        upd, reason, logged, state = self.from_env(None)
        self.assertIsNotNone(upd, 'the updater is enabled without a token (#44)')
        self.assertEqual(reason, 'enabled')
        self.assertEqual((upd.installed, upd.variant), ('0.1.3', 'f16'))
        self.assertEqual(state, 'absent')
        self.assertFalse([m for m in logged if 'token' in m])

    def test_a_stray_token_file_is_reported_but_never_used(self):
        upd, reason, logged, state = self.from_env(SENTINEL)
        self.assertIsNotNone(upd)
        self.assertEqual(state, 'present', 'CI asserts absent, so a token file cannot slip back in')
        self.assertIsNone(upd._token, 'the token file is not read into the updater')
        self.assertNotIn(SENTINEL, '\n'.join(logged) + repr(upd))

    def test_the_build_ships_no_token_file(self):
        workflow = read_repo_file('.github', 'workflows', 'windows-msi.yml')
        spec = read_repo_file('packaging', 'windows', 'whisperwriter.spec')
        for name, text in (('windows-msi.yml', workflow), ('whisperwriter.spec', spec)):
            for needle in ('WW_UPDATE_TOKEN', 'ww-secret'):
                self.assertNotIn(needle, text, f'{name} still mentions {needle}')
        self.assertNotIn('update-token', spec, 'the spec does not bundle a token file')
        self.assertNotIn("-Filter 'update-token'", workflow)
        self.assertIn('WW_BUILD_INFO', spec, 'control: the spec text was read')

    def test_not_frozen(self):
        upd, reason = updater.from_environment(log=lambda m: None, frozen=False)
        self.assertEqual((upd, reason), (None, 'not a frozen build'))

    # rc.5 item 22: the app-only MSI is the one an update fetches

    def test_the_updater_always_fetches_the_app_only_msi(self):
        upd, _reason, _logged, _state = self.from_env(SENTINEL)     # an f16 install
        self.assertEqual((upd.variant, upd.fetch_variant), ('f16', 'app'))
        self.assertEqual(updater.APP_VARIANT, 'app')
        rels = [full_release('0.2.0', 10, variants=('q8_0', 'f16', 'app')),
                full_release('0.1.9', 40, variants=('q8_0', 'f16'))]
        upd.list_releases = lambda: rels
        update, _tags = upd.check()
        self.assertEqual(update.msi['name'], 'WhisperWriter-zhTW-0.2.0-app.msi')

    def test_a_release_without_the_app_only_msi_is_not_offered(self):
        upd, *_ = self.from_env(SENTINEL)
        upd.list_releases = lambda: [full_release('0.2.0', 10, variants=('q8_0', 'f16'))]
        # not "up to date": the release is complete and the asset is missing (#48)
        with self.assertRaises(updater.UpdateError) as cm:
            upd.check()
        self.assertIn('WhisperNib-0.2.0-app.msi', str(cm.exception))
        self.assertIn('WhisperWriter-zhTW-0.2.0-app.msi', str(cm.exception))

    def test_an_app_only_install_is_a_known_variant(self):
        self.assertEqual(updater.availability(True, {'version': '0.2.0'}, 'app'), (True, 'enabled'))

    def test_an_explicit_fetch_variant_overrides_nothing_by_default(self):
        self.assertEqual(updater.Updater('t', '0.1.3', 'q8_0').fetch_variant, 'q8_0')

    def test_the_model_client_needs_nothing_else(self):
        install, internal = self.make_bundle(SENTINEL)
        os.remove(os.path.join(internal, 'build-info.json'))
        os.remove(os.path.join(install, 'models', 'variant.txt'))
        logged = []
        with mock.patch('whispernib.app_paths.bundle_dir', return_value=internal), \
                mock.patch('whispernib.app_paths.install_dir', return_value=install):
            client, reason = updater.client_from_environment(log=logged.append, frozen=True)
        self.assertIsNotNone(client)
        self.assertEqual(reason, 'enabled')
        self.assertNotIn(SENTINEL, '\n'.join(logged) + repr(client))

    def test_the_model_client_works_without_a_token_in_a_frozen_build(self):
        install, internal = self.make_bundle(None)
        logged = []
        with mock.patch('whispernib.app_paths.bundle_dir', return_value=internal), \
                mock.patch('whispernib.app_paths.install_dir', return_value=install):
            client, reason = updater.client_from_environment(log=logged.append, frozen=True)
        self.assertIsNotNone(client)
        self.assertEqual(reason, 'enabled')
        self.assertIsNone(client._token)
        self.assertEqual(logged, [])

    def test_a_source_run_has_a_model_client_without_a_token(self):
        # #154: the models releases are public; only the frozen-build gate kept a source run out
        logged = []
        client, reason = updater.client_from_environment(log=logged.append, frozen=False)
        self.assertIsNotNone(client)
        self.assertEqual(reason, 'enabled')
        self.assertIsNone(client._token)
        self.assertEqual(logged, [])

    def test_the_program_updates_itself_never_on_a_source_run_whatever_the_files_say(self):
        # #154: the model client of a source run is not the door to the program's own update.
        # Even where a build's own files are all there (version, variant), a run that is not
        # frozen has no updater, and the model client of that very run exists.
        install, internal = self.make_bundle(None)
        logged = []
        with mock.patch('whispernib.app_paths.bundle_dir', return_value=internal), \
                mock.patch('whispernib.app_paths.install_dir', return_value=install):
            self.assertEqual(updater.from_environment(log=logged.append, frozen=False),
                             (None, 'not a frozen build'))
            self.assertIsNotNone(updater.client_from_environment(log=logged.append,
                                                                 frozen=False)[0])
        self.assertEqual(updater.availability(False, {'version': '0.1.3'}, 'app'),
                         (False, 'not a frozen build'))
        self.assertEqual(logged, ['updater: disabled (not a frozen build)'])

    def test_updates_dir(self):
        self.assertEqual(updater.updates_dir({'LOCALAPPDATA': r'C:\Users\u\AppData\Local'}),
                         os.path.join(r'C:\Users\u\AppData\Local', 'WhisperNib', 'updates'))


# --- installing: msiexec started by the app, which then ends (#77) ---------------------------

MSI = r"C:\Users\O'Brien Lin\AppData\Local\WhisperWriter\updates\WhisperNib-0.2.2-app.msi"
MSI_LOG = r"C:\Users\O'Brien Lin\AppData\Roaming\WhisperWriter\logs\msiexec-update.log"


def utf16_log(*lines):
    """A verbose msiexec log as current Windows writes it: UTF-16LE with a BOM."""
    return ('\r\n'.join(lines) + '\r\n').encode('utf-16')


class Installer(unittest.TestCase):
    def test_the_exact_msiexec_argv(self):
        argv = updater.install_command(MSI, MSI_LOG, system_dir=r'C:\Windows\System32')
        self.assertEqual(argv, [r'C:\Windows\System32\msiexec.exe', '/i', MSI, '/passive',
                                '/norestart', '/l*v', MSI_LOG, 'WWRELAUNCH=1'])
        self.assertEqual(updater.RELAUNCH_PROPERTY, 'WWRELAUNCH')

    def test_msiexec_comes_from_system32_never_from_path(self):
        env = {'SystemRoot': r'D:\Win', 'PATH': r'C:\evil'}
        self.assertEqual(updater.system32_dir(env, platform='linux'), r'D:\Win\System32')
        self.assertEqual(updater.system32_dir({'WINDIR': 'E:\\W\\'}, platform='linux'), r'E:\W\System32')
        self.assertEqual(updater.system32_dir({}, platform='linux'), r'C:\Windows\System32')
        self.assertEqual(updater.install_command(MSI, MSI_LOG, system_dir='X:\\S\\')[0], r'X:\S\msiexec.exe')

    def test_launch_is_detached_and_falls_back_without_breakaway(self):
        calls = []

        def popen(cmd, creationflags, **kw):
            calls.append((cmd, creationflags, kw))
            if creationflags & 0x01000000:
                raise PermissionError('access denied')
            return SimpleNamespace(pid=7)

        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, 'msiexec.exe')
            open(exe, 'wb').close()
            argv = [exe, '/i', 'a.msi']
            self.assertEqual(updater.launch_installer(argv, popen=popen).pid, 7)
        self.assertEqual([c[0] for c in calls], [argv, argv])
        self.assertFalse(calls[1][1] & 0x01000000)
        self.assertNotIn('shell', calls[0][2])

    def test_the_installer_starts_at_normal_priority_in_both_attempts(self):
        # #100: msiexec and the program its MSI relaunches must not inherit a below-normal class.
        calls = []

        def popen(cmd, creationflags, **kw):
            calls.append(creationflags)
            if creationflags & 0x01000000:
                raise PermissionError('access denied')
            return SimpleNamespace(pid=7)

        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, 'msiexec.exe')
            open(exe, 'wb').close()
            updater.launch_installer([exe, '/i', 'a.msi'], popen=popen)
        self.assertEqual(len(calls), 2)
        for flags in calls:
            self.assertEqual(flags & 0x00000020, 0x00000020, hex(flags))

    def test_a_missing_msiexec_is_not_retried(self):
        def popen(cmd, creationflags, **kw):
            raise FileNotFoundError(cmd[0])
        with self.assertRaises(FileNotFoundError):
            updater.launch_installer(['/nonexistent/msiexec.exe'], popen=popen)

    def test_elevated_the_installer_goes_through_the_shell_with_runas(self):
        # #159: an unelevated msiexec cannot relaunch a program that has the RUNASADMIN layer
        # (CreateProcess -> 740), so then msiexec itself is started elevated.
        calls = []
        process = SimpleNamespace(pid=8, poll=lambda: None)

        def start(answer):
            return updater.launch_installer(
                argv, popen=lambda *a, **kw: self.fail('Popen'), elevate=True,
                system=SimpleNamespace(shell_start=lambda *a, **kw: calls.append((a, kw)) or answer))
        argv = [r'C:\Windows\System32\msiexec.exe', '/i', r'C:\a b\x.msi', 'WWRELAUNCH=1']
        self.assertIs(start(process), process, 'its end can be seen (#211)')
        (exe, params, cwd), kw = calls[0]
        self.assertEqual(exe, argv[0])
        self.assertEqual(params, '/i "C:\\a b\\x.msi" WWRELAUNCH=1')
        self.assertEqual(kw, {'verb': 'runas'})
        self.assertFalse(hasattr(start(None), 'poll'), 'no handle from the shell')

    def test_elevation_is_needed_only_with_the_layer_and_an_unelevated_process(self):
        from test_run_as_admin import EXE, FakeSystem, FakeWinreg
        layer = FakeWinreg({EXE: ('~ RUNASADMIN', 1)})

        def needs(winreg, elevated, platform='win32', frozen=True):
            return updater.installer_needs_elevation(
                frozen=frozen, platform=platform, executable=EXE,
                system=FakeSystem(elevated=elevated), winreg=winreg)
        self.assertTrue(needs(layer, elevated=False))
        self.assertFalse(needs(layer, elevated=True))
        self.assertFalse(needs(FakeWinreg(), elevated=False))
        self.assertFalse(needs(layer, elevated=False, platform='linux'))
        self.assertFalse(needs(layer, elevated=False, frozen=False))

    def test_pending_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = updater.write_pending(tmp, '0.2.2', '0.2.1', MSI, MSI_LOG, now=1000.0)
            self.assertEqual(path, os.path.join(tmp, 'pending-update.json'))
            with open(path, encoding='utf-8') as f:
                self.assertEqual(json.load(f), {'version': '0.2.2', 'from_version': '0.2.1',
                                                'msi': MSI, 'msi_log': MSI_LOG, 'started': 1000.0})
            self.assertEqual(os.listdir(tmp), ['pending-update.json'], 'no temporary file left')
            updater.drop_pending(tmp)
            self.assertEqual(os.listdir(tmp), [])

    def test_log_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, 'm.log')
            with open(log, 'wb') as f:
                f.write(utf16_log(
                    'MSI (s) (10:20) [12:00:01:000]: Doing action: InstallValidate',
                    'MSI (s) (10:20) [12:00:09:000]: Product: WhisperNib (app) -- Installation failed.',
                    'MSI (s) (10:20) [12:00:09:000]: Windows Installer installed the product. Product '
                    'Name: WhisperNib (app). Installation success or error status: 1603.',
                    'MSI (c) (30:40) [12:00:09:100]: MainEngineThread is returning 1603'))
            self.assertEqual(updater.msiexec_log_status(log), 1603)
            with open(log, 'wb') as f:          # ANSI, an older Windows
                f.write(b'... Installation success or error status: 0.\r\nMainEngineThread is returning 0\r\n')
            self.assertEqual(updater.msiexec_log_status(log), 0)
            with open(log, 'wb') as f:          # still running: no final status
                f.write(utf16_log('MSI (s) (10:20) [12:00:01:000]: Doing action: InstallFiles'))
            self.assertIsNone(updater.msiexec_log_status(log))
        self.assertIsNone(updater.msiexec_log_status(os.path.join('/nonexistent', 'm.log')))
        self.assertIsNone(updater.msiexec_log_status(None))
        # the later of the two lines wins
        self.assertEqual(updater.msiexec_log_status_text(
            'MainEngineThread is returning 1602\nInstallation success or error status: 0.'), 0)

    def test_outcome_decision_table(self):
        pending = {'version': '0.2.2', 'from_version': '0.2.1', 'msi_log': 'L', 'started': 1000.0}
        stale = 1000.0 + updater.PENDING_STALE_S + 1
        cases = [
            # installed now, log status, now -> outcome
            ('0.2.2', None, 1001.0, {'version': '0.2.2', 'exit_code': 0}),     # relaunched, log not final
            ('0.2.2', 1603, 1001.0, {'version': '0.2.2', 'exit_code': 0}),     # the version decides first
            ('0.2.2', 3010, 1001.0, {'version': '0.2.2', 'exit_code': 3010}),  # ... but a restart is due (#130)
            ('0.2.2', 1641, 1001.0, {'version': '0.2.2', 'exit_code': 1641}),
            ('0.2.1', 1603, 1001.0, {'version': '0.2.2', 'exit_code': 1603}),
            ('0.2.1', 1602, 1001.0, {'version': '0.2.2', 'exit_code': 1602}),
            ('0.2.1', None, 1001.0, None),                                      # msiexec may still run
            ('0.2.1', None, stale, {'version': '0.2.2', 'exit_code': '?'}),
            (None, None, stale, {'version': '0.2.2', 'exit_code': '?'}),
        ]
        for installed, status, now, expected in cases:
            with self.subTest(installed=installed, status=status, now=now):
                self.assertEqual(updater.pending_outcome(pending, installed, now=now,
                                                         log_status=lambda _p: status), expected)
        ok, msg = updater.describe_result({'version': '0.2.2', 'exit_code': '?'})
        self.assertFalse(ok)

    def test_the_start_after_a_failed_update_is_decided_at_once(self):
        """#211: msiexec starts the older version before it has written its last lines."""
        with tempfile.TemporaryDirectory() as tmp:
            for status, code in ((None, '?'), (1603, 1603)):
                with self.subTest(status=status):
                    updater.write_pending(tmp, '0.2.2', '0.2.1', MSI, MSI_LOG)
                    self.assertIsNone(updater.take_outcome(tmp, '0.2.1', log_status=lambda _p: None),
                                      'control: without the flag it waits')
                    got = updater.take_outcome(tmp, '0.2.1', log_status=lambda _p: status, failed=True)
                    self.assertEqual(got, {'version': '0.2.2', 'exit_code': code})
                    self.assertIsNone(updater.take_outcome(tmp, '0.2.1', failed=True), 'said once')
            updater.write_pending(tmp, '0.2.2', '0.2.1', MSI, MSI_LOG)
            self.assertEqual(updater.take_outcome(tmp, '0.2.2', log_status=lambda _p: None, failed=True)
                             ['exit_code'], 0, 'the running version still decides first')

    def test_take_outcome_reads_both_kinds_in_both_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            new, old = os.path.join(tmp, 'new'), os.path.join(tmp, 'old')
            os.makedirs(new)
            os.makedirs(old)
            # an older program's helper result in the old folder, this program's pending in the new
            with open(os.path.join(old, updater.RESULT_FILE), 'w', encoding='utf-8-sig') as f:
                f.write('{"version": "0.2.1", "exit_code": 0}')
            os.utime(os.path.join(old, updater.RESULT_FILE), (100, 100))
            updater.write_pending(new, '0.2.2', '0.2.1', MSI, MSI_LOG)
            os.utime(updater.pending_path(new), (200, 200))
            self.assertEqual(updater.take_outcome([new, old], '0.2.2'), {'version': '0.2.2', 'exit_code': 0})
            self.assertEqual(os.listdir(new) + os.listdir(old), [], 'both records removed')
            self.assertIsNone(updater.take_outcome([new, old], '0.2.2'))
            # an old-format file alone still reports (A12)
            with open(os.path.join(old, updater.RESULT_FILE), 'w', encoding='utf-8') as f:
                f.write('{"version": "0.2.1", "exit_code": 1603}')
            self.assertEqual(updater.take_outcome([new, old], '0.2.0')['exit_code'], 1603)

    def test_an_undecidable_pending_file_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            updater.write_pending(tmp, '0.2.2', '0.2.1', MSI, os.path.join(tmp, 'none.log'))
            self.assertIsNone(updater.take_outcome(tmp, '0.2.1'))
            self.assertTrue(os.path.exists(updater.pending_path(tmp)))
            with open(updater.pending_path(tmp), 'w') as f:
                f.write('not json')
            self.assertIsNone(updater.take_outcome(tmp, '0.2.1'))
            self.assertFalse(os.path.exists(updater.pending_path(tmp)), 'a broken file is removed')


class InstallAndExit(unittest.TestCase):
    """The order of install_and_exit: record, release, start msiexec, end."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, 'updates')
        self.logs = os.path.join(self.tmp.name, 'logs')
        self.order = []
        patch = mock.patch.object(updater, 'installer_present', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)

    def popen(self, argv, creationflags, **kw):
        self.order.append(('msiexec', argv, os.path.exists(updater.pending_path(self.dest))))
        return SimpleNamespace(pid=99)

    def run_it(self, **kw):
        args = dict(log_dir=self.logs, prepare_exit=lambda: self.order.append('release'),
                    popen=self.popen, exit_=lambda code: self.order.append(('exit', code)),
                    log=lambda m: None)
        args.update(kw)
        return updater.install_and_exit(MSI, '0.2.2', '0.2.1', self.dest, **args)

    def test_record_then_release_then_msiexec_then_exit(self):
        self.run_it()
        self.assertEqual(self.order[0], 'release')
        step, argv, pending_was_there = self.order[1]
        self.assertEqual(step, 'msiexec')
        self.assertTrue(pending_was_there, 'pending-update.json is written BEFORE msiexec starts')
        self.assertEqual(argv[1:], ['/i', MSI, '/passive', '/norestart', '/l*v',
                                    os.path.join(self.logs, updater.MSIEXEC_LOG_FILE), 'WWRELAUNCH=1'])
        self.assertEqual(self.order[2], ('exit', 0))
        self.assertEqual(len(self.order), 3)

    def test_missing_msiexec_releases_nothing(self):
        with mock.patch.object(updater, 'installer_present', return_value=False):
            with self.assertRaises(updater.UpdateError):
                self.run_it()
        self.assertEqual(self.order, [])
        self.assertFalse(os.path.exists(updater.pending_path(self.dest)))

    def test_a_file_that_is_no_package_releases_nothing(self):
        with mock.patch.object(updater.msi_ready, 'package_error', return_value=1620), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(updater.UpdateError) as caught:
                self.run_it()
        self.assertIn('1620', str(caught.exception))
        self.assertEqual(self.order, [])
        self.assertFalse(os.path.exists(updater.pending_path(self.dest)))

    def test_a_failed_launch_drops_the_record_and_does_not_exit(self):
        failed = []

        def popen(argv, creationflags, **kw):
            raise OSError('refused')
        self.run_it(popen=popen, on_launch_failed=failed.append)
        self.assertEqual(self.order, ['release'])
        self.assertEqual(len(failed), 1)
        self.assertFalse(os.path.exists(updater.pending_path(self.dest)))

    def steps(self):
        return [step[0] if isinstance(step, tuple) else step for step in self.order]

    def test_nothing_that_cannot_be_logged_after_the_release_stops_the_update(self):
        """msiexec replaces the files of a program that must be gone by then."""
        for since in ('files released', 'no other program', 'before the start', 'msiexec started',
                      'msiexec pid'):
            with self.subTest(since=since):
                self.order.clear()
                self.run_it(log=FullDisk(since).write, before_start=lambda: 1 / 0,
                            install_dir=self.tmp.name)
                self.assertEqual(self.steps(), ['release', 'msiexec', 'exit'])
                self.assertTrue(os.path.exists(updater.pending_path(self.dest)))

    def test_a_log_that_cannot_be_written_before_the_release_releases_nothing(self):
        failed = []
        with self.assertRaises(updater.UpdateError) as caught:
            self.run_it(log=FullDisk('ready to install').write, on_launch_failed=failed.append)
        self.assertIn('No space left', str(caught.exception))
        self.assertEqual((self.order, failed), ([], []))
        self.assertFalse(os.path.exists(updater.pending_path(self.dest)))

    def test_whatever_stops_the_start_is_a_failed_launch(self):
        def popen(argv, creationflags, **kw):
            raise ValueError('refused')
        for since in ('never', 'could not start'):
            with self.subTest(since=since):
                failed = []
                self.order.clear()
                self.run_it(popen=popen, on_launch_failed=failed.append, log=FullDisk(since).write)
                self.assertEqual([type(e) for e in failed], [ValueError])
                self.assertEqual(self.order, ['release'])
                self.assertFalse(os.path.exists(updater.pending_path(self.dest)))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_real_process_ends_when_its_disk_is_full_once_msiexec_runs(self):
        """The real end (hard_exit) and a real file that takes no byte; only msiexec is a fake."""
        code = ('import os, sys, types\n'
                'from whispernib import updater\n'
                'def popen(argv, creationflags, **kw):\n'
                '    sys.stdout = sys.stderr = open("/dev/full", "w", buffering=1)\n'
                '    return types.SimpleNamespace(pid=9)\n'
                'updater.installer_present = lambda argv: True\n'
                'try:\n'
                '    updater.install_and_exit("a.msi", "0.2.2", "0.2.1", sys.argv[1], sys.argv[1],\n'
                '                             popen=popen, elevate=False)\n'
                'finally:\n'
                '    os._exit(7)\n')
        env = dict(os.environ, PYTHONPATH=os.path.join(REPO, 'src'))
        ended = subprocess.run([sys.executable, '-u', '-c', code, self.dest], env=env, timeout=60,
                               capture_output=True, text=True)
        self.assertEqual(ended.returncode, 0, ended.stderr)
        self.assertIn('ready to install', ended.stdout, 'the log worked before msiexec started')
        self.assertTrue(os.path.exists(updater.pending_path(self.dest)))

    def test_the_cli_ends_too_when_its_log_cannot_be_written(self):
        msi = os.path.join(self.dest, 'WhisperNib-0.2.3-app.msi')
        os.makedirs(self.dest)
        with open(msi, 'wb') as f:
            f.write(b'msi bytes')
        sums = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with open(sums, 'w') as f:
            f.write(f'{hashlib.sha256(b"msi bytes").hexdigest()}  WhisperNib-0.2.3-app.msi\n')
        from whispernib import app_paths
        argv = [updater.CLI_INSTALL_FLAG, msi, '--sums', sums, '--version', '0.2.3',
                '--report', os.path.join(self.tmp.name, 'r.json')]
        with mock.patch.object(app_paths, 'log_dir', return_value=self.logs), \
                contextlib.redirect_stdout(FullDisk('msiexec started')):
            updater.cli_install_main(argv, exit_=lambda code: self.order.append(('exit', code)),
                                     popen=self.popen)
        self.assertEqual(self.steps(), ['msiexec', 'exit'])

    def test_the_cli_verifies_then_installs(self):
        msi = os.path.join(self.dest, 'WhisperNib-0.2.3-app.msi')
        os.makedirs(self.dest)
        with open(msi, 'wb') as f:
            f.write(b'msi bytes')
        sums = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        report = os.path.join(self.tmp.name, 'r.json')
        from whispernib import app_paths
        with mock.patch.object(app_paths, 'log_dir', return_value=self.logs):
            with open(sums, 'w') as f:
                f.write(f'{"0" * 64}  WhisperNib-0.2.3-app.msi\n')
            argv = [updater.CLI_INSTALL_FLAG, msi, '--sums', sums, '--version', '0.2.3', '--report', report]
            self.assertEqual(updater.cli_install_main(argv, exit_=self.order.append, popen=self.popen), 2)
            with open(report, encoding='utf-8') as f:
                self.assertEqual(json.load(f)['result'], 'error')
            self.assertEqual(self.order, [], 'a checksum mismatch starts nothing')
            with open(sums, 'w') as f:
                f.write(f'{hashlib.sha256(b"msi bytes").hexdigest()}  WhisperNib-0.2.3-app.msi\n')
            updater.cli_install_main(argv, exit_=self.order.append, popen=self.popen)
        with open(report, encoding='utf-8') as f:
            rep = json.load(f)
        self.assertEqual(rep['result'], 'starting msiexec')
        self.assertIn('WWRELAUNCH=1', rep['argv'])
        self.assertEqual([o[0] if isinstance(o, tuple) else o for o in self.order], ['msiexec', 0])
        with open(updater.pending_path(self.dest), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['version'], '0.2.3')

    def test_headless_flag_never_claims_the_lock(self):
        from whispernib import single_instance
        self.assertFalse(single_instance.guarded([updater.CLI_INSTALL_FLAG, MSI]))


HEAD = ('=== Verbose logging started', 'MSI (c) (C4:78) [22:42:37:001]: Resetting cached policy values')
BEGUN = 'MSI (s) (84:4C) [22:42:37:210]: Doing action: INSTALL'


class FakeMsiexec:
    """msiexec with the package's own custom actions: it writes `lines` into the log (None: it writes
    none), ends with `code` (None: it goes on), and starts WhisperNib again itself exactly when its log
    says that the sequence has begun and it ended (RelaunchApp, RelaunchAfterFailure)."""
    pid = 99

    def __init__(self, starts, code, lines=HEAD, looks=2):
        self.starts, self.code, self.lines, self.looks = starts, code, lines, looks

    def start(self, argv, creationflags, **kw):
        self.old_log = os.path.exists(argv[6])
        if self.lines is not None:
            with open(argv[6], 'wb') as f:
                f.write(utf16_log(*self.lines))
            if self.code is not None and BEGUN in self.lines:
                self.starts.append('package')
        return self

    def poll(self):
        self.looks -= 1
        return None if self.looks > 0 else self.code


class WhoStartsItAgain(unittest.TestCase):
    """#211: msiexec that ends before our package's sequence starts nothing, so this process does;
    from the first line of the sequence on the package does. Exactly one of the two."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest, self.logs = os.path.join(tmp.name, 'updates'), os.path.join(tmp.name, 'logs')
        os.makedirs(self.logs)
        self.msi_log = os.path.join(self.logs, updater.MSIEXEC_LOG_FILE)
        self.starts, self.exits, self.failed = [], [], []
        patch = mock.patch.object(updater, 'installer_present', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)

    def update(self, msiexec, start_again=None):
        def ours(args):
            self.starts.append(('ours', args))
            return True
        begin = time.monotonic()
        with contextlib.redirect_stdout(io.StringIO()):
            updater.install_and_exit(
                MSI, '0.2.2', '0.2.1', self.dest, log_dir=self.logs, prepare_exit=lambda: None,
                popen=msiexec.start, exit_=self.exits.append, log=lambda m: None,
                on_launch_failed=self.failed.append, start_again=start_again or ours)
        return time.monotonic() - begin

    def told(self):
        """What the program that is started again says, and that it says it once."""
        result = updater.take_outcome(self.dest, '0.2.1', failed=True)
        self.assertIsNone(updater.take_outcome(self.dest, '0.2.1', failed=True))
        ok, text = updater.describe_result(result)
        self.assertFalse(ok)
        return result['exit_code'], text

    OURS = [('ours', ['--update-failed'])]
    # a word of the text for each code of the table that has one of its own
    CODES = {1618: '另一個安裝', 1625: '原則', 1601: 'Windows Installer 服務', 1631: 'Windows Installer 服務',
             1619: '安裝檔', 1620: '安裝檔', 1622: '磁碟', 1632: '1632', 1613: '1613', 1633: '1633',
             1623: '1623', 1639: '1639', 1638: '1638', 1602: '取消', 1603: '1603'}

    def test_every_code_before_the_sequence_is_ours_and_says_why_once(self):
        for code, word in self.CODES.items():
            with self.subTest(code=code):
                self.starts.clear()
                self.exits.clear()
                lines = None if code == 1622 else (
                    *HEAD, f'MSI (c) (C4:78) [22:42:37:064]: MainEngineThread is returning {code}')
                self.update(FakeMsiexec(self.starts, code, lines))
                self.assertEqual((self.starts, self.exits), (self.OURS, [0]))
                told, text = self.told()
                self.assertEqual(told, code)
                self.assertIn(word, text)
        self.assertEqual(self.failed, [])

    def test_every_code_within_the_sequence_is_the_packages(self):
        for code in (*self.CODES, 0, 3010, 1641):
            with self.subTest(code=code):
                self.starts.clear()
                self.update(FakeMsiexec(self.starts, code, (*HEAD, BEGUN), looks=1))
                self.assertEqual(self.starts, ['package'])

    def test_an_installation_that_goes_on_is_left_at_its_first_line(self):
        took = self.update(FakeMsiexec(self.starts, None, (*HEAD, BEGUN)))
        self.assertEqual((self.starts, self.exits), ([], [0]))
        self.assertLess(took, updater.SEQUENCE_WAIT_S)

    def test_a_success_without_the_line_starts_nothing(self):
        for code in (0, 3010, 1641):
            self.update(FakeMsiexec(self.starts, code))
        self.assertEqual((self.starts, self.exits), ([], [0, 0, 0]))

    def test_the_line_is_found_when_it_comes_later(self):
        msiexec = FakeMsiexec(self.starts, None)
        polls = []

        def poll():
            polls.append(1)
            if len(polls) == 3:
                with open(self.msi_log, 'ab') as f:
                    f.write((BEGUN + '\r\n').encode('utf-16-le'))
        msiexec.poll = poll
        self.update(msiexec)
        self.assertEqual((self.starts, self.exits, len(polls)), ([], [0], 3))

    def test_it_never_stays_longer_than_the_limit(self):
        hangs = threading.Event()
        self.addCleanup(hangs.set)
        silent, stuck = FakeMsiexec(self.starts, None), FakeMsiexec(self.starts, 1618)
        stuck.poll = lambda: hangs.wait(30)         # a call that does not come back
        for msiexec in (silent, stuck):
            with mock.patch.object(updater.install_never_began, '__defaults__', (0.2,)):
                took = self.update(msiexec)
            self.assertGreaterEqual(took, 0.2)
            self.assertLess(took, 4)                # 0.2 s and a machine that stalls
        self.assertEqual((self.starts, self.exits), ([], [0, 0]))
        self.assertGreater(updater.SEQUENCE_WAIT_S, 3.5, "a real 1618 took 3.07 s")
        self.assertLessEqual(updater.SEQUENCE_WAIT_S, 5.0)

    def test_an_old_log_is_not_read_as_the_new_one(self):
        def write_old():
            with open(self.msi_log, 'wb') as f:
                f.write(utf16_log(*HEAD, BEGUN))
        write_old()
        msiexec = FakeMsiexec(self.starts, 1622, lines=None)
        self.update(msiexec)
        self.assertFalse(msiexec.old_log)
        self.assertEqual(self.starts, self.OURS)
        self.starts.clear()
        write_old()                                 # and none that can be removed: leave at once
        with mock.patch.object(updater.os, 'remove', side_effect=PermissionError('in use')):
            self.update(FakeMsiexec(self.starts, 1622, lines=None))
        self.assertEqual((self.starts, self.exits), ([], [0, 0]))

    def test_a_locked_log_is_left_and_the_installation_is_still_watched(self):
        # #355: msiexec gets another file, so that what it says can be read
        with open(self.msi_log, 'wb') as f:
            f.write(utf16_log(*HEAD, BEGUN))
        remove = os.remove

        def locked(path):
            if path == self.msi_log:
                raise PermissionError('in use')
            remove(path)
        msiexec = FakeMsiexec(self.starts, 1622, lines=(*HEAD,))
        with mock.patch.object(updater.os, 'remove', side_effect=locked):
            self.update(msiexec)
        self.assertEqual((self.starts, self.exits), (self.OURS, [0]))
        with open(updater.pending_path(self.dest), encoding='utf-8') as f:
            self.assertEqual(os.path.basename(json.load(f)['msi_log']), updater.MSIEXEC_SECOND_LOG_FILE)

    def test_any_doubt_leaves_at_once(self):
        with mock.patch.object(updater, 'read_msiexec_log', side_effect=PermissionError('locked')):
            took = self.update(FakeMsiexec(self.starts, 1618))
        self.assertLess(took, updater.SEQUENCE_WAIT_S)
        broken = FakeMsiexec(self.starts, 1618)
        broken.poll = mock.Mock(side_effect=OSError('no such handle'))
        self.update(broken)
        without = FakeMsiexec(self.starts, 1618)
        without.poll = None                         # started through the shell, no handle
        self.update(without)
        self.assertEqual((self.starts, self.exits), ([], [0, 0, 0]))

    def test_a_start_that_fails_is_said_by_the_program_that_still_runs(self):
        for start_again in (lambda args: False, mock.Mock(side_effect=OSError('refused'))):
            self.failed.clear()
            self.update(FakeMsiexec(self.starts, 1618), start_again)
            self.assertEqual(len(self.failed), 1)
            self.assertIn('1618', str(self.failed[0]))
            self.assertEqual(self.exits, [], 'on_launch_failed decides')
            self.assertFalse(os.path.exists(updater.pending_path(self.dest)), 'said, so not again')

    def test_the_result_is_recorded_before_the_start(self):
        def start_again(args):
            self.starts.append(self.told()[0])
            return True
        self.update(FakeMsiexec(self.starts, 1625), start_again)
        self.assertEqual(self.starts, [1625])

    def test_from_source_nothing_is_started(self):
        with mock.patch('whispernib.run_as_admin.start_again') as start:
            os.makedirs(self.dest)
            updater.write_pending(self.dest, '0.2.2', '0.2.1', MSI, MSI_LOG)
            self.assertFalse(updater.start_after_no_install(self.dest, 1618))
            start.assert_not_called()
            with mock.patch.object(sys, 'frozen', True, create=True):
                updater.start_after_no_install(self.dest, 1618)
            start.assert_called_once_with(['--update-failed'])

    def test_the_new_version_decides_before_a_recorded_code(self):
        self.update(FakeMsiexec(self.starts, 1618))
        self.assertEqual(updater.take_outcome(self.dest, '0.2.2')['exit_code'], 0)


class FakePolicyRegistry:
    """The Windows Installer policy keys in memory: {(hive, value name): (data, kind)}."""
    HKEY_LOCAL_MACHINE = 'HKLM'
    HKEY_CURRENT_USER = 'HKCU'
    KEY_READ = 1
    REG_SZ = 1
    REG_DWORD = 4

    class Key:
        def __init__(self, hive):
            self.hive = hive

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def __init__(self, values=None, key_hives=('HKLM', 'HKCU')):
        self.values, self.key_hives = dict(values or {}), key_hives

    def OpenKey(self, root, path, reserved, access):
        assert path == r'Software\Policies\Microsoft\Windows\Installer', path
        if root not in self.key_hives:
            raise FileNotFoundError(path)
        return self.Key(root)

    def QueryValueEx(self, key, name):
        if (key.hive, name) not in self.values:
            raise FileNotFoundError(name)
        return self.values[(key.hive, name)]


def dword(hive, name, value):
    return {(hive, name): (value, FakePolicyRegistry.REG_DWORD)}


class PolicyForbidsTheInstaller(unittest.TestCase):
    """#164: the policies behind msiexec's error 1625 are read before anything is released."""

    def blocked(self, values, elevated, **kw):
        reg = FakePolicyRegistry(values)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                updater.check_installer_allowed(elevated=elevated, platform='win32', frozen=True,
                                                winreg=reg, **kw)
        except updater.UpdateError as e:
            return str(e)
        return None

    def test_documented_blocks(self):
        # DisableMSI=2: no installs at all; DisableUserInstalls=1: no per-user installs, elevated
        # or not; DisableMSI=1: non-elevated per-user installs (ours) only
        for elevated in (False, True):
            self.assertIn('DisableMSI=2', self.blocked(dword('HKLM', 'DisableMSI', 2), elevated))
            self.assertIn('DisableUserInstalls=1',
                          self.blocked(dword('HKLM', 'DisableUserInstalls', 1), elevated))
        self.assertIn('DisableMSI=1', self.blocked(dword('HKLM', 'DisableMSI', 1), False))

    def test_what_is_not_blocked_goes_on(self):
        self.assertIsNone(self.blocked({}, False), 'no policy keys at all')
        self.assertIsNone(self.blocked(dword('HKLM', 'DisableMSI', 0), False))
        self.assertIsNone(self.blocked(dword('HKLM', 'DisableUserInstalls', 0), False))
        self.assertIsNone(self.blocked(dword('HKLM', 'DisableMSI', 1), True),
                          'DisableMSI=1 allows per-user elevated installs')
        both = {**dword('HKLM', 'AlwaysInstallElevated', 1), **dword('HKCU', 'AlwaysInstallElevated', 1)}
        self.assertIsNone(self.blocked({**dword('HKLM', 'DisableMSI', 1), **both}, False))
        one = {**dword('HKLM', 'DisableMSI', 1), **dword('HKLM', 'AlwaysInstallElevated', 1)}
        self.assertIn('DisableMSI=1', self.blocked(one, False), 'AlwaysInstallElevated needs both hives')
        # the per-user hive is not where DisableMSI / DisableUserInstalls are read from
        self.assertIsNone(self.blocked(dword('HKCU', 'DisableMSI', 2), False))
        self.assertIsNone(self.blocked(dword('HKCU', 'DisableUserInstalls', 1), False))

    def test_unreadable_values_do_not_refuse(self):
        text = {('HKLM', 'DisableMSI'): ('2', FakePolicyRegistry.REG_SZ)}
        self.assertIsNone(self.blocked(text, False), 'a string is not a DWORD')
        reg = FakePolicyRegistry(dword('HKLM', 'DisableMSI', 2), key_hives=())
        self.assertIsNone(updater.read_installer_policy('HKLM', 'DisableMSI', reg), 'no key')
        reg.OpenKey = mock.Mock(side_effect=PermissionError('denied'))
        self.assertIsNone(updater.read_installer_policy('HKLM', 'DisableMSI', reg), 'unreadable')
        # the control: the same fake answers when the key is there
        reg = FakePolicyRegistry(dword('HKLM', 'DisableMSI', 2))
        self.assertEqual(updater.read_installer_policy('HKLM', 'DisableMSI', reg), 2)

    def test_only_windows_and_only_the_frozen_program(self):
        reg = FakePolicyRegistry(dword('HKLM', 'DisableMSI', 2))
        updater.check_installer_allowed(elevated=False, platform='linux', frozen=True, winreg=reg)
        updater.check_installer_allowed(elevated=False, platform='win32', frozen=False, winreg=reg)
        with self.assertRaises(updater.UpdateError), contextlib.redirect_stdout(io.StringIO()):
            updater.check_installer_allowed(                            # the control
                elevated=False, platform='win32', frozen=True, winreg=reg)

    def test_elevation_is_worked_out_when_not_given(self):
        from test_run_as_admin import FakeSystem
        reg = FakePolicyRegistry(dword('HKLM', 'DisableMSI', 1))

        def check(elevated_process, needs_elevation=False, system=None):
            system = system or FakeSystem(elevated=elevated_process)
            with mock.patch.object(updater, 'installer_needs_elevation', return_value=needs_elevation), \
                    contextlib.redirect_stdout(io.StringIO()):
                updater.check_installer_allowed(platform='win32', frozen=True, winreg=reg, system=system)
        with self.assertRaises(updater.UpdateError):
            check(elevated_process=False)
        check(elevated_process=True)
        check(elevated_process=False, needs_elevation=True)     # msiexec is started elevated

        class Broken(FakeSystem):
            def own_elevated(self):
                raise OSError('cannot tell')
        check(elevated_process=False, system=Broken())          # unknown: not refused

    def test_the_message_says_what_and_what_to_do(self):
        text = self.blocked(dword('HKLM', 'DisableMSI', 2), False)
        # this module runs under zh-TW: the translation, not the English source
        self.assertEqual(text, '這台電腦的 Windows 原則禁止安裝程式（DisableMSI=2）。'
                               '請洽管理這台電腦的人，請他允許安裝，再更新一次')

    def test_install_and_exit_releases_nothing_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest, order = os.path.join(tmp, 'updates'), []
            blocked = updater.UpdateError('policy forbids it (DisableMSI=2)')
            with mock.patch.object(updater, 'installer_present', return_value=True), \
                    mock.patch.object(updater, 'installer_needs_elevation', return_value=False), \
                    mock.patch.object(updater, 'check_installer_allowed', side_effect=blocked):
                with self.assertRaises(updater.UpdateError) as caught:
                    updater.install_and_exit(
                        MSI, '0.2.2', '0.2.1', dest, log_dir=os.path.join(tmp, 'logs'),
                        prepare_exit=lambda: order.append('release'),
                        popen=lambda *a, **kw: order.append('msiexec'),
                        exit_=lambda code: order.append('exit'), log=lambda m: None)
            self.assertIs(caught.exception, blocked)
            self.assertEqual(order, [])
            self.assertFalse(os.path.exists(updater.pending_path(dest)))


class Results(unittest.TestCase):

    def test_results(self):
        self.assertEqual(updater.describe_result({'exit_code': 0, 'version': '0.1.3'}), (True, '已更新到 0.1.3。'))
        for code in (3010, 1641):            # #130: installed, yet not plain success
            ok, msg = updater.describe_result({'exit_code': code, 'version': '0.1.3'})
            self.assertTrue(ok)
            self.assertEqual(msg, '已更新到 0.1.3，但有檔案正在使用中，要等 Windows 重新開機才會換成新的。'
                                  '請現在重新開機，重新開機之前不要再更新。')
        ok, msg = updater.describe_result({'exit_code': 1603, 'version': '0.1.3'})
        self.assertFalse(ok)
        self.assertIn('1603', msg)
        self.assertFalse(updater.describe_result({'exit_code': 1602, 'version': '0.1.3'})[0])
        self.assertFalse(updater.describe_result({'exit_code': -1, 'version': '0.1.3'})[0])

    def test_take_last_result_reads_bom_and_removes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, updater.RESULT_FILE)
            with open(path, 'w', encoding='utf-8-sig') as f:   # PowerShell 5.1 writes a BOM
                f.write('{"version": "0.1.3", "exit_code": 0}')
            self.assertEqual(updater.take_last_result(tmp), {'version': '0.1.3', 'exit_code': 0})
            self.assertFalse(os.path.exists(path))
            self.assertIsNone(updater.take_last_result(tmp))


class ReleaseSources(unittest.TestCase):
    """#44 (decision 2026-12-08): releases are looked up in an ordered list of sources, each with
    whether the build's token goes to it. From 0.2.2 there is one, the public repository
    iblislin/whisper-nib, and it never gets a token (no build embeds one)."""

    REPOSITORY = 'iblislin/whisper-nib'
    OLD_REPOSITORY_PARTS = ('whisper-writer', '-zhtw')    # spelled in two parts: the name is in no file

    def start(self, **kw):
        self.gh = RejectingGitHub(**kw)
        self.addCleanup(self.gh.close)
        self.logged = []

    def updater_for(self, *sources):
        return updater.Updater(SENTINEL, '0.1.2', 'q8_0', log=self.logged.append,
                               api_base=self.gh.base, sources=sources)

    def auths(self):
        return [auth for _, path, auth in self.gh.seen if path.startswith('/repos/')]

    def test_the_only_source_is_the_new_public_repository_without_a_token(self):
        self.assertEqual(updater.SOURCES, (updater.Source(self.REPOSITORY, False),))
        self.assertFalse(updater.SOURCES[0].send_token)
        self.assertNotIn(''.join(self.OLD_REPOSITORY_PARTS), [s.repo.split('/')[-1] for s in updater.SOURCES],
                         'the old private repository is not a source any more')
        upd = updater.Updater(SENTINEL, '0.2.0', 'app')
        self.assertEqual((upd.sources, upd.repo), ([updater.Source(self.REPOSITORY, False)], self.REPOSITORY))
        self.assertEqual(updater.Updater(SENTINEL, '0.2.0', 'app', repo='a/b').sources, [updater.Source('a/b', True)])

    def test_the_default_updater_sends_no_authorization_even_when_given_a_token(self):
        self.start()
        upd = updater.Updater(SENTINEL, '0.1.2', 'q8_0', log=self.logged.append, api_base=self.gh.base)
        update, _ = upd.check()
        upd.download(update, os.path.join(self.start_dir(), 'updates'),
                     disk_usage=lambda _: SimpleNamespace(free=10 ** 12))
        self.assertEqual({auth for _, _, auth in self.gh.seen}, {None})

    def test_a_source_with_the_token_sends_it(self):
        self.start()
        update, _ = self.updater_for(updater.Source(self.REPOSITORY, True)).check()
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(self.auths(), [f'Bearer {SENTINEL}'], 'control: the token does go where it is meant to')

    def test_a_tokenless_source_never_receives_an_authorization_header(self):
        self.start()
        upd = self.updater_for(updater.Source(self.REPOSITORY, False))
        update, _ = upd.check()
        self.assertEqual(update.version, '0.1.3')
        upd.download(update, os.path.join(self.start_dir(), 'updates'),
                     disk_usage=lambda _: SimpleNamespace(free=10 ** 12))
        self.assertGreaterEqual(len(self.gh.seen), 5, 'the list, two assets and their redirects were all asked')
        self.assertEqual([auth for _, _, auth in self.gh.seen], [None] * len(self.gh.seen))

    def start_dir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def test_a_tokenless_source_is_not_retried_when_it_answers_401(self):
        self.start(anon_status=401)
        with self.assertRaises(updater.UpdateError):
            self.updater_for(updater.Source(self.REPOSITORY, False)).check()
        self.assertEqual(self.auths(), [None], 'one request: there is no token to drop')
        self.assertEqual([m for m in self.logged if 'token rejected' in m], [])

    def test_the_first_source_that_answers_wins_and_the_assets_come_from_it(self):
        self.start()
        upd = self.updater_for(updater.Source('someone/else', False), updater.Source(self.REPOSITORY, True))
        update, _ = upd.check()                                  # 'someone/else' is a 404 on the fake
        self.assertEqual(update.version, '0.1.3')
        self.assertEqual(upd.source, updater.Source(self.REPOSITORY, True))
        self.assertEqual(self.auths(), [None, f'Bearer {SENTINEL}'],
                         'each request carried what its own source says')
        self.assertTrue([m for m in self.logged if 'someone/else did not answer' in m])
        self.gh.seen.clear()
        upd.open_asset(update.sums).close()
        self.assertEqual([p for _, p, _ in self.gh.seen][0], f'/repos/{self.REPOSITORY}/releases/assets/13')

    def test_when_every_source_fails_the_first_ones_error_is_raised(self):
        self.start()
        upd = self.updater_for(updater.Source('a/one', False), updater.Source('b/two', False))
        with self.assertRaises(updater.UpdateError) as cm:
            upd.check()
        self.assertIn('404', str(cm.exception))
        self.assertEqual(self.auths(), [None, None])

    def test_a_models_release_lookup_follows_the_same_rule(self):
        self.start()
        upd = self.updater_for(updater.Source(self.REPOSITORY, False))
        with self.assertRaises(updater.UpdateError):             # the fake serves no /releases/tags/
            upd.release_by_tag('models-x')
        self.assertEqual(self.auths(), [None])

    def test_an_updater_without_a_source_is_refused(self):
        with self.assertRaises(ValueError):
            updater.Updater(SENTINEL, '0.2.0', 'app', sources=[])


class UpdatesFoldersAcrossTheRename(unittest.TestCase):
    """#44 A12: an installed program's helper writes last-update.json into ITS updates folder,
    which after the rename may be the other one. The folder rule is app_paths', exercised with the
    new name flipped on."""

    def setUp(self):
        from whispernib import app_paths
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.local = self.tmp.name
        self.old = os.path.join(self.local, 'WhisperWriter', 'updates')
        self.new = os.path.join(self.local, 'WhisperNib', 'updates')
        self.env = {'LOCALAPPDATA': self.local}
        patch = mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', 'WhisperNib')
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, folder, version, mtime):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, updater.RESULT_FILE)
        with open(path, 'w', encoding='utf-8-sig') as f:
            json.dump({'version': version, 'exit_code': 0}, f)
        os.utime(path, (mtime, mtime))
        return path

    def test_with_equal_names_it_is_one_folder(self):
        from whispernib import app_paths
        with mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', app_paths.LEGACY_APP_DIR_NAME):
            self.assertEqual(updater.updates_dirs(self.env), [self.old])
            self.assertEqual(updater.updates_dir(self.env), self.old)

    def test_the_folder_in_use_is_first_and_the_other_is_listed(self):
        self.assertEqual(updater.updates_dirs(self.env), [self.new, self.old], 'a fresh computer')
        os.makedirs(self.old)
        self.assertEqual(updater.updates_dirs(self.env), [self.old, self.new], 'an upgrade')
        self.assertEqual(updater.updates_dir(self.env), self.old)

    def test_a_result_only_in_the_other_folder_is_read_and_removed(self):
        path = self.write(self.old, '0.2.1', 100)
        self.assertEqual(updater.take_last_result([self.new, self.old]), {'version': '0.2.1', 'exit_code': 0})
        self.assertFalse(os.path.exists(path))
        self.assertIsNone(updater.take_last_result([self.new, self.old]))

    def test_with_two_results_both_are_removed_and_the_newer_is_reported(self):
        old_file = self.write(self.old, '0.2.1', 100)
        new_file = self.write(self.new, '0.2.2', 200)
        self.assertEqual(updater.take_last_result([self.old, self.new])['version'], '0.2.2')
        self.assertFalse(os.path.exists(old_file))
        self.assertFalse(os.path.exists(new_file))
        old_file = self.write(self.old, '0.2.3', 300)           # the other order
        new_file = self.write(self.new, '0.2.2', 200)
        self.assertEqual(updater.take_last_result([self.new, self.old])['version'], '0.2.3')
        self.assertEqual((os.path.exists(old_file), os.path.exists(new_file)), (False, False))

    def test_a_broken_file_is_removed_and_does_not_hide_the_other(self):
        os.makedirs(self.old)
        junk = os.path.join(self.old, updater.RESULT_FILE)
        with open(junk, 'w') as f:
            f.write('not json')
        self.write(self.new, '0.2.2', 200)
        self.assertEqual(updater.take_last_result([self.old, self.new])['version'], '0.2.2')
        self.assertFalse(os.path.exists(junk))

    def test_the_controller_reports_a_result_from_either_folder(self):
        os.makedirs(self.new)
        self.write(self.old, '0.2.1', 100)
        from whispernib import update_ui
        with mock.patch.object(updater, 'updates_dirs', return_value=[self.new, self.old]), \
                mock.patch.object(updater, 'updates_dir', return_value=self.new):
            notes = []
            ctl = update_ui.UpdateController(lambda t, m: notes.append(m), lambda: None,
                                             auto_check=False, upd=None, reason='x')
            self.addCleanup(end_controller, ctl)
            ctl.report_last_result()
        self.assertEqual(len(notes), 1)
        self.assertIn('0.2.1', notes[0])


# --- CI steps --------------------------------------------------------------------------------

class CiSteps(unittest.TestCase):
    def setUp(self):
        import ci
        self.ci = ci
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_ci(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()):
            self.ci.main(list(argv))

    def test_build_info(self):
        out = os.path.join(self.tmp.name, 'cfg', 'build-info.json')
        self.run_ci('build-info', '--version', '0.1.3', '--commit', 'abc', '--out', out,
                    '--date', '2026-12-06')     # rc.4 wave E: the build date for 「關於」
        self.assertEqual(updater.load_build_info(os.path.dirname(out)),
                         {'version': '0.1.3', 'commit': 'abc', 'build_date': '2026-12-06'})
        with self.assertRaises(SystemExit):
            self.run_ci('build-info', '--version', 'v0.1.3', '--commit', 'abc', '--out', out)

    def test_build_info_keeps_the_full_rc_version(self):
        out = os.path.join(self.tmp.name, 'cfg', 'build-info.json')
        self.run_ci('build-info', '--version', '0.2.0-rc.1', '--commit', 'abc', '--out', out)
        info = updater.load_build_info(os.path.dirname(out))
        self.assertEqual({k: info[k] for k in ('version', 'commit')},
                         {'version': '0.2.0-rc.1', 'commit': 'abc'})
        self.assertEqual(updater.parse_version(info['version']), (0, 2, 0, 1))
        for bad in ('0.2.0-rc', '0.2.0-rc.', '0.2.0-beta.1', '0.2.0-rc.1-x', '0.2'):
            with self.assertRaises(SystemExit, msg=bad):
                self.run_ci('build-info', '--version', bad, '--commit', 'abc', '--out', out)

    def check(self, rep):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.ci.check_update_report(rep)

    def test_update_report_enabled_without_a_token(self):
        rep = {'enabled': True, 'reason': 'enabled', 'token': 'absent', 'installed': '0.0.9', 'variant': 'q8_0',
               'result': 'update available', 'chosen': '0.1.2', 'asset': 'WhisperWriter-zhTW-0.1.2-q8_0.msi',
               'size': 902215057, 'sums_asset': 'SHA256SUMS.txt', 'log': []}
        self.assertIn('newer 0.1.2', self.check(rep))
        self.assertIn('up to date', self.check(dict(rep, result='up to date')))
        with self.assertRaises(SystemExit):
            self.check(dict(rep, result='error', error='GitHub 回應 HTTP 404 Not Found'))

    def test_update_report_refuses_an_embedded_token_or_a_disabled_updater(self):
        rep = {'enabled': True, 'reason': 'enabled', 'token': 'present', 'result': 'up to date', 'log': []}
        with self.assertRaises(SystemExit):
            self.check(rep)          # a token file slipped back into the build
        with self.assertRaises(SystemExit):
            self.check(dict(rep, token='absent', enabled=False, reason='build version unknown'))

    def test_files_containing(self):
        d = os.path.join(self.tmp.name, 'logs')
        os.makedirs(d)
        for name, data in (('clean.log', b'nothing here'), ('dirty.log', f'Bearer {SENTINEL}'.encode()),
                           ('wide.log', SENTINEL.encode('utf-16-le'))):
            with open(os.path.join(d, name), 'wb') as f:
                f.write(data)
        hits = sorted(os.path.basename(p) for p in self.ci.files_containing(SENTINEL, [d]))
        self.assertEqual(hits, ['dirty.log', 'wide.log'])

    def test_selftest_report_fields(self):
        base = {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'post_chars': 5, 'frozen': True,
                'raw_text': ' ask not what your country can do for you', 'server_in_job': True, 'server_in_job_checked': True, 'vendor': 'cpu', 'load_s': 1,
                'transcribe_s': 1, 'server_log': os.path.join(self.tmp.name, 'w.log'),
                'version': '0.0.9', 'update_token': 'absent',
                'pydantic': '2.14.4', 'pydantic_core': '2.50.5',   # required since rc.4 (J1)
                'chime_found': True,                               # required since rc.6 (item 14)
                'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11,   # (item 5)
                'token_probe_table': True,                         # (#381)
                'keyring_backend': 'WinVaultKeyring', 'keyring_roundtrip': True,   # (#48)
                'accessibility': {'starts': True, 'generated': []},                # (#85)
                'packed_model_problems': [],                                       # #274
                'dictionary': self.ci.repo_dictionary(),                           # #373
                'candidate_model': self.ci.candidate_model_pin(),                  # #275
                'skill_files': self.ci.repo_skill_files(),
                'skill_export_ok': True, 'skill_export_error': None, 'skill_export_cr': 0,   # #126
                'skill_export_entries': self.ci.repo_skill_files(), 'skill_export_stamped': True,
                'library_held': False, 'files_held': [],                             # #130
                'app_audio': fake_app_audio.answers('0.0.9'),      # #376
                'training_skill_files': self.ci.repo_skill_files(self.ci.TRAINING_SKILL),   # #68
                'training_skill_export_ok': True, 'training_skill_export_error': None,
                'training_skill_export_entries': self.ci.repo_skill_files(self.ci.TRAINING_SKILL),
                'training_skill_export_cr': 0, 'training_skill_export_stamped': True,
                'fonts': fake_font_check.GOOD,
                'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True,
                                'icons': 37, 'noto_flags': 10}}                  # #16 Task A1
        with open(base['server_log'], 'w', encoding='utf-8') as f:
            f.write('server | x\napp    | y\n')
        with contextlib.redirect_stdout(io.StringIO()):
            self.ci.check_selftest_report(dict(base), version='0.0.9', update_token='absent')
            with self.assertRaises(SystemExit):
                self.ci.check_selftest_report(dict(base), update_token='present')
            with self.assertRaises(SystemExit):
                self.ci.check_selftest_report(dict(base), version='0.1.3')
            with self.assertRaises(SystemExit):
                self.ci.check_selftest_report(dict(base, update_token=SENTINEL))

    def test_workflow_has_no_update_token_anywhere(self):
        text = read_repo_file('.github', 'workflows', 'windows-msi.yml')
        self.assertNotIn('secrets.', text.replace('secrets.GITHUB_TOKEN', ''))
        self.assertIn('--update-token absent', text, 'control: the selftest still asserts the token is absent')
        self.assertNotIn('--expect-token', text)


# --- tray controller -------------------------------------------------------------------------

class Controller(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qapp = QApplication.instance() or QApplication([])

    def make(self, upd=True, auto_check=True):
        from PySide6.QtWidgets import QMenu
        from whispernib import update_ui
        self.notes = []
        self.quits = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        u = SimpleNamespace(installed='0.1.2', check=lambda: (None, [])) if upd else None
        ctl = update_ui.UpdateController(lambda t, m: self.notes.append(m), lambda: self.quits.append(1),
                                         auto_check=auto_check, upd=u,
                                         reason='' if upd else 'update token absent',
                                         updates_dir=self.tmp.name)
        self.addCleanup(end_controller, ctl)
        self.menu = QMenu()
        ctl.add_actions(self.menu, self.menu)
        return ctl

    def update(self):
        return updater.pick_update([full_release('0.1.3')], '0.1.2', 'q8_0')

    def test_new_version_notifies_once_and_shows_the_item(self):
        ctl = self.make()
        self.assertFalse(ctl.update_action.isVisible())
        ctl.on_check_finished(self.update(), None, False)
        self.assertTrue(ctl.update_action.isVisible())
        self.assertEqual(ctl.update_action.text(), '更新到 0.1.3…')
        self.assertEqual(len(self.notes), 1)
        self.assertIn('有新版本 0.1.3 可以更新', self.notes[0])
        ctl.on_check_finished(self.update(), None, False)
        self.assertEqual(len(self.notes), 1, 'the 24-hour check does not repeat it')
        self.assertEqual(self.quits, [], 'nothing downloads or quits by itself')

    def test_up_to_date_silent_unless_manual(self):
        ctl = self.make()
        ctl.on_check_finished(None, None, False)
        self.assertEqual(self.notes, [])
        ctl.on_check_finished(None, None, True)
        self.assertEqual(self.notes, ['目前的 0.1.2 已是最新版本。'])

    def test_errors_notify_only_when_manual(self):
        ctl = self.make()
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.on_check_finished(None, updater.UpdateError('無法連線到 GitHub'), False)
            self.assertEqual(self.notes, [])
            ctl.on_check_finished(None, updater.UpdateError('無法連線到 GitHub'), True)
        self.assertIn('檢查更新失敗', self.notes[0])

    def test_disabled_build(self):
        ctl = self.make(upd=False)
        self.assertFalse(ctl.check_action.isEnabled())
        self.assertIn('update token absent', ctl.check_action.toolTip())
        ctl.check(manual=True)
        self.assertIn('無法自動更新', self.notes[0])

    def test_menu_items(self):
        self.make()
        self.assertEqual([a.text() for a in self.menu.actions()], ['檢查更新', ''])

    def test_auto_check_off_schedules_nothing(self):
        ctl = self.make(auto_check=False)
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.start()
        self.assertIsNone(ctl.timer)
        ctl = self.make(auto_check=True)
        ctl.start()
        self.assertEqual(ctl.timer.interval(), 24 * 3600 * 1000)
        ctl.timer.stop()

    def test_declining_downloads_nothing(self):
        ctl = self.make()
        ctl.on_check_finished(self.update(), None, False)
        with mock.patch('whispernib.updater.Worker') as worker, contextlib.redirect_stdout(io.StringIO()):
            ctl.start_update()
            self.assertEqual(ctl.state, 'asking')
            ctl.decline()
        worker.assert_not_called()
        self.assertIsNone(ctl.cancel_event)
        self.assertEqual(ctl.state, 'available')

    # (the question, the download and its end, as the Updates page shows them: test_update_page.py)

    def test_download_failure_keeps_the_app(self):
        ctl = self.make()
        ctl.on_check_finished(self.update(), None, False)
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.on_download_finished(None, updater.UpdateError('SHA-256 不符'))
        self.assertIn('更新失敗', self.notes[-1])
        self.assertEqual(self.quits, [])

    def test_a_policy_that_forbids_the_installer_refuses_before_the_download(self):
        # #164: Windows Installer would end with 1625 after this program had already gone
        ctl = self.make()
        ctl.on_check_finished(self.update(), None, False)
        ctl.updater = SimpleNamespace(installed='0.1.2',
                                      download=lambda *a, **kw: self.fail('downloaded'))
        ctl.install_dir = None
        blocked = updater.UpdateError('policy forbids it (DisableMSI=2)')
        with mock.patch.object(updater, 'check_installer_allowed', side_effect=blocked) as check:
            work = ctl._download_job(self.update(), threading.Event())
            with self.assertRaises(updater.UpdateError) as caught:
                work()
            check.assert_called_once()
            self.assertIs(caught.exception, blocked)
            with self.assertRaises(updater.UpdateError):    # the last look before installing
                ctl._last_checks()('/x/a.msi')
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.on_download_finished(None, blocked)
        self.assertEqual(ctl.state, 'failed')
        self.assertIn('DisableMSI=2', ctl.failure)
        self.assertIn('更新失敗', self.notes[-1])
        self.assertEqual(self.quits, [], 'the program keeps running')

    def test_verified_download_starts_msiexec_then_quits(self):
        ctl = self.make()
        order = []
        ctl.prepare_exit = lambda: order.append('release')
        ctl.on_check_finished(self.update(), None, False)
        from whispernib import app_paths
        with mock.patch('whispernib.updater.installer_present', return_value=True), \
                mock.patch('whispernib.updater.launch_installer',
                           side_effect=lambda argv, popen=None, **kw: order.append(argv) or SimpleNamespace(pid=9)), \
                mock.patch.object(app_paths, 'log_dir', return_value=self.tmp.name), \
                contextlib.redirect_stdout(io.StringIO()), worker_ends(ctl):
            ctl.on_download_finished('/x/WhisperWriter-zhTW-0.1.3-q8_0.msi', None)
            assert_within(self, lambda: self.quits, 'the installation to begin')
        self.assertEqual(order[0], 'release')
        self.assertEqual(order[1][1:3], ['/i', '/x/WhisperWriter-zhTW-0.1.3-q8_0.msi'])
        self.assertEqual(order[1][-1], 'WWRELAUNCH=1')
        self.assertEqual(self.quits, [1])
        with open(updater.pending_path(self.tmp.name), encoding='utf-8') as f:
            pending = json.load(f)
        self.assertEqual((pending['version'], pending['from_version']), ('0.1.3', '0.1.2'))

    def test_the_tray_ends_through_exit_now_when_given(self):
        ctl = self.make()
        ended = []
        ctl.exit_now = ended.append
        ctl.on_check_finished(self.update(), None, False)
        from whispernib import app_paths
        with mock.patch('whispernib.updater.installer_present', return_value=True), \
                mock.patch('whispernib.updater.launch_installer', return_value=SimpleNamespace(pid=9)), \
                mock.patch.object(app_paths, 'log_dir', return_value=self.tmp.name), \
                contextlib.redirect_stdout(io.StringIO()), worker_ends(ctl):
            ctl.on_download_finished('/x/a.msi', None)
            assert_within(self, lambda: ended, 'the installation to begin')
        self.assertEqual(ended, [0])
        self.assertEqual(self.quits, [])

    def test_missing_msiexec_keeps_the_app(self):
        ctl = self.make()
        released = []
        ctl.prepare_exit = lambda: released.append(1)
        ctl.on_check_finished(self.update(), None, False)
        from whispernib import app_paths
        with mock.patch('whispernib.updater.installer_present', return_value=False), \
                mock.patch.object(app_paths, 'log_dir', return_value=self.tmp.name), \
                contextlib.redirect_stdout(io.StringIO()), worker_ends(ctl):
            ctl.on_download_finished('/x/a.msi', None)
            assert_within(self, lambda: ctl.state == 'failed', 'the installation to fail')
        self.assertEqual((self.quits, released), ([], []))
        self.assertIn('無法啟動安裝程式', self.notes[-1])
        self.assertIn('無法啟動安裝程式', ctl.failure)

    def test_a_failed_launch_after_the_release_says_why_and_quits(self):
        ctl = self.make()
        ctl.on_check_finished(self.update(), None, False)
        from whispernib import app_paths
        with mock.patch('whispernib.updater.installer_present', return_value=True), \
                mock.patch('whispernib.updater.launch_installer', side_effect=OSError('refused')), \
                mock.patch.object(app_paths, 'log_dir', return_value=self.tmp.name), \
                mock.patch('whispernib.update_toast.Notice.clear', side_effect=OSError('full')), \
                mock.patch('whispernib.update_ui.Modal.message') as message, \
                contextlib.redirect_stdout(io.StringIO()), worker_ends(ctl):
            ctl.on_download_finished('/x/a.msi', None)
            assert_within(self, lambda: self.quits, 'the program to quit')
        # in a window: the tray icon, which shows the notifications, is gone after the release. Not that
        # the current version stays in use: the program ends (#401)
        self.assertEqual([call.args[2] for call in message.call_args_list],
                         ['更新沒有完成，WhisperNib 即將結束。請再開啟一次。\n\n原因：refused'])
        self.assertNotIn('無法啟動安裝程式', self.notes[-1])
        self.assertEqual(self.quits, [1])
        self.assertFalse(os.path.exists(updater.pending_path(self.tmp.name)))

    def install(self, since='never', prepare_exit=None, quit_app=None, message=None):
        """An update up to its end, msiexec and the end of the process being fakes. The names of
        what happened, in order; `since`: from where on the log cannot be written."""
        ctl = self.make()
        did = self.did = []
        self.said = []

        def started(*_args, **_kwargs):
            did.append('msiexec')
            return SimpleNamespace(pid=9)

        def said(_parent, _title, text):
            self.said.append(text)
            if message is not None:
                message()
        ctl.prepare_exit = prepare_exit or (lambda: did.append('release'))
        ctl.exit_now = lambda code: did.append(f'exit {code}')
        ctl.quit_app = quit_app or (lambda: did.append('quit'))
        ctl.on_check_finished(self.update(), None, False)
        self.notes.clear()
        from whispernib import app_paths, update_ui
        log = FullDisk(since)
        with mock.patch.object(updater, 'installer_present', return_value=True), \
                mock.patch.object(updater, 'launch_installer', started), \
                mock.patch.object(app_paths, 'log_dir', return_value=self.tmp.name), \
                mock.patch.object(update_ui.Modal, 'message', said), \
                contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            ctl.on_download_finished('/x/a.msi', None)
            came = wait_for(lambda: ctl.state == 'failed' or any(d.startswith(('exit', 'quit')) for d in did),
                            timeout_s=5)
            for worker in [t for t in threading.enumerate() if isinstance(t, updater.Worker)]:
                worker.join(5)
            self.qapp.processEvents()
        self.assertTrue(came, 'the program neither ended nor said that it failed')
        self.pending = os.path.exists(updater.pending_path(self.tmp.name))
        return ctl

    def test_the_process_ends_once_msiexec_runs_whatever_the_log_does(self):
        for since in ('msiexec started', 'msiexec pid', 'msiexec started; quitting', 'files released'):
            with self.subTest(since=since):
                self.install(since)
                self.assertEqual((self.did, self.said, self.pending),
                                 (['release', 'msiexec', 'exit 0'], [], True))

    def test_a_full_disk_before_the_release_keeps_the_program(self):
        ctl = self.install('ready to install')
        self.assertEqual((self.did, self.said, self.pending), ([], [], False))
        self.assertEqual(ctl.state, 'failed')
        self.assertIn('No space left', ctl.failure)
        self.assertEqual(len(self.notes), 1)
        self.assertIn('無法啟動安裝程式', self.notes[0])

    def test_a_release_that_fails_is_said_once_and_the_program_quits(self):
        def on_the_worker():
            raise RuntimeError('the engine did not end')

        def on_the_gui_thread():
            return on_the_worker
        for since, release in (('never', on_the_gui_thread), ('Traceback', on_the_gui_thread),
                               ('never', on_the_worker)):       # called at once: the GUI thread raises
            with self.subTest(since=since, release=release.__name__):
                self.install(since, prepare_exit=release)
                self.assertEqual((self.did, self.pending), (['quit'], False))
                self.assertEqual(self.said, ['更新沒有完成，WhisperNib 即將結束。請再開啟一次。\n\n'
                                             '原因：更新發生錯誤（RuntimeError）'])
                self.assertEqual(self.notes, [], 'the tray icon is gone by now')

    def test_a_look_for_a_dictation_that_fails_keeps_the_program_and_its_dictations(self):
        """#401: the last look, with the worker waiting for the answer and every dictation refused."""
        held, looks = [], []

        def find():
            looks.append(1)
            if held:                # the look of on_release_asked, not the ones before
                raise RuntimeError('no such window')
            return ()
        real = self.make

        def make(**kw):
            ctl = real(**kw)
            ctl.find_blockers, ctl.hold_dictations = find, held.append
            return ctl
        with mock.patch.object(self, 'make', make):
            ctl = self.install()
        self.assertGreater(len(looks), 1, 'control: it looked')
        self.assertEqual((held, self.did, self.said, self.pending), ([True, False], [], [], False))
        self.assertEqual((ctl.state, len(self.notes)), ('failed', 1))

    def test_after_the_release_the_program_ends_even_when_quitting_fails(self):
        def fails():
            raise RuntimeError('the engine did not end')
        for since in ('never', 'Traceback'):
            with self.subTest(since=since):
                self.install(since, prepare_exit=lambda: fails, quit_app=fails)
                self.assertEqual((self.did, len(self.said)), (['exit 1'], 1))
        self.install(prepare_exit=lambda: fails, message=fails)     # the window cannot be shown
        self.assertEqual(self.did, ['quit'])

    def test_previous_pending_update_reported_from_the_installed_version(self):
        ctl = self.make()
        ctl.updater.installed = '0.1.3'      # the relaunched program is the new version
        updater.write_pending(self.tmp.name, '0.1.3', '0.1.2', '/x/a.msi', '/nonexistent.log')
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.report_last_result()
        self.assertEqual(self.notes, ['已更新到 0.1.3。'])
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_the_start_after_a_failed_update_says_so_once(self):
        """#211: the MSI started the older version again, while its log had no last line yet."""
        ctl = self.make(auto_check=False)
        updater.write_pending(self.tmp.name, '0.1.3', '0.1.2', '/x/a.msi', '/nonexistent.log')
        with mock.patch.object(sys, 'argv', ['WhisperNib.exe', updater.UPDATE_FAILED_FLAG]), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ctl.announce_outcome(), 'nothing says "ready" as after a success')
            ctl.start()
        self.assertEqual(len(self.notes), 1)
        self.assertIn('更新到 0.1.3 失敗', self.notes[0])
        self.assertIn('仍使用目前的版本', self.notes[0])
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_the_first_start_after_an_update_says_at_once_that_it_loads(self):
        # #250: at the tray icon, not when the engine is ready; start() does not say it again
        ctl = self.make(auto_check=False)
        ctl.updater.installed = '0.1.3'
        updater.write_pending(self.tmp.name, '0.1.3', '0.1.2', '/x/a.msi', '/nonexistent.log')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(ctl.announce_outcome())
            ctl.start()
            ctl.tell_ready()
        self.assertEqual(self.notes, ['已更新到 0.1.3。正在載入模型，載入完成後就可以口述。',
                                      '已更新到 0.1.3。準備好了，可以開始口述。'])
        self.assertIn("previous update result 0 for '0.1.3'", out.getvalue())     # CI reads it

    def test_an_outcome_that_cannot_be_told_yet_is_left_to_the_start(self):
        ctl = self.make(auto_check=False)
        updater.write_pending(self.tmp.name, '0.1.3', '0.1.2', '/x/a.msi', '/nonexistent.log')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ctl.announce_outcome())
            self.assertEqual(self.notes, [])
            ctl.updater.installed = '0.1.3'
            ctl.start()
        self.assertEqual(self.notes, ['已更新到 0.1.3。'])

    def test_a_failed_update_says_nothing_about_loading(self):
        ctl = self.make()
        with open(os.path.join(self.tmp.name, updater.RESULT_FILE), 'w', encoding='utf-8') as f:
            json.dump({'version': '0.1.3', 'exit_code': 1602}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ctl.announce_outcome())
        self.assertNotIn('載入', self.notes[0])

    def test_previous_result_reported_and_msi_removed(self):
        ctl = self.make()
        with open(os.path.join(self.tmp.name, updater.RESULT_FILE), 'w', encoding='utf-8') as f:
            json.dump({'version': '0.1.3', 'exit_code': 0}, f)
        with open(os.path.join(self.tmp.name, 'WhisperWriter-zhTW-0.1.3-q8_0.msi'), 'wb') as f:
            f.write(b'x')
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.report_last_result()
        self.assertEqual(self.notes, ['已更新到 0.1.3。'])
        self.assertEqual(os.listdir(self.tmp.name), [])


class Wiring(unittest.TestCase):
    def test_schema_default_on(self):
        from whispernib import config_models
        schema = config_models.ui_schema()
        self.assertIs(schema['updates']['auto_check']['value'], True)

    def test_schema_channel_defaults_to_stable(self):
        from whispernib import config_models
        channel = config_models.ui_schema()['updates']['channel']
        self.assertEqual(channel['value'], 'stable')
        self.assertEqual(channel['type'], 'str')
        self.assertEqual(channel['options'], list(updater.CHANNELS))
        # English source string since rc.4 wave D (zh-TW comes with the i18n wave)
        self.assertIn('• stable: released versions only.', channel['description'])
        self.assertIn('• beta: also release candidates', channel['description'])
        self.assertIn('-rc.N', channel['description'])

    def test_settings_window_offers_the_channel_as_a_button_group(self):
        # Two options: a Semantic button group (ui-design.md: fewer than 4 options).
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from whispernib import app_paths
        from whispernib.ui.widgets.buttons import ButtonGroup
        from whispernib.ui.settings_window import SettingsWindow
        from whispernib.utils import ConfigManager
        for patch in (mock.patch.object(ConfigManager, '_instance', None),
                      mock.patch.dict(app_paths._configured)):
            patch.start()
            self.addCleanup(patch.stop)
        ConfigManager.initialize()
        win = SettingsWindow()
        self.addCleanup(win.deleteLater)
        group = win.findChild(ButtonGroup, 'updates_channel_input')
        self.assertIsNotNone(group)
        self.assertEqual(group.options(), ['stable', 'beta'])
        self.assertEqual(group.value(), 'stable')
        win.close()

    def test_the_settings_window_case_leaves_no_configuration_behind(self):
        # #90: it used to leave the real ConfigManager singleton (misc.playful_status_text on)
        # for every later module of the shard, which made a bare RecIndicator pick random
        # Transcribing phrases and test_rec_indicator_session fail on their widths
        from whispernib import app_paths
        from whispernib.utils import ConfigManager
        name = 'test_settings_window_offers_the_channel_as_a_button_group'
        with mock.patch.object(ConfigManager, '_instance', None), \
                mock.patch.dict(app_paths._configured):
            folders = dict(app_paths._configured)
            result = unittest.TestResult()
            Wiring(name).run(result)
            self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
            self.assertIsNone(ConfigManager._instance)
            self.assertEqual(app_paths._configured, folders)

    def test_main_passes_the_configured_channel(self):
        from whispernib import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        host.notify = host.exit_app = lambda *a: None
        seen = {}

        def fake_env(channel='stable', **kw):
            seen['channel'] = channel
            return None, 'update token absent'
        for configured in ('beta', 'stable', None):
            with mock.patch('whispernib.app_paths.is_frozen', return_value=True), \
                    mock.patch('whispernib.updater.from_environment', side_effect=fake_env), \
                    mock.patch.object(main.ConfigManager, 'get_config_value', return_value=configured), \
                    mock.patch('whispernib.update_ui.UpdateController.__init__', return_value=None):
                host.setup_updater()
            self.assertEqual(seen['channel'], configured)

    def test_main_lets_the_updater_hold_the_activation_key(self):
        # #355: without this the last look before the restart cannot keep a dictation out
        from whispernib import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        host.notify = host.exit_app = lambda *a: None
        with mock.patch('whispernib.app_paths.is_frozen', return_value=True), \
                mock.patch('whispernib.updater.from_environment', return_value=(None, 'x')), \
                mock.patch.object(main.ConfigManager, 'get_config_value', return_value=None), \
                mock.patch('whispernib.update_ui.UpdateController.__init__',
                           return_value=None) as init:
            host.setup_updater()
        self.assertEqual(init.call_args.kwargs['hold_dictations'], host.hold_dictations)

    def test_spec_bundles_build_info_and_no_token(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("os.environ['WW_BUILD_INFO']", spec)
        self.assertNotIn('WW_UPDATE_TOKEN_FILE', spec)
        self.assertIn("'whispernib.updater'", spec)
        self.assertIn("'whispernib.update_ui'", spec)

    def test_source_run_has_no_updater(self):
        from whispernib import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        with mock.patch('whispernib.app_paths.is_frozen', return_value=False):
            host.setup_updater()
        self.assertIsNone(host.update_controller)


if __name__ == '__main__':
    unittest.main()
