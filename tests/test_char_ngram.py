# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the character n-gram of the candidate list: the reader (whisperwriter.char_ngram), the builder
(tools/build_char_ngram.py) and `homophone_candidates.NgramRanker`.

`ARPA` is a trigram of 20 units written for these tests; every expected number is added up by hand
in the test that expects it. All its values are binary fractions, and each level has fewer than 256
of them, so the quantised file holds them exactly too. A larger generated model is compared with a
back-off written in ten lines here.

Run: python -m unittest tests.test_char_ngram
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import math
import random
import struct
import tempfile
import unittest
import zlib
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import char_ngram  # noqa: E402
from whisperwriter import homophone_candidates as hc  # noqa: E402
import build_char_ngram  # noqa: E402

ARPA = """\
\\data\\
ngram 1=20
ngram 2=7
ngram 3=3

\\1-grams:
-3.0\t<unk>\t0
-99\t<s>\t-0.5
-1.5\t</s>\t0
-1.25\t我\t-0.25
-2.0\t們\t-0.125
-1.0\t的\t-0.75
-2.25\t問\t-0.375
-2.5\t題\t-0.0625
-2.75\t天\t-0.5
-2.75\t氣\t0
-2.75\t很\t0
-2.75\t多\t0
-2.75\t是\t0
-2.75\t不\t0
-2.75\t好\t0
-2.75\t中\t0
-2.75\t文\t0
-2.75\t,\t0
-2.875\tqt\t0
-2.875\t<num>\t0

\\2-grams:
-0.5\t<s> 我\t-0.03125
-0.25\t我 們\t-0.0625
-0.75\t們 的\t-0.5
-1.0\t的 問\t-0.25
-0.125\t問 題\t-0.15625
-0.375\t題 </s>
-1.75\t天 氣

\\3-grams:
-0.0625\t<s> 我 們
-0.5\t我 們 的
-0.03125\t的 問 題

\\end\\
"""
DUMP = '20261201'
LN10 = math.log(10)


class Models(unittest.TestCase):
    """Builds files into a folder of the test; readers are closed again."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def arpa(self, text=ARPA, name='model.arpa'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def build(self, text=ARPA, name='model.ngram', **options):
        path = os.path.join(self.tmp, name)
        build_char_ngram.build(self.arpa(text), path, DUMP, say=lambda *a: None, **options)
        return path

    def open(self, path):
        model = char_ngram.CharNgram(path)
        self.addCleanup(model.close)
        return model

    def model(self, **options):
        return self.open(self.build(**options))


def walk(model, state, units):
    out = []
    for unit in units:
        p, state = model.step(state, unit)
        out.append(p)
    return out


def after(model, *units, state=None):
    state = model.nothing() if state is None else state
    for unit in units:
        _, state = model.step(state, unit)
    return state


class Arithmetic(Models):
    """Every case in both kinds of file."""

    def each(self):
        for bits in (8, 32):
            with self.subTest(bits=bits):
                yield self.model(bits=bits, name=f'{bits}.ngram')

    def expect(self, model, state, unit, value):
        self.assertAlmostEqual(model.step(state, unit)[0], value, places=6)

    def test_the_order(self):
        for m in self.each():
            self.assertEqual(m.order, 3)

    def test_no_context(self):
        for m in self.each():
            self.expect(m, m.nothing(), '我', -1.25)

    def test_the_start_of_a_sentence(self):
        for m in self.each():
            self.expect(m, m.begin(), '我', -0.5)                   # "<s> 我"
            self.expect(m, m.begin(), '天', -2.75 + -0.5)           # 天 + back-off of <s>

    def test_the_whole_context_is_known(self):
        for m in self.each():
            self.expect(m, after(m, '我', state=m.begin()), '們', -0.0625)
            self.expect(m, after(m, '的', '問'), '題', -0.03125)

    def test_one_level_down(self):
        for m in self.each():       # "們 的 問" is not there: "的 問" + back-off of "們 的"
            self.expect(m, after(m, '們', '的'), '問', -1.0 + -0.5)

    def test_two_levels_down(self):
        for m in self.each():       # 天 + back-off of "的" + back-off of "們 的"
            self.expect(m, after(m, '們', '的'), '天', -2.75 + -0.75 + -0.5)

    def test_a_longer_context_that_is_not_there_adds_nothing(self):
        for m in self.each():       # "天 我" is not there, "我 們" is
            self.expect(m, after(m, '天', '我'), '們', -0.25)
            self.expect(m, after(m, '天', '我'), '天', -2.75 + -0.25)

    def test_an_unknown_unit(self):
        for m in self.each():
            self.expect(m, after(m, '們', '的'), '貓', -3.0 + -0.75 + -0.5)
            # nothing continues <unk> and it has no back-off weight; "的 <unk>" is not there
            self.expect(m, after(m, '的', '貓'), '問', -2.25)
            self.assertEqual(after(m, '的', '貓'), after(m, '的', '狗'))

    def test_a_whole_sentence(self):
        for m in self.each():
            got = walk(m, m.begin(), ['我', '們', '的', '問', '題', '</s>'])
            want = [-0.5, -0.0625, -0.5, -1.0 + -0.5, -0.03125, -0.375 + -0.15625]
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, places=6)

    def test_one_state_serves_two_sentences(self):
        for m in self.each():
            shared = after(m, '我', state=m.begin())
            first = walk(m, shared, ['們', '的'])
            walk(m, shared, ['天', '氣'])
            self.assertEqual(walk(m, shared, ['們', '的']), first)
            one, two = after(m, '們', state=shared), after(m, '天', state=shared)
            one, two = after(m, '的', state=one), after(m, '氣', state=two)
            self.expect(m, one, '問', -1.0 + -0.5)
            self.expect(m, two, '問', -2.25)


def generated(order=4, units=300, seed=275):
    """(ARPA text, {gram: probability}, {gram: back-off}, units): enough groups of every order to
    fill many blocks of 64, and more than 256 different values on a level."""
    rnd = random.Random(seed)
    words = [chr(0x4E00 + i) for i in range(units)]
    grams = [[(w,) for w in ['<unk>', '<s>', '</s>'] + words]]
    for n in range(2, order + 1):
        out = set()
        for prefix in grams[-1]:
            if prefix[-1] in ('</s>', '<unk>'):
                continue
            if n == 2 and prefix[0] in words[:3]:
                many = units                    # a group of every unit: a large count in a block
            else:
                many = rnd.choice((0, 1, 2, 3, 6))
            for w in rnd.sample(words, many):
                out.add(prefix + (w,))
        grams.append(sorted(out))
    prob, back = {}, {}
    text = ['\\data\\'] + [f'ngram {n}={len(g)}' for n, g in enumerate(grams, 1)]
    for n, level in enumerate(grams, 1):
        text += ['', f'\\{n}-grams:']
        for gram in level:
            prob[gram] = -rnd.randrange(1, 6_000_000) / 1_000_000
            line = f'{prob[gram]:.6f}\t{" ".join(gram)}'
            if n < order:
                back[gram] = -rnd.randrange(0, 2_000_000) / 1_000_000 if rnd.random() < 0.7 else 0.0
                line += f'\t{back[gram]:.6f}'
            text.append(line)
    text += ['', '\\end\\', '']
    return '\n'.join(text), prob, back, words


def by_hand(prob, back, context, word):
    """The back-off as ARPA defines it."""
    total = 0.0
    while context + (word,) not in prob:
        total += back.get(context, 0.0)
        context = context[1:]
    return total + prob[context + (word,)]


class Generated(Models):
    ORDER = 4

    def sentences(self, words, count=300):
        rnd = random.Random(5)
        common = words[:8]
        for _ in range(count):
            yield [rnd.choice(common if rnd.random() < 0.6 else words + ['貓'])
                   for _ in range(rnd.randrange(1, 12))] + ['</s>']

    def differences(self, model, prob, back, words, kept):
        out = []
        for sentence in self.sentences(words):
            state, context = model.begin(), ('<s>',)
            for word in sentence:
                known = word if word in kept else '<unk>'
                p, state = model.step(state, word)
                out.append(abs(p - by_hand(prob, back, context, known)))
                context = (context + (known,))[1 - self.ORDER:]
        return out

    def test_the_values_of_an_unquantised_file(self):
        text, prob, back, words = generated(self.ORDER)
        model = self.open(self.build(text, bits=32))
        worst = max(self.differences(model, prob, back, words, set(words) | {'</s>'}))
        self.assertLess(worst, 1e-5)

    def test_a_quantised_file_is_within_the_errors_in_its_head(self):
        text, prob, back, words = generated(self.ORDER)
        model = self.open(self.build(text, bits=8))
        errors = model.head['errors']
        self.assertGreater(max(errors.values()), 0.0)           # there was something to round
        bound = max(v for k, v in errors.items() if k.startswith('prob')) + sum(
            v for k, v in errors.items() if k.startswith('back'))
        found = self.differences(model, prob, back, words, set(words) | {'</s>'})
        self.assertGreater(max(found), 1e-5)                    # and this file is the rounded one
        self.assertLessEqual(max(found), bound + 1e-5)

    def test_units_beyond_the_limit_are_unknown(self):
        text, prob, back, words = generated(self.ORDER)
        rank = sorted(words, key=lambda w: -prob[(w,)])
        kept = set(rank[:97]) | {'<unk>', '<s>', '</s>'}
        prob = {g: p for g, p in prob.items() if set(g) <= kept}
        back = {g: b for g, b in back.items() if set(g) <= kept}
        model = self.open(self.build(text, bits=32, units=100))
        self.assertEqual(model.head['counts'][0], 100)
        self.assertLess(max(self.differences(model, prob, back, words, kept)), 1e-5)


class TheNumbersOfTheUnits(Models):
    """`Units` finds in the file what a dictionary of all units would say."""
    NAMES = ['<unk>', '<s>', '</s>', '我', '𠮷', 'a', 'qt', 'q', 'qtx', 'xqt', '我們', 'é', '\ufffd', 'last']

    def units(self, names):
        return char_ngram.Units(memoryview('\n'.join(names).encode('utf-8')))

    def all_the_same(self, names):
        units = self.units(names)
        self.assertEqual(units.count, len(names))
        for n, name in enumerate(names):
            self.assertEqual((units[name], units.number(name)), (n, n), name)
        return units

    def test_first_last_short_long_and_wide(self):
        for names in (self.NAMES, self.NAMES[::-1]):
            units = self.all_the_same(names)
            for name in ('las', 'ast', 't', '', '們', '貓', '我\n𠮷', '\n', '<unk>\n', '\ud800', '\ud800x', '\x00',
                         '𠮸', 'x' * 500):
                self.assertIsNone(units.number(name), ascii(name))
                self.assertEqual(units[name], names.index('<unk>'), ascii(name))

    def test_more_units_than_one_mark_covers(self):
        self.all_the_same(self.NAMES + [f'w{n}' for n in range(1000)] + ['wide' * 9])

    def test_it_never_holds_more_than_its_limit(self):
        units = self.units(self.NAMES)
        with mock.patch.object(char_ngram.Units, 'MOST', 5):
            for n in range(40):
                self.assertEqual(units[f'new{n}'], 0)
                self.assertEqual(units['qt'], 6)
                self.assertLessEqual(len(units), 5)

    def test_opening_a_file_makes_no_object_for_each_unit(self):
        text, _, _, words = generated(2)
        model = self.open(self.build(text))
        self.assertEqual(len(model._ids), 0)
        walk(model, model.begin(), words[:3] + words[:3])
        self.assertEqual(set(model._ids), set(words[:3]))


class Head(Models):
    def test_the_source_the_licence_and_the_errors_are_recorded(self):
        model = self.model(name='m.ngram')
        head = model.head
        self.assertEqual(head['source']['name'], 'model.arpa')
        with open(os.path.join(self.tmp, 'model.arpa'), 'rb') as f:
            self.assertEqual(head['source']['sha256'], hashlib.sha256(f.read()).hexdigest())
        for part in ('CC BY-SA 4.0', 'Chinese Wikipedia', '2026-12-01', 'Changed'):
            self.assertIn(part, head['licence'])
        self.assertEqual(sorted(head['errors']), ['back2', 'prob2', 'prob3'])
        self.assertEqual(head['counts'], [20, 7, 3])

    def test_the_same_input_gives_the_same_bytes(self):
        text = generated(3)[0]
        files = [self.build(text, name=name) for name in ('a.ngram', 'b.ngram')]
        data = []
        for path in files:
            with open(path, 'rb') as f:
                data.append(f.read())
        self.assertEqual(data[0], data[1])

    def test_a_file_of_this_format_is_known_by_its_first_bytes(self):
        self.assertTrue(char_ngram.is_char_ngram(self.build()))
        self.assertFalse(char_ngram.is_char_ngram(self.arpa()))


class Damaged(Models):
    def data(self):
        with open(self.build(), 'rb') as f:
            return f.read()

    def put(self, data):
        path = os.path.join(self.tmp, 'bad.ngram')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def refused(self, data, words):
        path = self.put(data)
        with self.assertRaisesRegex(char_ngram.ModelError, words):
            char_ngram.CharNgram(path)
        self.assertNotMapped(path)

    def assertNotMapped(self, path):
        if os.path.exists('/proc/self/maps'):
            with open('/proc/self/maps') as f:
                self.assertNotIn(path, f.read())
        os.remove(path)

    def test_a_cut_file(self):
        data = self.data()
        for length in (0, 5, 19, 40, len(data) // 2, len(data) - 1):
            with self.subTest(length=length):
                self.refused(data[:length], 'cut|not a')

    def test_a_longer_file(self):
        self.refused(self.data() + b'\0', 'cut|longer')

    def test_another_kind_of_file(self):
        self.refused(b'mmap lm http://kheafield.com/code' + self.data(), 'not a')

    def test_another_version(self):
        data = self.data()
        self.refused(data[:8] + struct.pack('<I', 2) + data[12:], 'version')

    def test_a_damaged_head(self):
        data = self.data()
        at = data.index(b'CC BY-SA')     # nothing but the CRC of the head looks at this text
        self.refused(data[:at] + b'D' + data[at + 1:], 'head')

    def test_damaged_values_are_found_by_the_check_and_not_at_each_start(self):
        data = self.data()
        sound = self.open(self.build())
        head_length = struct.unpack('<I', data[12:16])[0]
        at = char_ngram.aligned(20 + head_length) + sound.head['blocks']['prob3'][0]
        model = self.open(self.put(data[:at] + bytes([data[at] ^ 1]) + data[at + 1:]))
        with self.assertRaisesRegex(char_ngram.ModelError, 'damaged'):
            model.verify()
        sound.verify()

    def test_a_damaged_list_of_units(self):
        data = self.data()
        for old, new, words in (('題'.encode(), b'\xff\xff\xff', 'damaged'), (b'<unk>', b'<unq>', 'damaged'),
                                (b'<num>', b'<nu\xff>', 'damaged'),
                                (b'</s>', b'</t>', 'units'), (b'qt', b'q\n', 'units')):
            with self.subTest(old=old):
                self.assertEqual(data.count(old), 1)        # so the head stays as it was
                self.refused(data.replace(old, new), words)

    def test_a_unit_that_is_there_twice_is_found_by_the_check(self):
        data = self.data()
        model = self.open(self.put(data.replace('題'.encode(), '問'.encode())))
        model.head['blocks']['units'][2] = zlib.crc32(model._raw['units'])
        with self.assertRaisesRegex(char_ngram.ModelError, 'twice'):
            model.verify()

    def test_a_missing_file_is_not_a_damaged_one(self):
        with self.assertRaises(FileNotFoundError):
            char_ngram.CharNgram(os.path.join(self.tmp, 'none.ngram'))


class Close(Models):
    def test_the_file_can_be_deleted_after_close(self):
        path = self.build()
        model = char_ngram.CharNgram(path)
        model.verify()
        walk(model, model.begin(), ['我', '們', '貓', '</s>'])
        mapping = model._map
        model.close()
        model.close()
        self.assertTrue(mapping.closed)
        if os.path.exists('/proc/self/maps'):
            with open('/proc/self/maps') as f:
                self.assertNotIn(path, f.read())
        os.remove(path)
        with self.assertRaises(ValueError):
            model.step(model.nothing(), '我')


class Builder(Models):
    def refused(self, text, words):
        out = os.path.join(self.tmp, 'm.ngram')
        with self.assertRaisesRegex(ValueError, words):
            build_char_ngram.build(self.arpa(text), out, DUMP, say=lambda *a: None)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['model.arpa'])

    def test_a_cut_arpa_file(self):
        self.refused(ARPA[:ARPA.index('-0.03125\t的 問 題')], 'cut|count')

    def test_a_group_whose_beginning_is_not_there(self):
        self.refused(ARPA.replace('的 問 題', '的 天 題'), 'beginning')

    def test_a_group_that_is_there_twice(self):
        self.refused(ARPA.replace('天 氣', '問 題'), 'twice')

    def test_the_marks_of_a_sentence_are_needed(self):
        self.refused(ARPA.replace('<unk>', '貓'), '<unk>')


class Rank(Models):
    CANDIDATES = ['問提', '問題', '天氣', '我', 'Claude']

    def test_the_differences_are_those_of_the_whole_sentences(self):
        ranker = hc.NgramRanker(self.build())
        self.addCleanup(ranker.model.close)
        for left, right in (('我們的', '很多'), ('我們', '好'), ('', ''), ('', '不好是'),
                            ('我用 Qt 6，', ''), ('天氣的', '')):
            part = ranker.rank(left, right, self.CANDIDATES)
            whole = ranker.score([left + c + right for c in self.CANDIDATES])
            for i in range(1, len(self.CANDIDATES)):
                self.assertAlmostEqual(part[i] - part[0], whole[i] - whole[0], places=5,
                                       msg=(left, right, self.CANDIDATES[i]))

    def test_the_scores_are_natural_logarithms(self):
        ranker = hc.NgramRanker(self.build())
        self.addCleanup(ranker.model.close)
        self.assertAlmostEqual(ranker.score(['我們的問題'])[0],
                               (-0.5 - 0.0625 - 0.5 - 1.5 - 0.03125 - 0.53125) * LN10, places=5)
        self.assertEqual(ranker.name, 'char-ngram')

    def test_the_variable_takes_a_file_of_our_format_by_its_first_bytes(self):
        path = self.build()
        with mock.patch.dict(os.environ, {hc.LM_ENV: path}):
            ranker = hc.default_ranker(hc.Lexicon())
        self.addCleanup(ranker.model.close)
        self.assertIsInstance(ranker, hc.NgramRanker)
        with mock.patch.dict(os.environ, {hc.LM_ENV: self.arpa()}), \
                mock.patch.object(hc, 'KenLMRanker') as kenlm:
            self.assertIs(hc.default_ranker(hc.Lexicon()), kenlm.return_value)


if __name__ == '__main__':
    unittest.main()
