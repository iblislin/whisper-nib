# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The subtitle style of an export (#103): text colour, background colour, background opacity and
font size, and what each format can express of them (ASS: all four; VTT: all four; SRT: the font
colour only; TXT: none). A style left at its defaults writes exactly the bytes an export without
a style always wrote.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_subtitle_style -v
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
from whisperwriter.transcripts.subtitles import Cue, Style  # noqa: E402

CUES = [Cue(1.0, 2.5, '第一句'),
        Cue(3.0, 5.0, '這是一個很長很長很長的句子，所以它會被折成兩行來顯示在畫面上')]
YELLOW_ON_BLUE = Style('#FFCC00', '#102030', 50, 'large')


def ass_style(text):
    """{field name: value} of the `Style: Default` line of an ASS file."""
    lines = text.split('\n')
    names = next(l for l in lines if l.startswith('Format: Name, Fontname')).split(': ', 1)[1]
    values = next(l for l in lines if l.startswith('Style: Default,')).split(': ', 1)[1]
    return dict(zip(names.split(', '), values.split(',')))


class StyleValue(unittest.TestCase):
    def test_the_default_is_white_text_on_no_background_at_medium_size(self):
        self.assertEqual(subtitles.DEFAULT_STYLE, Style('#FFFFFF', '#000000', 0, 'medium'))

    def test_a_mapping_is_read_field_by_field_and_a_bad_field_falls_back(self):
        got = Style.from_mapping({'text_colour': '#ffcc00', 'background_colour': 'red',
                                  'opacity': 35, 'size': 'huge'})
        self.assertEqual(got, Style('#FFCC00', '#000000', 35, 'medium'),
                         'colours are upper-cased; a colour that is not #RRGGBB, a size that is '
                         'not offered fall back one by one')

    def test_an_opacity_outside_0_to_100_or_not_a_whole_number_falls_back(self):
        for bad in (-1, 101, 5.5, True, '50', None):
            with self.subTest(bad=bad):
                self.assertEqual(Style.from_mapping({'opacity': bad}).opacity, 0)

    def test_what_is_not_a_mapping_is_the_default(self):
        for bad in (None, [], 'x', 3):
            self.assertEqual(Style.from_mapping(bad), subtitles.DEFAULT_STYLE)

    def test_a_style_survives_its_own_mapping(self):
        self.assertEqual(Style.from_mapping(YELLOW_ON_BLUE.to_mapping()), YELLOW_ON_BLUE)


class WhatEachFormatCanExpress(unittest.TestCase):
    def test_the_support_table_is_the_one_of_the_issue(self):
        self.assertEqual(tuple(subtitles.support('ass')), (True, True, True))
        self.assertEqual(tuple(subtitles.support('vtt')), (True, True, True))
        self.assertEqual(tuple(subtitles.support('srt')), (True, False, False))
        self.assertEqual(tuple(subtitles.support('txt')), (False, False, False))

    def test_the_effective_style_keeps_only_what_the_format_can_carry(self):
        self.assertEqual(subtitles.effective('srt', YELLOW_ON_BLUE),
                         Style('#FFCC00', '#000000', 0, 'medium'))
        self.assertEqual(subtitles.effective('txt', YELLOW_ON_BLUE), subtitles.DEFAULT_STYLE)
        self.assertEqual(subtitles.effective('ass', YELLOW_ON_BLUE), YELLOW_ON_BLUE)


class Ass(unittest.TestCase):
    def test_no_style_and_the_default_style_write_the_bytes_of_before(self):
        before = subtitles.to_ass(CUES)
        self.assertEqual(subtitles.to_ass(CUES, subtitles.DEFAULT_STYLE), before)
        self.assertEqual(subtitles.encode('ass', CUES, subtitles.DEFAULT_STYLE),
                         subtitles.encode('ass', CUES))
        self.assertIn('Style: Default,Microsoft JhengHei,54,&H00FFFFFF,&H000000FF,&H00000000,'
                      '&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1', before)

    def test_the_text_colour_is_primary_colour_in_bgr_order(self):
        # #FFCC00 is R=FF G=CC B=00, which ASS writes as &HAABBGGRR = &H0000CCFF
        self.assertEqual(ass_style(subtitles.to_ass(CUES, YELLOW_ON_BLUE))['PrimaryColour'],
                         '&H0000CCFF')

    def test_the_background_is_back_colour_with_an_inverted_alpha_and_a_box(self):
        got = ass_style(subtitles.to_ass(CUES, YELLOW_ON_BLUE))
        # #102030 is R=10 G=20 B=30 -> BBGGRR 302010; 50 % opaque is alpha 0x80 (00 is opaque)
        self.assertEqual(got['BackColour'], '&H80302010')
        self.assertEqual(got['BorderStyle'], '3', 'BorderStyle 3 is the opaque box')
        self.assertEqual(got['OutlineColour'], '&H80302010',
                         'VSFilter draws the box in the outline colour, so it carries the same')
        self.assertEqual(got['Shadow'], '0')

    def test_alpha_runs_from_opaque_to_fully_transparent(self):
        for opacity, alpha in ((100, '00'), (50, '80'), (25, 'BF'), (1, 'FC')):
            with self.subTest(opacity=opacity):
                style = Style('#FFFFFF', '#000000', opacity, 'medium')
                self.assertEqual(ass_style(subtitles.to_ass(CUES, style))['BackColour'],
                                 f'&H{alpha}000000')

    def test_no_opacity_keeps_the_outlined_text_and_no_box(self):
        got = ass_style(subtitles.to_ass(CUES, Style('#FFCC00', '#102030', 0, 'medium')))
        self.assertEqual(got['BorderStyle'], '1')
        self.assertEqual(got['OutlineColour'], '&H00000000')
        self.assertEqual(got['BackColour'], '&HFF302010')
        self.assertEqual(got['PrimaryColour'], '&H0000CCFF')

    def test_the_font_size_is_the_fontsize_of_the_style(self):
        for size, number in (('small', '44'), ('medium', '54'), ('large', '70')):
            with self.subTest(size=size):
                style = Style('#FFFFFF', '#000000', 0, size)
                self.assertEqual(ass_style(subtitles.to_ass(CUES, style))['Fontsize'], number)

    def test_the_style_line_keeps_its_field_count_and_the_dialogue_lines_are_unchanged(self):
        styled = subtitles.to_ass(CUES, YELLOW_ON_BLUE)
        plain = subtitles.to_ass(CUES)
        self.assertEqual(len(ass_style(styled)), len(ass_style(plain)))
        self.assertEqual([l for l in styled.split('\n') if l.startswith('Dialogue:')],
                         [l for l in plain.split('\n') if l.startswith('Dialogue:')])
        self.assertEqual(ass_style(styled)['Alignment'], '2')


class Vtt(unittest.TestCase):
    def test_no_style_and_the_default_style_write_the_bytes_of_before(self):
        self.assertEqual(subtitles.to_vtt(CUES, subtitles.DEFAULT_STYLE), subtitles.to_vtt(CUES))
        self.assertNotIn('STYLE', subtitles.to_vtt(CUES))

    def test_a_style_block_with_the_cue_pseudo_element_sits_before_the_first_cue(self):
        text = subtitles.to_vtt(CUES, YELLOW_ON_BLUE)
        self.assertTrue(text.startswith('WEBVTT\n\nSTYLE\n::cue {\n'), text[:40])
        block, rest = text.split('\n\n', 2)[1], text.split('\n\n', 2)[2]
        self.assertNotIn('-->', block, 'a STYLE block may not hold a timing line')
        self.assertIn('color: #FFCC00;', block)
        self.assertIn('background: rgba(16, 32, 48, 0.5);', block)
        self.assertIn('font-size: 130%;', block)
        self.assertTrue(block.rstrip().endswith('}'))
        self.assertTrue(rest.startswith('00:00:01.000 --> 00:00:02.500\n'), rest[:40])

    def test_no_opacity_says_so_in_the_block(self):
        text = subtitles.to_vtt(CUES, Style('#FFFFFF', '#102030', 0, 'medium'))
        self.assertIn('background: rgba(16, 32, 48, 0);', text)
        self.assertIn('font-size: 100%;', text)

    def test_a_whole_opacity_is_one(self):
        text = subtitles.to_vtt(CUES, Style('#FFFFFF', '#102030', 100, 'small'))
        self.assertIn('background: rgba(16, 32, 48, 1);', text)
        self.assertIn('font-size: 80%;', text)

    def test_the_cues_themselves_are_unchanged(self):
        plain = subtitles.to_vtt(CUES)
        styled = subtitles.to_vtt(CUES, YELLOW_ON_BLUE)
        self.assertTrue(styled.endswith(plain[len('WEBVTT\n\n'):]))


class Srt(unittest.TestCase):
    def test_no_style_and_the_default_style_write_the_bytes_of_before(self):
        self.assertEqual(subtitles.to_srt(CUES, subtitles.DEFAULT_STYLE), subtitles.to_srt(CUES))
        self.assertNotIn('<font', subtitles.to_srt(CUES))

    def test_the_text_colour_is_a_font_tag_on_every_line(self):
        text = subtitles.to_srt(CUES, YELLOW_ON_BLUE)
        self.assertIn('<font color="#FFCC00">第一句</font>', text)
        long_cue = text.split('\n\n')[1].split('\n')[2:]
        self.assertEqual(len(long_cue), 2, 'the long cue is two lines')
        for line in long_cue:
            self.assertTrue(line.startswith('<font color="#FFCC00">') and line.endswith('</font>'),
                            line)

    def test_a_background_or_a_size_adds_nothing(self):
        only_colour = Style('#FFCC00', '#000000', 0, 'medium')
        self.assertEqual(subtitles.to_srt(CUES, YELLOW_ON_BLUE), subtitles.to_srt(CUES, only_colour))
        no_colour = Style('#FFFFFF', '#102030', 80, 'large')
        self.assertEqual(subtitles.to_srt(CUES, no_colour), subtitles.to_srt(CUES))

    def test_the_timing_and_numbering_are_unchanged(self):
        text = subtitles.to_srt(CUES, YELLOW_ON_BLUE)
        self.assertIn('1\n00:00:01,000 --> 00:00:02,500\n', text)
        self.assertIn('2\n00:00:03,000 --> 00:00:05,000\n', text)


class Txt(unittest.TestCase):
    def test_a_style_changes_nothing(self):
        self.assertEqual(subtitles.to_txt(CUES, YELLOW_ON_BLUE), subtitles.to_txt(CUES))
        self.assertEqual(subtitles.encode('txt', CUES, YELLOW_ON_BLUE), subtitles.encode('txt', CUES))


class Encode(unittest.TestCase):
    def test_the_style_goes_through_encode_with_the_bom_of_the_format(self):
        for fmt, bom in (('srt', True), ('vtt', False), ('ass', True), ('txt', False)):
            with self.subTest(fmt=fmt):
                data = subtitles.encode(fmt, CUES, YELLOW_ON_BLUE)
                self.assertEqual(data.startswith(b'\xef\xbb\xbf'), bom)
                self.assertGreater(len(data), 20, 'control: something was written')

    def test_encode_without_a_style_is_what_it_always_was(self):
        for fmt in ('srt', 'vtt', 'ass', 'txt'):
            with self.subTest(fmt=fmt):
                self.assertEqual(subtitles.encode(fmt, CUES),
                                 subtitles.encode(fmt, CUES, subtitles.DEFAULT_STYLE))


if __name__ == '__main__':
    unittest.main()
