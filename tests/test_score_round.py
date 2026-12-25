# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/score_round.py and to_ggml.sh (#288, #293): one scorer for a round, and the way to a ggml file.

Run:  python -m unittest tests.test_score_round
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, 'tools', 'gpu-train')
sys.path.insert(0, TOOLS)

import score_round  # noqa: E402
from whisperwriter.evalset import mixed_errors as me  # noqa: E402

LONG = '今天天氣很好我們一起去公園散步然後回家吃晚飯'


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = folder.name

    def put(self, name, rows):
        with open(os.path.join(self.at, name), 'w', encoding='utf-8') as f:
            f.write(rows if isinstance(rows, str) else ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))

    def job(self, refs, texts, measures, **more):
        """`texts` = {file name of a model: [text or row of each clip]}; clips are numbered."""
        self.put('refs.jsonl', [{'id': i, **r} for i, r in enumerate(refs)])
        for name, rows in texts.items():
            self.put(name + '.jsonl', [{'id': i, **(r if isinstance(r, dict) else {'text': r})} for i, r in enumerate(rows)])
        return {'round': 'x', 'run': 'new', 'base': 'old', 'models': ['new', 'old'], 'texts': '{model}-{file}.jsonl',
                'sets': {'s': {'refs': 'refs.jsonl', 'id': ['id'], 'file': 'a'}},
                'measures': [{'key': m['kind'], 'set': 's', **m} for m in measures], **more}

    def numbers(self, job):
        results, differences = score_round.score(job, self.at)
        return {r['key']: r for r in results + differences}

    def one(self, kind, refs, new, old=None, **more):
        old = new if old is None else old
        return self.numbers(self.job(refs, {'new-a': new, 'old-a': old}, [{'kind': kind, **more}]))


class Counting(Folder):
    def test_error_rate_and_its_ranges_are_those_of_the_shared_scorer(self):
        refs = ['我用 GitHub 寫程式', '今天天氣很好', '他說好', '明天去台北', '這是一個測試']
        new, old = ['我用 github 寫程式', '今天天氣很號', '他說', '明天去台北', '這是測試'], ['我用寫程式', '今天天氣很好', '她說好', '明天去台', '這是一個測試']
        n = self.one('mer', [{'text': t} for t in refs], new, old)
        runs = [me.score_many(zip(refs, t), convert=me.to_traditional)['per_clip'] for t in (new, old)]
        for model, run in zip(('new', 'old'), runs):
            self.assertEqual(n[f'mer/{model}']['range'], [round(x, 2) for x in me.rate_interval(run)])
        pair = me.paired_bootstrap(*runs)
        self.assertEqual((n['mer/new']['value'], n['mer/old']['value']), (round(pair['rate'], 2), round(pair['base_rate'], 2)))
        self.assertEqual((n['mer/against-old']['value'], n['mer/against-old']['range']), (round(pair['diff'], 2), [round(pair['lo'], 2), round(pair['hi'], 2)]))

    def test_a_group_with_nothing_to_count_gives_no_figure(self):
        self.put('cased.tsv', 'github\tGitHub\tproper\tsure\nmodel\tmodel\tcommon\tsure\n')
        refs, texts = [{'text': '我用 github'}, {'text': '今天很好'}], {'new-a': ['我用', '今天很好'], 'old-a': ['我用 GitHub', '今天很好']}
        job = self.job(refs, texts, [{'kind': 'capitals'}, {'kind': 'mer'}], capitals=['cased.tsv'])
        n = self.numbers(job)
        self.assertEqual((n['capitals/old']['value'], n['capitals/old']['counts']), (100.0, [[1, 1]]))
        for key in ('capitals/new', 'capitals/against-old'):
            self.assertIsNone(n[key]['value'])
            self.assertTrue(n[key]['nothing_to_count'])
            self.assertNotIn('range', n[key])
        self.assertEqual(n['capitals/new']['counts'], [[0, 0]])
        self.assertIsNotNone(n['mer/new']['value'])
        # a figure made of it is not made
        with self.assertRaisesRegex(score_round.Wrong, 'nothing to divide by'):
            self.numbers({**job, 'combined': [{'key': 'mean', 'kind': 'mean', 'of': ['mer', 'capitals']}]})
        with open(os.path.join(self.at, 'job.json'), 'w', encoding='utf-8') as f:
            json.dump(job, f)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(score_round.main([os.path.join(self.at, 'job.json'), '--out', os.path.join(self.at, 'out.json')]), 0)
        self.assertIn('nothing to count', said.getvalue())

    def test_numbers_in_one_form_stand_beside_the_plain_rate(self):
        refs, measure = [{'text': '他買了兩百個蘋果'}, {'text': '今天天氣很好'}], [{'kind': 'mer'}, {'kind': 'twice'}]
        texts = {'new-a': ['他買了兩百個蘋果', '今天天氣很號'], 'old-a': ['他買了200個蘋果', '今天天氣很好']}
        plain = self.numbers(self.job(refs, texts, measure))
        both = self.numbers(self.job(refs, texts, measure, numbers_in_one_form=True))
        self.assertEqual({k: both[k] for k in plain}, plain)
        self.assertEqual(set(both) - set(plain), {'mer/numbers/new', 'mer/numbers/old', 'mer/numbers/against-old'})
        self.assertEqual([both[k]['counts'] for k in ('mer/old', 'mer/numbers/old', 'mer/numbers/new')], [[[2, 14]], [[0, 14]], [[1, 14]]])
        self.assertEqual([both[k]['judge'] for k in ('mer/old', 'mer/numbers/old')], ['mer-s2twp@2', 'mer-s2twp-numbers@1'])

    def test_a_text_that_stops_early_and_one_that_is_there_twice(self):
        refs = [{'text': LONG}] * 4
        texts = [LONG, LONG[:-8], LONG[:-7], LONG[:12] + LONG]
        self.assertEqual(self.one('ends_early', refs, texts)['ends_early/new']['value'], 1)
        self.assertEqual(self.one('twice', refs, texts)['twice/new']['value'], 1)
        said_twice = LONG[:12] + LONG
        self.assertEqual(self.one('twice', [{'text': said_twice}], [said_twice])['twice/new']['value'], 0)

    def test_words_on_silence(self):
        n = self.one('with_words', [{}] * 4, ['', '。', '好', 'ok'], ['', '', '', ''])
        self.assertEqual((n['with_words/new']['value'], n['with_words/against-old']['value']), (2, 2))

    def test_a_name_that_is_found_and_a_listed_word_that_nobody_said(self):
        refs = [{'text': '我找林小華', 'name': '林小華', 'listed': ['林小華', '陳大文']}] * 2
        self.assertEqual(self.one('found', refs, ['我找林小華', '我找林曉華'])['found/new']['counts'], [[1, 2]])
        n = self.one('unsaid', refs, ['我找林小華', '我找陳大文'], other=1)
        self.assertEqual((n['unsaid/new']['counts'], n['unsaid/new']['value']), ([[1, 2]], 50.0))

    def test_a_gain_is_compared_with_a_gain(self):
        refs = [{'text': '林小華', 'name': '林小華'}] * 4
        good, bad = '林小華', '林曉華'
        job = self.job(refs, {'new-a': [good] * 3 + [bad], 'new-b': [good] + [bad] * 3, 'old-a': [good] * 2 + [bad] * 2, 'old-b': [good] + [bad] * 3},
                       [{'kind': 'found', 'minus': {'file': 'b'}}])
        n = self.numbers(job)
        self.assertEqual([n[k]['value'] for k in ('found/new', 'found/old', 'found/against-old')], [50.0, 25.0, 25.0])

    def test_segments_and_the_pauses_they_end_in(self):
        clips = [{'start': 0, 'onset': 0, 'end': 2.0}, {'start': 3.5, 'onset': 3.6, 'end': 5}, {'start': 5.1, 'onset': 5.1, 'end': 6}]
        refs = [{'clips': clips}] * 2
        rows = [{'text': '', 'segments': [[0, 2.0, ''], [3.5, 6, '']]}, {'text': '', 'segments': [[0, 6.0, '']]}]
        self.assertEqual(self.one('pauses', refs, rows)['pauses/new']['counts'], [[1, 2]])        # the pause of 0.1 s does not count
        self.assertEqual(self.one('segments', refs, rows)['segments/new']['value'], 1.5)

    def test_marks(self):
        rows = [{'text': '好', 'raw': '好，'}]
        self.assertEqual(self.one('marks', [{}], rows, output_field='raw')['marks/new']['counts'], [[1, 1]])
        self.assertEqual(self.one('marks', [{}], ['好，ab 1。'])['marks/new']['counts'], [[2, 4]])

    def test_capitals_by_the_table(self):
        self.put('t.tsv', 'gan\tGAN\tname\tsure\nmodel\tmodel\tcommon\tsure\nbert\tBERT\tname\tunsure\nx\tx\tvariable\tsure\n')
        refs = [{'text': '用 gan 和 gan 的 model 跟 bert'}]
        job = self.job(refs, {'new-a': ['用 GAN 和 gan 的 Model 跟 bert'], 'old-a': ['用 gan 的 model']}, [{'kind': 'capitals'}, {'kind': 'small'}], capitals=['t.tsv'])
        n = self.numbers(job)
        self.assertEqual([n[k]['counts'] for k in ('capitals/new', 'capitals/old', 'small/new', 'small/old')], [[[1, 2]], [[0, 1]], [[0, 1]], [[1, 1]]])

    def test_equal_forms_count_on_both_sides_and_beside_the_plain_number(self):
        self.put('forms.txt', '# two ways\ncycle gan = CycleGAN\n')
        job = self.job([{'text': '用 cycle gan 做'}, {'text': '用 CycleGAN 做'}], {'new-a': ['用 CycleGAN 做', '用 cycle  GAN 做'], 'old-a': ['用 cycle gan 做', '用 CycleGAN 做']},
                       [{'kind': 'mer'}], equal_forms='forms.txt')
        n = self.numbers(job)
        self.assertGreater(n['mer/new']['value'], 0)
        self.assertEqual(n['mer/equal-forms/new']['value'], 0)
        self.assertNotIn('mer/equal-forms/new', self.one('mer', [{'text': '好'}], ['好']))

    def test_two_spellings_of_a_chinese_word_are_one_word(self):
        self.put('forms.txt', '計劃 = 計畫\n週 = 周\n')
        job = self.job([{'text': '下 週 的 計 畫'}, {'text': '筆劃'}], {'new-a': ['下周的计划', '筆畫'], 'old-a': ['下周的計劃', '筆劃']}, [{'kind': 'mer'}], equal_forms='forms.txt')
        n = self.numbers(job)
        self.assertEqual([n[k]['counts'] for k in ('mer/old', 'mer/equal-forms/old')], [[[1, 7]], [[0, 7]]])
        self.assertEqual(n['mer/equal-forms/new']['counts'], [[1, 7]])           # one character of a word is no spelling by itself
        self.put('second.txt', '畫 = 劃\n')
        both = self.numbers({**job, 'equal_forms': {'equal-forms': 'forms.txt', 'two': 'second.txt'}})
        self.assertEqual([both[f'mer{t}/new']['counts'][0][0] for t in ('', '/equal-forms', '/two')], [n['mer/new']['counts'][0][0], 1, 0])
        for lines, why in (('計劃 = 計畫\n計畫 = 計划', 'changed by another line'), ('週末 = 周末\n週 = 周', 'never found')):
            self.put('forms.txt', lines)
            with self.assertRaisesRegex(score_round.Wrong, why):
                self.numbers(job)

    def test_clips_of_one_group_are_drawn_together(self):
        refs = [{'text': '林', 'name': '林', 'who': i // 5} for i in range(20)]
        texts = ['林' if i < 10 else '王' for i in range(20)]
        alone, grouped = (self.one('found', refs, texts, **g)['found/new']['range'] for g in ({}, {'group': 'who'}))
        self.assertGreater(grouped[1] - grouped[0], alone[1] - alone[0])

    def test_latin_letters_where_the_reference_has_none(self):
        refs = [{'text': '拿完球'}, {'text': '用 git'}, {'text': '拿完球'}]
        self.assertEqual(self.one('latin', refs, ['Na Wan Chiao', '用 git', '拿完球'])['latin/new']['value'], 1)

    def test_clips_that_are_left_out(self):
        refs = [{'text': '好', 'seen': seen} for seen in (True, False, False)]
        self.assertEqual(self.one('mer', refs, ['壞', '好', '好'], without='seen')['mer/new']['counts'], [[0, 2]])
        with self.assertRaisesRegex(score_round.Wrong, 'does not say'):
            self.one('mer', [{'text': '好', 'seen': True}, {'text': '好'}], ['好', '好'], without='seen')

    def test_only_the_clips_of_one_sort(self):
        refs = [{'text': '好', 'sort': s} for s in 'aba']
        self.assertEqual(self.one('mer', refs, ['好', '壞', '壞'], only={'sort': 'a'})['mer/new']['counts'], [[1, 2]])
        with self.assertRaisesRegex(score_round.Wrong, 'no reference row'):
            self.one('mer', refs, ['好', '壞', '壞'], only={'sort': 'c'})

    def test_a_second_model_to_compare_with(self):
        job = self.job([{'text': '好'}] * 2, {'new-a': ['好', '好'], 'old-a': ['壞', '好'], 'older-a': ['壞', '壞']}, [{'kind': 'mer'}],
                       models=['new', 'old', 'older'], also_against=['older'], combined=[{'key': 'm', 'kind': 'mean', 'of': ['mer']}])
        n = self.numbers(job)
        self.assertEqual([n[k]['value'] for k in ('mer/against-old', 'mer/against-older', 'm/against-older')], [-50.0, -100.0, -100.0])

    def test_the_answers_with_a_word_that_nobody_said(self):
        refs = [{'text': '我找他', 'listed': ['陳大文']}] * 2
        job = self.job(refs, {'new-a': ['我找陳大文', '我找他'], 'old-a': ['陳大文', '陳大文']}, [{'kind': 'unsaid'}])
        answers = []
        score_round.score(job, self.at, None, answers)
        self.assertEqual(answers, ['unsaid\tsaid: 我找他\twritten: 我找陳大文'])
        self.put('job.json', json.dumps(job))
        self.put('answers.tsv', 'old')
        path = os.path.join(self.at, 'answers.tsv')
        os.chmod(path, 0o644)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(score_round.main([os.path.join(self.at, 'job.json'), '--out', os.path.join(self.at, 'out.json'), '--answers', path]), 0)
        with open(path, encoding='utf-8') as f:
            self.assertEqual(f.read(), answers[0] + '\n')
        if os.name != 'nt':
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)         # texts of recordings: for the owner only

    def combined(self, combined, second='s'):
        refs = [{'text': '我們今天去公園'}] * 30
        half = ['我們今天去公園', '我們今天去花園'] * 15
        job = self.job(refs, {'new-a': half, 'old-a': ['我們今天去公園'] * 30, 'new-b': half[1:] + half[:1], 'old-b': ['我們今天去公園'] * 30},
                       [{'kind': 'mer', 'key': 'a'}, {'kind': 'mer', 'key': 'b', 'set': second, 'file': 'b'}, {'kind': 'with_words', 'key': 'w'}, {'kind': 'found', 'key': 'f'}], combined=combined)
        self.put('refs.jsonl', [{'id': i, 'name': '花園', **r} for i, r in enumerate(refs)])
        self.put('other.jsonl', [{'id': i, 'name': '花園', 'x': 1, **r} for i, r in enumerate(refs)])
        job['sets']['t'] = {'refs': 'other.jsonl', 'id': ['id'], 'file': 'a', 'group': 'id'}
        return job

    def test_the_mean_of_differences_over_the_same_clips(self):
        n = self.numbers(self.combined([{'key': 'm', 'kind': 'mean', 'of': ['a', 'b']}]))
        self.assertEqual(n['m/against-old']['value'], n['a/against-old']['value'])
        self.assertEqual(n['m/against-old']['range'], [n['m/against-old']['value']] * 2)        # b is wrong just where a is right
        self.assertLess(n['a/against-old']['range'][0], n['a/against-old']['value'])

    def test_a_count_over_several_measures(self):
        n = self.numbers(self.combined([{'key': 'c', 'kind': 'count', 'of': ['w', 'f']}]))
        self.assertEqual([n[k]['value'] for k in ('c/new', 'c/old', 'c/against-old')], [45, 30, 15])

    def test_a_combination_of_what_is_not_there(self):
        for c, words in (({'key': 'c', 'kind': 'mean', 'of': ['a', 'z']}, 'not measured'), ({'key': 'a', 'kind': 'mean', 'of': ['a']}, 'there already'),
                         ({'key': 'c', 'kind': 'sum', 'of': ['a']}, 'unknown kind')):
            with self.assertRaisesRegex(score_round.Wrong, words):
                self.numbers(self.combined([c]))

    def test_only_the_longer_clips(self):
        refs = [{'text': '好', 'seconds': s} for s in (3, 20, 31)]
        self.assertEqual(self.one('mer', refs, ['壞', '好', '好'], at_least=['seconds', 20])['mer/new']['counts'], [[0, 2]])

    def test_the_last_step_of_the_live_decoder_counts(self):
        self.put('a.jsonl', [{'clip': 'c', 'k': k, 'final': f, 'prov': p, 'ref': '今天很好'} for k, f, p in ((1, '今天', '很好'), (0, '金', '天'))])
        job = {'round': 'x', 'run': 'a', 'base': 'a', 'models': ['a'], 'texts': '{model}.jsonl', 'sets': {'s': {'refs': 'a.jsonl', 'id': ['clip'], 'field': 'ref', 'file': ''}},
               'measures': [{'key': 'm', 'kind': 'mer', 'set': 's'}]}
        self.assertEqual(self.numbers(job)['m/a']['value'], 0)


class Refusing(Folder):
    def test_what_does_not_fit_is_refused_without_naming_a_clip(self):
        secret = 'recording-of-somebody'
        good = [{'clip': secret, 'text': '好'}]
        base = {'round': 'x', 'run': 'new', 'base': 'old', 'models': ['new', 'old'], 'texts': '{model}.jsonl',
                'sets': {'s': {'refs': 'refs.jsonl', 'id': ['clip'], 'file': ''}}, 'measures': [{'key': 'm', 'kind': 'mer', 'set': 's'}]}
        self.put('refs.jsonl', good)
        self.put('old.jsonl', good)
        for new, change, words in (([], {}, 'no rows'), (good * 2, {}, 'there twice'), ([{'clip': 'other', 'text': '好'}], {}, '1 of 1 clips have no text'),
                                   (good, {'models': ['new']}, '`models` must hold'), (good, {'measures': base['measures'] * 2}, 'two measures have the key'),
                                   (good, {'measures': [{'key': 'm', 'kind': 'mood', 'set': 's'}]}, 'unknown kind')):
            with self.subTest(words=words):
                self.put('new.jsonl', new)
                self.put('job.json', json.dumps({**base, **change}))
                said = io.StringIO()
                with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
                    code = score_round.main([os.path.join(self.at, 'job.json'), '--out', os.path.join(self.at, 'out.json')])
                self.assertEqual(code, 1)
                self.assertIn(words, said.getvalue())
                self.assertNotIn(secret, said.getvalue())
                self.assertFalse(os.path.exists(os.path.join(self.at, 'out.json')))

    def test_the_file_holds_numbers_and_the_weights_but_no_text(self):
        self.put('job.json', json.dumps(self.job([{'text': '祕密的話'}], {'new-a': ['祕密的畫'], 'old-a': ['祕密的話']}, [{'kind': 'mer', 'prompt': 'none'}])))
        self.put('merge.json', json.dumps({'merged_sha256': 'm', 'base_model': 'x'}))
        command = [os.path.join(self.at, 'job.json'), '--out', os.path.join(self.at, 'out.json'), '--weights', os.path.join(self.at, 'merge.json')]
        old = {'model_sha256': 'o', 'server_sha256': 's', 'server_libs_sha256': {'libwhisper.so': '1'}}
        for new, code in ((None, 1), ({'model_sha256': 'x'}, 1), ({'model_sha256': 'm', 'server_libs_sha256': {'libwhisper.so': '2'}}, 1), ({'model_sha256': 'm'}, 0)):
            for name, meta in (('new', new and {**old, **new}), ('old', old)):           # whose texts are they, and from one engine?
                if meta:
                    self.put(f'{name}-a.jsonl.meta.json', json.dumps(meta))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(score_round.main(command), code, new)
        with open(os.path.join(self.at, 'out.json'), encoding='utf-8') as f:
            text = f.read()
        data = json.loads(text)
        self.assertEqual((data['weights'], data['stage'], data['results'][0]['prompt']), ({'merged_sha256': 'm'}, 'evaluate', 'none'))
        self.assertEqual(data['engines'], {'a': {'server_sha256': 's', 'server_libs_sha256': {'libwhisper.so': '1'}}})
        self.assertNotIn('祕', text)


@unittest.skipIf(os.name == 'nt', 'a script of the Linux training image')
class ToGgml(Folder):
    def setUp(self):
        super().setUp()
        self.tools, self.hf, self.out = (os.path.join(self.at, x) for x in ('tools', 'hf', 'out.bin'))
        os.mkdir(self.tools)
        os.mkdir(self.hf)
        self.put('hf/model.safetensors', 'weights')
        self.put('tools/mel_filters.npz', 'mel')
        self.put('tools/convert-h5-to-ggml.py', 'import sys\nfrom pathlib import Path\nhf, whisper, out = map(Path, sys.argv[1:])\n'
                 'mel = (whisper / "whisper/assets/mel_filters.npz").read_text()\n(out / "ggml-model.bin").write_text(f"fp16 {mel} " + (hf / "model.safetensors").read_text())\n')
        self.put('tools/whisper-quantize', '#!/bin/sh\n[ -z "$BROKEN" ] || exit 5\n{ printf "%s " "$3"; cat "$1"; } > "$2"\n')
        os.chmod(os.path.join(self.tools, 'whisper-quantize'), 0o755)
        self.sums = self.checksums()

    def checksums(self):          # no line end after the last one: an older sha256sum --strict refuses the empty line that <<< makes of it
        return '\n'.join(f'{score_round.sha256(os.path.join(self.tools, n))}  {n}' for n in sorted(os.listdir(self.tools)))

    def run_it(self, *more, **env):
        return subprocess.run(['bash', os.path.join(TOOLS, 'to_ggml.sh'), self.hf, self.out, *more], capture_output=True, text=True,
                              env={**os.environ, 'GGML_TOOLS': self.tools, 'GGML_TOOLS_SUMS': self.sums, **env})

    def read(self):
        with open(self.out) as f:
            return f.read()

    def test_it_converts_and_quantises(self):
        done = self.run_it()
        self.assertEqual((done.returncode, self.read()), (0, 'q8_0 fp16 mel weights'), done.stderr)
        os.unlink(self.out)
        self.run_it('f16')
        self.assertEqual(self.read(), 'fp16 mel weights')
        self.assertEqual(sorted(os.listdir(self.at)), ['hf', 'out.bin', 'tools'])

    def test_a_failure_leaves_nothing_and_an_old_file_stays(self):
        self.assertNotEqual(self.run_it(BROKEN='1').returncode, 0)
        self.assertEqual(sorted(os.listdir(self.at)), ['hf', 'tools'])
        self.put('out.bin', 'old')
        self.assertEqual(self.run_it().returncode, 3)
        self.assertEqual(self.read(), 'old')

    def test_several_files_come_from_one_conversion_or_none_at_all(self):
        with open(os.path.join(self.tools, 'convert-h5-to-ggml.py')) as f:
            self.put('tools/convert-h5-to-ggml.py', f.read() + 'open(Path(sys.argv[0]).parent.parent / "times", "a").write("x")\n')
        self.sums = self.checksums()
        q8, q6 = (os.path.join(self.at, x) for x in ('q8.bin', 'q6.bin'))
        for more, code in (((q8,), 2), ((q8, 'q9'), 2), ((self.out, 'q8_0'), 2)):
            self.assertEqual(self.run_it('f16', *more).returncode, code, more)
        self.assertNotEqual(self.run_it('f16', q8, 'q8_0', BROKEN='1').returncode, 0)
        self.assertEqual(sorted(os.listdir(self.at)), ['hf', 'times', 'tools'])
        os.unlink(os.path.join(self.at, 'times'))
        done = self.run_it('f16', q8, 'q8_0', q6, 'q6_k')
        self.assertEqual(done.returncode, 0, done.stderr)
        said = []
        for path in (self.out, q8, q6, os.path.join(self.at, 'times')):
            with open(path) as f:
                said.append(f.read())
        self.assertEqual(said, ['fp16 mel weights', 'q8_0 fp16 mel weights', 'q6_k fp16 mel weights', 'x'])
        os.unlink(self.out)
        self.assertEqual(self.run_it('f16', q8, 'q8_0').returncode, 3)
        self.assertFalse(os.path.exists(self.out))

    def test_other_programs_are_refused(self):
        done = self.run_it(GGML_TOOLS_SUMS='')
        self.assertEqual(done.returncode, 3)
        self.assertIn('not the programs used so far', done.stderr)
        self.assertFalse(os.path.exists(self.out))


if __name__ == '__main__':
    unittest.main()
