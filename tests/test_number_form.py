# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/number_form.py (#293): the error rate with numbers in one form.

Run:  python -m unittest tests.test_number_form
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'gpu-train'))

import number_form as nf  # noqa: E402


def likeliest(text):
    return ''.join(p if isinstance(p, str) else p[0] for p in nf.split(text))


class Readings(unittest.TestCase):
    def test_the_likeliest_reading(self):
        for text, read in {
                '2018年': '二零一八年', '15%': '百分之十五', '3.5倍': '三點五倍', '第3頁': '第三頁', '2個': '兩個', '12月25號': '十二月二十五號',
                '10:30': '十點三十分', '1,200元': '一千二百元', '105': '一百零五', '20,005': '二萬零五', '0.5': '零點五', '10010': '一零零一零',
                '4萬多家': '四萬多家', '１０歲': '十歲', '1/3': '三分之一', '110': '一百一十', '30000': '三萬'}.items():
            with self.subTest(text=text):
                self.assertEqual(likeliest(text), read)

    def test_what_stays_as_it_is(self):
        for text in ('GPT-3', '5G', 'layer 3', '3-gram', '一個萬一三重星期一', '三心二意', 'A一個', '這三D', '三model'):
            with self.subTest(text=text):
                self.assertEqual(likeliest(text), text)
        self.assertEqual(likeliest('ResNet50有50層'), 'ResNet50有五十層')
        self.assertEqual([likeliest(t) for t in ('三D列印', 'A一死亡事故', '五G')], ['3D列印', 'A1死亡事故', '5G'])

    def test_other_right_readings(self):
        for text, read in (('2018', '兩千零一十八'), ('2018', '二零一八'), ('200', '兩百'), ('120', '一百二'), ('2500', '兩千五'), ('35000', '三萬五'), ('10:30', '十點半'), ('911', '九一一'),
                           ('110', '一百一'), ('110', '么么零'), ('50%', '五十趴'), ('10/31', '十月三十一日')):
            with self.subTest(text=text, read=read):
                self.assertIn(read, nf.split(text)[1])


class Count(unittest.TestCase):
    def test_two_ways_to_write_one_number_are_no_error(self):
        for ref, said in (('他買了兩百個蘋果', '他買了200個蘋果'), ('民國2018年的事', '民國二零一八年的事'), ('我們十點半見', '我們10:30見'), ('总共３个人來', '總共三個人來'),
                          ('漲了百分之十五', '漲了15%'), ('他買了2000元的書', '他買了2,000元的書')):
            with self.subTest(ref=ref):
                self.assertEqual(nf.count(ref, said)[0], 0)
                self.assertEqual(nf.count(said, ref)[0], 0)

    def test_a_wrong_number_stays_wrong(self):
        self.assertEqual(nf.count('他買了三百個蘋果', '他買了200個蘋果'), (1, 8))
        self.assertEqual(nf.count('他買了300個蘋果', '他買了200個蘋果'), (1, 8))
        self.assertGreater(nf.count('GPT-3 很好', 'GPT-4 很好')[0], 0)

    def test_the_length_is_that_of_the_reference_whatever_is_said(self):
        self.assertEqual({nf.count('2018年很好', said)[1] for said in ('2018年很好', '兩千零一十八年很好', '', '很好')}, {7})

    def test_without_digits_it_is_the_plain_error_rate(self):
        for ref, said in (('今天天氣很好', '今天天气真好'), ('用 Docker 部署', '用 docker 布署'), ('有', '')):
            a, b = (nf.me.mer_tokens(t, nf.me.to_traditional) for t in (ref, said))
            self.assertEqual(nf.count(ref, said), (sum(op != nf.me.MATCH for op, *_ in nf.me.align(a, b)), len(a)))


if __name__ == '__main__':
    unittest.main()
