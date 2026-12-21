#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#223: blind comparison of teacher models on the same 200 prompts.

  teacher_pilot.py prompts OUT.jsonl [--seed 2231]
  teacher_pilot.py counts --team NAME=RAW.jsonl ... [--opencc-dict DIR] [--moe-text PATH]
                          [--n 8] [--json OUT.json]
  teacher_pilot.py rating --team NAME=RAW.jsonl ... --page PAGE.html --key KEY.json
                          [--opencc-dict DIR] [--groups-per-stratum 25] [--repeats 5] [--seed 2232]
  teacher_pilot.py score ANSWERS.json KEY.json --baseline NAME

`prompts` writes 200 one-sentence requests: each of the 50 target words of teacher_sentences.py
four times, once per cell of (situation stratum x length). The stratum `prone` holds the seven
situations where pilot 1's sentences hit the Mainland term list most often (0.84-2.53 % of their
lines, against 0.00-0.32 % for the other seven). The prompt names the word and its reading only.
Every team is sent the same file through `teacher_sentences.py run`.

`counts` measures every response of every team, each check on its own (not cascaded, so one
failure does not hide another): Simplified glyphs, Mainland terms, format (exactly one line that
passes teacher_sentences.format_check), the N-character dictionary overlap, the target word
(absent / talked about as a word / partner present), definition tone, near duplicates within the
team, and the character 4-gram diversity; plus sentences per hour from the run's timestamps.

`rating` builds the blind page: from the prompts where every team's response passes the script,
format and target checks, --groups-per-stratum groups per stratum, each the four (or N) responses
in a random order labelled A, B, C ...; --repeats of them are shown a second time in another order.
The page is one self-contained HTML file (no network) that keeps answers in localStorage and
downloads them as JSON. The team behind each label is written only to KEY.json.

`score` reads the downloaded answers and the key and prints per-team means over the original
groups, the paired difference to --baseline, and the rater's agreement with themself on repeats.

Sentences, pages and keys are private: write them outside the repository.
"""
import argparse
import collections
import hashlib
import html
import json
import os
import random
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import teacher_sentences as ts  # noqa: E402

# Pilot 1 (10,000 lines, 2026-12-21): Mainland-term rejections per situation. The seven at or
# above 0.84 % form the `prone` stratum; the other seven are at or below 0.32 %.
PRONE_SITUATIONS = [
    '向主管報告工作進度',  # 17 / 672
    '開會時口述會議重點',  # 16 / 808
    '和同事討論程式、部署或測試，句子裡夾著英文技術名詞',  # 7 / 616
    '在通勤路上口述一則行程安排',  # 6 / 632
    '跟客服或店家講電話',  # 7 / 800
    '在公司的群組聊天裡回覆同事',  # 6 / 704
    '口述一封簡短的電子郵件',  # 6 / 712
]
OTHER_SITUATIONS = [s for s in ts.SITUATIONS if s not in PRONE_SITUATIONS]
LENGTHS = [b for b in ts.LENGTHS if b[0] in ('短', '中')]

# Zhuyin of the 50 target words, from the Ministry of Education's revised Mandarin dictionary
# (dict_revised 2015_20260929) where the word is a headword. 早到, 栽花 and 藍布 are not
# headwords; their readings are those of their characters, none of which has a second reading.
# 散光 and 老子 have two readings each; the one meant by the confusion pair is used (the eye
# condition; the casual "father / I" read with a neutral 子, as in the pair with 腦子).
READINGS = {
    '詩人': 'ㄕ ㄖㄣˊ', '私人': 'ㄙ ㄖㄣˊ', '山腳': 'ㄕㄢ ㄐㄧㄠˇ', '三角': 'ㄙㄢ ㄐㄧㄠˇ',
    '散光': 'ㄙㄢˇ ㄍㄨㄤ', '閃光': 'ㄕㄢˇ ㄍㄨㄤ', '師長': 'ㄕ ㄓㄤˇ', '司長': 'ㄙ ㄓㄤˇ',
    '主力': 'ㄓㄨˇ ㄌㄧˋ', '阻力': 'ㄗㄨˇ ㄌㄧˋ', '支援': 'ㄓ ㄩㄢˊ', '資源': 'ㄗ ㄩㄢˊ',
    '早到': 'ㄗㄠˇ ㄉㄠˋ', '找到': 'ㄓㄠˇ ㄉㄠˋ', '栽花': 'ㄗㄞ ㄏㄨㄚ', '摘花': 'ㄓㄞ ㄏㄨㄚ',
    '成就': 'ㄔㄥˊ ㄐㄧㄡˋ', '陳舊': 'ㄔㄣˊ ㄐㄧㄡˋ', '一層': 'ㄧ ㄘㄥˊ', '一成': 'ㄧ ㄔㄥˊ',
    '推遲': 'ㄊㄨㄟ ㄔˊ', '推辭': 'ㄊㄨㄟ ㄘˊ', '魚刺': 'ㄩˊ ㄘˋ', '魚翅': 'ㄩˊ ㄔˋ',
    '初步': 'ㄔㄨ ㄅㄨˋ', '粗布': 'ㄘㄨ ㄅㄨˋ', '人生': 'ㄖㄣˊ ㄕㄥ', '人參': 'ㄖㄣˊ ㄕㄣ',
    '清蒸': 'ㄑㄧㄥ ㄓㄥ', '親征': 'ㄑㄧㄣ ㄓㄥ', '金銀': 'ㄐㄧㄣ ㄧㄣˊ', '經營': 'ㄐㄧㄥ ㄧㄥˊ',
    '開飯': 'ㄎㄞ ㄈㄢˋ', '開放': 'ㄎㄞ ㄈㄤˋ', '反問': 'ㄈㄢˇ ㄨㄣˋ', '訪問': 'ㄈㄤˇ ㄨㄣˋ',
    '航空': 'ㄏㄤˊ ㄎㄨㄥ', '防空': 'ㄈㄤˊ ㄎㄨㄥ', '開發': 'ㄎㄞ ㄈㄚ', '開花': 'ㄎㄞ ㄏㄨㄚ',
    '福利': 'ㄈㄨˊ ㄌㄧˋ', '狐狸': 'ㄏㄨˊ ˙ㄌㄧ', '入口': 'ㄖㄨˋ ㄎㄡˇ', '路口': 'ㄌㄨˋ ㄎㄡˇ',
    '旅客': 'ㄌㄩˇ ㄎㄜˋ', '女客': 'ㄋㄩˇ ㄎㄜˋ', '老子': 'ㄌㄠˇ ˙ㄗ', '腦子': 'ㄋㄠˇ ˙ㄗ',
    '南部': 'ㄋㄢˊ ㄅㄨˋ', '藍布': 'ㄌㄢˊ ㄅㄨˋ',
}

CELLS = [('prone', LENGTHS[0]), ('prone', LENGTHS[1]), ('other', LENGTHS[0]),
         ('other', LENGTHS[1])]


def stratum(situation):
    return 'prone' if situation in PRONE_SITUATIONS else 'other'


def make_prompts(seed):
    """Four one-sentence prompts per target word, one per CELLS entry, fixed by `seed`."""
    rng = random.Random(seed)
    out = []
    for target, partner in ts.targets():
        for i, (strat, (band, length)) in enumerate(CELLS):
            situation = rng.choice(PRONE_SITUATIONS if strat == 'prone' else OTHER_SITUATIONS)
            register = rng.choice(ts.REGISTERS)
            out.append({
                'id': f'{target}-c{i}', 'target': target, 'partner': partner,
                'reading': READINGS[target], 'stratum': strat,
                'situation': situation, 'register': register, 'length': band,
                'seed': rng.randrange(1, 2 ** 31), 'k': 1,
                'messages': [{'role': 'system', 'content': ts.SYSTEM},
                             {'role': 'user', 'content': ts.build_prompt(
                                 target, partner, situation, register, length, 1,
                                 reading=READINGS[target])}],
            })
    return out


# --- automatic checks ------------------------------------------------------------------------
DEFINITION_RE = re.compile(r'是指|所謂|指的是|意思是|又稱|的意思')
CHECKS = ['error', 'simplified', 'mainland', 'format', 'moe', 'target:absent',
          'target:mentioned-as-word', 'target:partner-present', 'definition-tone', 'near-dup']
# The checks that keep a response off the rating page (the issue's rule: the rater is not shown
# what the automatic checks already reject; those rates are reported here instead).
RATING_GATE = ['error', 'simplified', 'mainland', 'format', 'target:absent',
               'target:mentioned-as-word', 'target:partner-present']


def response_text(rec):
    """The response as one line (all its non-empty lines joined), for checks that read text."""
    return ' '.join(ts.split_lines(rec.get('content', '')))


def check_response(rec, simplified_only, moe=None):
    """The set of CHECKS (except near-dup) that `rec` fails."""
    fails = set()
    if rec.get('finish') not in ('stop',) or not rec.get('content', '').strip():
        fails.add('error')
    text = response_text(rec)
    if any(c in simplified_only for c in text):
        fails.add('simplified')
    if ts.mainland_terms(text):
        fails.add('mainland')
    lines = ts.split_lines(rec.get('content', ''))
    if len(lines) != 1 or ts.format_check(lines[0]):
        fails.add('format')
    if moe is not None and moe.overlaps(text):
        fails.add('moe')
    tr = ts.target_check(text, rec['target'], rec['partner'])
    if tr:
        fails.add(tr)
    if DEFINITION_RE.search(text):
        fails.add('definition-tone')
    return fails


def evaluate(records, simplified_only, moe=None, near=0.7):
    """{prompt id: set of failed checks} for one team, near-dup within the team included."""
    dd = ts.NearDedup(near)
    out = {}
    for rec in sorted(records, key=lambda r: r['id']):
        fails = check_response(rec, simplified_only, moe)
        text = response_text(rec)
        if text and dd.check(text):
            fails.add('near-dup')
        out[rec['id']] = fails
    return out


def team_stats(records, fails):
    texts = [response_text(r) for r in records]
    distinct, total = ts.char4_diversity(texts)
    ok = [r for r in records if not fails[r['id']] & set(RATING_GATE)]
    od, ot = ts.char4_diversity(response_text(r) for r in ok)
    span = (max(r['t_end'] for r in records) - min(r['t_start'] for r in records)) / 3600
    han = [len(ts.han_only(t)) for t in texts if t]
    toks = [r['tokens'] for r in records if r.get('tokens')]
    counts = collections.Counter(c for f in fails.values() for c in f)
    return {
        'responses': len(records),
        'fails': {c: counts[c] for c in CHECKS},
        'pass_gate': len(ok),
        'pass_all': sum(1 for f in fails.values() if not f),
        'diversity_all': round(distinct / total, 3) if total else None,
        'diversity_passing': round(od / ot, 3) if ot else None,
        'wall_h': round(span, 4),
        'responses_per_h': round(len(records) / span) if span else None,
        'han_chars_median': statistics.median(han) if han else None,
        'tokens_median': statistics.median(toks) if toks else None,
    }


def load_team_args(pairs):
    teams = collections.OrderedDict()
    for p in pairs:
        name, _, path = p.partition('=')
        if not name or not path:
            sys.exit(f'--team wants NAME=RAW.jsonl, got {p!r}')
        teams[name] = [json.loads(x) for x in open(path, encoding='utf-8') if x.strip()]
    return teams


def load_simplified(a):
    d = a.opencc_dict or ts.find_opencc_dict()
    if not d:
        sys.exit('no OpenCC text dictionary found: pass --opencc-dict')
    return ts.load_simplified_only(d)


def cmd_counts(a):
    simp = load_simplified(a)
    moe = None
    if a.moe_text:
        with open(a.moe_text, encoding='utf-8') as f:
            moe = ts.MoeIndex(f, a.n)
    teams = load_team_args(a.team)
    result = {}
    for name, recs in teams.items():
        fails = evaluate(recs, simp, moe)
        result[name] = team_stats(recs, fails)
        result[name]['moe_measured'] = moe is not None
    cols = ['responses', 'error', 'simplified', 'mainland', 'format', 'moe', 'target:absent',
            'target:mentioned-as-word', 'target:partner-present', 'definition-tone', 'near-dup',
            'pass_gate', 'pass_all', 'diversity_all', 'diversity_passing', 'responses_per_h',
            'han_chars_median', 'tokens_median']
    print('| check | ' + ' | '.join(result) + ' |')
    print('|---|' + '---|' * len(result))
    for c in cols:
        row = [result[n]['fails'][c] if c in CHECKS else result[n][c] for n in result]
        print(f'| {c} | ' + ' | '.join('' if v is None else str(v) for v in row) + ' |')
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=1)


# --- rating page -----------------------------------------------------------------------------
LABELS = 'ABCDEFGH'


def select_groups(teams_fails, prompts_by_id, per_stratum, repeats, seed):
    """Choose the groups and their label orders.

    teams_fails: {team: {prompt id: set of failed checks}}. A prompt is eligible when no team's
    response fails a RATING_GATE check. Returns (groups in display order, eligible counts), each
    group {'gid', 'prompt_id', 'stratum', 'order': [team per label], 'repeat_of': gid or None}.
    """
    rng = random.Random(seed)
    names = list(teams_fails)
    common = set.intersection(*(set(f) for f in teams_fails.values()))
    eligible = {'prone': [], 'other': []}
    for pid in sorted(common):
        if all(not teams_fails[n][pid] & set(RATING_GATE) for n in names):
            eligible[prompts_by_id[pid]['stratum']].append(pid)
    chosen = []
    for strat in ('prone', 'other'):
        pool = eligible[strat]
        chosen += [(pid, strat) for pid in rng.sample(pool, min(per_stratum, len(pool)))]
    originals = []
    for pid, strat in chosen:
        order = names[:]
        rng.shuffle(order)
        originals.append({'prompt_id': pid, 'stratum': strat, 'order': order, 'repeat_of': None})
    reps = []
    for g in rng.sample(originals, min(repeats, len(originals))):
        order = g['order'][:]
        while len(order) > 1 and order == g['order']:
            rng.shuffle(order)
        reps.append({'prompt_id': g['prompt_id'], 'stratum': g['stratum'], 'order': order,
                     'repeat_of': g})
    # Display order: shuffle until no repeat sits within 5 places of its original.
    seq = originals + reps
    for _ in range(1000):
        rng.shuffle(seq)
        pos = {id(g): i for i, g in enumerate(seq)}
        if all(abs(pos[id(r)] - pos[id(r['repeat_of'])]) > 5 for r in reps):
            break
    for i, g in enumerate(seq):
        g['gid'] = f'g{i + 1:02d}'
    for g in seq:
        if g['repeat_of'] is not None:
            g['repeat_of'] = g['repeat_of']['gid']
    return seq, {k: len(v) for k, v in eligible.items()}


def page_data(groups, teams_by_id, prompts_by_id):
    """What the page shows: no team names, no prompt ids, no repeat marks."""
    out = []
    for g in groups:
        p = prompts_by_id[g['prompt_id']]
        out.append({'gid': g['gid'], 'target': p['target'], 'reading': p.get('reading', ''),
                    'situation': p['situation'],
                    'sentences': [{'label': LABELS[i],
                                   'text': response_text(teams_by_id[team][g['prompt_id']])}
                                  for i, team in enumerate(g['order'])]})
    return out


def key_data(groups, seed, eligible):
    return {'seed': seed, 'eligible': eligible,
            'groups': {g['gid']: {'prompt_id': g['prompt_id'], 'stratum': g['stratum'],
                                  'repeat_of': g['repeat_of'],
                                  'labels': {LABELS[i]: t for i, t in enumerate(g['order'])}}
                       for g in groups}}


def render_page(data, title='#223 教師句子盲評'):
    blob = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    # Browsers share localStorage between file:// pages, so answers are keyed to this page's
    # content: another page (an earlier build, a demo) never fills in these groups.
    store = 'whisper-nib-223-teacher-pilot-' + hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]
    return (PAGE.replace('__TITLE__', html.escape(title)).replace('__STORE__', store)
            .replace('__DATA__', blob))


def cmd_rating(a):
    simp = load_simplified(a)
    teams = load_team_args(a.team)
    prompts_by_id = {}
    for name, recs in teams.items():
        for r in recs:
            p = prompts_by_id.setdefault(r['id'], dict(r))
            p.setdefault('stratum', stratum(r['situation']))
            p.setdefault('reading', READINGS.get(r['target'], ''))
    fails = {n: evaluate(recs, simp) for n, recs in teams.items()}
    by_id = {n: {r['id']: r for r in recs} for n, recs in teams.items()}
    groups, eligible = select_groups(fails, prompts_by_id, a.groups_per_stratum, a.repeats,
                                     a.seed)
    old = os.umask(0o077)
    try:
        with open(a.page, 'w', encoding='utf-8') as f:
            f.write(render_page(page_data(groups, by_id, prompts_by_id)))
        with open(a.key, 'w', encoding='utf-8') as f:
            json.dump(key_data(groups, a.seed, eligible), f, ensure_ascii=False, indent=1)
    finally:
        os.umask(old)
    n_rep = sum(1 for g in groups if g['repeat_of'])
    print(json.dumps({'eligible': eligible, 'groups': len(groups), 'repeats': n_rep}))


# --- scoring ---------------------------------------------------------------------------------
SCALES = ['nat', 'tw', 'tgt']


def score(answers, key, baseline):
    """Per-team means over original groups, paired differences to `baseline`, repeat agreement."""
    ratings = answers.get('ratings', {})
    per = collections.defaultdict(lambda: collections.defaultdict(dict))  # team -> scale -> pid
    for gid, g in key['groups'].items():
        if g['repeat_of']:
            continue
        for label, team in g['labels'].items():
            for s in SCALES:
                v = ratings.get(gid, {}).get(label, {}).get(s)
                if v:
                    per[team][s][g['prompt_id']] = v
    out = {'teams': {}, 'repeats': None}
    for team, scales in per.items():
        row = {}
        for s in SCALES:
            vals = list(scales[s].values())
            row[s] = round(statistics.mean(vals), 3) if vals else None
            row[s + '_n'] = len(vals)
            if team != baseline and baseline in per:
                common = sorted(set(scales[s]) & set(per[baseline][s]))
                diffs = [scales[s][p] - per[baseline][s][p] for p in common]
                row[s + '_diff'] = round(statistics.mean(diffs), 3) if diffs else None
        tot = [sum(scales[s][p] for s in SCALES) for p in scales['nat']
               if all(p in scales[s] for s in SCALES)]
        row['total'] = round(statistics.mean(tot), 3) if tot else None
        out['teams'][team] = row
    same = diff = 0
    absd = []
    for gid, g in key['groups'].items():
        if not g['repeat_of']:
            continue
        orig = key['groups'][g['repeat_of']]
        inv = {t: lab for lab, t in orig['labels'].items()}
        for label, team in g['labels'].items():
            for s in SCALES:
                a = ratings.get(gid, {}).get(label, {}).get(s)
                b = ratings.get(g['repeat_of'], {}).get(inv[team], {}).get(s)
                if a and b:
                    same += a == b
                    diff += a != b
                    absd.append(abs(a - b))
    if same + diff:
        out['repeats'] = {'pairs': same + diff, 'identical': same,
                          'mean_abs_diff': round(statistics.mean(absd), 3)}
    return out


def cmd_score(a):
    answers = json.load(open(a.answers, encoding='utf-8'))
    key = json.load(open(a.key, encoding='utf-8'))
    print(json.dumps(score(answers, key, a.baseline), ensure_ascii=False, indent=1))


# --- the page --------------------------------------------------------------------------------
PAGE = r'''<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root { --fg:#1d1d1f; --muted:#6b6b70; --line:#d8d8dc; --bg:#fafafa; --card:#fff; --cur:#1a5fb4;
        --sel:#1a5fb4; --selfg:#fff; --done:#2e7d32; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#ececec; --muted:#a0a0a8; --line:#3a3a40; --bg:#17171a; --card:#222226;
          --cur:#78aeed; --sel:#3c7fd0; --selfg:#fff; --done:#81c784; } }
* { box-sizing:border-box; }
body { margin:0; font:16px/1.6 system-ui, "Noto Sans TC", "PingFang TC", "Microsoft JhengHei",
       sans-serif; color:var(--fg); background:var(--bg); }
main { max-width:980px; margin:0 auto; padding:16px 20px 60px; }
header { display:flex; flex-wrap:wrap; gap:8px 16px; align-items:baseline; }
h1 { font-size:20px; margin:0; }
.muted { color:var(--muted); font-size:14px; }
details { margin:10px 0 14px; font-size:14px; }
details ul { margin:6px 0; padding-left:20px; }
kbd { border:1px solid var(--line); border-radius:4px; padding:0 5px; font-size:13px; }
.target { font-size:26px; font-weight:700; margin:14px 0 2px; }
.target small { font-size:15px; font-weight:400; color:var(--muted); margin-left:8px; }
table { width:100%; border-collapse:collapse; background:var(--card); }
th, td { border-bottom:1px solid var(--line); padding:10px 8px; vertical-align:middle; }
th { font-size:13px; color:var(--muted); font-weight:500; text-align:center; }
td.label { width:34px; font-weight:700; text-align:center; color:var(--muted); }
td.text { font-size:19px; line-height:1.7; }
td.scale { width:118px; text-align:center; white-space:nowrap; }
button { font:inherit; }
.opt { width:32px; height:32px; border:1px solid var(--line); border-radius:6px;
       background:transparent; color:var(--fg); cursor:pointer; margin:0 1px; }
.opt.on { background:var(--sel); color:var(--selfg); border-color:var(--sel); }
td.scale.cur { outline:2px solid var(--cur); outline-offset:-3px; border-radius:6px; }
nav { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:16px 0; }
nav button { padding:6px 12px; border:1px solid var(--line); border-radius:6px;
             background:var(--card); color:var(--fg); cursor:pointer; }
#status { margin-left:auto; }
#done-msg { color:var(--done); font-weight:600; min-height:1.6em; }
</style>
</head>
<body>
<main>
<header>
  <h1>教師句子盲評</h1>
  <span class="muted" id="progress"></span>
</header>
<details open>
  <summary>怎麼評（第一次請看完，之後可收起）</summary>
  <ul>
    <li>每組四句，都要用到上面那個目標詞。句子順序每組隨機，A 到 D 不代表任何模型。</li>
    <li>每句打三項，各 1 到 3 分：
      <b>自然度</b>（1 不像人話，2 讀得懂但彆扭，3 像臺灣人會對手機說的話）、
      <b>臺灣語氣</b>（1 有明顯大陸用語或語氣，2 有點怪或不確定，3 道地的臺灣說法）、
      <b>目標詞用法</b>（1 意思錯或硬塞，2 意思對但放得勉強，3 自然而且意思對）。</li>
    <li>鍵盤：<kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd> 打分並跳到下一格；
      <kbd>↑</kbd> <kbd>↓</kbd> <kbd>←</kbd> <kbd>→</kbd> 移動；
      <kbd>Enter</kbd> 或 <kbd>n</kbd> 下一組，<kbd>p</kbd> 上一組；
      <kbd>f</kbd> 跳到第一個沒評完的組。滑鼠點也可以。</li>
    <li>每次打分都自動存在這個瀏覽器（localStorage）。評完按「下載 JSON」，把檔案交回。</li>
    <li>大約 55 組、25 分鐘。可以分次評，關掉再開會從原處繼續。</li>
  </ul>
</details>
<div class="target" id="target"></div>
<div class="muted" id="situation"></div>
<table>
  <thead><tr><th></th><th style="text-align:left">句子</th><th>自然度</th><th>臺灣語氣</th>
  <th>目標詞用法</th></tr></thead>
  <tbody id="rows"></tbody>
</table>
<div id="done-msg"></div>
<nav>
  <button id="prev">← 上一組 (p)</button>
  <button id="next">下一組 (Enter) →</button>
  <button id="first-open">第一個沒評完的 (f)</button>
  <button id="download">下載 JSON</button>
  <button id="reset">全部清除</button>
  <span class="muted" id="status"></span>
</nav>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
"use strict";
const GROUPS = JSON.parse(document.getElementById("data").textContent);
const SCALES = ["nat", "tw", "tgt"];
const STORE = "__STORE__";
const fresh = () => ({ ratings: {}, ms: {}, started: new Date().toISOString(), page: STORE });
let state;
try { state = JSON.parse(localStorage.getItem(STORE)) || fresh(); } catch (e) { state = fresh(); }
let gi = Math.min(state.pos || 0, GROUPS.length - 1), row = 0, col = 0, shownAt = Date.now();

function save() {
  try { localStorage.setItem(STORE, JSON.stringify(state)); }
  catch (e) { document.getElementById("status").textContent = "無法存檔：" + e.message; }
}
function val(g, label, s) { return ((state.ratings[g.gid] || {})[label] || {})[s]; }
function complete(g) {
  return g.sentences.every(x => SCALES.every(s => val(g, x.label, s)));
}
function flushTime() {
  const g = GROUPS[gi], now = Date.now();
  state.ms[g.gid] = (state.ms[g.gid] || 0) + (now - shownAt);
  shownAt = now;
}
function render() {
  const g = GROUPS[gi];
  document.getElementById("target").innerHTML = "";
  const t = document.getElementById("target");
  t.textContent = g.target;
  const sm = document.createElement("small"); sm.textContent = g.reading; t.appendChild(sm);
  document.getElementById("situation").textContent = "情境：" + g.situation;
  const tb = document.getElementById("rows"); tb.innerHTML = "";
  g.sentences.forEach((x, r) => {
    const tr = document.createElement("tr");
    const l = document.createElement("td"); l.className = "label"; l.textContent = x.label;
    const tx = document.createElement("td"); tx.className = "text"; tx.textContent = x.text;
    tr.append(l, tx);
    SCALES.forEach((s, c) => {
      const td = document.createElement("td");
      td.className = "scale" + (r === row && c === col ? " cur" : "");
      [1, 2, 3].forEach(v => {
        const b = document.createElement("button");
        b.className = "opt" + (val(g, x.label, s) === v ? " on" : "");
        b.textContent = v; b.type = "button";
        b.onclick = () => { row = r; col = c; setVal(v); };
        td.appendChild(b);
      });
      tr.appendChild(td);
    });
    tb.appendChild(tr);
  });
  const done = GROUPS.filter(complete).length;
  document.getElementById("progress").textContent =
    `第 ${gi + 1} / ${GROUPS.length} 組 · 已評完 ${done} 組`;
  document.getElementById("done-msg").textContent = complete(g)
    ? (done === GROUPS.length ? "全部評完了，請按「下載 JSON」。" : "這組評完了，按 Enter 下一組。")
    : "";
  state.pos = gi; save();
}
function setVal(v) {
  const g = GROUPS[gi], label = g.sentences[row].label, s = SCALES[col];
  state.ratings[g.gid] = state.ratings[g.gid] || {};
  state.ratings[g.gid][label] = state.ratings[g.gid][label] || {};
  state.ratings[g.gid][label][s] = v;
  state.updated = new Date().toISOString();
  if (col < SCALES.length - 1) col++;
  else if (row < g.sentences.length - 1) { row++; col = 0; }
  render();
}
function go(i) {
  if (i < 0 || i >= GROUPS.length) return;
  flushTime(); gi = i; row = 0; col = 0; render(); window.scrollTo(0, 0);
}
function firstOpen() {
  const i = GROUPS.findIndex(g => !complete(g)); if (i >= 0) go(i);
}
function download() {
  flushTime(); state.downloaded = new Date().toISOString(); save();
  const blob = new Blob([JSON.stringify(state, null, 1)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "teacher-pilot-answers-" + state.downloaded.slice(0, 19).replace(/:/g, "") + ".json";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const n = GROUPS[gi].sentences.length;
  if (["1", "2", "3"].includes(e.key)) { setVal(Number(e.key)); }
  else if (e.key === "ArrowRight") { if (col < 2) col++; else if (row < n - 1) { row++; col = 0; } render(); }
  else if (e.key === "ArrowLeft") { if (col > 0) col--; else if (row > 0) { row--; col = 2; } render(); }
  else if (e.key === "ArrowDown") { if (row < n - 1) row++; render(); }
  else if (e.key === "ArrowUp") { if (row > 0) row--; render(); }
  else if (e.key === "Enter" || e.key === "n") { go(gi + 1); }
  else if (e.key === "p") { go(gi - 1); }
  else if (e.key === "f") { firstOpen(); }
  else return;
  e.preventDefault();
});
document.getElementById("prev").onclick = () => go(gi - 1);
document.getElementById("next").onclick = () => go(gi + 1);
document.getElementById("first-open").onclick = firstOpen;
document.getElementById("download").onclick = download;
document.getElementById("reset").onclick = () => {
  if (confirm("確定清除所有分數？（建議先下載 JSON）")) { state = fresh(); gi = 0; row = 0; col = 0; save(); render(); }
};
window.addEventListener("beforeunload", () => { flushTime(); save(); });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { flushTime(); save(); } else { shownAt = Date.now(); }
});
render();
</script>
</body>
</html>
'''


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('prompts')
    q.add_argument('out')
    q.add_argument('--seed', type=int, default=2231)
    for name in ('counts', 'rating'):
        q = sp.add_parser(name)
        q.add_argument('--team', action='append', required=True, metavar='NAME=RAW.jsonl')
        q.add_argument('--opencc-dict')
        if name == 'counts':
            q.add_argument('--moe-text')
            q.add_argument('--n', type=int, default=8)
            q.add_argument('--json')
        else:
            q.add_argument('--page', required=True)
            q.add_argument('--key', required=True)
            q.add_argument('--groups-per-stratum', type=int, default=25)
            q.add_argument('--repeats', type=int, default=5)
            q.add_argument('--seed', type=int, default=2232)
    q = sp.add_parser('score')
    q.add_argument('answers')
    q.add_argument('key')
    q.add_argument('--baseline', required=True)
    a = p.parse_args(argv)
    if a.cmd == 'prompts':
        ps = make_prompts(a.seed)
        with open(a.out, 'w', encoding='utf-8') as f:
            for x in ps:
                f.write(json.dumps(x, ensure_ascii=False) + '\n')
        print(f'{len(ps)} prompts')
    else:
        {'counts': cmd_counts, 'rating': cmd_rating, 'score': cmd_score}[a.cmd](a)


if __name__ == '__main__':
    main()
