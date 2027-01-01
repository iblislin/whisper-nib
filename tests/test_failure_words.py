# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.failure_words: every error that the store can keep for a transcript has a sentence for the user (#271).

The codes are found by a scan of src/whispernib/transcripts, not by a list here: a new code without a
sentence fails. A code that never reaches the store is named in NOT_STORED with its reason, and an entry
that the scan no longer finds fails, too.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_failure_words -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module
from whispernib import error_log
from whispernib.transcripts import failure, live_session, session_audio
from whispernib.ui import failure_words as words

zh_tw_module(globals())

FOLDER = os.path.join(REPO, 'src', 'whispernib', 'transcripts')
CODED_EXCEPTIONS = ('MediaError', 'SessionAudioError')
CODE_NAMES = re.compile(r'(?:STOP_[A-Z_]+|NO_AUDIO|BAD_FILE|ENGINE_LOST|SOURCE_CHANGED)$')
NOT_STORED = {
    'cancelled': 'the status says it',
    'user': 'the user ended the recording: the status is CANCELLED, or there is sound',
    'quit': 'the program exits: likewise',
    'deleted': 'there is no transcript to keep it',
    'flac': 'a conversion that failed leaves the WAV, and no error (recording_files.FlacKeeper)',
    'differs': 'likewise',
    'in_use': 'likewise, and it is tried again (#574)',
}


def scan():
    """{code: where it was found}: the first argument of a coded exception, and the named codes."""
    found = {}
    for name in sorted(os.listdir(FOLDER)):
        if not name.endswith('.py'):
            continue
        with open(os.path.join(FOLDER, name), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and node.args:
                called = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
                pairs = [(called in CODED_EXCEPTIONS, node.args[0])]
            elif isinstance(node, ast.Assign):
                target, value = node.targets[0], node.value
                both = (zip(target.elts, value.elts)
                        if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple)
                        else [(target, value)])
                pairs = [(isinstance(t, ast.Name) and CODE_NAMES.match(t.id), v) for t, v in both]
            else:
                continue
            for wanted, value in pairs:
                if wanted and isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found.setdefault(value.value, f'{name}:{node.lineno}')
    return found


class EveryCode(unittest.TestCase):
    def test_the_scan_finds_codes_of_each_kind(self):
        found = scan()
        for code in ('no_audio', 'decode_failed', 'bad_file', 'io', 'disk_full', 'capture_failed',
                     'engine_lost'):
            self.assertIn(code, found)

    def test_every_code_that_can_be_stored_has_a_sentence(self):
        found = scan()
        self.assertEqual({c: at for c, at in found.items()
                          if c not in NOT_STORED and c not in words.SENTENCES}, {})
        self.assertEqual(set(NOT_STORED) - set(found), set(), 'a stale entry in NOT_STORED')
        self.assertEqual(set(words.SENTENCES) - set(found), set(), 'a sentence for no code')
        self.assertEqual(set(NOT_STORED) & set(words.SENTENCES), set())

    def test_each_is_translated_and_shows_no_code(self):
        for code in words.SENTENCES:
            for error in (code, f'{code}: /home/x/Secret.mp4: raw detail'):
                with self.subTest(error=error):
                    text = words.failure_text(error)
                    self.assertRegex(text, r'[\u4e00-\u9fff].*。$')
                    for raw in (code, 'raw detail', 'Secret'):
                        self.assertNotIn(raw, text)
                    self.assertNotEqual(text, words.failure_text('no_such_code'))


class Others(unittest.TestCase):
    GENERAL = '發生預期外的錯誤，無法繼續轉寫。'

    def test_what_nobody_knows_gets_the_general_sentence(self):
        for error in ('no_such_code', 'no_such_code: raw', 'ValueError: 機密 /home/x', 'ValueError',
                      'the decoder said no', '', None,
                      'WhisperCppError: whisper-server answered HTTP 500 (raw)'):
            with self.subTest(error=error):
                self.assertEqual(words.failure_text(error), self.GENERAL)

    def test_the_gpu_is_said_as_everywhere_else(self):
        for message, code in (('CUDA failed with error out of memory', error_log.CUDA_OOM),
                              ('cudaErrorInvalidDevice: invalid device ordinal', error_log.CUDA_DEVICE),
                              ('CUDA error 999', error_log.CUDA_OTHER)):
            with self.subTest(message=message):
                text = words.failure_text(f'RuntimeError: {message}')
                self.assertEqual(text, f'{error_log.code_summary(code)}。{error_log.code_advice(code)}。')
                self.assertNotIn('cuda', text.lower())

    def test_a_missing_ffmpeg_is_said_for_the_system(self):
        for platform, said in (('linux', 'ffmpeg 套件'), ('win32', '重新安裝程式')):
            with mock.patch.object(sys, 'platform', platform):
                self.assertIn(said, words.failure_text('no_ffmpeg: ffmpeg was not found'))

    def test_memory_and_a_full_disk(self):
        self.assertIn('記憶體不足', words.failure_text('MemoryError: '))
        self.assertIn('確認磁碟還有空間',
                      words.failure_text('decode_failed: no output was written: [Errno 28] raw'))

    def test_an_engine_lost_in_an_earlier_version(self):
        self.assertEqual(
            words.failure_text('WhisperCppError: whisper-server failed again after a restart: x'),
            words.failure_text(failure.ENGINE_LOST))

    def test_the_detail_is_what_the_sentence_does_not_say(self):
        for error, detail in (('no_audio', ''), ('', ''), (None, ''),
                              ('decode_failed: Invalid data', 'decode_failed: Invalid data'),
                              ('ValueError: boom', 'ValueError: boom'), ('no_such_code', 'no_such_code')):
            self.assertEqual(words.detail(error), detail)


class HowARecordingEnded(unittest.TestCase):
    """#376, step 7: an end that the user did not ask for: what happened, what is kept, what to do."""
    ASKED_FOR = {'user', 'quit', 'deleted'}

    def reasons(self):
        return {value for module in (live_session, session_audio) for name, value in vars(module).items()
                if name.startswith('STOP_') and isinstance(value, str)}

    def test_every_end_that_nobody_asked_for_has_its_words(self):
        self.assertGreaterEqual(len(self.reasons()), 11, 'control')
        seen = {}
        for reason in self.reasons():
            with self.subTest(reason=reason):
                said = words.ended_words(reason, 'queued')
                if reason in self.ASKED_FOR:
                    self.assertIsNone(said)
                    continue
                header, text, _wrong = said
                self.assertTrue(re.search('[\u4e00-\u9fff]', header), header)
                self.assertIn('已經錄到的聲音會留著', text)
                self.assertNotIn(reason, header + text)
                self.assertLessEqual(max(map(len, re.split('[。\n]', header + '。' + text))), 40, text)
                seen.setdefault(header, []).append(reason)
        self.assertEqual({len(reasons) for reasons in seen.values()} - {1, 2}, set())

    def test_which_of_them_are_a_fault(self):
        for reason in self.reasons() - self.ASKED_FOR:
            for status in ('queued', 'interrupted'):
                self.assertEqual(words.ended_words(reason, status).wrong,
                                 reason not in ('target_exited', 'limit'), reason)
            self.assertTrue(words.ended_words(reason, 'failed').wrong, 'nothing was recorded')

    def test_what_becomes_of_the_text(self):
        for status, said in (('queued', '並轉成逐字稿'), ('running', '並轉成逐字稿'),
                             ('interrupted', '「繼續」')):
            self.assertIn(said, words.ended_words('target_exited', status)[1])

    def test_one_without_any_sound(self):
        for reason in self.reasons() - self.ASKED_FOR:
            header, text, _wrong = words.ended_words(reason, 'failed')
            self.assertEqual(header, '沒有錄到聲音')
            self.assertEqual(text, words.failure_text(reason))
            self.assertNotEqual(text, Others.GENERAL, reason)


if __name__ == '__main__':
    unittest.main()
