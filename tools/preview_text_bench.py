# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Measure the post-processing of the live preview (#238, src/whisperwriter/preview_text.py).

    python tools/preview_text_bench.py stability   # synthetic takes: does settled text ever change?
    python tools/preview_text_bench.py replay      # tests/fixtures/preview_emits in the real box
    python tools/preview_text_bench.py cost        # time per update against the take's length

Three ways to show an engine's (committed, provisional) are compared:
- raw:   as the engine gives them (before #238);
- naive: the pipeline over the committed text, and over both; what is left is the provisional part;
- new:   PreviewText.

The synthetic takes cut public sentences (the evaluation set's reading script, the fixtures'
sentences, and sentences with numerals, times and ranges) into steps of a few characters, in
Traditional and in Simplified characters, with a provisional part that is right, wrong or empty.
"""
import argparse
import glob
import os
import random
import statistics
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import postprocess, transcription  # noqa: E402
from whisperwriter.preview_text import PreviewText  # noqa: E402

OPTIONS = {
    'opencc_config': 's2twp', 'opencc_keep': ['控制台', '台中'], 'numerals_to_digits': True,
    'replacements': ['Darker=>Docker', '~cloud code=>Claude Code', '嗯=>', '在來一次=>再來一次'],
    'fullwidth_comma': True, 'exclamation_to_period': True, 'collapse_punctuation': True,
    'cjk_latin_spacing': True, 'remove_trailing_period': True, 'add_trailing_space': False,
    'remove_capitalization': False,
}
NUMBERS = (
    '早上十點十五分開會，下午三點到三點半休息，一共三天到五天。',
    '大概兩三秒，等三十秒之後再試，第六頁的第二點，百分之五十的人，百分之三點五。',
    '十二月五號禮拜五，九點到九點半，三週四週五週都可以，密碼是六三七。',
    '一百二十頁的文件，嗯，要兩個小時，十幾萬筆，三萬五千元，這一段一下子就好了。',
    '用 cloud code 跑 Darker, 然後看說明了什麼，嗯！在來一次。頭髮長了去理髮，發現後面的程式。',
)


def pasted(raw):
    with postprocess.for_preview():
        text = postprocess.content_steps(raw, OPTIONS)
    return transcription.typing_steps(text, OPTIONS)


def raw_shown():
    return lambda committed, provisional: (committed, provisional)


def naive_shown():
    def show(committed, provisional):
        whole, settled = pasted(committed + provisional), pasted(committed)
        common = len(os.path.commonprefix((whole, settled)))
        return whole[:common], whole[common:]
    return show


def new_shown():
    return PreviewText(lambda: OPTIONS).update


WAYS = {'raw': raw_shown, 'naive': naive_shown, 'new': new_shown}


def sentences():
    import json
    found = []
    script = os.path.join(REPO, 'src', 'whisperwriter', 'evalset', 'read_script.txt')
    with open(script, encoding='utf-8') as f:
        found += [line.strip() for line in f if line.strip() and not line.startswith('#')]
    for path in glob.glob(os.path.join(REPO, 'tests', 'fixtures', 'preview_emits', '*.json')):
        with open(path, encoding='utf-8') as f:
            found += json.load(f)['source']['sentences']
    return sorted(set(found)) + list(NUMBERS) * 10


def takes(count, seed):
    """(raw text, [(committed, provisional), ...]) of synthetic takes; the last step commits it all."""
    chance, pool = random.Random(seed), sentences()
    simplified = postprocess._opencc_converter('t2s')
    for number in range(count):
        text = ''.join(chance.choice(pool).rstrip('。') + chance.choice('，。,') for _ in range(8))
        if number % 2:
            text = simplified.convert(text)
        steps, at = [], 0
        while at < len(text):
            at = min(len(text), at + chance.randint(1, 9))
            ahead = text[at:at + chance.randint(0, 8)]
            if ahead and chance.random() < 0.3:         # a guess that turns out wrong
                ahead = ahead[:-1] + chance.choice('的了發三，五')
            steps.append((text[:at], ahead))
        yield text, steps


def stability(count, seed):
    print(f'{count} takes, seed {seed}')
    for name, way in WAYS.items():
        updates = changed = lost = settled_chars = differs = differs_end = grey = 0
        for text, steps in takes(count, seed):
            show, before, shown = way(), '', ('', '')
            for committed, provisional in steps:
                updates += 1
                shown = show(committed, provisional) or shown
                if not shown[0].startswith(before):
                    changed += 1
                    lost += len(before) - len(os.path.commonprefix((before, shown[0])))
                before = shown[0]
                differs += ''.join(shown) != pasted(committed + provisional)
                grey += len(''.join(shown)) - len(shown[0])
            settled_chars += len(shown[0])
            differs_end += ''.join(shown) != pasted(text)
        print(f'{name:6} updates {updates}, settled text changed in {changed} ({lost} characters), '
              f'preview differs from the pasted text of the same raw text in {differs}, '
              f'at the end of a take in {differs_end}, grey characters per update {grey / updates:.1f}')


def processed_timeline(timeline, way, simplified):
    """The timeline as the box gets it: previews through `way`, the final texts post-processed."""
    script = postprocess._opencc_converter('t2s').convert if simplified else str
    show, events = way(), []
    for event in timeline['events']:
        event = dict(event)
        if event['kind'] == 'preview':
            shown = show(script(event['final']), script(event['provisional']))
            if shown is None:
                continue
            event['final'], event['provisional'] = shown
        elif 'text' in event:
            event['text'] = pasted(script(event['text']))
        events.append(event)
    return dict(timeline, events=events)


def replay():
    import preview_replay
    for path in sorted(glob.glob(os.path.join(REPO, 'tests', 'fixtures', 'preview_emits', '*.json'))):
        for simplified in (False, True):
            for name, way in WAYS.items():
                timeline = processed_timeline(preview_replay.load(path), way, simplified)
                played = preview_replay.Replay(timeline)
                played.run()
                print(f'{os.path.basename(path):28} {"Hans" if simplified else "Hant"} {name:6}',
                      played.metrics())
                played.close()


def cost():
    pool = ''.join(line + '，' for line in sentences())
    for name in ('naive', 'new'):
        for length in (100, 400, 1600, 6400):
            text = (pool * (1 + length // len(pool)))[:length + 20]
            show, times = WAYS[name](), []
            for at in range(9, length, 9):
                started = time.perf_counter()
                show(text[:at], text[at:at + 8])
                times.append((time.perf_counter() - started) * 1000)
            times = times[1:]       # the first one loads the dictionaries
            late = times[-10:]
            print(f'{name:6} take of {length:5} characters: median {statistics.median(times):6.2f} ms, '
                  f'last ten {statistics.median(late):6.2f} ms, slowest {max(times):6.2f} ms')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('what', choices=('stability', 'replay', 'cost'))
    parser.add_argument('--takes', type=int, default=400)
    parser.add_argument('--seed', type=int, default=238)
    args = parser.parse_args()
    if args.what == 'stability':
        stability(args.takes, args.seed)
    else:
        {'replay': replay, 'cost': cost}[args.what]()


if __name__ == '__main__':
    main()
