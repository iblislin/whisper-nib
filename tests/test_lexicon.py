# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the compact dictionary (whispernib.lexicon) and its tool (tools/build_lexicon.py).

What counts is that `CompactLexicon` answers every question as `Lexicon` does. CC-CEDICT itself is not in
the repository, so the comparison here runs over a made-up dictionary with everything that occurs in it:
one to four characters, several readings, obsolete forms, words that share a sound or run together.
`python tools/build_lexicon.py check` runs the same comparison over the whole CC-CEDICT.

Run: python -m unittest tests.test_lexicon
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gzip
import io
import random
import re
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import lexicon as lx  # noqa: E402
import build_lexicon  # noqa: E402

SYLLABLES = ('zhe yang jiang zhi zi dao zao shi si xing xin sheng sen wen ti yan jiu nu: lu:e er '
             'ying yin qi ge ke').split()


def cedict_lines(words=1500, seed=275):
    """A dictionary in CC-CEDICT's format, always the same one."""
    draw = random.Random(seed)
    characters = [chr(0x4e00 + 13 * i) for i in range(120)] + ['\u3400', '\u9fff', '\uf900']
    lines = ['# a comment', '#! date=2026-12-21T04:22:23Z']
    for ch in characters:
        lines.append(f'{ch} {ch} [{draw.choice(SYLLABLES)}{draw.randint(1, 5)}] /a character/')
    for _ in range(words):
        length = draw.choice((1, 2, 2, 2, 3, 4))
        word = ''.join(draw.choices(characters, k=length))
        sounds = ' '.join(f'{draw.choice(SYLLABLES)}{draw.randint(1, 5)}' for _ in word)
        sense = draw.choice(('a word', 'a word', 'a word', 'old variant of something'))
        lines.append(f'{word} {word} [{sounds}] /{sense}/')
    return lines


def reference(lines=None):
    return lx.Lexicon(lx.parse_cedict(cedict_lines() if lines is None else lines))


def packed(lexicon, **more):
    return lx.pack(lexicon, {'name': 'made up'}, **more)


class SameAnswers(unittest.TestCase):
    def test_every_word_reading_and_sound(self):
        ours, theirs = lx.CompactLexicon(packed(reference())), reference()
        self.assertEqual(lx.check(ours, theirs), [])
        # the dictionary has what the comparison is about
        self.assertEqual({len(w) for w in theirs.readings}, {1, 2, 3, 4})
        self.assertTrue(any(len(r) > 1 for w, r in theirs.readings.items() if len(w) > 1))
        self.assertTrue(set(theirs.readings) - theirs.offered)
        self.assertGreater(len(theirs.fused1), 10)
        self.assertTrue(any(len(words) > 3 for words in theirs.index.values()))

    def test_the_comparison_finds_a_difference_of_each_kind(self):
        base = cedict_lines()
        ours = lx.CompactLexicon(packed(reference(base)))
        word = sorted(w for w in reference(base).offered if len(w) == 2)[0]
        for more, question in (([f'{word}{word} x [ge1 ge1 ge1 ge1] /new/'], 'words'),
                               ([f'{word} x [ge1 ke1] /another reading/'], 'readings'),
                               ([f'{word} x [ge1 ke1] /another reading/'], 'sound'),
                               ([base[-1]], 'lines')):
            theirs = reference(base + more)
            self.assertIn(question, {q for q, _ in lx.check(ours, theirs)}, more)

    def test_the_reading_of_a_span_that_is_no_word(self):
        ours, theirs = lx.CompactLexicon(packed(reference())), reference()
        draw = random.Random(1)
        characters = sorted(w for w in theirs.readings if len(w) == 1)
        for _ in range(300):
            span = ''.join(draw.choices(characters, k=draw.randint(1, 4)))
            self.assertEqual(ours.span_readings(span), theirs.span_readings(span), span)
        self.assertEqual(ours.span_readings('x'), [])

    def test_the_list_is_the_same_whichever_dictionary_it_reads(self):
        theirs = reference()
        ours = lx.CompactLexicon(packed(theirs))
        lists = []
        for lexicon in (ours, theirs):
            engine = hc.CandidateEngine(lambda lexicon=lexicon: lexicon, hc.PriorRanker)
            draw = random.Random(2)
            characters = sorted(w for w in theirs.readings if len(w) == 1)
            texts = [''.join(draw.choices(characters, k=12)) for _ in range(12)]
            lists.append([engine.suggest(text, at, at + size, limit=50)
                          for text in texts for at, size in ((3, 0), (5, 1), (6, 2))])
        self.assertEqual(lists[0], lists[1])
        self.assertTrue(any(lists[0]))

    def test_a_question_about_nothing_in_the_dictionary(self):
        ours = lx.CompactLexicon(packed(reference()))
        for word in ('', 'Qt', '\U00020000', '一' * 5):
            self.assertNotIn(word, ours)
            self.assertEqual((ours.lines(word), ours.readings_of(word), ours.is_offered(word)),
                             (0, [], False))
        self.assertEqual(ours.words_of(('no|thing',)), [])
        self.assertEqual(ours.words_of(('z|i',) * 5), [])
        self.assertEqual(ours.fused_words('no|thing'), [])

    def test_an_empty_dictionary(self):
        self.assertEqual(lx.check(lx.CompactLexicon(packed(reference([]))), reference([])), [])


# Lines of CC-CEDICT, shortened; the last one is made up
TAIWAN = """\
垃圾 垃圾 [la1 ji1] /trash; refuse; garbage/(coll.) of poor quality/Taiwan pr. [le4 se4]/
刊載 刊载 [kan1 zai3] /to publish/Taiwan pr. [kan1zai4]/
口吃 口吃 [kou3 chi1] /to stammer/Taiwan pr. [kou3ji2]/
垃圾桶 垃圾桶 [la1 ji1 tong3] /trash can/Taiwan pr. [le4se4tong3]/
著著失敗 着着失败 [zhao1 zhao1 shi1 bai4] /to fail at every step/Taiwan pr. [zhuo2zhuo2-shi1bai4]/
傍 傍 [bang4] /near/Taiwan pr. [pang2], [bang1], [bang4]/
帆 帆 [fan1] /sail/Taiwan pr. [fan2], except 帆布[fan1 bu4] canvas/
和 和 [he2] /(joining two nouns) and; together with (Taiwan pr. [han4])/peace/
和 和 [he4] /to join in the singing/
樂色 乐色 [le4 se4] /(slang) trash (pun on the Taiwan pr. of 垃圾[la1 ji1])/
臺灣省 台湾省 [Tai2 wan1 sheng3] /Taiwan province (PRC term)/
綠 绿 [lu:4] /a note with too many syllables/Taiwan pr. [lu:4 se4]/
""".splitlines()


class TaiwanReadings(unittest.TestCase):
    """#480: what a line notes as 「Taiwan pr.」 is a reading beside the other one."""

    def setUp(self):
        self.theirs = reference(TAIWAN)
        self.ours = lx.CompactLexicon(packed(self.theirs))

    def readings(self, word):
        return [' '.join(f'{s}{t}' for s, t in zip(*r)) for r in self.ours.readings_of(word)]

    def test_a_word_is_found_by_both_sounds(self):
        for word, both in (('垃圾', (('la', 'ji'), ('le', 'se'))), ('口吃', (('kou', 'chi'), ('kou', 'ji')))):
            for sound in both:
                with self.subTest(word, sound=sound):
                    self.assertIn(word, self.ours.words_of(hc.word_key(sound)))

    def test_the_reading_of_the_line_stays_the_first(self):
        self.assertEqual(self.readings('垃圾'), ['la1 ji1', 'le4 se4'])
        self.assertEqual(self.readings('口吃'), ['kou3 chi1', 'kou3 ji2'])

    def test_another_tone_alone_is_a_reading_too_and_the_word_stands_once_under_its_sound(self):
        self.assertEqual(self.readings('刊載'), ['kan1 zai3', 'kan1 zai4'])
        self.assertEqual(list(self.ours.words_of(hc.word_key(('kan', 'zai')))), ['刊載'])

    def test_every_way_the_note_is_written(self):
        for word, wanted in (('垃圾桶', ['la1 ji1 tong3', 'le4 se4 tong3']),
                             ('著著失敗', ['zhao1 zhao1 shi1 bai4', 'zhuo2 zhuo2 shi1 bai4']),
                             ('傍', ['bang4', 'pang2', 'bang1']),
                             ('帆', ['fan1', 'fan2'])):
            with self.subTest(word):
                self.assertEqual(self.readings(word), wanted)

    def test_the_readings_of_all_lines_come_before_the_noted_ones(self):
        # a span asks only for the first four readings of a character
        self.assertEqual(self.readings('和'), ['he2', 'he4', 'han4'])

    def test_what_is_no_such_note(self):
        for word, wanted in (('樂色', ['le4 se4']), ('臺灣省', ['tai2 wan1 sheng3']), ('綠', ['lv4'])):
            with self.subTest(word):
                self.assertEqual(self.readings(word), wanted)

    def test_a_note_is_no_second_line_of_the_dictionary(self):
        self.assertEqual((self.ours.lines('垃圾'), self.ours.lines('和')), (1, 2))

    def test_both_dictionaries_answer_the_same(self):
        self.assertEqual(lx.check(self.ours, self.theirs), [])

    def test_the_list_offers_the_word_that_was_heard_with_its_taiwan_sound(self):
        engine = hc.CandidateEngine(lambda: self.ours, hc.PriorRanker)
        self.assertIn('垃圾', [s.text for s in engine.suggest('樂色', 0, 2)])


class TheFile(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        self.data = packed(reference())

    def at(self, name, data):
        path = os.path.join(self.tmp, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def open(self, path):
        lexicon = lx.CompactLexicon(path)
        self.addCleanup(lexicon.close)
        return lexicon

    def test_the_same_input_gives_the_same_bytes(self):
        self.assertEqual(self.data, packed(reference()))

    def test_a_file_is_written_whole_and_can_be_mapped(self):
        path = os.path.join(self.tmp, 'lexicon.bin')
        lx.write_lexicon(self.data, path)
        self.assertEqual(os.listdir(self.tmp), ['lexicon.bin'])
        self.assertEqual(lx.check(self.open(path), reference()), [])

    def test_a_failed_write_leaves_the_old_file_and_nothing_else(self):
        path = self.at('lexicon.bin', b'old')
        with mock.patch.object(os, 'replace', side_effect=PermissionError('mapped')):
            with self.assertRaises(PermissionError):
                lx.write_lexicon(self.data, path)
        self.assertEqual(os.listdir(self.tmp), ['lexicon.bin'])
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'old')

    def test_a_file_that_is_not_one_is_refused(self):
        version = bytearray(self.data)
        struct.pack_into('<I', version, 8, lx.VERSION + 1)
        for name, data, said in (
                ('empty', b'', 'cut off'), ('short', self.data[:10], 'cut off'),
                ('head only', self.data[:200], 'cut off'),
                ('last byte missing', self.data[:-1], 'full length'),
                ('one byte more', self.data + b'\0', 'full length'),
                ('another file', b'not a dictionary' * 9, 'not a dictionary'),
                ('version', bytes(version), 'version'),
                ('head', self.data[:24] + b'}' + self.data[25:], 'damaged head')):
            with self.subTest(name), self.assertRaisesRegex(lx.LexiconError, said):
                lx.CompactLexicon(self.at(name, data))

    def test_a_wrong_length_of_a_block_is_refused(self):
        for block, asks in (('word1', lx.CompactLexicon),
                            ('read2', lambda data: lx.CompactLexicon(data).words_of(('z|i',) * 2))):
            place = re.search(rb'"%s": \[\d+, (\d+)\]' % block.encode(), self.data)
            moved = bytearray(self.data)
            moved[place.start(1):place.end(1)] = b'9' * (place.end(1) - place.start(1))
            with self.subTest(block), self.assertRaisesRegex(lx.LexiconError, 'wrong length'):
                asks(bytes(moved))

    def test_a_changed_byte_is_found_by_the_check_of_the_contents(self):
        lx.CompactLexicon(self.data).verify()
        for at in (self.data.index(b'made up'), len(self.data) - 9):
            changed = bytearray(self.data)
            changed[at] ^= 1
            with self.subTest(at), self.assertRaisesRegex(lx.LexiconError, 'damaged'):
                lx.CompactLexicon(bytes(changed)).verify()

    def test_a_closed_dictionary_lets_go_of_its_file(self):
        lexicon = lx.CompactLexicon(self.at('lexicon.bin', self.data))
        word = next(lexicon.words())
        self.assertTrue(lexicon.readings_of(word))
        with mock.patch.object(lexicon, '_map', wraps=lexicon._map) as mapped:
            lexicon.close()
            mapped.close.assert_called_once_with()      # raises while a view of it is alive
        with self.assertRaises(ValueError):
            lexicon.readings_of(word)

    def test_a_dictionary_that_does_not_fit_the_format_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'too large'):
            packed(reference([f'一 一 [{a}{b}1] /x/' for a in map(chr, range(97, 123))
                              for b in map(chr, range(97, 123))]))

    def test_the_source_and_the_licence_stand_in_the_head(self):
        path = self.at('cedict.txt', '\n'.join(cedict_lines()).encode('utf-8'))
        zipped = self.at('cedict.txt.gz', gzip.compress(
            '\n'.join(cedict_lines()).encode('utf-8'), mtime=0))
        self.assertEqual(lx.build(path), lx.build(zipped))
        head = lx.CompactLexicon(lx.build(path)).head
        self.assertEqual((head['source']['name'], head['source']['date']),
                         ('CC-CEDICT', '2026-12-21T04:22:23Z'))
        self.assertIn('CC BY-SA 4.0', head['notice'])


class TheFrequency(unittest.TestCase):
    def test_nats_below_the_most_common_word(self):
        lexicon = reference()
        first, second, never = sorted(lexicon.readings)[:3]
        ours = lx.CompactLexicon(packed(lexicon, counts={first: 1000, second: 50, 'no word': 9999},
                                        counted='a text'))
        self.assertEqual(ours.frequency(first), 0.0)
        self.assertAlmostEqual(ours.frequency(second), -2.996, delta=1 / 16)       # ln(1000 / 50)
        self.assertAlmostEqual(ours.frequency(never), -7.601, delta=1 / 16)        # half a time
        self.assertEqual(ours.frequency('no word'), -255 / 8)
        self.assertEqual(ours.head['frequency'], {'source': 'a text', 'top': 1000, 'total': 11049})
        self.assertEqual(lx.check(ours, lexicon), [])

    def test_a_file_without_counts_says_so(self):
        self.assertIsNone(lx.CompactLexicon(packed(reference())).frequency('一'))

    def test_counts_of_another_dictionary_are_refused(self):
        with self.assertRaises(ValueError):
            packed(reference(), counts={'no word': 5})


class OnThisComputer(unittest.TestCase):
    """homophone_candidates.load_lexicon: the file is made when it is not there."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cedict = os.path.join(self._tmp.name, 'cedict.txt')
        with open(self.cedict, 'w', encoding='utf-8') as f:
            f.write('\n'.join(cedict_lines()))
        self.path = os.path.join(self._tmp.name, 'dictionaries', hc.LEXICON_FILE)
        self.asked = 0

    def load(self):
        def cedict():
            self.asked += 1
            return self.cedict
        with redirect_stdout(io.StringIO()) as said:
            lexicon = hc.load_lexicon(self.path, cedict)
        self.addCleanup(lexicon.close)
        self.assertEqual(lx.check(lexicon, reference()), [])
        return said.getvalue()

    def test_it_is_made_once(self):
        self.assertEqual(self.load(), '')
        self.assertEqual(self.load(), '')
        self.assertEqual(self.asked, 1)

    def test_a_file_that_cannot_be_read_is_made_again(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'wb') as f:
            f.write(b'cut')
        self.assertIn('made again', self.load())
        self.assertEqual(self.load(), '')
        self.assertEqual(self.asked, 1)

    def test_without_a_place_to_write_it_is_used_from_memory(self):
        with mock.patch.object(hc, 'write_lexicon', side_effect=PermissionError('read-only')):
            self.assertIn('not written', self.load())
        self.assertFalse(os.path.exists(self.path))

    def test_the_file_name_says_the_version(self):
        self.assertIn(f'-{lx.VERSION}.', hc.LEXICON_FILE)


class TheTool(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cedict = self.file('cedict.txt', '\n'.join(cedict_lines()))

    def file(self, name, text=None):
        path = os.path.join(self._tmp.name, name)
        if text is not None:
            with open(path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(text)
        return path

    def run_tool(self, *args):
        with redirect_stdout(io.StringIO()) as said:
            build_lexicon.main(list(args))
        return said.getvalue()

    def test_count_build_and_check(self):
        word = sorted(w for w in reference().offered if len(w) == 3)[0]
        spaced = ' '.join(word)
        text = self.file('text.txt', f'{spaced} , {spaced}\n<num> {word} abc\n')
        counts, out = self.file('counts.tsv'), self.file('lexicon.bin')
        self.run_tool('count', text, counts, '--cedict', self.cedict, '--name', 'a text',
                      '--jobs', '1')
        self.assertEqual(lx.read_counts(counts), ({word: 3}, 'a text'))
        self.run_tool('build', self.cedict, out, '--counts', counts)
        self.assertIn('0 answers differ', self.run_tool('check', self.cedict, out))

    def test_a_second_text_gets_the_weight_of_its_share(self):
        one, two = self.file('one.tsv', '# one\n甲\t900\n乙\t100\n'), self.file('two.tsv', '# two\n乙\t4\n丙\t1\n')
        out = self.file('mixed.tsv')
        self.run_tool('mix', one, two, out, '--share', '0.5')
        self.assertEqual(lx.read_counts(out), ({'甲': 900, '乙': 900, '丙': 200}, '0.5 one; 0.5 two'))

    def test_the_spellings_of_a_word_are_counted_together(self):
        form = str.maketrans('臺後', '台后')
        self.assertEqual(
            build_lexicon.pooled({'臺灣': 90, '台灣': 2, '後': 5, '后': 1, '不在': 7},
                                 ['臺灣', '台灣', '後', '后', '沒有'], lambda w: w.translate(form)),
            {'臺灣': 92, '台灣': 92, '後': 5, '后': 1}, 'single characters stay apart')

    def test_a_difference_ends_the_check_with_an_error(self):
        out = self.file('lexicon.bin')
        self.run_tool('build', self.cedict, out)
        other = self.file('other.txt', '\n'.join(cedict_lines()[:-1]))
        with self.assertRaises(SystemExit) as end:
            self.run_tool('check', other, out)
        self.assertEqual(end.exception.code, 1)

    def test_a_text_is_cut_into_parts_at_its_lines(self):
        text = self.file('text.txt', '一二三\n' * 50)
        parts = build_lexicon.parts_of(text, chunk=33)
        self.assertGreater(len(parts), 5)
        self.assertEqual([p[1] for p in parts], [0] + [p[2] for p in parts[:-1]])
        self.assertEqual(parts[-1][2], os.path.getsize(text))
        self.assertTrue(all(end % 10 == 0 for _, _, end in parts))


if __name__ == '__main__':
    unittest.main()
