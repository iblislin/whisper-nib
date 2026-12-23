# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#274: a model is downloaded from its packed copy (`<file>.packed`, docs/packed-models.md) where the
release has one: unpacked into the same part file, taken up again at a chunk's border, and replaced
by the plain asset when, and only when, the packed file itself is at fault.

The release is test_resume_download's, with one asset more; `packed_plan` makes single answers for
that one go wrong. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_packed_download
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import errno
import hashlib
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import ct2_models  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import packed_model  # noqa: E402
from whisperwriter import resumable  # noqa: E402
from whisperwriter import updater  # noqa: E402
from whisperwriter.ui import model_list  # noqa: E402
from test_model_list import ControllerCase  # noqa: E402
from test_models import F16, Q8  # noqa: E402
from test_packed_model import f16  # noqa: E402
from test_resume_download import CHUNK, LOCK, NOTE, PART, Case, Release  # noqa: E402
from wait_support import assert_within  # noqa: E402

PACKED = Q8 + '.packed'
# 5 chunks of 100 000 bytes and one of 60: packed ones, larger and smaller than a read
PLAIN = f16(250_000) + b'the end' + bytes(53)
SIZE = len(PLAIN)
STEP = 100_000
HEAD = packed_model.Head(Q8, SIZE, hashlib.sha256(PLAIN).hexdigest())


def chunks(plain):
    return [packed_model.encode_chunk(plain[at:at + STEP], 2, 2) for at in range(0, len(plain), STEP)]


def pack(plain, head=HEAD):
    return packed_model.encode_head(head) + b''.join(chunks(plain))


FILE = pack(PLAIN)
BORDERS = [len(packed_model.encode_head(HEAD))]         # where each chunk begins, and the end
for _chunk in chunks(PLAIN):
    BORDERS.append(BORDERS[-1] + len(_chunk))
MIDDLE = BORDERS[2] + 5000                              # two chunks are whole, the third is not


class PackedRelease(Release):
    def __init__(self):
        self.packed_plan, self.packed_asked = [], []
        super().__init__()
        self.serve(PLAIN)
        self.serve_packed(FILE)

    def serve_packed(self, data, asset_id=5):
        """None: the release has no packed file."""
        self.packed = data
        self.release['assets'] = [a for a in self.release['assets'] if a['name'] != PACKED]
        if data is not None:
            self.release['assets'].append({'id': asset_id, 'name': PACKED, 'size': len(data),
                                           'state': 'uploaded'})

    def route(self, h):
        if h.path in ('/blob/5', '/blob/6'):
            self.serve_part(h, self.packed, self.packed_plan, self.packed_asked)
        else:
            super().route(h)


class PackedCase(Case):
    RELEASE = PackedRelease

    def setUp(self):
        super().setUp()
        self.fell_back = []

    def get(self, index=0, **kw):
        kw.setdefault('fell_back', lambda: self.fell_back.append(len(self.progress)))
        return super().get(index, **kw)

    def forget(self):
        super().forget()
        self.gh.packed_asked.clear()
        self.fell_back.clear()

    def whole(self):
        super().whole(PLAIN)

    def asked(self):
        """(Range of each request for the packed file, for the plain one)"""
        return self.gh.packed_asked, self.gh.asked

    def interrupted(self, at=MIDDLE):
        self.gh.packed_plan = [{'cut': at}] + [{'status': 503}] * len(resumable.WAITS)
        self.fails('503')
        self.assertEqual(self.files(), [PART, NOTE])
        self.forget()


class ThePackedOne(PackedCase):
    def test_it_is_taken_and_the_plain_file_comes_out(self):
        digests = models.DigestCache(hasher=mock.Mock(side_effect=AssertionError('read again')))
        self.get(digests=digests)
        self.whole()
        self.assertEqual(self.asked(), ([None], []))
        self.assertEqual(digests.known(self.final), HEAD.sha256)
        self.assertEqual({total for _done, total in self.progress}, {len(FILE)})
        self.assertEqual(self.progress[-1], (len(FILE), len(FILE)), 'the bytes that travel')
        self.assertEqual(self.fell_back, [])
        remote = models.fetch_listing(self.client).models[0]
        self.assertEqual(remote.size, SIZE, 'the list goes on showing the size on the disk')

    def test_without_it_or_without_zstd_the_download_is_the_plain_one(self):
        def requests():
            self.gh.seen.clear()
            self.forget()
            self.get()
            self.whole()
            self.assertEqual(self.asked(), ([], [None]))
            self.assertEqual({total for _done, total in self.progress}, {SIZE})
            os.remove(self.final)
            return len(self.gh.seen)
        with mock.patch.object(packed_model, 'available', return_value=False):
            before = requests()
        self.gh.serve_packed(None)
        self.assertEqual(requests(), before)

    def test_a_similar_name_is_not_it(self):
        self.gh.release['assets'][-1]['name'] = F16 + '.packed'
        self.get()
        self.assertEqual(self.asked(), ([], [None]))

    def test_the_checksum_of_the_plain_file_is_what_counts(self):
        self.gh.sums = f'{"0" * 64}  {PACKED}\n'.encode()
        self.fails(Q8)
        self.assertEqual((self.asked(), self.files()), (([], []), []))

    def test_the_place_asked_for_is_the_plain_files(self):
        need = SIZE + models.DISK_SLACK
        self.fails('磁碟空間不足', free=need - 1)
        self.interrupted()
        self.fails('磁碟空間不足', free=need - 2 * STEP - 1)
        self.get(free=need - 2 * STEP)
        self.whole()

    def test_the_listing_is_the_same_but_for_the_packed_asset(self):
        """What is offered, the CT2 rows' assets, and the names of the checksums."""
        with_it = models.list_models(self.gh.release)
        self.assertEqual([m.packed and m.packed['name'] for m in with_it.models], [PACKED, None])
        own = ct2_models.own_models()[0]
        files = [{'id': n, 'name': own.prefix + name, 'state': 'uploaded'}
                 for n, name in enumerate(('model.bin', 'config.json'))]
        rows = ct2_models.own_assets({'assets': [*files, *self.gh.release['assets']]}, own)
        self.gh.serve_packed(None)
        without = models.list_models(self.gh.release)
        self.assertEqual([m._replace(packed=None) for m in with_it.models], without.models)
        self.assertEqual(rows, ct2_models.own_assets(
            {'assets': [*files, *self.gh.release['assets']]}, own))


class TakenUpAgain(PackedCase):
    def test_broken_in_a_chunk_or_at_its_border_no_byte_travels_twice(self):
        for at in (10, BORDERS[0], BORDERS[0] + 7, BORDERS[2], MIDDLE, len(FILE) - 1):
            with self.subTest(at):
                self.gh.packed_plan = [{'cut': at}]
                self.get()
                self.whole()
                self.assertEqual(self.asked(), ([None, f'bytes={at}-'], []))
                self.assertEqual(self.waits, [1])
                done = [d for d, _total in self.progress]
                self.assertEqual(done, sorted(done))
                os.remove(self.final)
                self.forget()

    def test_a_line_that_never_carries_a_whole_chunk_gets_there(self):
        self.gh.packed_plan = [{'cut': 9000}] * 30
        self.get()
        self.whole()
        self.assertEqual(self.waits, [1] * 30)

    def test_another_run_goes_on_at_the_chunks_border(self):
        self.gh.packed_plan = [{'cut': MIDDLE}] + [{'status': 503}] * 5
        self.fails('503')
        self.assertEqual(self.waits, [1, 2, 4, 8, 15])
        note = self.note()
        self.assertEqual((note['version'], note['written'], note['offset'], note['packed']),
                         (2, 2 * STEP, BORDERS[2], {'id': 5, 'name': PACKED, 'size': len(FILE)}))
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([f'bytes={BORDERS[2]}-'], []))
        self.assertEqual(self.progress[0], (BORDERS[2], len(FILE)))

    def test_the_end_of_the_program_keeps_it_and_a_cancel_does_not(self):
        for stop, kept in (('pause', [PART, NOTE]), ('set', [])):
            with self.subTest(stop):
                cancel = resumable.CancelEvent()
                self.fails(error=updater.Cancelled, cancel=cancel,
                           progress=lambda done, _total: done > MIDDLE and getattr(cancel, stop)())
                self.assertEqual(self.files(), kept)
                self.assertEqual(self.gh.asked, [])

    def test_all_chunks_here_and_only_the_name_missing(self):
        real = os.replace

        def replace(source, target):
            if target == self.final:
                raise PermissionError(errno.EACCES, 'in use')
            real(source, target)
        with mock.patch.object(resumable.os, 'replace', replace):
            self.fails('in use')
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([], []))

    def test_an_answer_that_is_not_the_rest_starts_from_zero_once(self):
        for how in ({'ignore': True}, {'etag': '"two"'}, {'status': 416}, {'start': MIDDLE - 1},
                    {'total': SIZE}):
            with self.subTest(how):
                self.gh.packed_plan = [{'cut': MIDDLE}, how]
                self.get()
                self.whole()
                self.assertEqual(self.asked(), ([None, f'bytes={MIDDLE}-', None], []))
                self.assertEqual(self.fell_back, [])
                os.remove(self.final)
                self.forget()
        self.gh.packed_plan = [{'cut': MIDDLE}, {'ignore': True}] * 3
        self.fails('下載不完整')
        self.assertEqual((len(self.gh.packed_asked), self.gh.asked, self.files()), (4, [], []))

    def test_a_server_without_ranges_that_is_cut_in_the_middle_twice(self):
        """Another run after the first: the whole file comes with a 200 and is not appended."""
        self.interrupted()
        self.gh.packed_plan = [{'ignore': True}]
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([f'bytes={BORDERS[2]}-', None], []))


class TheReleaseChanged(PackedCase):
    """A part is finished the way it was begun, or not at all."""

    def test_a_part_of_the_plain_file_goes_on_as_that(self):
        self.gh.serve_packed(None)
        self.gh.plan = [{'cut': CHUNK}] + [{'status': 503}] * 5
        self.fails('503')
        self.assertEqual(self.note()['version'], 1)
        self.gh.serve_packed(FILE)
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([], [f'bytes={CHUNK}-']))

    def test_a_part_of_a_packed_file_that_is_gone_or_replaced_is_not_used(self):
        self.interrupted()
        self.gh.serve_packed(None)
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([], [None]))
        os.remove(self.final)
        self.gh.serve_packed(FILE)
        self.interrupted()
        self.gh.serve_packed(FILE, asset_id=6)
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([None], []))

    def test_a_note_with_impossible_numbers_is_not_used(self):
        for change in ({'offset': 3}, {'offset': 'x'}, {'offset': None}, {'packed': 7},
                       {'version': 1}, {'version': 3}):
            with self.subTest(change):
                self.interrupted()
                self.change_note(**change)
                self.get()
                self.whole()
                self.assertEqual(self.asked(), ([None], []))
                self.assertEqual(self.fell_back, [])
                os.remove(self.final)
                self.forget()


def damaged(at):
    return FILE[:at] + bytes([FILE[at] ^ 0xff]) + FILE[at + 1:]


class AtFault(PackedCase):
    def falls_back(self):
        self.get()
        self.whole()
        self.assertEqual(self.gh.asked, [None])
        self.assertEqual(len(self.fell_back), 1)
        self.assertEqual(self.waits, [])
        lines = [line for line in self.logged if PACKED in line and 'cannot be used' in line]
        self.assertEqual(len(lines), 1, self.logged)
        after = self.progress[self.fell_back[0]:]
        self.assertEqual((after[0], after[-1]), ((0, SIZE), (SIZE, SIZE)))

    def test_every_fault_of_the_packed_file_ends_in_the_plain_one(self):
        other = PLAIN[:-1] + b'!'
        files = {
            'a damaged chunk': damaged(MIDDLE),
            'no head': damaged(0),
            'a newer version': damaged(8),
            'another model': pack(PLAIN, HEAD._replace(name=F16)),
            'another SHA-256 in the head': pack(PLAIN, HEAD._replace(sha256='0' * 64)),
            'good chunks of other bytes': pack(other),
            'cut short': FILE[:MIDDLE],
            'one byte too many': FILE + b'x',
        }
        for name, data in files.items():
            with self.subTest(name):
                self.gh.serve_packed(data)
                self.falls_back()
                self.assertEqual(self.gh.packed_asked, [None])
                os.remove(self.final)
                self.forget()
                self.logged.clear()

    def test_a_head_that_is_wrong_is_seen_before_the_whole_file_came(self):
        self.gh.serve_packed(pack(PLAIN, HEAD._replace(sha256='0' * 64)))
        self.get()
        packed = [done for done, total in self.progress if total != SIZE]
        self.assertLess(max(packed, default=0), len(self.gh.packed))

    def test_an_asset_that_is_gone(self):
        self.gh.packed_plan = [{'status': 404}]
        self.falls_back()

    def test_a_damaged_part_on_the_disk(self):
        self.interrupted()
        with open(self.final + '.part', 'r+b') as f:
            f.write(b'damaged')
        self.falls_back()

    def test_the_plain_one_is_then_taken_up_again_as_ever(self):
        self.gh.serve_packed(damaged(MIDDLE))
        self.gh.plan = [{'cut': CHUNK}, {'ignore': True}, {'cut': CHUNK + 9}] + [{'status': 503}] * 5
        self.fails('503')
        self.assertEqual(self.gh.asked[:4], [None, f'bytes={CHUNK}-', None, f'bytes={CHUNK + 9}-'])
        self.assertEqual((self.note()['version'], self.note()['written']), (1, CHUNK + 9))
        self.forget()
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([], [f'bytes={CHUNK + 9}-']), 'not the packed one again')

    def test_the_plain_one_may_begin_again_once_whatever_the_packed_one_did(self):
        self.gh.serve_packed(damaged(MIDDLE + 9))
        self.gh.packed_plan = [{'cut': MIDDLE}, {'ignore': True}]
        self.gh.plan = [{'cut': CHUNK}, {'ignore': True}]
        self.get()
        self.whole()
        self.assertEqual(self.asked(), ([None, f'bytes={MIDDLE}-', None],
                                        [None, f'bytes={CHUNK}-', None]))

    def test_the_plain_one_wrong_as_well_is_an_error(self):
        self.gh.serve_packed(damaged(MIDDLE + 9))
        self.gh.packed_plan = [{'cut': MIDDLE}]
        self.gh.sums = f'{HEAD.sha256}  {Q8}\n'.encode()
        self.gh.model = PLAIN[::-1]
        self.fails('SHA-256')
        self.assertEqual((self.asked(), self.files()),
                         (([None, f'bytes={MIDDLE}-'], [None]), []))

    def test_the_log_says_that_a_packed_file_ends_early(self):
        self.gh.serve_packed(FILE[:MIDDLE])
        self.get()
        self.assertTrue([line for line in self.logged if f'ends at {2 * STEP} of {SIZE}' in line],
                        self.logged)


class NotAtFault(PackedCase):
    def test_what_the_line_and_the_disk_do_is_no_reason_for_the_plain_one(self):
        self.gh.packed_plan = [{'status': 503}] * 6
        self.fails('503')
        self.assertEqual((self.asked(), self.files()), (([None] * 6, []), []))
        self.forget()
        self.gh.packed_plan = [{'status': 403}]
        self.fails('403')
        self.assertEqual((self.asked(), self.fell_back), (([None], []), []))

    def test_a_full_disk(self):
        real, count = resumable.Part.write, []

        def write(part, *args):
            count.append(1)
            if len(count) == 3:
                raise OSError(errno.ENOSPC, 'No space left on device')
            real(part, *args)
        with mock.patch.object(resumable.Part, 'write', write):
            self.fails('No space left')
        self.assertEqual((self.files(), self.gh.asked, self.fell_back), ([PART, NOTE], [], []))
        self.assertEqual(self.note()['offset'], BORDERS[2])
        self.forget()
        self.get()
        self.whole()

    def test_a_cancel_during_the_wait(self):
        cancel = resumable.CancelEvent()

        def wait(_seconds, event):
            self.assertEqual(self.files(), [PART, NOTE, LOCK])
            event.set()
        self.replace(resumable, '_wait', wait)
        self.gh.packed_plan = [{'cut': MIDDLE}]
        self.fails(error=updater.Cancelled, cancel=cancel)
        self.assertEqual((self.files(), self.asked()), ([], ([None], [])))


class OnTheRow(ControllerCase):
    def setUp(self):
        super().setUp()
        self.gh.close()
        self.gh = PackedRelease()
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(None, '0.4.0', 'app', log=lambda _line: None,
                                      api_base=self.gh.base)
        self.panel = model_list.ModelList(path_value=lambda: None)
        self.addCleanup(self.panel.deleteLater)
        self.panel.set_controller(self.ctl)
        self.listed()
        self.texts = []
        self.ctl.rowChanged.connect(lambda key: self.texts.append((key, self.panel.status_text(key))))

    def test_the_row_says_why_it_begins_again_and_then_shows_the_bar(self):
        text = '壓縮檔無法使用，改為下載原檔…'
        self.gh.serve_packed(damaged(MIDDLE))
        self.ctl.listing = models.fetch_listing(self.client)
        self.panel.button('q8_0').click()
        assert_within(self, lambda: self.installed, 'the download')
        self.assertIn(('q8_0', text), self.texts)
        self.assertEqual(self.files(), [Q8])
        self.assertFalse(self.ctl.fell_back('q8_0'), 'not once it ended')
        # what the row shows while the plain file comes: the text first, in its time the bar
        self.ctl.download_key = 'q8_0'
        self.ctl.on_download_fell_back('q8_0')
        self.ctl.on_download_progress('q8_0', 1000, SIZE)
        self.panel.refresh()
        self.assertEqual(self.panel.status_text('q8_0'), text)
        self.assertEqual(self.ctl._fell_back.interval(), 6000)
        self.ctl._fell_back.setInterval(0)
        assert_within(self, lambda: not self.panel.download_row('q8_0').isHidden(), 'the bar')
        self.ctl.download_key = None

    def test_the_next_one_in_the_queue_follows(self):
        self.assertEqual(self.panel.size_text(models.asset_by_key('q8_0')), '500.1 kB')
        self.panel.button('q8_0').click()
        self.panel.button('f16').click()
        assert_within(self, lambda: len(self.installed) == 2, 'both')
        self.assertEqual(self.files(), sorted([Q8, F16]))
        self.assertEqual((self.gh.packed_asked, self.gh.asked), ([None], []))


if __name__ == '__main__':
    unittest.main()
