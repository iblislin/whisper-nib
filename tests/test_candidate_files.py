# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#534: a file of the list of candidates is missing from the installation, or damaged. The 「修正」 page says so, and has
a button that downloads that file alone (candidate_files.py, ui/candidate_files_message.py).

- the engine: which file is used, what is a fault and what is only an error of the moment, `check`;
- the page: the texts, the button, the download with its cancel and its failures;
- nothing asks the network before the click.

The network is a server on 127.0.0.1 with a small model; no test asks GitHub.
"""
import io
import os
import sys

import sandboxed  # noqa: E402,F401
import contextlib
import errno
import hashlib
import http.server
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

import test_char_ngram  # noqa: E402  (puts tools/ on the path)
import build_char_ngram  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
from test_correction_popup import cp  # noqa: E402
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whispernib import candidate_files as cf  # noqa: E402
from whispernib import dictionary_federation  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import lexicon, resumable, updater  # noqa: E402
from whispernib.ui import candidate_files_message as cfm  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui.app_window import CorrectionPage  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])
zh_tw_module(globals())
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEXICON = hc.shipped_lexicon_path()
D, M = hc.DICTIONARY, hc.MODEL
TEXTS = {
    (M,): '候選字的排序會比較不準。有一個檔案不見了或已損壞。',
    (D,): '候選清單打不開。有一個檔案不見了或已損壞。',
    (D, M): '候選清單打不開。有兩個檔案不見了或已損壞。',
}
INSTALL = '也可以先移除 WhisperNib，再安裝同一版。設定會保留。'
GET = '重新下載同一版 WhisperNib 也可以。'


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class Server:
    """Gives `files` {name: bytes}. `plan`: what the next answers do instead: {'status': n}, {'body': bytes},
    {'hold': an Event that the second half waits for}. `asked`: the names."""

    def __init__(self, files):
        self.files, self.plan, self.asked = files, [], []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):  # noqa: N802
                outer.answer(self)
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.base = f'http://127.0.0.1:{self.httpd.server_address[1]}/'
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def answer(self, handler):
        name = handler.path.lstrip('/')
        self.asked.append(name)
        how = self.plan.pop(0) if self.plan else {}
        if 'status' in how:
            handler.send_response(how['status'])
            handler.end_headers()
            return
        body = how.get('body', self.files[name])
        found = re.match(r'bytes=(\d+)-$', handler.headers.get('Range') or '')
        at = int(found[1]) if found else 0
        handler.send_response(206 if at else 200)
        if at:
            handler.send_header('Content-Range', f'bytes {at}-{len(body) - 1}/{len(body)}')
        handler.send_header('ETag', '"one"')
        handler.send_header('Content-Length', str(len(body) - at))
        handler.end_headers()
        with contextlib.suppress(ConnectionError):
            half = (len(body) + at) // 2
            handler.wfile.write(body[at:half])
            handler.wfile.flush()
            if 'hold' in how:
                how['hold'].wait(20)
            handler.wfile.write(body[half:])

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(10)


class Installation(unittest.TestCase):
    """An installed program in a folder of its own; its files are taken away or damaged there."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lexicon = os.path.join(folder.name, 'lexicon.bin')
        self.model = os.path.join(folder.name, 'model.ngram')
        self.own = os.path.join(folder.name, 'own')
        self.own_file = {D: os.path.join(self.own, hc.LEXICON_FILE), M: os.path.join(self.own, hc.MODEL_FILE)}
        shutil.copy(LEXICON, self.lexicon)
        arpa = os.path.join(folder.name, 'model.arpa')
        with open(arpa, 'w', encoding='utf-8') as f:
            f.write(test_char_ngram.ARPA)
        build_char_ngram.build(arpa, self.model, test_char_ngram.DUMP, say=lambda *a: None)
        self.good = {}
        for key, path in ((D, self.lexicon), (M, self.model)):
            with open(path, 'rb') as f:
                self.good[key] = f.read()
        self.frozen = True
        environ = {k: v for k, v in os.environ.items() if k != hc.LM_ENV}
        self.cedict = mock.Mock(side_effect=OSError('a download'))
        self.patch(hc, 'shipped_lexicon_path', lambda: self.lexicon)
        self.patch(hc, 'model_path', lambda: self.model)
        self.patch(hc, 'dictionary_dir', lambda: self.own)
        self.patch(urllib.request, 'urlopen', self.cedict)      # what `ensure_cedict` asks; the button does not
        environment = mock.patch.dict(os.environ, environ, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def patch(self, owner, name, value):
        patcher = mock.patch.object(owner, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def damage(self, path):
        with open(path, 'r+b') as f:
            f.truncate(os.path.getsize(path) // 2)

    def damage_in_the_middle(self, path):
        """The head and the length stay right."""
        with open(path, 'r+b') as f:
            f.seek(-3, os.SEEK_END)
            byte = f.read(1)[0]
            f.seek(-3, os.SEEK_END)
            f.write(bytes([byte ^ 1]))

    def put(self, *keys):
        """Good files in the person's data folder."""
        os.makedirs(self.own, exist_ok=True)
        for key in keys:
            with open(self.own_file[key], 'wb') as f:
                f.write(self.good[key])

    def engine(self):
        # (only here: an installed program has its icons elsewhere too)
        with mock.patch('whispernib.app_paths.is_frozen', lambda *_: self.frozen):
            engine = hc.default_engine()
        engine._federation = dictionary_federation.Federation(())   # the person's own words need settings, and are not meant

        def close():
            for part in (engine.lexicon, getattr(engine.ranker, 'model', None)):
                if part is not None:
                    part.close()
        self.addCleanup(close)
        return engine

    def warmed(self, engine=None):
        """As the worker does it for a page."""
        engine = engine or self.engine()
        with quiet():
            cpn.CorrectionPanel._warm_work(engine)
        return engine


class WhatTheWorkerMeets(Installation):
    def test_nothing_while_both_are_in_order(self):
        engine = self.warmed()
        self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))

    def test_each_file_missing_cut_or_changed_in_the_middle(self):
        for way in (self.damage_in_the_middle, self.damage, os.remove):
            for key, path in ((M, self.model), (D, self.lexicon)):
                with self.subTest(way.__name__, key=key):
                    with open(path, 'wb') as f:
                        f.write(self.good[key])
                    way(path)
                    engine = self.warmed()
                    self.assertEqual(engine.faults, {key})
                    with open(path, 'wb') as f:
                        f.write(self.good[key])

    def test_both_are_looked_at_whatever_is_wrong_with_them(self):
        ways = self.damage, self.damage_in_the_middle, os.remove
        for first in ways:
            for second in ways:
                with self.subTest(dictionary=first.__name__, model=second.__name__):
                    for key, path in ((D, self.lexicon), (M, self.model)):
                        with open(path, 'wb') as f:
                            f.write(self.good[key])
                    first(self.lexicon)
                    second(self.model)
                    self.assertEqual(self.warmed().faults, {D, M})

    def test_a_good_one_in_the_data_folder_is_used_without_a_word(self):
        for way in (self.damage_in_the_middle, self.damage, os.remove):
            with self.subTest(way.__name__):
                for key, path in ((D, self.lexicon), (M, self.model)):
                    with open(path, 'wb') as f:
                        f.write(self.good[key])
                    way(path)
                self.put(D, M)
                engine = self.warmed()
                self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))
                self.assertIsNotNone(engine.lexicon)

    def test_the_programs_own_goes_first(self):
        self.put(D, M)
        for path in self.own_file.values():
            self.damage(path)
        self.assertEqual(self.warmed().faults, frozenset())

    def test_the_variable_goes_before_all(self):
        with mock.patch.dict(os.environ, {hc.LM_ENV: self.model}), \
                mock.patch.object(hc, 'model_path', lambda: self.model + '.none'):
            engine = self.warmed()
            self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))

    def test_a_model_whose_damage_only_a_list_meets(self):
        for own in ((), (M,)):
            with self.subTest(own=own):
                self.put(*own)
                engine = self.warmed()
                with mock.patch.object(engine.ranker, 'rank', side_effect=hc.DamagedModel('made up')), quiet():
                    self.assertTrue(engine.suggest('問提', 0, 2))
                self.assertEqual(engine.faults, set() if own else {M})

    def test_verify_finds_one_changed_byte(self):
        self.damage_in_the_middle(self.model)
        ranker = hc.NgramRanker(self.model)         # control: opening it does not
        self.addCleanup(ranker.model.close)
        from whispernib.char_ngram import ModelError
        with self.assertRaises(ModelError):
            ranker.model.verify()

    def test_all_of_the_model_is_read_once(self):
        engine = self.engine()
        with mock.patch('whispernib.char_ngram.CharNgram.verify') as verify:
            for _ in range(3):
                self.warmed(engine)
        self.assertEqual(verify.call_count, 1)

    def test_an_installed_program_downloads_nothing_by_itself(self):
        os.remove(self.lexicon)
        engine = self.warmed()
        with quiet(), self.assertRaises(hc.NoGoodFile):
            engine.suggest('問提', 0, 2)
        self.assertEqual(self.cedict.call_count, 0)
        self.assertFalse(os.path.exists(self.own))

    def test_nothing_changes_in_a_source_checkout(self):
        self.frozen = False
        os.remove(self.lexicon)
        os.remove(self.model)
        engine = self.warmed()
        self.assertEqual((engine.faults, self.cedict.call_count), (frozenset(), 0))
        with quiet(), self.assertRaisesRegex(OSError, 'a download'):    # control: the list asks for CC-CEDICT
            engine.suggest('問提', 0, 2)
        self.assertEqual(engine.faults, frozenset())


class AnErrorOfTheMoment(Installation):
    """A file that an antivirus holds: no message, and another try after RETRY_S."""

    def held(self, *names):
        real = {name: getattr(hc, name) for name in names}
        self.holding = True

        def maybe(name):
            def opener(path):
                if self.holding:
                    raise PermissionError(errno.EACCES, 'held', path)
                return real[name](path)
            return opener
        for name in names:
            self.patch(hc, name, maybe(name))

    def test_no_fault_and_another_try_for_each_file(self):
        self.held('open_lexicon', 'NgramRanker')
        now = [1000.0]
        self.patch(hc.time, 'monotonic', lambda: now[0])
        engine = self.warmed()
        self.assertEqual((engine.faults, engine.lexicon), (frozenset(), None))
        self.holding = False
        now[0] += engine.RETRY_S - 1
        self.warmed(engine)
        self.assertEqual((engine.lexicon, engine.ranker), (None, None), 'control: not before')
        now[0] += 1
        self.warmed(engine)
        self.assertIsNotNone(engine.lexicon)
        self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))

    def test_the_model_alone_the_list_goes_on_meanwhile(self):
        self.held('NgramRanker')
        now = [1000.0]
        self.patch(hc.time, 'monotonic', lambda: now[0])
        engine = self.warmed()
        with quiet():
            self.assertTrue(engine.suggest('問提', 0, 2))
        self.assertNotEqual(engine.ranker.name, 'char-ngram')
        self.holding = False
        now[0] += engine.RETRY_S
        with quiet():
            self.assertTrue(engine.suggest('問提', 0, 2))
        self.assertEqual((engine.faults, engine.ranker.name), (frozenset(), 'char-ngram'))

    def test_a_missing_file_that_comes_back_takes_its_fault_away(self):
        os.remove(self.model)
        now = [1000.0]
        self.patch(hc.time, 'monotonic', lambda: now[0])
        engine = self.warmed()
        self.assertEqual(engine.faults, {M})
        with open(self.model, 'wb') as f:
            f.write(self.good[M])
        now[0] += engine.RETRY_S
        with quiet():
            engine.suggest('問提', 0, 2)
        self.assertEqual(engine.faults, frozenset())

    def test_a_damaged_file_is_not_opened_again_before_it_changes(self):
        self.damage(self.model)
        opened = []
        real = hc.NgramRanker
        self.patch(hc, 'NgramRanker', lambda path: opened.append(path) or real(path))
        engine = self.warmed()
        for _ in range(3):
            with quiet():
                engine.reload()
        self.assertEqual(opened.count(self.model), 1)
        self.assertEqual(engine.faults, {M})


class ThePins(unittest.TestCase):
    def test_the_model_is_the_one_of_the_packages(self):
        with open(os.path.join(REPO, 'packaging', 'linux', 'pins.env'), encoding='utf-8') as f:
            pins = dict(re.findall(r'(?m)^(CANDIDATE_MODEL_\w+)=(\S+)$', f.read()))
        file = cf.FILES[M]
        self.assertEqual((file.url, file.sha256), (pins['CANDIDATE_MODEL_URL'], pins['CANDIDATE_MODEL_SHA256']))
        self.assertEqual((file.name, file.size), (hc.MODEL_FILE, 49617272))

    def test_the_dictionary_is_the_one_of_the_checkout(self):
        with open(LEXICON, 'rb') as f:
            data = f.read()
        file = cf.FILES[D]
        self.assertEqual((file.name, file.size, file.sha256),
                         (hc.LEXICON_FILE, len(data), hashlib.sha256(data).hexdigest()))
        self.assertEqual(file.sha256, lexicon.SHIPPED['sha256'])
        self.assertEqual(file.url, cf.RELEASE + 'lexicon-1.bin')


class WithANetwork(Installation):
    def setUp(self):
        super().setUp()
        names = {D: 'lexicon-1.bin', M: hc.MODEL_FILE}
        self.server = Server({names[key]: data for key, data in self.good.items()})
        self.addCleanup(self.server.close)
        self.real_size = {key: file.size for key, file in cf.FILES.items()}
        patcher = mock.patch.dict(cf.FILES, {
            key: cf.File(names[key], len(data), hashlib.sha256(data).hexdigest(), self.server.base + names[key])
            for key, data in self.good.items()})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patch(resumable, '_wait', lambda seconds, cancel: None)
        self.patch(updater, 'REPORT_INTERVAL_S', 0)

    def own_files(self):
        return sorted(os.listdir(self.own)) if os.path.exists(self.own) else []


class TheFetch(WithANetwork):
    def fetch(self, *keys, **more):
        with quiet():
            cf.fetch(keys or (D, M), self.own, **more)

    def failure(self, *keys):
        with self.assertRaises(updater.UpdateError) as caught:
            self.fetch(*keys)
        return cf.failure_of(caught.exception, self.own).kind

    def test_both_with_one_count_of_bytes(self):
        seen = []
        self.fetch(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(self.own_files(), sorted([hc.LEXICON_FILE, hc.MODEL_FILE]))
        total = len(self.good[D]) + len(self.good[M])
        self.assertEqual({t for _, t in seen}, {total})
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))
        self.assertEqual(seen[-1][0], total)
        self.assertEqual(self.server.asked, [hc.LEXICON_FILE, hc.MODEL_FILE], 'one request for each')

    def test_other_bytes_are_never_used_and_do_not_stay(self):
        same_length = bytes(len(self.good[M]))
        for body in (same_length, b'<html>please sign in</html>', self.good[M] + b'more'):
            with self.subTest(len(body)):
                self.server.plan = [{'body': body}] * 9
                self.assertEqual(self.failure(M), cf.WRONG)
                self.assertEqual(self.own_files(), [])

    def test_the_second_file_is_tried_when_the_reason_is_the_first_ones_own(self):
        total = len(self.good[D]) + len(self.good[M])
        for how, kind in (({'status': 404}, cf.REFUSED), ({'body': bytes(len(self.good[D]))}, cf.WRONG)):
            with self.subTest(kind):
                self.server.plan, self.server.asked = [how], []
                seen = []
                with self.assertRaises(updater.UpdateError) as caught:
                    self.fetch(D, M, progress=lambda done, size: seen.append((done, size)))
                self.assertEqual(cf.failure_of(caught.exception, self.own).kind, kind)
                self.assertEqual(self.server.asked, [hc.LEXICON_FILE, hc.MODEL_FILE])
                self.assertEqual(self.own_files(), [hc.MODEL_FILE])
                self.assertEqual({size for _, size in seen}, {total})
                done = [d for d, _ in seen]
                self.assertEqual(done, sorted(done))
                self.assertEqual(done[-1], total)
                shutil.rmtree(self.own)

    def test_the_first_of_two_errors_is_the_one_that_is_raised(self):
        self.server.plan = [{'status': 404}, {'body': bytes(len(self.good[M]))}]
        self.assertEqual(self.failure(D, M), cf.REFUSED)
        self.assertEqual(self.server.asked, [hc.LEXICON_FILE, hc.MODEL_FILE])

    def test_a_reason_that_holds_for_both_stops_at_once(self):
        reasons = {cf.OFFLINE: updater.ConnectionFailed('no'), cf.FULL: updater.DiskError('no', full=True),
                   cf.FOLDER: updater.DiskError('no'), 'cancel': updater.Cancelled('no')}
        for kind, error in reasons.items():
            with self.subTest(kind), mock.patch.object(resumable.Download, 'run', side_effect=error) as run:
                with self.assertRaises(updater.UpdateError) as caught:
                    self.fetch(D, M)
                self.assertIs(caught.exception, error)
                self.assertEqual(run.call_count, 1)

    def test_no_network_is_said_after_one_try(self):
        waits = []
        self.patch(resumable, '_wait', lambda seconds, cancel: waits.append(seconds))
        file = cf.FILES[M]
        with mock.patch.dict(cf.FILES, {M: file._replace(url='http://127.0.0.1:9/none')}):
            self.assertEqual(self.failure(M), cf.OFFLINE)
        self.assertEqual((waits, self.own_files()), ([], []))

    def test_github_has_no_such_file(self):
        self.server.plan = [{'status': 404}]
        self.assertEqual(self.failure(M), cf.REFUSED)

    def test_the_disk(self):
        with mock.patch.object(cf, 'SLACK', 10 ** 18):
            self.assertEqual(self.failure(M), cf.FULL)
        self.assertEqual(self.server.asked, [], 'before anything is asked for')
        for number, kind in ((errno.ENOSPC, cf.FULL), (errno.EACCES, cf.FOLDER)):
            with mock.patch.object(resumable.Part, 'write', side_effect=OSError(number, 'no')):
                self.assertEqual(self.failure(M), kind)
        shutil.rmtree(self.own)
        with open(self.own, 'w'):       # a file where the folder has to be
            pass
        self.assertEqual(self.failure(M), cf.FOLDER)

    def test_it_takes_the_place_of_a_damaged_one(self):
        self.put(M)
        self.damage(self.own_file[M])
        self.fetch(M)
        with open(self.own_file[M], 'rb') as f:
            self.assertEqual(f.read(), self.good[M])

    def test_who_cannot_install_again(self):
        for variant, appimage, wanted in (('app', False, False), ('portable', False, True), ('appimage', True, True)):
            # a real mark in a real folder: the updater's answer for the portable package is None (#475)
            with self.subTest(variant), tempfile.TemporaryDirectory() as folder:
                os.mkdir(os.path.join(folder, 'models'))
                with open(os.path.join(folder, 'models', 'variant.txt'), 'w', encoding='utf-8') as f:
                    f.write(variant + '\n')
                with mock.patch.object(sys, 'frozen', True, create=True), \
                        mock.patch.object(sys, 'executable', os.path.join(folder, 'WhisperNib.exe')), \
                        mock.patch('whispernib.app_paths.is_appimage_build', lambda: appimage):
                    self.assertEqual(cf.by_hand(), wanted)


class ThePage(WithANetwork):
    def setUp(self):
        super().setUp()
        self.download = cfm.FilesDownload()
        self.addCleanup(self.download.deleteLater)
        self.addCleanup(self.finish)
        self.patch(cfm, 'the_download', lambda: self.download)
        said = quiet()
        said.__enter__()
        self.addCleanup(said.__exit__, None, None, None)

    def finish(self):
        self.download.cancel()
        assert_within(self, lambda: not self.download.keys or self.download._over, 'the download to end')
        cpn._candidate_pool().submit(int).result(20)

    def page(self, engine):
        recordings = tempfile.TemporaryDirectory()
        self.addCleanup(recordings.cleanup)
        with mock.patch.object(cpn, 'default_candidate_engine', lambda: engine), \
                mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': recordings.name}):
            page = CorrectionPage(cp.CorrectionState())
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(page)
        self.addCleanup(lambda: shiboken6.isValid(area) and close_and_delete(area))
        self.addCleanup(lambda: cpn._candidate_pool().submit(int).result(20))
        area.resize(900, 1000)
        self.area = area
        return page

    def shown(self, engine):
        page = self.page(engine)
        self.area.show()
        cpn._candidate_pool().submit(int).result(20)
        APP.processEvents()
        return page

    def without_the_model(self):
        os.remove(self.model)
        self.the_engine = self.engine()
        page = self.shown(self.the_engine)
        self.assertTrue(page.files_message.button.isVisible(), 'control')
        return page

    def click(self, page):
        page.files_message.button.click()

    def held_download(self):
        """The next answer stops in the middle until the Event is set; a block is small enough for this model."""
        hold = threading.Event()
        self.addCleanup(hold.set)
        self.server.plan = [{'hold': hold}]
        self.patch(updater, 'CHUNK', 16)
        return hold

    def until_idle(self):
        assert_within(self, lambda: not self.download.keys, 'the download to end')


class WhatThePageSays(ThePage):
    def test_the_text_and_the_button_for_each_fault(self):
        sizes = {(M,): '50 MB', (D,): '2 MB', (D, M): '52 MB'}
        for gone, text in TEXTS.items():
            with self.subTest(gone), mock.patch.object(hc, 'model_path', lambda: self.model + '.none' * (M in gone)), \
                    mock.patch.object(hc, 'shipped_lexicon_path', lambda: self.lexicon + '.none' * (D in gone)), \
                    mock.patch.object(cf, 'total_size', lambda keys: sum(self.real_size[k] for k in keys)):
                message = self.shown(self.engine()).files_message
                self.assertTrue(message.isVisible() and message.button.isVisible() and not message.row.isVisible())
                self.assertEqual(message.text(), text)
                self.assertEqual(message.button.text(), f'下載缺少的檔案（{sizes[gone]}）')
                names = [{D: 'lexicon-1.bin', M: hc.MODEL_FILE}[key] for key in gone]
                self.assertEqual(message.button.toolTip().split('\n'), names)

    def test_nothing_and_no_height_while_all_is_well(self):
        page = self.shown(self.engine())
        self.assertFalse(page.files_message.isVisible())
        usual = page.heightForWidth(900)
        page.files_message.setText('x')
        page.files_message.show()
        self.assertGreater(page.heightForWidth(900), usual, 'control')
        page.files_message.hide()
        page.layout().removeWidget(page.files_message)
        self.assertEqual(page.heightForWidth(900), usual, 'as without it')

    def test_the_message_does_not_make_the_smallest_window_higher(self):
        whole = self.shown(self.engine())
        page = self.without_the_model()
        self.assertTrue(page.files_message.isVisible())
        self.assertEqual(page.usual_height(777), whole.usual_height(777))

    def test_the_files_are_looked_at_once_however_often_the_page_is_opened(self):
        os.remove(self.model)
        engine = self.engine()
        with mock.patch.object(engine, 'warm', wraps=engine.warm) as warm:
            page = self.shown(engine)
            for _ in range(3):
                page.hide()
                page.show()
                APP.processEvents()
            cpn._candidate_pool().submit(int).result(20)
        self.assertEqual(warm.call_count, 1)
        self.assertTrue(page.files_message.isVisible())

    def test_what_another_window_met_is_said_at_the_next_opening(self):
        engine = self.engine()
        page = self.shown(engine)
        self.assertFalse(page.files_message.isVisible())
        page.hide()
        engine._files[M].fault = True
        page.show()
        self.assertTrue(page.files_message.isVisible())

    def test_what_a_list_meets_is_said_at_once_and_what_it_finds_mended_too(self):
        engine = self.engine()
        page = self.shown(engine)
        page.panel.edit.setPlainText('問提')
        with mock.patch.object(engine.ranker, 'rank', side_effect=hc.DamagedModel('made up')):
            page.panel.ask_candidates(0)
            cpn._candidate_pool().submit(int).result(20)
        assert_within(self, page.files_message.isVisible, 'the message')
        self.put(M)
        with mock.patch.object(engine, 'RETRY_S', 0):
            page.panel.ask_candidates(0)
            cpn._candidate_pool().submit(int).result(20)
        assert_within(self, lambda: not page.files_message.isVisible(), 'the message to go')

    def test_the_line_in_the_place_of_the_list(self):
        os.remove(self.lexicon)
        engine = self.engine()
        page = self.shown(engine)
        self.assertEqual(cpn.tr(page.panel._why_no_list()), '清單打不開。請看「修正」頁。')
        engine._files[D].fault = False      # as after an error of the moment
        self.assertEqual(cpn.tr(page.panel._why_no_list()), '清單打不開。請過一分鐘再試。')


class TheButton(ThePage):
    def test_nothing_asks_the_network_before_the_click(self):
        os.remove(self.lexicon)
        page = self.without_the_model()
        page.panel.edit.setPlainText('問提')
        page.panel.ask_candidates(0)
        cpn._candidate_pool().submit(int).result(20)
        APP.processEvents()
        self.assertEqual((self.server.asked, self.cedict.call_count, self.own_files()), ([], 0, []))
        self.click(page)            # control
        self.until_idle()
        self.assertEqual(self.server.asked, [hc.LEXICON_FILE, hc.MODEL_FILE])

    def test_the_file_is_used_at_once_and_the_message_goes(self):
        page = self.without_the_model()
        self.assertNotEqual(self.the_engine.ranker.name, 'char-ngram')
        self.click(page)
        self.until_idle()
        self.assertFalse(page.files_message.isVisible())
        self.assertEqual((self.the_engine.faults, self.the_engine.ranker.name), (frozenset(), 'char-ngram'))
        self.assertEqual(self.own_files(), [hc.MODEL_FILE])
        self.assertTrue(self.the_engine.suggest('問提', 0, 2))
        self.assertEqual(self.the_engine.source, 'cedict+char-ngram')

    def test_the_dictionary_for_the_list_and_for_the_personal_dictionary(self):
        os.remove(self.lexicon)
        installed = hc.InstalledLexicon()
        self.assertIsNone(installed.get())
        engine = self.engine()
        page = self.shown(engine)
        self.click(page)
        self.until_idle()
        self.assertFalse(page.files_message.isVisible())
        self.assertTrue(engine.suggest('問提', 0, 2))
        self.addCleanup(installed.get().close)
        self.assertIsNotNone(installed.get())

    def test_the_progress_and_two_clicks(self):
        hold = self.held_download()
        page = self.without_the_model()
        message = page.files_message
        self.click(page)
        self.assertTrue(message.row.isVisible() and not message.button.isVisible())
        message.act()                               # the second click
        self.assertFalse(self.download.start({M}, self.the_engine))
        assert_within(self, lambda: message.row.state == 'running', 'the first bytes')
        self.assertIn('已下載', message.row.text())
        self.assertEqual(message.text(), TEXTS[(M,)])
        hold.set()
        self.until_idle()
        self.assertEqual(self.server.asked, [hc.MODEL_FILE])
        self.assertFalse(message.isVisible())

    def test_cancel_leaves_nothing_and_offers_the_button_again(self):
        hold = self.held_download()
        page = self.without_the_model()
        message = page.files_message
        self.click(page)
        assert_within(self, lambda: message.row.state == 'running', 'the first bytes')
        message.row.cancel_button.click()
        hold.set()
        self.until_idle()
        self.assertEqual(self.own_files(), [])
        self.assertTrue(message.button.isVisible() and not message.row.isVisible())
        self.assertEqual(message.text(), TEXTS[(M,)])
        self.click(page)            # and it works the next time
        self.until_idle()
        self.assertFalse(message.isVisible())

    def test_a_failure_says_why_and_offers_another_try(self):
        for by_hand, also in ((False, INSTALL), (True, GET)):
            with self.subTest(by_hand=by_hand), mock.patch.object(cf, 'by_hand', lambda: by_hand):
                page = self.without_the_model()
                message = page.files_message
                self.server.plan = [{'body': bytes(len(self.good[M]))}]
                self.click(page)
                self.until_idle()
                self.assertTrue(message.row.isVisible() and message.row.retry_button.isVisible())
                self.assertEqual(message.row.text(), '下載失敗：收到的檔案不對。')
                self.assertEqual(message.text(), TEXTS[(M,)] + also)
                self.assertEqual(self.own_files(), [])
                message.row.retry_button.click()
                self.until_idle()
                self.assertFalse(message.isVisible())
                self.assertEqual(self.own_files(), [hc.MODEL_FILE])
                shutil.rmtree(self.own)
                with open(self.model, 'wb') as f:
                    f.write(self.good[M])

    def test_the_words_for_each_reason(self):
        page = self.without_the_model()
        message = page.files_message
        for kind, words, also in (
                (cf.OFFLINE, '下載失敗：無法連線到 GitHub。', INSTALL),
                (cf.REFUSED, '下載失敗：GitHub 沒有提供這個檔案。', INSTALL),
                (cf.FULL, '下載失敗：磁碟空間不足。', '檔案的資料夾：/somewhere'),
                (cf.FOLDER, '下載失敗：無法寫入檔案。', '檔案的資料夾：/somewhere'),
                (cf.OTHER, '下載失敗。', INSTALL)):
            with self.subTest(kind):
                self.download.failure = cf.Failure(kind, '/somewhere', False)
                message.refresh()
                self.assertEqual((message.row.text(), message.text()), (words, TEXTS[(M,)] + also))

    def test_the_first_of_two_files_is_used_when_the_second_fails(self):
        os.remove(self.lexicon)
        page = self.without_the_model()
        self.server.plan = [{}, {'status': 404}]
        self.click(page)
        self.until_idle()
        self.assertEqual(self.the_engine.faults, {M})
        self.assertIsNotNone(self.the_engine.lexicon)
        self.assertEqual(page.files_message.text(), TEXTS[(M,)] + INSTALL)

    def test_it_goes_on_without_the_page(self):
        hold = self.held_download()
        page = self.without_the_model()
        self.click(page)
        assert_within(self, lambda: self.download.done, 'the first bytes')
        page.hide()
        close_and_delete(self.area)
        hold.set()
        self.until_idle()
        self.assertEqual((self.own_files(), self.the_engine.faults), ([hc.MODEL_FILE], frozenset()))

    def test_the_end_of_the_program_ends_it_and_the_part_stays(self):
        hold = self.held_download()
        page = self.without_the_model()
        self.click(page)
        assert_within(self, lambda: self.download.done, 'the first bytes')
        with mock.patch.object(cfm, '_DOWNLOAD', [self.download]):
            cfm.end_download()
        hold.set()
        assert_within(self, lambda: self.download._cancel is None, 'the worker to end')
        self.assertFalse(self.download.start({M}, self.the_engine))
        self.assertEqual(self.own_files(), [hc.MODEL_FILE + '.part', hc.MODEL_FILE + '.part.json'])
        self.assertEqual(self.the_engine.faults, {M})
        import inspect
        from whispernib import main
        self.assertIn('candidate_files_message.end_download', inspect.getsource(main.WhisperWriterApp.begin_cleanup))
        with quiet():               # and the next program goes on with it
            cf.fetch([M], self.own)
        self.assertEqual(self.own_files(), [hc.MODEL_FILE])


if __name__ == '__main__':
    unittest.main()
