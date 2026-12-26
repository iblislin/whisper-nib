# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#233: the model list verifies downloaded models without hashing or fetching again every time.

- the digests (models.DigestCache with a store) outlive the process: keyed by normalised path,
  size and mtime_ns, written atomically, a corrupt store is an empty one, a changed file is hashed
  again, and a download records the digest it was verified with;
- the releases and their SHA256SUMS.txt (models.ResponseCache) are fetched with If-None-Match;
  a 304 reuses the stored copy, a SHA256SUMS.txt the release still lists is not asked for at all,
  and with no network the stored copies are used and the listing says so;
- update_ui.ModelController: a row whose file did not change shows its verdict with no hashing
  (after a restart too), showing the list again asks nothing and hashes nothing, the files are
  hashed one after another (the one being read has a percentage, the others wait), hashing does
  not wait for the network, and 「重新檢查」 reads every file anew;
- ui/model_list.py shows 「檢查中… N%」, 「等待檢查」, the offline notice and 「重新檢查」.

The GitHub side is test_models.FakeModelsRelease on 127.0.0.1: nothing real is fetched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_verify_cache
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import json
import shutil
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import models  # noqa: E402
from whisperwriter import update_ui  # noqa: E402
from whisperwriter import updater  # noqa: E402
from whisperwriter.ui.model_list import ModelList  # noqa: E402
from test_model_list import APP, ControllerCase, Temp, pump  # noqa: E402,F401
from test_models import Q8, F16, SENTINEL, FakeModelsRelease  # noqa: E402
from wait_support import assert_within  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())


class Counting:
    """A hasher that counts its calls (and reports progress like sha256_file)."""
    progress = True

    def __init__(self, gate=None):
        self.calls = []
        self.gate = gate                    # an Event: the FIRST call waits for it after 1 block

    def __call__(self, path, cancel=None, progress=None):
        self.calls.append(path)
        if self.gate is not None and len(self.calls) == 1:
            def held(done, total):
                if progress is not None:
                    progress(done, total)
                if done < total:
                    self.gate.wait(20)
            return models.sha256_file(path, cancel, block=max(1, os.path.getsize(path) // 4),
                                      progress=held)
        return models.sha256_file(path, cancel, progress=progress)


class Folder(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = os.path.join(self.root, 'state', 'model-digests.json')

    def put(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path


class PersistentDigests(Folder):
    def test_an_unchanged_file_is_not_hashed_after_a_restart(self):
        path = self.put('m.bin', b'model bytes')
        first = Counting()
        self.assertEqual(models.DigestCache(first, store=self.store).digest(path),
                         hashlib.sha256(b'model bytes').hexdigest())
        again = Counting()
        cache = models.DigestCache(again, store=self.store)     # the next run of the app
        self.assertEqual(cache.known(path), hashlib.sha256(b'model bytes').hexdigest())
        self.assertEqual(cache.digest(path), hashlib.sha256(b'model bytes').hexdigest())
        self.assertEqual((len(first.calls), again.calls), (1, []))

    def test_the_store_keys_by_normalised_path_size_and_mtime(self):
        path = self.put('m.bin', b'abc')
        models.DigestCache(store=self.store).digest(path)
        with open(self.store, encoding='utf-8') as f:
            data = json.load(f)
        st = os.stat(path)
        self.assertEqual(data['files'], {os.path.normcase(os.path.abspath(path)): {
            'size': 3, 'mtime_ns': st.st_mtime_ns, 'sha256': hashlib.sha256(b'abc').hexdigest()}})

    def test_a_changed_file_is_hashed_again_and_replaces_its_entry(self):
        path = self.put('m.bin', b'abc')
        models.DigestCache(store=self.store).digest(path)
        self.put('m.bin', b'abcd')
        hasher = Counting()
        cache = models.DigestCache(hasher, store=self.store)
        self.assertIsNone(cache.known(path))
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abcd').hexdigest())
        self.assertEqual(len(hasher.calls), 1)
        with open(self.store, encoding='utf-8') as f:
            self.assertEqual(len(json.load(f)['files']), 1)

    def test_a_same_size_change_is_seen_by_its_mtime(self):
        path = self.put('m.bin', b'abc')
        models.DigestCache(store=self.store).digest(path)
        self.put('m.bin', b'xyz')
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertIsNone(models.DigestCache(store=self.store).known(path))

    def test_a_corrupt_or_unreadable_store_is_an_empty_one(self):
        path = self.put('m.bin', b'abc')
        os.makedirs(os.path.dirname(self.store))
        for content in ('{not json', '[1, 2]', '{"files": {"x": 5}}',
                        '{"files": {"%s": {"size": "3", "mtime_ns": 1, "sha256": "a"}}}' % 'p'):
            with open(self.store, 'w', encoding='utf-8') as f:
                f.write(content)
            hasher = Counting()
            cache = models.DigestCache(hasher, store=self.store)
            self.assertEqual(cache.digest(path), hashlib.sha256(b'abc').hexdigest(), content)
            self.assertEqual(len(hasher.calls), 1, content)
        os.remove(self.store)
        os.makedirs(self.store)             # a folder where the file should be: unreadable
        cache = models.DigestCache(store=self.store)
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abc').hexdigest())

    def test_an_unwritable_store_is_no_error(self):
        blocker = self.put('blocker', b'a file, so no folder can be made under it')
        cache = models.DigestCache(store=os.path.join(blocker, 'digests.json'))
        path = self.put('m.bin', b'abc')
        self.assertEqual(cache.digest(path), hashlib.sha256(b'abc').hexdigest())
        self.assertEqual(cache.known(path), hashlib.sha256(b'abc').hexdigest())

    def test_the_write_is_atomic_and_leaves_no_temporary_file(self):
        path = self.put('m.bin', b'abc')
        models.DigestCache(store=self.store).digest(path)
        self.assertEqual(os.listdir(os.path.dirname(self.store)), ['model-digests.json'])

    def test_a_recorded_digest_is_known_without_hashing(self):
        path = self.put('m.bin', b'abc')
        hasher = Counting()
        models.DigestCache(hasher, store=self.store).record(path, 'AB' * 32)
        self.assertEqual(models.DigestCache(hasher, store=self.store).digest(path), 'ab' * 32)
        self.assertEqual(hasher.calls, [])

    def test_forget_makes_the_next_digest_hash_again(self):
        path = self.put('m.bin', b'abc')
        hasher = Counting()
        cache = models.DigestCache(hasher, store=self.store)
        cache.digest(path)
        cache.forget(path)
        self.assertIsNone(models.DigestCache(store=self.store).known(path))
        cache.digest(path)
        self.assertEqual(len(hasher.calls), 2)

    def test_the_app_wide_store_is_in_the_user_data_dir(self):
        from whisperwriter import app_paths
        self.assertEqual(models._default_digest_store(), app_paths.model_digests_path())
        self.assertEqual(os.path.dirname(app_paths.model_digests_path()),
                         app_paths.user_data_dir())
        self.assertEqual(os.path.dirname(app_paths.release_cache_path()),
                         app_paths.user_data_dir())


class ReleaseServer(unittest.TestCase):
    def setUp(self):
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        self.logs = []
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=self.logs.append,
                                      api_base=self.gh.base)
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cache = models.ResponseCache(store=os.path.join(self.root, 'release-cache.json'))

    def requests(self, kind):
        return [(p, tag) for p, tag in self.gh.conditional if kind in p]


class ConditionalRequests(ReleaseServer):
    def test_the_second_listing_is_a_conditional_request_answered_304(self):
        first = models.fetch_listing(self.client, self.cache)
        again = models.fetch_listing(self.client, self.cache)
        self.assertEqual(again, first)
        tagged = [tag for _p, tag in self.requests(models.LEGACY_ROUND)]
        self.assertEqual(tagged[0], None)
        self.assertTrue(tagged[1] and tagged[1].startswith('"'), tagged)
        self.assertEqual(self.gh.not_modified, 1)
        self.assertEqual(self.cache.counts['not_modified'], 1)
        self.assertFalse(again.offline)

    def test_the_stored_copy_survives_a_restart(self):
        models.fetch_listing(self.client, self.cache)
        cache = models.ResponseCache(store=os.path.join(self.root, 'release-cache.json'))
        models.fetch_listing(self.client, cache)
        self.assertEqual(cache.counts['not_modified'], 1)

    def test_a_sums_file_without_a_listed_digest_is_a_conditional_request(self):
        listing = models.fetch_listing(self.client, self.cache)
        how = []
        first = models.fetch_expected(self.client, listing, self.cache, how)
        again = models.fetch_expected(self.client, listing, self.cache, how)
        self.assertEqual(first, again)
        self.assertEqual(how, ['fetched', 'not_modified'])
        self.assertEqual(self.requests('/blob/4')[-1][1], self.cache.get('asset:4')['etag'])

    def test_a_sums_file_the_release_lists_with_the_same_digest_is_not_requested(self):
        self.gh.release['assets'][3]['digest'] = 'sha256:' + hashlib.sha256(self.gh.sums).hexdigest()
        listing = models.fetch_listing(self.client, self.cache)
        models.fetch_expected(self.client, listing, self.cache)
        before = len(self.requests('assets/'))
        how = []
        expected = models.fetch_expected(self.client, listing, self.cache, how)
        self.assertEqual(how, ['reused'])
        self.assertEqual(len(self.requests('assets/')), before, 'no request at all')
        self.assertEqual(expected[Q8], hashlib.sha256(self.gh.model).hexdigest())

    def test_a_changed_sums_file_is_fetched_again(self):
        self.gh.release['assets'][3]['digest'] = 'sha256:' + hashlib.sha256(self.gh.sums).hexdigest()
        listing = models.fetch_listing(self.client, self.cache)
        models.fetch_expected(self.client, listing, self.cache)
        self.gh.sums = f'{"2" * 64}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['digest'] = 'sha256:' + hashlib.sha256(self.gh.sums).hexdigest()
        listing = models.fetch_listing(self.client, self.cache)
        how = []
        self.assertEqual(models.fetch_expected(self.client, listing, self.cache, how)[Q8], '2' * 64)
        self.assertEqual(how, ['fetched'])

    def test_a_release_github_answers_with_an_error_is_not_hidden_by_the_stored_copy(self):
        models.fetch_listing(self.client, self.cache)
        self.gh.tag_status = 404
        with self.assertRaises(updater.HttpStatusError):
            models.fetch_listing(self.client, self.cache)

    def test_with_no_network_the_stored_copies_are_used_and_the_listing_says_so(self):
        listing = models.fetch_listing(self.client, self.cache)
        expected = models.fetch_expected(self.client, listing, self.cache)
        self.gh.close()
        offline = models.fetch_listing(self.client, self.cache)
        self.assertTrue(offline.offline)
        self.assertEqual(offline.models, listing.models)
        how = []
        self.assertEqual(models.fetch_expected(self.client, offline, self.cache, how), expected)
        self.assertEqual(how, ['offline'])
        self.assertTrue(self.logs)
        self.assertNotIn(SENTINEL, ' '.join(self.logs))

    def test_with_no_network_and_nothing_stored_it_is_an_error(self):
        self.gh.close()
        with self.assertRaises(updater.UpdateError):
            models.fetch_listing(self.client, self.cache)

    def test_the_stored_sums_are_known_without_a_request(self):
        listing = models.fetch_listing(self.client, self.cache)
        models.fetch_expected(self.client, listing, self.cache)
        cache = models.ResponseCache(store=os.path.join(self.root, 'release-cache.json'))
        self.assertEqual(models.stored_expected(cache)[Q8], hashlib.sha256(self.gh.model).hexdigest())
        self.assertEqual(models.stored_expected(models.ResponseCache()), {})

    def test_a_corrupt_release_cache_is_an_empty_one(self):
        path = os.path.join(self.root, 'release-cache.json')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{"entries": {"x": "not a dict"}, ')
        cache = models.ResponseCache(store=path)
        self.assertEqual(cache.entries(), {})
        models.fetch_listing(self.client, cache)
        self.assertEqual(cache.counts['fetched'], 1)

    def test_no_request_carries_the_token_and_no_log_names_it(self):
        listing = models.fetch_listing(self.client, self.cache)
        models.fetch_expected(self.client, listing, self.cache)
        models.fetch_listing(self.client, self.cache)
        self.assertNotIn(SENTINEL, json.dumps(self.cache.entries()))
        self.assertNotIn(SENTINEL, ' '.join(self.logs))


class DownloadRecordsItsDigest(ReleaseServer):
    def test_a_fresh_download_is_never_hashed_again(self):
        listing = models.fetch_listing(self.client)
        remote = next(r for r in listing.models if r.file == Q8)
        hasher = Counting()
        digests = models.DigestCache(hasher, store=os.path.join(self.root, 'digests.json'))
        path = models.download_model(self.client, listing, remote, os.path.join(self.root, 'm'),
                                     digests=digests)
        again = models.DigestCache(hasher, store=os.path.join(self.root, 'digests.json'))
        self.assertEqual(again.digest(path), hashlib.sha256(self.gh.model).hexdigest())
        self.assertEqual(hasher.calls, [])


class ControllerBase(ControllerCase):
    """update_ui.ModelController over the persistent caches."""

    def setUp(self):
        super().setUp()
        self.state_dir = os.path.join(self.root, 'state')
        self.hasher = Counting()

    def stores(self):
        return (models.DigestCache(self.hasher, store=os.path.join(self.state_dir, 'd.json')),
                models.ResponseCache(store=os.path.join(self.state_dir, 'r.json')))

    def make(self, factory=None):
        digests, releases = self.stores()
        ctl = update_ui.ModelController(
            factory or (lambda: (self.client, 'enabled')), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir, digests=digests,
            release_cache=releases)
        self.addCleanup(ctl.shutdown)
        return ctl

    def state(self, ctl, key):
        return getattr(ctl.check(key), 'state', ctl.check(key))

    def verified_once(self):
        """A first run: the file is hashed once and verified."""
        self.put(Q8, self.gh.model)
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the first verdict')
        self.assertEqual(len(self.hasher.calls), 1)
        ctl.shutdown()
        return ctl


class Controller(ControllerBase):
    def test_after_a_restart_the_verdict_needs_no_hashing_and_no_network(self):
        self.verified_once()
        self.gh.close()                     # the next run has no network at all
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the stored verdict')
        self.assertEqual(len(self.hasher.calls), 1, 'not hashed again')
        assert_within(self, lambda: ctl.listing is not None, 'the stored listing')
        self.assertTrue(ctl.listing.offline)
        self.assertTrue(ctl.list_notice)

    def test_the_verdict_is_shown_before_the_network_answers(self):
        self.verified_once()
        gate = threading.Event()
        self.addCleanup(gate.set)
        real = self.client

        class Slow:
            def __getattr__(self, name):
                return getattr(real, name)

            def release_by_tag(self, tag, **kw):
                gate.wait(20)
                return real.release_by_tag(tag, **kw)
        ctl = self.make(lambda: (Slow(), 'enabled'))
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified',
                      'the verdict while the listing is held')
        self.assertIsNone(ctl.listing)
        gate.set()
        assert_within(self, lambda: ctl.listing is not None, 'the listing')

    def test_showing_the_list_again_asks_nothing_and_hashes_nothing(self):
        self.put(Q8, self.gh.model)
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the first verdict')
        assert_within(self, lambda: ctl._sums == 'done', 'the sums')
        seen = len(self.gh.seen)
        for _ in range(3):                  # three tab switches
            ctl.start_checks()
            self.assertEqual(self.state(ctl, 'q8_0'), 'verified', 'never 檢查中 again')
        self.assertEqual(len(self.gh.seen), seen)
        self.assertEqual(len(self.hasher.calls), 1)

    def test_a_tab_switch_while_hashing_does_not_start_the_hash_again(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.hasher = Counting(gate)
        self.put(Q8, self.gh.model * 50)
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: ctl.check_percent('q8_0') is not None, 'the hash under way')
        ctl.start_checks()
        ctl.start_checks()
        gate.set()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'mismatch' and not ctl._waiting,
                      'the verdict, nothing left to hash')
        self.assertEqual(len(self.hasher.calls), 1)

    def test_files_are_hashed_one_after_another_with_a_percentage(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.hasher = Counting(gate)
        self.put(Q8, self.gh.model * 50)
        self.put(F16, b'f' * 5000)
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: (ctl.check('q8_0'), ctl.check('f16'))
                      == (update_ui.VERIFYING, update_ui.QUEUED), 'one read, one waiting')
        assert_within(self, lambda: ctl.check_percent('q8_0') == 25, 'a quarter read')
        self.assertIsNone(ctl.check_percent('f16'))
        gate.set()
        assert_within(self, lambda: self.state(ctl, 'f16') == 'mismatch', 'both done')
        self.assertEqual(self.state(ctl, 'q8_0'), 'mismatch')
        self.assertEqual(len(self.hasher.calls), 2)

    def test_hashing_does_not_wait_for_the_network(self):
        self.put(Q8, self.gh.model)
        gate = threading.Event()
        self.addCleanup(gate.set)
        real = self.client

        class Slow:
            def __getattr__(self, name):
                return getattr(real, name)

            def release_by_tag(self, tag, **kw):
                gate.wait(20)
                return real.release_by_tag(tag, **kw)
        ctl = self.make(lambda: (Slow(), 'enabled'))
        ctl.ensure_listing()
        # the digest is in the cache a moment before the GUI thread hears that the hash ended:
        # wait for the row's own end of the hash (it leaves the hashing queue), then it can only
        # be waiting for the sums, which the held listing keeps from coming
        assert_within(self, lambda: ctl.digests.known(os.path.join(self.dir, Q8))
                      and 'q8_0' not in ctl._waiting, 'the hash done while the listing is held')
        self.assertIsNone(ctl.listing)
        self.assertEqual(ctl.check('q8_0'), update_ui.VERIFYING, 'waits for the sums')
        gate.set()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'compared on arrival')

    def test_check_again_hashes_every_file_and_asks_for_the_sums_again(self):
        self.put(Q8, self.gh.model)
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the first verdict')
        assert_within(self, lambda: ctl._sums == 'done', 'the sums')
        sums_requests = len([p for p, _a in self.gh.seen if p.endswith('/assets/4')])
        ctl.recheck()
        assert_within(self, lambda: len(self.hasher.calls) == 2, 'hashed again')
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the new verdict')
        assert_within(self, lambda: len([p for p, _a in self.gh.seen
                                         if p.endswith('/assets/4')]) == sums_requests + 1,
                      'the sums asked again')

    def test_a_download_is_verified_without_a_second_hash(self):
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: ctl.listing is not None, 'the listing')
        ctl.download('q8_0')
        assert_within(self, lambda: self.installed, 'the download')
        self.assertEqual(self.state(ctl, 'q8_0'), 'verified')
        ctl.start_checks()                  # the list looks again
        self.assertEqual(self.state(ctl, 'q8_0'), 'verified')
        self.assertEqual(self.hasher.calls, [])

    def test_with_no_sums_ever_fetched_a_file_is_unverified(self):
        self.put(Q8, self.gh.model)
        self.gh.close()
        ctl = self.make()
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'unverified', 'unverified')
        self.assertIsNone(ctl.listing)


class ListShows(ControllerBase):
    """ui/model_list.py's words for the new states (zh-TW)."""

    def panel(self, ctl):
        # a model path elsewhere, so that no row is 「使用中」 (that state wins over the others)
        elsewhere = self.put('elsewhere.bin', b'another model', folder=self.root)
        panel = ModelList(path_value=lambda: elsewhere)
        self.addCleanup(panel.deleteLater)
        panel.set_controller(ctl)
        self.addCleanup(panel.set_controller, None)
        return panel

    def test_the_percentage_and_the_waiting_row(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.hasher = Counting(gate)
        self.put(Q8, self.gh.model * 50)
        self.put(F16, b'f' * 5000)
        ctl = self.make()
        panel = self.panel(ctl)
        ctl.ensure_listing()
        assert_within(self, lambda: ctl.check_percent('q8_0') == 25, 'a quarter read')
        assert_within(self, lambda: panel.status_text('q8_0') == '檢查中… 25%', 'the percentage')
        self.assertEqual(panel.status_text('f16'), '等待檢查')
        self.assertFalse(panel.button('f16').isEnabled())
        gate.set()
        assert_within(self, lambda: panel.status_text('f16') == '檢查碼不符', 'done')

    def test_the_offline_notice(self):
        self.verified_once()
        self.gh.close()
        ctl = self.make()
        panel = self.panel(ctl)
        ctl.ensure_listing()
        assert_within(self, lambda: ctl.listing is not None, 'the stored listing')
        panel.refresh()
        self.assertFalse(panel.message.isHidden())
        self.assertIn('GitHub', panel.message.text())

    def test_check_again_is_offered(self):
        ctl = self.make()
        panel = self.panel(ctl)
        self.assertFalse(panel.recheck_button.isHidden())
        self.assertEqual(panel.recheck_button.text(), '重新檢查')

    def test_check_again_from_the_list(self):
        self.put(Q8, self.gh.model)
        ctl = self.make()
        panel = self.panel(ctl)
        ctl.ensure_listing()
        assert_within(self, lambda: self.state(ctl, 'q8_0') == 'verified', 'the first verdict')
        panel.recheck_button.click()
        assert_within(self, lambda: len(self.hasher.calls) == 2, 'hashed again')


class CheckAgainWaits(ControllerBase):
    """#432: 「重新檢查」 is disabled while a check runs, and never stays so."""
    BUSY = '正在檢查模型，請等檢查完成。'
    panel = ListShows.panel

    def reading(self, ctl):
        assert_within(self, lambda: ctl.check_percent('q8_0'), 'a part of the file is read')

    def held_hash(self):
        """The next hash waits for the returned gate."""
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.hasher.gate, self.hasher.calls[:] = gate, []
        return gate

    def held_sums(self, fails=False):
        """The SHA256SUMS.txt answer waits for the returned gate."""
        gate, real = threading.Event(), models.fetch_expected
        self.addCleanup(gate.set)

        def fetch(*args, **kwargs):
            gate.wait(20)
            if fails:
                raise updater.UpdateError('no answer')
            return real(*args, **kwargs)
        patcher = mock.patch.object(models, 'fetch_expected', fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gate

    def checked(self, factory=None):
        """A panel whose first check is done."""
        self.put(Q8, self.gh.model)
        ctl = self.make(factory)
        panel = self.panel(ctl)
        ctl.ensure_listing()
        self.wait_enabled(panel)
        return ctl, panel

    def wait_enabled(self, panel):
        assert_within(self, panel.recheck_button.isEnabled, 'the check is done')
        self.assertNotEqual(panel.recheck_button.toolTip(), self.BUSY)

    def assert_disabled(self, panel):
        self.assertEqual((panel.recheck_button.isEnabled(), panel.recheck_button.toolTip()),
                         (False, self.BUSY))

    def test_two_presses_make_one_check(self):
        ctl, panel = self.checked()
        gate = self.held_hash()
        panel.recheck_button.click()
        self.reading(ctl)
        self.assert_disabled(panel)
        panel.recheck_button.click()
        gate.set()
        self.wait_enabled(panel)
        self.assertEqual(len(self.hasher.calls), 1)

    def test_the_check_that_begins_by_itself(self):
        gate = self.held_hash()
        self.put(Q8, self.gh.model)
        ctl = self.make()
        panel = self.panel(ctl)
        ctl.ensure_listing()
        self.reading(ctl)
        self.assert_disabled(panel)
        gate.set()
        self.wait_enabled(panel)

    def test_disabled_while_the_first_sums_are_asked_for(self):
        # the list draws itself anew when the listing arrives, before the sums are asked for
        gate = self.held_sums()
        ctl = self.make()
        panel = self.panel(ctl)
        ctl.ensure_listing()
        assert_within(self, lambda: ctl.listing is not None, 'the listing')
        self.assert_disabled(panel)
        gate.set()
        self.wait_enabled(panel)

    def test_disabled_until_the_sums_are_there_though_no_row_changes(self):
        ctl, panel = self.checked()
        gate = self.held_sums()
        panel.recheck_button.click()
        assert_within(self, lambda: len(self.hasher.calls) == 2 and not ctl._waiting, 'hashed')
        self.assertEqual(self.state(ctl, 'q8_0'), 'verified')     # by the sums of before
        self.assert_disabled(panel)
        gate.set()
        self.wait_enabled(panel)

    def test_enabled_after_checksums_that_did_not_come(self):
        ctl, panel = self.checked()
        gate = self.held_sums(fails=True)
        panel.recheck_button.click()
        self.assert_disabled(panel)
        gate.set()
        self.wait_enabled(panel)

    def test_enabled_with_no_network_at_all(self):
        self.gh.close()
        self.checked()

    def test_enabled_in_a_build_that_cannot_ask(self):
        ctl, panel = self.checked(lambda: (None, 'no token'))
        panel.recheck_button.click()
        self.wait_enabled(panel)

    def test_enabled_after_a_file_that_vanished(self):
        ctl, panel = self.checked()
        gate = self.held_hash()
        panel.recheck_button.click()
        self.reading(ctl)
        self.assert_disabled(panel)
        os.remove(os.path.join(self.dir, Q8))
        gate.set()
        self.wait_enabled(panel)

    def test_the_page_opened_again_during_a_check(self):
        ctl, panel = self.checked()
        gate = self.held_hash()
        panel.recheck_button.click()
        other = self.panel(ctl)                 # built during the check
        self.assert_disabled(other)
        panel.set_controller(None)
        panel.set_controller(ctl)
        self.assert_disabled(panel)
        gate.set()
        self.wait_enabled(panel)
        self.wait_enabled(other)


if __name__ == '__main__':
    unittest.main()
