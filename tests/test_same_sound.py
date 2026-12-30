# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#570: which word of the word list sounds like a very common one (whispernib.same_sound), and the count that
its limit was chosen by (tools/same_sound_count.py).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_same_sound
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import same_sound_count as tool  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import same_sound  # noqa: E402
from whispernib.lexicon import JoinedWords, Lexicon  # noqa: E402
from whispernib.same_sound import SameSound, common_twin  # noqa: E402


class Counted(Lexicon):
    """A small dictionary: {word: ([its readings], how common)}."""

    def __init__(self, words):
        self.common = {word: common for word, (_readings, common) in words.items()}
        super().__init__((word, reading.split()) for word, (readings, _common) in words.items()
                         for reading in readings)

    def frequency(self, word):
        return self.common.get(word, -30.0)


class TheShippedDictionary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lexicon = hc.open_lexicon(hc.shipped_lexicon_path())
        cls.addClassCleanup(cls.lexicon.close)

    def test_the_examples_of_the_issue(self):
        said = {word: common_twin(word, self.lexicon) for word in ('友人', '舊事', '公式', '有人', '就是')}
        self.assertEqual(said, {'友人': '有人', '舊事': '就是', '公式': None, '有人': None, '就是': None})

    def test_the_limit_has_room_on_both_sides(self):
        """The conditions that were written before the count: names hardly ever, both examples with room."""
        drawn = tool.draws(self.lexicon, 570)
        counts = {name: len(tool.noticed(words, self.lexicon, same_sound.LIMIT)) for name, words in drawn.items()}
        self.assertEqual({name: len(words) for name, words in drawn.items()}, dict.fromkeys(counts, 1000))
        self.assertLessEqual(counts['names'], 20)
        self.assertLessEqual(counts['given'], 50)
        self.assertLessEqual(counts['ordinary'], 100)
        self.assertGreater(counts['ordinary'], 0, 'the control: somebody gets it')
        self.assertEqual(tool.noticed(tool.EXAMPLES, self.lexicon, same_sound.LIMIT + 0.5), list(tool.EXAMPLES))

    def test_the_draw_is_the_same_each_time(self):
        self.assertEqual(tool.draws(self.lexicon, 570), tool.draws(self.lexicon, 570))
        self.assertNotEqual(tool.draws(self.lexicon, 570)['names'], tool.draws(self.lexicon, 571)['names'])

    def test_the_tool_prints_a_line_for_each_limit(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tool.main(['--limits=-5,-6'])
        lines = out.getvalue().splitlines()
        self.assertEqual([line.split()[0] for line in lines[2:]], ['-5.0', '-6.0'])
        self.assertEqual(lines[3].split()[-2:], ['友人', '舊事'])


class TheRule(unittest.TestCase):
    def twin(self, word, more=()):
        lexicon = Counted({'有人': (['you3 ren2'], -5.0), '友人': (['you3 ren2'], -8.0), **dict(more)})
        return common_twin(word, lexicon)

    def test_the_same_sound_with_the_tones(self):
        self.assertEqual(self.twin('友人'), '有人')
        others = {'油人': (['you2 ren2'], -9.0), '有銀': (['you3 yin2'], -9.0)}
        self.assertEqual([self.twin(word, others) for word in others], [None, None])

    def test_sounds_that_are_only_close_do_not_count(self):
        """The dictionary finds zh with z and -ing with -in; the rule does not."""
        more = {'中心': (['zhong1 xin1'], -5.0), '宗心': (['zong1 xin1'], -9.0), '中星': (['zhong1 xing1'], -9.0),
                '忠心': (['zhong1 xin1'], -9.0)}
        self.assertEqual([self.twin(word, more) for word in ('宗心', '中星', '忠心')], [None, None, '中心'])

    def test_every_reading_of_either_word_counts(self):
        more = {'長處': (['chang2 chu4', 'zhang3 chu4'], -9.0), '掌觸': (['zhang3 chu4'], -5.0),
                '便宜': (['bian4 yi2', 'pian2 yi5'], -5.0), '變宜': (['bian4 yi2'], -9.0)}
        self.assertEqual([self.twin(word, more) for word in ('長處', '變宜')], ['掌觸', '便宜'])

    def test_a_word_that_the_dictionary_does_not_have_gets_the_readings_of_its_characters(self):
        more = {'佑': (['you4'], -9.0), '又': (['you4', 'you3'], -5.0), '仁': (['ren2'], -9.0)}
        self.assertEqual([self.twin(word, more) for word in ('又仁', '佑仁', '又龘')], ['有人', None, None])

    def test_very_common_and_more_common_than_the_word(self):
        rare = {'心事': (['xin1 shi4'], same_sound.LIMIT - 0.125), '新事': (['xin1 shi4'], -9.0)}
        self.assertIsNone(self.twin('新事', rare))
        rare['心事'] = ['xin1 shi4'], same_sound.LIMIT
        self.assertEqual(self.twin('新事', rare), '心事')
        self.assertIsNone(self.twin('心事', rare))
        self.assertIsNone(self.twin('有仁', {'有仁': (['you3 ren2'], -5.0)}), 'as common')

    def test_the_most_common_one_is_named(self):
        self.assertEqual(self.twin('友人', {'有仁': (['you3 ren2'], -5.5)}), '有人')
        self.assertEqual(self.twin('友人', {'有仁': (['you3 ren2'], -4.5)}), '有仁')

    def test_only_two_to_four_han_characters(self):
        more = {'在': (['zai4'], -3.0), '再': (['zai4'], -9.0)}
        self.assertEqual([self.twin(word, more) for word in ('', '再', 'Kafka', '友人A', '友人友人友')], [None] * 5)

    def test_the_words_of_other_sources_are_not_common(self):
        base = Counted({'友': (['you3'], -9.0), '仁': (['ren2'], -9.0)})
        joined = JoinedWords(base, {'terms': Counted({'有人': (['you3 ren2'], -1.0)})})
        self.assertIsNone(common_twin('友仁', joined))

    def test_a_dictionary_without_counts_says_nothing(self):
        self.assertIsNone(common_twin('友人', Lexicon([('有人', ['you3', 'ren2']), ('友人', ['you3', 'ren2'])])))


class TheListOfWords(unittest.TestCase):
    def test_a_word_is_looked_up_once_for_a_dictionary(self):
        first = Counted({'有人': (['you3 ren2'], -5.0), '友人': (['you3 ren2'], -8.0)})
        now = [first]
        sounds = SameSound(lambda: now[0])
        with mock.patch.object(same_sound, 'common_twin', side_effect=common_twin) as asked:
            self.assertEqual(sounds.twins(['友人', 'Kafka']), {'友人': '有人'})
            self.assertEqual(sounds.twins(['Kafka', '友人']), {'友人': '有人'})
            self.assertEqual(asked.call_count, 2)
            now[0] = Counted({'友人': (['you3 ren2'], -8.0)})
            self.assertEqual(sounds.twins(['友人']), {})
            now[0] = None
            self.assertEqual(sounds.twins(['友人']), {})

    def test_a_file_that_is_missing_or_damaged_says_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'lexicon-1.bin')
            installed = hc.InstalledLexicon(lambda: path)
            sounds = SameSound(installed.get)
            self.assertEqual(sounds.twins(['友人']), {})
            with open(hc.shipped_lexicon_path(), 'rb') as f:
                good = f.read()
            for data in (good[:-9] + b'?' + good[-8:], good[:5000], b''):
                with open(path, 'wb') as f:
                    f.write(data)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sounds.twins(['友人']), {}, len(data))
            with open(path, 'wb') as f:
                f.write(good)
            self.assertEqual(sounds.twins(['友人']), {'友人': '有人'}, 'the control')
            installed.get().close()

    def test_an_error_of_the_file_in_the_middle_says_nothing(self):
        lexicon = mock.Mock(span_readings=mock.Mock(side_effect=hc.LexiconError('damaged')))
        lexicon.base = lexicon
        self.assertEqual(SameSound(lambda: lexicon).twins(['友人']), {})

    def test_the_program_reads_its_own_dictionary_and_not_before_it_is_asked(self):
        code = ('import sys; from whispernib.same_sound import SameSound; s = SameSound(); '
                'print("whispernib.homophone_candidates" in sys.modules, s.twins(["友人"]))')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                              env={**os.environ, 'PYTHONPATH': os.path.join(REPO, 'src'), 'PYTHONIOENCODING': 'utf-8'})
        self.assertEqual(done.stdout.strip(), "False {'友人': '有人'}", done.stderr[-2000:])

    def test_it_rests_beside_a_window(self):
        with mock.patch.object(same_sound, 'with_rests', side_effect=lambda words: words) as rests:
            SameSound(lambda: Counted({'有人': (['you3 ren2'], -5.0)})).twins(['友人'])
        rests.assert_called_once_with(['友人'])


if __name__ == '__main__':
    unittest.main()
