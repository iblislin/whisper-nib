# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Subtitle cues and the SRT / WebVTT / ASS / TXT writers of the offline transcriber (plan Task 1).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_subtitles -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.transcripts import subtitles  # noqa: E402
from whisperwriter.transcripts.subtitles import Cue  # noqa: E402


class SubtitleTests(unittest.TestCase):
    def test_srt_hour_crossing_timecodes(self):
        out = subtitles.to_srt([Cue(3599.5, 3601.25, '跨小時')])
        self.assertIn('00:59:59,500 --> 01:00:01,250', out)
        self.assertTrue(out.startswith('1\n'))

    def test_vtt_header_and_dot_millis(self):
        out = subtitles.to_vtt([Cue(1.0, 2.5, 'a')])
        self.assertTrue(out.startswith('WEBVTT\n\n'))
        self.assertIn('00:00:01.000 --> 00:00:02.500', out)

    def test_ass_centisecond_times_and_bottom_centre_style(self):
        out = subtitles.to_ass([Cue(61.234, 62.0, '甲')])
        self.assertIn('Dialogue: 0,0:01:01.23,0:01:02.00,Default,,0,0,0,,甲', out)
        self.assertRegex(out, r'Style: Default,[^,]+,\d+,.*,2,')   # Alignment 2 = bottom centre

    def test_ass_alignment_field_is_bottom_centre(self):
        # The regex above also matches Outline=2 (a later field), so it cannot tell Alignment
        # apart from Outline. Check the Alignment field itself: the 19th field, index 18.
        style = next(line for line in subtitles.to_ass([]).split('\n') if line.startswith('Style: Default,'))
        fields = style[len('Style: '):].split(',')
        self.assertEqual(fields[0], 'Default')
        self.assertEqual(fields[18], '2')

    def test_txt_no_times_and_blank_line_after_long_pause(self):
        out = subtitles.to_txt([Cue(0, 1, '一'), Cue(1.5, 2, '二'), Cue(4.1, 5, '三')])
        self.assertEqual(out, '一\n二\n\n三\n')

    def test_shape_cue_never_longer_than_seven_seconds(self):
        cues = subtitles.shape_cue(10.0, 26.0, '第一句話很長，第二句話也很長，第三句話更長。')
        self.assertTrue(all(c.end - c.start <= 7.0 + 1e-9 for c in cues))
        self.assertEqual((cues[0].start, cues[-1].end), (10.0, 26.0))
        self.assertEqual(''.join(c.text for c in cues), '第一句話很長，第二句話也很長，第三句話更長。')

    def test_shape_cue_breaks_at_punctuation(self):
        cues = subtitles.shape_cue(0.0, 9.0, '前半段說完了，後半段接著說')
        self.assertTrue(cues[0].text.endswith('，'))

    def test_shape_cue_pieces_carry_no_leading_or_trailing_space(self):
        text = 'And so, my fellow Americans, ask not what your country can do for you, ask what you can do for your country.'
        cues = subtitles.shape_cue(0.0, 12.0, text)
        self.assertGreater(len(cues), 1)
        for cue in cues:
            self.assertEqual(cue.text, cue.text.strip())
        self.assertEqual(' '.join(c.text for c in cues), text)
        self.assertEqual((cues[0].start, cues[-1].end), (0.0, 12.0))

    def test_shape_cue_splits_text_wider_than_two_lines(self):
        text = '字' * 50 + '。' + '字' * 20                  # 71 full-width units, but only 3 s long
        cues = subtitles.shape_cue(0.0, 3.0, text)
        self.assertEqual(len(cues), 2)                        # the fewest pieces that fit 2 x 20 units per cue
        self.assertTrue(all(subtitles.text_width(c.text) <= 2 * subtitles.LINE_WIDTH for c in cues))
        self.assertEqual(''.join(c.text for c in cues), text)

    def test_wrap_lines_at_most_two(self):
        self.assertLessEqual(len(subtitles.wrap_lines('字' * 40)), 2)

    def test_range_export_name(self):
        cues = [Cue(3723.0, 3725.0, 'a'), Cue(3726.0, 3730.0, 'b')]
        self.assertEqual(subtitles.default_export_name('會議.mp4', 'srt', cues, whole=False),
                         '會議_010203-010210.srt')
        self.assertEqual(subtitles.default_export_name('會議.mp4', 'txt', cues, whole=True), '會議.txt')

    def test_encode_bom_per_format(self):
        self.assertTrue(subtitles.encode('srt', [Cue(0, 1, 'a')]).startswith(b'\xef\xbb\xbf'))
        self.assertFalse(subtitles.encode('vtt', [Cue(0, 1, 'a')]).startswith(b'\xef\xbb\xbf'))


if __name__ == '__main__':
    unittest.main()
