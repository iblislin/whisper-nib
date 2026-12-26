# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#274: a model download that breaks goes on where it stopped (src/whisperwriter/resumable.py), through
models.download_model, against a release on 127.0.0.1 whose storage answers as the real one does:
206 with Content-Range and ETag, 416 past the end, `If-Range` ignored. `plan` makes single answers
go wrong. No test waits: `resumable._wait` is replaced by one that notes the seconds.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_resume_download
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import errno
import hashlib
import io
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import model_delete  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import resumable  # noqa: E402
from whisperwriter import updater  # noqa: E402
from whisperwriter.ui import model_list  # noqa: E402
from test_model_list import ControllerCase  # noqa: E402
from test_models import F16, Q8, FakeModelsRelease  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402

CHUNK = updater.CHUNK
BODY = random.Random(274).randbytes(5 * CHUNK + 123)
SECOND = random.Random(275).randbytes(3000)
SIZE = len(BODY)
REAL_WAIT = resumable._wait
PART, NOTE, LOCK = Q8 + '.part', Q8 + '.part.json', Q8 + '.part.lock'


class Release(FakeModelsRelease):
    """`plan`: one dict for each coming request of the q8_0 file, then all goes well:
    status (nothing but that status), cut (that many bytes, then the line is dead), ignore (a 200 with
    the whole file for a Range), etag / start / total (what the 206 says instead of the truth), stall
    (an Event: silence after `cut` bytes until it is set)."""

    def __init__(self):
        super().__init__(model_bytes=BODY)
        self.plan, self.asked = [], []
        self.etag = '"one"'
        self.serve(BODY)

    def serve(self, body):
        self.model = body
        self.release['assets'][0]['size'] = len(body)
        self.release['assets'][1]['size'] = len(SECOND)
        self.sums = (f'{hashlib.sha256(body).hexdigest()}  {Q8}\n'
                     f'{hashlib.sha256(SECOND).hexdigest()}  {F16}\n').encode()

    def route(self, h):
        if h.path == '/blob/2':
            self._send(h, SECOND)
        elif h.path == '/blob/1':
            self.serve_part(h, self.model, self.plan, self.asked)
        else:
            super().route(h)

    def serve_part(self, h, whole, plan, asked):
        how = plan.pop(0) if plan else {}
        asked.append(h.headers.get('Range'))
        found = re.match(r'bytes=(\d+)-$', h.headers.get('Range') or '')
        at = int(found[1]) if found and not how.get('ignore') else 0
        body = whole[at:]
        status = how.get('status') or (416 if at and not body else 206 if at else 200)
        h.send_response(status)
        if status >= 400:
            h.end_headers()
            return
        if status == 206:
            h.send_header('Content-Range', f'bytes {how.get("start", at)}-{len(whole) - 1}/'
                                           f'{how.get("total", len(whole))}')
        h.send_header('ETag', how.get('etag', self.etag))
        h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        try:
            h.wfile.write(body[:how.get('cut', len(body))])
            h.wfile.flush()
            if how.get('stall') is not None:
                how['stall'].wait(20)
        except (BrokenPipeError, ConnectionResetError):
            pass


class Case(unittest.TestCase):
    RELEASE = Release

    def setUp(self):
        self.gh = self.RELEASE()
        self.addCleanup(self.gh.close)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.final = os.path.join(self.dir, Q8)
        self.logged, self.waits, self.progress = [], [], []
        self.client = updater.Updater(None, '0.4.0', 'app', log=self.logged.append,
                                      api_base=self.gh.base)
        self.replace(resumable, '_wait', lambda seconds, cancel: self.waits.append(seconds))
        self.replace(updater, 'REPORT_INTERVAL_S', 0)
        quiet = contextlib.redirect_stdout(io.StringIO())       # the rounds that are not listed
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def replace(self, owner, name, value):
        patcher = mock.patch.object(owner, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, index=0, free=10 ** 12, **kw):
        listing = models.fetch_listing(self.client)
        kw.setdefault('progress', lambda done, total: self.progress.append((done, total)))
        return models.download_model(self.client, listing, listing.models[index], self.dir,
                                     disk_usage=lambda _folder: SimpleNamespace(free=free), **kw)

    def fails(self, pattern='', error=updater.UpdateError, **kw):
        with self.assertRaisesRegex(error, pattern):
            self.get(**kw)

    def files(self):
        return sorted(os.listdir(self.dir))

    def note(self):
        with open(self.final + '.part.json', encoding='utf-8') as f:
            return json.load(f)

    def change_note(self, **changes):
        note = {**self.note(), **changes}
        with open(self.final + '.part.json', 'w', encoding='utf-8') as f:
            json.dump(note, f)

    def interrupted(self, at=2 * CHUNK + 10):
        """`at` bytes are kept, as after a connection that did not come back; the counters are new."""
        self.gh.plan = [{'cut': at}] + [{'status': 503}] * len(resumable.WAITS)
        self.fails('503')
        self.assertEqual(self.files(), [PART, NOTE])
        self.assertEqual(self.note()['written'], at)
        self.forget()

    def forget(self):
        self.gh.asked.clear()
        self.waits.clear()
        self.progress.clear()

    def whole(self, body=BODY):
        with open(self.final, 'rb') as f:
            self.assertTrue(f.read() == body, 'the file is the release\'s, byte for byte')
        self.assertEqual(self.files(), [Q8], 'no part, note or lock is left')


class TakenUpAgain(Case):
    def test_broken_once_it_goes_on_from_there_and_hashes_every_byte_once(self):
        at = 2 * CHUNK + 10
        self.gh.plan = [{'cut': at}]
        retrying = []
        with mock.patch.object(updater, 'sha256_file', side_effect=AssertionError('read again')):
            self.get(retrying=lambda: retrying.append(self.progress[-1]))
        self.whole()
        self.assertEqual(self.gh.asked, [None, f'bytes={at}-'])
        self.assertEqual((self.waits, retrying), ([1], [(at, SIZE)]))
        done = [d for d, _total in self.progress]
        self.assertEqual(done, sorted(done), 'the bar never goes back')
        self.assertEqual({total for _done, total in self.progress}, {SIZE})
        self.assertTrue([line for line in self.logged if 'trying again in 1 s' in line], self.logged)

    def test_five_tries_without_a_new_byte_end_it_and_the_next_time_goes_on(self):
        at = CHUNK + 7
        self.gh.plan = [{'cut': at}] + [{'status': 503}] * 5
        self.fails('503')
        self.assertEqual(self.waits, [1, 2, 4, 8, 15])
        self.assertEqual(self.files(), [PART, NOTE])
        self.assertEqual(models.downloaded_models({'LOCALAPPDATA': self.dir}), [])
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [f'bytes={at}-'])
        self.assertEqual(self.progress[0], (at, SIZE), 'the bar starts at the share that is here')

    def test_new_bytes_start_the_count_again(self):
        self.gh.plan = [{'cut': 1000}] * 12
        self.get()
        self.whole()
        self.assertEqual(self.waits, [1] * 12)

    def test_a_silent_line_is_a_broken_one(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.gh.plan = [{'cut': CHUNK, 'stall': go_on}]
        real_open, real_wait = self.client.open_asset, resumable._wait

        def impatient(asset, extra=None):
            reply = real_open(asset, extra)
            if not go_on.is_set() and asset['name'] == Q8:
                reply.fp.raw._sock.settimeout(0.2)
            return reply

        def wait(seconds, cancel):
            go_on.set()
            real_wait(seconds, cancel)
        self.client.open_asset = impatient
        self.replace(resumable, '_wait', wait)
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked[0], None)
        self.assertTrue(self.gh.asked[1].startswith('bytes='), self.gh.asked)

    def test_too_many_requests_is_waited_out_and_a_refusal_is_not(self):
        self.gh.plan = [{'status': 429}]
        self.get()
        self.assertEqual(self.waits, [1])
        os.remove(self.final)
        self.interrupted()
        for status in (401, 403, 404):
            with self.subTest(status):
                self.forget()
                self.gh.plan = [{'status': status}]
                self.fails(str(status))
                self.assertEqual((self.waits, self.files()), ([], [PART, NOTE]))

    def test_without_a_network_it_ends_at_once_and_keeps_the_part(self):
        self.interrupted()
        for error in (updater.ConnectionFailed('gone'), ConnectionResetError('gone'),
                      updater.HttpStatusError('gone', 503, False)):
            with self.subTest(type(error).__name__), \
                    mock.patch.object(self.client, '_sums_text', side_effect=error) as asked:
                self.fails('gone')
                self.assertEqual((asked.call_count, self.waits), (1, []))
                self.assertEqual((self.gh.asked, self.files()), ([], [PART, NOTE]))
        self.get()
        self.assertEqual(self.gh.asked, [f'bytes={2 * CHUNK + 10}-'], 'control: it goes on')

    def test_a_killed_process_leaves_what_its_note_says(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.gh.plan = [{'cut': 3 * CHUNK, 'stall': go_on}]
        code = ('import sys\n'
                'from whisperwriter import models, resumable, updater\n'
                'resumable.SAVE_EVERY_S = 0\n'
                'client = updater.Updater(None, "0.4.0", "app", api_base=sys.argv[1])\n'
                'listing = models.fetch_listing(client)\n'
                'models.download_model(client, listing, listing.models[0], sys.argv[2])\n')
        child = subprocess.Popen(
            [sys.executable, '-c', code, self.gh.base, self.dir], stdout=subprocess.DEVNULL,
            env={**os.environ, 'PYTHONPATH': os.pathsep.join(sys.path)})
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        assert_within(self, lambda: (resumable.read_note(self.final) or {}).get('written')
                      == 3 * CHUNK, 'the child to note three blocks', timeout_s=60, pump=sleep_pump)
        self.fails('下載中')                     # two processes never write one part
        child.kill()
        child.wait()
        go_on.set()
        self.assertEqual(self.files(), [PART, NOTE, LOCK])
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [None, f'bytes={3 * CHUNK}-'])


class WhatDoesNotFit(Case):
    def test_an_answer_that_is_not_the_rest_of_this_file_starts_from_zero(self):
        at = 2 * CHUNK
        for how in ({'ignore': True}, {'status': 416}, {'etag': '"two"'}, {'start': at - 1},
                    {'total': SIZE + 1}):
            with self.subTest(how):
                self.gh.plan = [{'cut': at}, how]
                self.get()
                self.whole()
                self.assertEqual(self.gh.asked, [None, f'bytes={at}-', None])
                self.assertEqual(self.waits, [1])
                os.remove(self.final)
                self.forget()

    def test_from_zero_only_once(self):
        self.gh.plan = [{'cut': 9}, {'ignore': True}] * 3
        self.fails('下載不完整')
        self.assertEqual(len(self.gh.asked), 4)
        self.assertEqual(self.files(), [])

    def test_a_file_replaced_in_the_release_meanwhile_is_not_mixed_with_the_old_one(self):
        self.interrupted()
        other = BODY[::-1]
        self.gh.serve(other)                # the same name and size, another content
        self.get()
        self.whole(other)
        self.assertEqual(self.gh.asked, [None])

    def test_each_fact_of_the_note_counts(self):
        for change in ({'version': 2}, {'written': 0}, {'written': 'x'}, {'written': SIZE},
                       {'asset': None}, {'etag': 5},
                       *({'asset': {key: value}} for key, value in
                         (('id', 99), ('name', F16), ('size', SIZE + 1), ('sha256', '0' * 64)))):
            with self.subTest(change):
                self.interrupted()
                if isinstance(change.get('asset'), dict):
                    change = {'asset': {**self.note()['asset'], **change['asset']}}
                self.change_note(**change)
                self.get()
                self.whole()
                self.assertEqual(self.gh.asked, [None])
                os.remove(self.final)

    def test_a_note_that_cannot_be_read_is_none(self):
        self.interrupted()
        with open(self.final + '.part.json', 'w', encoding='utf-8') as f:
            f.write('{"version": 1, "wri')
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [None])

    def test_a_part_shorter_than_its_note_is_not_used(self):
        self.interrupted()
        os.truncate(self.final + '.part', 100)
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [None])

    def test_a_part_longer_than_its_note_is_cut_back_to_it(self):
        at = 2 * CHUNK + 10
        self.interrupted(at)
        with open(self.final + '.part', 'ab') as f:
            f.write(b'never flushed')
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [f'bytes={at}-'])

    def test_a_damaged_part_costs_one_download_from_zero(self):
        self.interrupted()
        with open(self.final + '.part', 'r+b') as f:
            f.write(b'damaged')
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [f'bytes={2 * CHUNK + 10}-', None])

    def test_a_file_that_is_wrong_from_the_start_is_asked_for_once(self):
        self.gh.sums = f'{"0" * 64}  {Q8}\n'.encode()
        self.fails('SHA-256')
        self.assertEqual((self.gh.asked, self.files()), ([None], []))

    def test_more_bytes_than_the_file_has_are_refused(self):
        real = self.gh.release['assets'][0]
        self.gh.release['assets'][0] = {**real, 'size': CHUNK}
        self.fails('SHA-256')
        self.assertLessEqual(max(done for done, _total in self.progress), CHUNK)
        self.assertEqual(self.files(), [])


class StoppedOnPurpose(Case):
    def test_a_cancel_while_bytes_come_removes_the_part(self):
        self.interrupted()
        cancel = resumable.CancelEvent()

        def progress(done, _total):
            if done > 3 * CHUNK:
                cancel.set()
        self.fails(error=updater.Cancelled, cancel=cancel, progress=progress)
        self.assertEqual(self.files(), [])

    def test_a_cancel_ends_the_wait_and_removes_the_part(self):
        cancel = resumable.CancelEvent()

        def wait(seconds, event):
            self.waits.append(seconds)
            self.assertIs(event, cancel)
            self.assertEqual(self.files(), [PART, NOTE, LOCK])
            self.assertEqual(self.note()['written'], CHUNK)
            cancel.set()
        self.replace(resumable, '_wait', wait)
        self.gh.plan = [{'cut': CHUNK}]
        self.fails(error=updater.Cancelled, cancel=cancel)
        self.assertEqual((self.waits, self.gh.asked, self.files()), ([1], [None], []))

    def test_the_end_of_the_program_keeps_the_part(self):
        cancel = resumable.CancelEvent()
        self.fails(error=updater.Cancelled, cancel=cancel,
                   progress=lambda done, _total: done >= 2 * CHUNK and cancel.pause())
        self.assertEqual(self.files(), [PART, NOTE])
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [f'bytes={2 * CHUNK}-'])

    def test_the_real_wait_ends_at_once_with_the_cancel(self):
        cancel = threading.Event()
        waiting = threading.Thread(target=REAL_WAIT, args=(3600, cancel), daemon=True)
        waiting.start()
        cancel.set()
        waiting.join(20)
        self.assertFalse(waiting.is_alive())


class Disk(Case):
    def test_a_full_disk_keeps_what_came(self):
        real, count = resumable.Part.write, []

        def write(part, block):
            count.append(1)
            if len(count) == 3:
                raise OSError(errno.ENOSPC, 'No space left on device')
            real(part, block)
        with mock.patch.object(resumable.Part, 'write', write):
            self.fails('No space left')
        self.assertEqual((self.files(), self.waits), ([PART, NOTE], []))
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [f'bytes={2 * CHUNK}-'])

    def test_only_the_missing_bytes_need_a_place(self):
        at = 2 * CHUNK + 10
        need = SIZE + models.DISK_SLACK
        self.fails('磁碟空間不足', free=need - 1)
        self.assertEqual(self.gh.asked, [])
        self.interrupted(at)
        self.fails('磁碟空間不足', free=need - at - 1)
        self.get(free=need - at)
        self.whole()

    def test_a_file_that_cannot_be_put_in_place_is_not_downloaded_again(self):
        real = os.replace

        def replace(source, target):
            if target == self.final:
                raise PermissionError(errno.EACCES, 'in use')
            real(source, target)
        with mock.patch.object(resumable.os, 'replace', replace):
            self.fails('in use')
        self.assertEqual(self.files(), [PART, NOTE])
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [])

    def test_the_note_follows_the_flush_and_is_not_written_for_every_block(self):
        now, order = [0.0], []
        part = resumable.Part(self.final, clock=lambda: now[0])
        real_sync, real_replace = os.fsync, os.replace
        with mock.patch.object(resumable.os, 'fsync',
                               lambda fd: (order.append('flush'), real_sync(fd))), \
                mock.patch.object(resumable.os, 'replace',
                                  lambda a, b: (order.append('note'), real_replace(a, b))):
            part.begin({'id': 1, 'name': Q8, 'size': SIZE, 'sha256': ''})
            for _ in range(20):
                part.write(b'x' * 100)
            self.assertEqual((order, self.files()), ([], [PART]))
            now[0] = resumable.SAVE_EVERY_S
            part.write(b'x' * 100)
            self.assertEqual(order, ['flush', 'flush', 'note'], 'the bytes, the note, its name')
            self.assertEqual(self.note()['written'], 2100)
            self.assertEqual(os.path.getsize(self.final + '.part'), 2100)
            part.write(b'x' * 100)
            self.assertEqual(self.note()['written'], 2100)
            part.close()
        self.assertEqual(self.note()['written'], 2200)


class KeptParts(Case):
    def test_another_download_leaves_it(self):
        self.interrupted()
        self.get(1)
        self.assertEqual(self.files(), [F16, PART, NOTE])
        self.get()
        self.assertEqual(self.gh.asked, [f'bytes={2 * CHUNK + 10}-'])

    def test_after_two_weeks_the_next_download_removes_it(self):
        self.interrupted()
        noted = os.path.getmtime(self.final + '.part.json')
        models.remove_partial_files(self.dir, now=noted + 14 * 24 * 3600 - 60)
        self.assertEqual(self.files(), [PART, NOTE])
        models.remove_partial_files(self.dir, keep=Q8, now=noted + 14 * 24 * 3600 + 60)
        self.assertEqual(self.files(), [PART, NOTE], 'it is about to be used')
        models.remove_partial_files(self.dir, now=noted + 14 * 24 * 3600 + 60)
        self.assertEqual(self.files(), [])

    def test_once_the_model_is_here_it_goes(self):
        def put(body, age):
            self.interrupted()
            with open(self.final, 'wb') as f:
                f.write(body)
            noted = os.path.getmtime(self.final + '.part.json')
            os.utime(self.final, (noted + age, noted + age))
        digests = models.DigestCache()
        for body, age, known, kept in ((BODY, 60, False, False), (BODY, -60, False, True),
                                       (BODY, -60, True, False), (BODY[::-1], 60, True, True),
                                       (BODY[:9], 60, False, True)):
            with self.subTest(age=age, known=known, right=body is BODY):
                put(body, age)
                if known:
                    digests.digest(self.final)
                models.remove_partial_files(self.dir, digests=digests)
                self.assertEqual(self.files(), [Q8, PART, NOTE] if kept else [Q8])
                for name in self.files():
                    os.remove(os.path.join(self.dir, name))
                digests = models.DigestCache()

    def test_without_a_note_only_the_programs_own_names_go(self):
        adapter = models.ADAPTER_ASSETS[0].file
        others = ['ggml-large-v3.bin.part', 'video.mp4.part', 'x.part.json', 'notes.json']
        for name in [F16 + '.part', adapter + '.part', Q8 + '.part.json', Q8 + '.part.json.tmp',
                     *others]:
            with open(os.path.join(self.dir, name), 'wb') as f:
                f.write(b'half')
        models.remove_partial_files(self.dir)
        self.assertEqual(self.files(), sorted(others))

    def test_a_part_that_is_being_written_belongs_to_its_writer(self):
        self.interrupted()
        writer = resumable.Part(self.final)
        self.assertTrue(writer.hold())
        self.addCleanup(writer.close)
        before = self.files()
        self.fails('下載中')
        models.remove_partial_files(self.dir, now=2 ** 40)
        self.assertEqual(resumable.discard(self.final), 0)
        self.assertEqual((self.files(), self.gh.asked), (before, []))

    def test_deleting_the_row_removes_it(self):
        self.interrupted()
        size = sum(os.path.getsize(os.path.join(self.dir, name)) for name in self.files())
        with open(self.final, 'wb') as f:
            f.write(b'x' * 50)
        self.replace(models, 'model_dirs', lambda environ=None: [self.dir])
        self.assertEqual(model_delete.delete(models.asset_by_key('q8_0')), size + 50)
        self.assertEqual(self.files(), [])


class TheOthersAreAsBefore(Case):
    def test_the_programs_own_update_does_not_go_on_and_leaves_nothing(self):
        """fetch_verified: the MSI, the AppImage, our CT2 files."""
        listing = models.fetch_listing(self.client)
        remote = listing.models[0]
        for how, message in (({'cut': CHUNK}, '下載不完整'), ({'status': 503}, '503')):
            with self.subTest(how):
                self.gh.asked.clear()
                self.gh.plan = [how]
                with self.assertRaisesRegex(updater.UpdateError, message):
                    self.client.fetch_verified(remote.asset, remote.sums, self.final, need=0)
                self.assertEqual((self.gh.asked, self.waits, self.files()), ([None], [], []))


class OnTheRow(ControllerCase):
    """The state the list shows, through update_ui.ModelController."""

    def setUp(self):
        super().setUp()
        self.gh.close()
        self.gh = Release()
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(None, '0.4.0', 'app', log=lambda _line: None,
                                      api_base=self.gh.base)
        self.waiting, self.go_on = threading.Event(), threading.Event()
        self.addCleanup(self.go_on.set)

        def wait(_seconds, cancel):
            self.waiting.set()
            while not (self.go_on.wait(0.01) or cancel.is_set()):
                pass
        patcher = mock.patch.object(resumable, '_wait', wait)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.panel = model_list.ModelList(path_value=lambda: None)
        self.addCleanup(self.panel.deleteLater)
        self.panel.set_controller(self.ctl)
        self.listed()

    def broken(self):
        self.gh.plan = [{'cut': 2 * CHUNK}]
        self.panel.button('q8_0').click()
        assert_within(self, lambda: self.ctl.retrying('q8_0'), 'the broken connection to be told')

    def test_the_row_says_that_it_tries_again_and_the_bar_comes_back(self):
        self.broken()
        cell = self.panel._cells['q8_0']
        self.assertEqual(self.panel.status_text('q8_0'), '連線中斷，重試中…')
        self.assertTrue(cell.download.isHidden())
        self.assertEqual(self.panel.button('q8_0').icon_name(), 'x')
        self.ctl.on_download_progress('q8_0', 3 * CHUNK, SIZE)
        self.assertFalse(cell.download.isHidden())
        self.assertFalse(self.ctl.retrying('q8_0'))
        self.go_on.set()
        assert_within(self, lambda: self.installed, 'the download')
        self.assertEqual(self.files(), [Q8])

    def test_cancel_during_the_wait_ends_it_and_the_next_one_runs(self):
        self.broken()
        self.assertTrue(self.ctl.download('f16'))
        self.panel.button('q8_0').click()
        assert_within(self, lambda: self.files() == [F16] and self.ctl.download_key is None,
                      'the part to go and the next file to come')
        self.assertIsNone(self.ctl.error('q8_0'))

    def test_the_end_of_the_program_keeps_the_part(self):
        self.broken()
        self.ctl.shutdown()
        assert_within(self, lambda: self.files() == [PART, NOTE], 'the worker to end')


if __name__ == '__main__':
    unittest.main()
