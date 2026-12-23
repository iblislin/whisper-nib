# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.store, format 2 (#216): a recording's transcript keeps its sound in its own folder.
A file transcript is written byte for byte as before.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_store_recordings -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import unittest
import uuid
from unittest import mock

from test_transcript_store import StoreCase, TranscriptCue, store

# The file a transcript of a file was written as before format 2 existed (origin/main).
PINNED_FILE_TRANSCRIPT = '''{
 "id": "f4240-01234567",
 "created": 1000.0,
 "source_path": @PATH@,
 "source_name": "meeting 會議.mp4",
 "source_size": 1234,
 "source_mtime": 1700000000.0,
 "duration_s": 60.0,
 "model": "ggml-small.bin",
 "backend": "whisper.cpp",
 "status": "failed",
 "error": "boom",
 "processed_s": 3.0,
 "cues": [
  {
   "start": 0.0,
   "end": 1.5,
   "recognized": "你好",
   "edited": null
  },
  {
   "start": 1.5,
   "end": 3.0,
   "recognized": "second",
   "edited": "Second."
  }
 ],
 "drafts": {
  "0": "你好嗎"
 },
 "format": 1
}'''


class FileTranscriptsUnchanged(StoreCase):
    def test_a_file_transcript_is_written_byte_for_byte_as_before(self):
        os.utime(self.source, (1700000000.0, 1700000000.0))
        fixed = uuid.UUID('01234567-0000-4000-8000-000000000000')
        with mock.patch.object(store.uuid, 'uuid4', return_value=fixed):
            t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(0.0, 1.5, '你好'),
                                      TranscriptCue(1.5, 3.0, 'second')], 3.0)
        self.store.set_edit(t.id, 1, 'Second.')
        self.store.set_draft(t.id, 0, '你好嗎')
        self.store.set_status(t.id, store.FAILED, 'boom')
        with open(os.path.join(self.root, t.id, 'transcript.json'), 'rb') as f:
            written = f.read()
        expected = PINNED_FILE_TRANSCRIPT.replace(
            '@PATH@', json.dumps(self.source, ensure_ascii=False))
        self.assertEqual(written, expected.replace('\n', os.linesep).encode('utf-8'))


if __name__ == '__main__':
    unittest.main()
