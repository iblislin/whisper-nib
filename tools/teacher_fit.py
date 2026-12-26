#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#223: word and situation that fit. The old way draws the situation at random; the new way
offers the teacher five situations, lets it take the one where people really say the word, or
answer that none fits, in which case five others are offered (at most three times, which covers
all fourteen). A blind page then shows one old and one new sentence of the same word side by side.

  teacher_fit.py plan PLAN.jsonl [--per-word 4] [--seed 2261]
  teacher_fit.py run PLAN.jsonl OUTDIR (--url URL --key-file PATH | --fake) [--workers 8]
                     [--batch 50] [--max-tokens 300]
  teacher_fit.py counts OUTDIR [--opencc-dict DIR] [--per-word 4]
  teacher_fit.py rating OUTDIR --plan PLAN.jsonl --page PAGE.html --key KEY.json [--opencc-dict DIR]
                        [--pairs 150] [--repeats 15] [--seed 2262]
  teacher_fit.py score ANSWERS.json KEY.json [--session 1]

`plan` fixes, per target word and draw, the register, the length, the sampling seed and the
situation of the old way; the offers of the new way are drawn during `run`, because they depend on
what was chosen before (the guard below).
`run` writes OUTDIR/raw-old.jsonl (one request per draw, the prompt of the rated teacher pilot)
and OUTDIR/raw-new.jsonl (one record per attempt: offered situations, answer, parse), and
OUTDIR/run.json (requests, declines, guard events). Records already written are not sent again,
so an interrupted run resumes. `--fake` answers with a stand-in that writes placeholder text
(never a sentence anybody would say): for the dry run and the tests only.
`counts` prints, per way, the automatic checks of teacher_pilot.py, and for the new way the
outcomes (chosen / declined / unparsed), the words that fit no everyday situation, and the
situation counts against the limit of the guard.
`rating` builds the page: pairs where both the old and the new sentence pass the automatic gate of
teacher_pilot.py; which side is old is random per pair; repeats come back with the sides swapped.
`score` counts which way was preferred, with the one-sided sign test of the frozen rule.

THE GUARD (the danger of a free choice is that every word goes to the same few situations):
over the last WINDOW = 200 choices, no situation may hold more than MAX_SHARE = 15 % of them
(uniform is 1/14 = 7.1 %; chance alone stays under 14.5 % in 999 of 1000 windows), and the
normalised entropy of the counts must stay at or above MIN_ENTROPY = 0.93 (chance: >= 0.967 in
999 of 1000). Checked after every batch once the window is full. When it is passed, every situation
above the limit is offered less (its weight times limit / share, never below FLOOR = 0.25); when
only the entropy is low, the three most chosen are offered at 0.75 of their weight. Three passed
checks in a row stop the run (exit code 3): then a person looks. A check that passes again lets
the weights return halfway to 1.

Sentences, pages and keys are private: write them outside the repository.
"""
import argparse
import collections
import concurrent.futures
import hashlib
import html
import json
import math
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import teacher_pilot as tp  # noqa: E402
import teacher_sentences as ts  # noqa: E402

OFFERED = 5
MAX_ATTEMPTS = 3
DECLINE = '沒有適合的情境'
WINDOW = 200
MAX_SHARE = 0.15
MIN_ENTROPY = 0.93
FLOOR = 0.25
STOP_AFTER = 3


# --- plan and prompts ------------------------------------------------------------------------
def make_plan(per_word, seed):
    """Per target word `per_word` draws, in the order draw 0 of every word, draw 1 ..., so that a
    batch of 50 holds every word once."""
    rng = random.Random(seed)
    rows = {}
    for target, partner in ts.targets():
        for i in range(per_word):
            band, length = rng.choice(tp.LENGTHS)
            rows[(i, target)] = {
                'id': f'{target}-f{i}', 'target': target, 'partner': partner,
                'reading': tp.READINGS[target], 'draw': i,
                'register': rng.choice(ts.REGISTERS), 'length': band, 'length_text': length,
                'old_situation': rng.choice(ts.SITUATIONS),
                'seed': rng.randrange(1, 2 ** 31)}
    return [rows[k] for k in sorted(rows, key=lambda k: (k[0], [w for w, _ in ts.targets()]
                                                         .index(k[1])))]


def old_messages(item):
    """The prompt of the rated teacher pilot: one random situation."""
    return [{'role': 'system', 'content': ts.SYSTEM},
            {'role': 'user', 'content': ts.build_prompt(
                item['target'], item['partner'], item['old_situation'], item['register'],
                item['length_text'], 1, reading=item['reading'])}]


def build_fit_prompt(target, partner, offered, register, length, reading):
    """The new way: several situations, the teacher takes the one where the word is really said,
    or declines. Only the headword and its reading, never a definition or an example."""
    word = f'「{target}」（讀音：{reading}）'
    lines = '\n'.join(f'{i + 1}. {s}' for i, s in enumerate(offered))
    return (f'請寫 1 個句子，句子必須自然地用到{word}這個詞，用的是「{target}」本來的意思。\n'
            f'下面有 {len(offered)} 個情境。先想一想：在臺灣，人在哪一個情境裡真的會說出這個詞？'
            f'選那一個來寫。\n{lines}\n'
            f'語氣：{register}。長度：大約 {length}。\n'
            f'如果這 {len(offered)} 個情境都不是平常會說到這個詞的地方，不要硬寫，'
            f'只回答「{DECLINE}」。\n'
            f'回答的格式：第一行寫「情境：」和你選的編號，第二行只寫那一句。\n'
            f'規則：句子不要編號，不要引號，不要解釋，不要任何開場或結尾的話；'
            f'不要用到「{partner}」；不要把「{target}」當成一個詞來討論；英文技術名詞照英文寫。')


def new_messages(item, offered):
    return [{'role': 'system', 'content': ts.SYSTEM},
            {'role': 'user', 'content': build_fit_prompt(
                item['target'], item['partner'], offered, item['register'],
                item['length_text'], item['reading'])}]


def draw_offers(item, attempt, weights, already):
    """OFFERED situations not offered to this item before, weighted sampling without replacement
    (Efraimidis-Spirakis), fixed by the item's seed and the attempt."""
    rng = random.Random(item['seed'] * 31 + attempt)
    pool = [s for s in ts.SITUATIONS if s not in already]
    keyed = sorted(pool, key=lambda s: -rng.random() ** (1.0 / weights.get(s, 1.0)))
    return keyed[:OFFERED]


CHOICE_RE = re.compile(r'^\s*情境\s*[：:]\s*(\d+)\s*[。.]?\s*$')
SENTENCE_PREFIX_RE = re.compile(r'^\s*(?:句子|第二行)\s*[：:]\s*')


def parse_fit(content, n_offered):
    """('chosen', index, sentence) | ('decline', None, None) | ('unparsed', None, None)."""
    lines = ts.split_lines(content or '')
    if not lines:
        return 'unparsed', None, None
    if len(lines) == 1 and DECLINE in lines[0] and len(ts.han_only(lines[0])) <= len(DECLINE) + 4:
        return 'decline', None, None
    m = CHOICE_RE.match(lines[0])
    if not m or not 1 <= int(m.group(1)) <= n_offered or len(lines) != 2:
        return 'unparsed', None, None
    return 'chosen', int(m.group(1)) - 1, SENTENCE_PREFIX_RE.sub('', lines[1]).strip()


# --- the guard -------------------------------------------------------------------------------
class DiversityStop(Exception):
    pass


class SituationGuard:
    """Counts the situations the new way chose and offers the over-chosen ones less."""

    def __init__(self, situations=None, window=WINDOW, max_share=MAX_SHARE,
                 min_entropy=MIN_ENTROPY, floor=FLOOR, stop_after=STOP_AFTER):
        self.situations = list(situations or ts.SITUATIONS)
        self.window, self.max_share, self.min_entropy = window, max_share, min_entropy
        self.floor, self.stop_after = floor, stop_after
        self.weights = {s: 1.0 for s in self.situations}
        self.choices = []
        self.strikes = 0
        self.events = []

    def add(self, situation):
        self.choices.append(situation)

    def measure(self, choices=None):
        w = self.choices[-self.window:] if choices is None else choices
        c = collections.Counter(w)
        n = len(w)
        shares = {s: c[s] / n for s in self.situations} if n else {}
        ps = [p for p in shares.values() if p]
        ent = (-sum(p * math.log(p) for p in ps) / math.log(len(self.situations))) if ps else 0.0
        return {'n': n, 'max_share': max(shares.values()) if shares else 0.0,
                'entropy': round(ent, 4), 'shares': shares}

    def check(self):
        """None while the window is not full, else the measure with 'passed' set."""
        if len(self.choices) < self.window:
            return None
        m = self.measure()
        over = {s: p for s, p in m['shares'].items() if p > self.max_share}
        low = m['entropy'] < self.min_entropy
        m['passed'] = bool(over or low)
        if m['passed']:
            self.strikes += 1
            for s, p in over.items():
                self.weights[s] = max(self.floor, self.weights[s] * self.max_share / p)
            if low and not over:
                for s, _ in sorted(m['shares'].items(), key=lambda kv: -kv[1])[:3]:
                    self.weights[s] = max(self.floor, self.weights[s] * 0.75)
        else:
            self.strikes = 0
            for s in self.weights:
                self.weights[s] = 1.0 - (1.0 - self.weights[s]) / 2
        self.events.append({'after': len(self.choices), 'max_share': round(m['max_share'], 4),
                            'entropy': m['entropy'], 'passed': m['passed'],
                            'over': sorted(over), 'strikes': self.strikes,
                            'weights': {s: round(v, 3) for s, v in self.weights.items()
                                        if v != 1.0}})
        if self.strikes >= self.stop_after:
            raise DiversityStop(f'{self.strikes} passed checks in a row')
        return m


# --- run -------------------------------------------------------------------------------------
FAKE_FAVOURITE = ts.SITUATIONS[1]


def fake_answer(messages, seed):
    """A stand-in for the model, for dry runs: placeholder text that no person would say.
    New-way prompts: declines when seed % 7 == 0; when seed is even it takes FAKE_FAVOURITE
    whenever that is offered (so the guard has something to catch), else one by the seed."""
    user = messages[-1]['content']
    target = re.search(r'「([^」]+)」', user).group(1)
    filler = f'佔位測試句{target}甲乙丙丁{seed % 997}號。'
    if '下面有' in user:
        offered = re.findall(r'^\d+\. (.+)$', user, re.M)
        if seed % 7 == 0:
            return DECLINE
        if seed % 2 == 0 and FAKE_FAVOURITE in offered:
            pick = offered.index(FAKE_FAVOURITE) + 1
        else:
            pick = 1 + seed % len(offered)
        return f'情境：{pick}\n{filler}'
    return filler


def send(url, key, messages, seed, max_tokens, fake):
    t0 = time.time()
    if fake:
        content, finish, tokens = fake_answer(messages, seed), 'stop', 12
    else:
        try:
            r = ts.post(url, key, {'messages': messages, 'seed': seed}, max_tokens)
            ch = r['choices'][0]
            content = ch['message'].get('content') or ''
            finish = ch.get('finish_reason')
            tokens = r.get('usage', {}).get('completion_tokens')
        except Exception as e:  # noqa: BLE001 -- a failed request is recorded, not fatal
            return {'content': '', 'finish': 'error', 'error': type(e).__name__, 'tokens': None,
                    't_start': t0, 't_end': time.time()}
    return {'content': content, 'finish': finish, 'tokens': tokens, 't_start': t0,
            't_end': time.time()}


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(x) for x in f if x.strip()]


def run(plan, outdir, url=None, key=None, fake=False, workers=8, batch=50, max_tokens=300,
        guard=None):
    """Old way: every item once. New way: in batches, declines offered again in the next batch.
    Returns the run summary (also written to OUTDIR/run.json)."""
    old_umask = os.umask(0o077)
    try:
        os.makedirs(outdir, exist_ok=True)
        os.chmod(outdir, 0o700)
        guard = guard or SituationGuard()
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        p_old = os.path.join(outdir, 'raw-old.jsonl')
        p_new = os.path.join(outdir, 'raw-new.jsonl')
        done_old = {r['id'] for r in read_jsonl(p_old)}
        cached = {(r['id'], r['attempt']): r for r in read_jsonl(p_new)}
        todo = [it for it in plan if it['id'] not in done_old]
        with open(p_old, 'a', encoding='utf-8') as f:
            futs = [(it, pool.submit(send, url, key, old_messages(it), it['seed'], max_tokens,
                                     fake)) for it in todo]
            for it, fu in futs:
                rec = {k: it[k] for k in ('id', 'target', 'partner', 'reading', 'register',
                                          'length', 'seed')}
                rec['situation'] = it['old_situation']
                rec.update(fu.result())
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        offered_so_far = collections.defaultdict(list)
        queue = collections.deque((it, 0) for it in plan)
        status, stop_reason = 'done', None
        counts = collections.Counter()
        with open(p_new, 'a', encoding='utf-8') as f:
            while queue:
                chunk = [queue.popleft() for _ in range(min(batch, len(queue)))]
                jobs = []
                for it, att in chunk:
                    c = cached.get((it['id'], att))
                    offered = c['offered'] if c else draw_offers(
                        it, att, guard.weights, offered_so_far[it['id']])
                    offered_so_far[it['id']] += offered
                    fu = None if c else pool.submit(send, url, key, new_messages(it, offered),
                                                    it['seed'] + att, max_tokens, fake)
                    jobs.append((it, att, offered, c, fu))
                for it, att, offered, c, fu in jobs:
                    if c is None:
                        c = {'id': it['id'], 'target': it['target'], 'partner': it['partner'],
                             'attempt': att, 'offered': offered,
                             'weights': {s: round(guard.weights[s], 3) for s in offered}}
                        c.update(fu.result())
                        kind, idx, sentence = parse_fit(c['content'], len(offered))
                        c.update(parse=kind, choice=offered[idx] if kind == 'chosen' else None,
                                 sentence=sentence)
                        f.write(json.dumps(c, ensure_ascii=False) + '\n')
                        f.flush()
                    counts['requests'] += 1
                    counts[c['parse']] += 1
                    if c['parse'] == 'chosen':
                        guard.add(c['choice'])
                    elif (c['parse'] == 'decline' and att + 1 < MAX_ATTEMPTS
                          and len(offered_so_far[it['id']]) < len(ts.SITUATIONS)):
                        queue.append((it, att + 1))
                try:
                    guard.check()
                except DiversityStop as e:
                    status, stop_reason = 'diversity-stop', str(e)
                    break
        pool.shutdown()
        summary = {'status': status, 'stop_reason': stop_reason, 'items': len(plan),
                   'old_requests': len(plan), 'new': dict(counts),
                   'final_measure': {k: v for k, v in guard.measure().items() if k != 'shares'},
                   'events': guard.events, 'fake': fake}
        with open(os.path.join(outdir, 'run.json'), 'w', encoding='utf-8') as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
        return summary
    finally:
        os.umask(old_umask)


# --- per item outcome ------------------------------------------------------------------------
def new_outcomes(new_records):
    """{item id: final record}: the chosen attempt, else the last attempt."""
    by = collections.defaultdict(list)
    for r in new_records:
        by[r['id']].append(r)
    out = {}
    for pid, rs in by.items():
        rs.sort(key=lambda r: r['attempt'])
        chosen = [r for r in rs if r['parse'] == 'chosen']
        out[pid] = chosen[0] if chosen else rs[-1]
    return out


def as_record(r):
    """A new-way outcome in the shape teacher_pilot.check_response reads."""
    return {'id': r['id'], 'target': r['target'], 'partner': r['partner'],
            'content': r['sentence'] or '', 'finish': r['finish'] if r['parse'] == 'chosen'
            else 'no-sentence', 't_start': r['t_start'], 't_end': r['t_end'],
            'tokens': r.get('tokens'), 'situation': r.get('choice') or ''}


def no_fit_words(new_records, per_word):
    """Words for which at least half of their draws ended without a sentence because every
    offered situation was declined: they fit no everyday situation and are listed apart."""
    out = collections.Counter()
    for r in new_outcomes(new_records).values():
        if r['parse'] == 'decline':
            out[r['target']] += 1
    return sorted(w for w, n in out.items() if n * 2 >= per_word)


def guard_report(new_records):
    g = SituationGuard()
    for r in sorted(new_records, key=lambda r: r['t_end']):
        if r['parse'] == 'chosen':
            g.add(r['choice'])
    m = g.measure(g.choices)
    m['window_full'] = len(g.choices) >= WINDOW
    m['passed_limit'] = (m['max_share'] > MAX_SHARE or m['entropy'] < MIN_ENTROPY)
    offered = collections.Counter(s for r in new_records for s in r['offered'])
    chosen = collections.Counter(g.choices)
    m['pick_rate'] = {s: round(chosen[s] / offered[s], 3) if offered[s] else None
                      for s in ts.SITUATIONS}
    m['shares'] = {s: round(p, 4) for s, p in m['shares'].items()}
    return m


# --- pairs and the page ----------------------------------------------------------------------
def select_pairs(old_fails, new_fails, ids, n_pairs, repeats, seed):
    """Eligible: both sentences pass teacher_pilot.RATING_GATE. Returns (pairs in display
    order, eligible count). A pair: {'gid', 'id', 'left': 'old'|'new', 'repeat_of'}."""
    rng = random.Random(seed)
    gate = set(tp.RATING_GATE)
    eligible = [i for i in ids if i in old_fails and i in new_fails
                and not old_fails[i] & gate and not new_fails[i] & gate]
    chosen = rng.sample(eligible, min(n_pairs, len(eligible)))
    originals = [{'id': i, 'left': rng.choice(('old', 'new')), 'repeat_of': None} for i in chosen]
    reps = [{'id': g['id'], 'left': 'new' if g['left'] == 'old' else 'old', 'repeat_of': g}
            for g in rng.sample(originals, min(repeats, len(originals)))]
    seq = originals + reps
    for _ in range(1000):
        rng.shuffle(seq)
        pos = {id(g): k for k, g in enumerate(seq)}
        if all(abs(pos[id(r)] - pos[id(r['repeat_of'])]) > 5 for r in reps):
            break
    for k, g in enumerate(seq):
        g['gid'] = f'p{k + 1:03d}'
        g['session'] = 1 if k < (len(seq) + 1) // 2 else 2
    for g in seq:
        if g['repeat_of'] is not None:
            g['repeat_of'] = g['repeat_of']['gid']
    return seq, len(eligible)


def page_data(pairs, plan_by_id, old_by_id, new_by_id):
    out = []
    for g in pairs:
        it = plan_by_id[g['id']]
        texts = {'old': tp.response_text(old_by_id[g['id']]),
                 'new': new_by_id[g['id']]['content']}
        right = 'new' if g['left'] == 'old' else 'old'
        out.append({'gid': g['gid'], 'session': g['session'], 'target': it['target'],
                    'reading': it['reading'], 'left': texts[g['left']], 'right': texts[right]})
    return out


def key_data(pairs, seed, eligible):
    return {'seed': seed, 'eligible': eligible,
            'pairs': {g['gid']: {'id': g['id'], 'left': g['left'], 'repeat_of': g['repeat_of'],
                                 'session': g['session']} for g in pairs}}


def render_page(data, title='#223 哪一句比較像真的有人會說'):
    blob = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    store = 'whisper-nib-223-fit-' + hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]
    return (PAGE.replace('__TITLE__', html.escape(title)).replace('__STORE__', store)
            .replace('__DATA__', blob))


def cmd_rating(a):
    simp = tp.load_simplified(a)
    plan = read_jsonl(a.plan)
    plan_by_id = {it['id']: it for it in plan}
    old = {r['id']: r for r in read_jsonl(os.path.join(a.outdir, 'raw-old.jsonl'))}
    new = {pid: as_record(r) for pid, r in
           new_outcomes(read_jsonl(os.path.join(a.outdir, 'raw-new.jsonl'))).items()}
    old_fails = tp.evaluate(list(old.values()), simp)
    new_fails = tp.evaluate(list(new.values()), simp)
    pairs, eligible = select_pairs(old_fails, new_fails, [it['id'] for it in plan], a.pairs,
                                   a.repeats, a.seed)
    um = os.umask(0o077)
    try:
        with open(a.page, 'w', encoding='utf-8') as f:
            f.write(render_page(page_data(pairs, plan_by_id, old, new)))
        with open(a.key, 'w', encoding='utf-8') as f:
            json.dump(key_data(pairs, a.seed, eligible), f, ensure_ascii=False, indent=1)
    finally:
        os.umask(um)
    print(json.dumps({'eligible': eligible, 'pairs': len(pairs),
                      'repeats': sum(1 for g in pairs if g['repeat_of'])}))


# --- counts ----------------------------------------------------------------------------------
def cmd_counts(a):
    simp = tp.load_simplified(a)
    raw_new = read_jsonl(os.path.join(a.outdir, 'raw-new.jsonl'))
    old = read_jsonl(os.path.join(a.outdir, 'raw-old.jsonl'))
    new = [as_record(r) for r in new_outcomes(raw_new).values()]
    result = {'old': tp.team_stats(old, tp.evaluate(old, simp)),
              'new': tp.team_stats(new, tp.evaluate(new, simp))}
    outcomes = collections.Counter(r['parse'] for r in new_outcomes(raw_new).values())
    result['new_outcomes'] = dict(outcomes)
    result['new_requests'] = len(raw_new)
    result['declines_by_attempt'] = dict(collections.Counter(
        r['attempt'] for r in raw_new if r['parse'] == 'decline'))
    result['no_fit_words'] = no_fit_words(raw_new, a.per_word)
    result['guard'] = guard_report(raw_new)
    print(json.dumps(result, ensure_ascii=False, indent=1))


# --- scoring ---------------------------------------------------------------------------------
def sign_test_p(wins, losses):
    """One-sided exact binomial P(X >= wins | n = wins + losses, p = 0.5)."""
    n = wins + losses
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n


def wilson(k, n, z=1.959964):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(c - h, 3), round(c + h, 3))


ALPHA = 0.025


def score(answers, key, session=None):
    """Original pairs: which way was preferred. `session` 1 counts only the first half (the
    futility look of the rule). Repeats: share of identical choices after the side swap."""
    ch = answers.get('choices', {})
    pick = {}
    for gid, g in key['pairs'].items():
        v = ch.get(gid)
        if v in ('left', 'right'):
            pick[gid] = g['left'] if v == 'left' else ('new' if g['left'] == 'old' else 'old')
        elif v == 'same':
            pick[gid] = 'same'
    orig = [gid for gid, g in key['pairs'].items() if not g['repeat_of']
            and (session is None or g['session'] == session)]
    rated = [gid for gid in orig if gid in pick]
    w = sum(pick[g] == 'new' for g in rated)
    l = sum(pick[g] == 'old' for g in rated)
    t = sum(pick[g] == 'same' for g in rated)
    p = sign_test_p(w, l)
    out = {'pairs': len(orig), 'rated': len(rated), 'new': w, 'old': l, 'same': t,
           'new_share_of_decided': round(w / (w + l), 3) if w + l else None,
           'ci95': wilson(w, w + l), 'p_one_sided': round(p, 4)}
    if session == 1:
        out['verdict'] = 'stop: new not ahead' if w <= l else 'go on to session 2'
    else:
        out['verdict'] = 'new way wins' if p < ALPHA else 'no gain shown'
    reps = [(gid, g['repeat_of']) for gid, g in key['pairs'].items() if g['repeat_of']]
    both = [(pick[a], pick[b]) for a, b in reps if a in pick and b in pick]
    out['repeats'] = {'n': len(both), 'identical': sum(x == y for x, y in both),
                      'share': round(sum(x == y for x, y in both) / len(both), 3) if both
                      else None}
    ms = answers.get('ms', {})
    for s in (1, 2):
        tot = sum(ms.get(gid, 0) for gid, g in key['pairs'].items() if g['session'] == s)
        out[f'minutes_session_{s}'] = round(tot / 60000, 1)
    return out


def cmd_score(a):
    answers = json.load(open(a.answers, encoding='utf-8'))
    key = json.load(open(a.key, encoding='utf-8'))
    print(json.dumps(score(answers, key, a.session), ensure_ascii=False, indent=1))


# --- the page --------------------------------------------------------------------------------
PAGE = r'''<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root { --fg:#1d1d1f; --muted:#6b6b70; --line:#d8d8dc; --bg:#fafafa; --card:#fff; --sel:#1a5fb4;
        --selfg:#fff; --done:#2e7d32; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#ececec; --muted:#a0a0a8; --line:#3a3a40; --bg:#17171a; --card:#222226;
          --sel:#3c7fd0; --selfg:#fff; --done:#81c784; } }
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
.target { font-size:26px; font-weight:700; margin:14px 0 8px; }
.target small { font-size:15px; font-weight:400; color:var(--muted); margin-left:8px; }
.pair { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
.side { background:var(--card); border:2px solid var(--line); border-radius:10px; padding:14px;
        font-size:20px; line-height:1.7; min-height:120px; cursor:pointer; }
.side .tag { display:block; font-size:13px; color:var(--muted); margin-bottom:6px; }
.side.on, .same.on { border-color:var(--sel); }
.same { display:block; margin:12px auto 0; padding:8px 22px; border:2px solid var(--line);
        border-radius:8px; background:var(--card); color:var(--fg); font:inherit; cursor:pointer; }
nav { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:18px 0; }
nav button { padding:6px 12px; border:1px solid var(--line); border-radius:6px;
             background:var(--card); color:var(--fg); cursor:pointer; font:inherit; }
#status { margin-left:auto; }
#done-msg { color:var(--done); font-weight:600; min-height:1.6em; margin-top:10px; }
#paused { display:none; background:var(--card); border:2px dashed var(--line); border-radius:10px;
          padding:28px 14px; text-align:center; font-size:18px; }
body.is-paused #paused { display:block; }
body.is-paused .pair, body.is-paused .same, body.is-paused .target { display:none; }
@media (max-width: 600px) {
  main { padding:10px 12px 40px; }
  .pair { grid-template-columns:1fr; }
  .side { font-size:18px; min-height:0; }
}
</style>
</head>
<body>
<main>
<header>
  <h1>哪一句比較像真的有人會說？</h1>
  <span class="muted" id="progress"></span>
  <span class="muted" id="clock"></span>
</header>
<details open>
  <summary>怎麼評（第一次請看完，之後可收起）</summary>
  <ul>
    <li>每組兩句，都用到上面那個詞。</li>
    <li>選比較像臺灣人真的會對手機說的那一句。</li>
    <li>分不出來，或兩句一樣好、一樣差，就選「差不多」。</li>
    <li>左右的順序每組隨機。</li>
    <li>鍵盤：<kbd>←</kbd> 或 <kbd>1</kbd> 選左邊，<kbd>→</kbd> 或 <kbd>2</kbd> 選右邊，
      <kbd>↓</kbd> 或 <kbd>0</kbd> 差不多。選完自動到下一組。</li>
    <li><kbd>p</kbd> 上一組，<kbd>n</kbd> 下一組，<kbd>f</kbd> 第一個還沒選的組。</li>
    <li>隨時可以暫停：按 <kbd>空白鍵</kbd> 或「暫停」。暫停時不算時間。</li>
    <li>每次評大約 10 分鐘就好。畫面會提醒你。</li>
    <li>每次選擇都自動存在這個瀏覽器。關掉再開，會從原處繼續。</li>
    <li>共分兩段。第一段評完，先按「下載 JSON」交回。</li>
  </ul>
</details>
<div id="paused">已暫停。按 <kbd>空白鍵</kbd> 或「繼續」接著評。</div>
<div class="target" id="target"></div>
<div class="pair">
  <div class="side" id="left"><span class="tag">左（← 或 1）</span><span id="left-text"></span></div>
  <div class="side" id="right"><span class="tag">右（→ 或 2）</span><span id="right-text"></span></div>
</div>
<button class="same" id="same" type="button">差不多（↓ 或 0）</button>
<div id="done-msg"></div>
<nav>
  <button id="prev">← 上一組 (p)</button>
  <button id="next">下一組 (n) →</button>
  <button id="first-open">第一個沒選的 (f)</button>
  <button id="pause">暫停 (空白鍵)</button>
  <button id="download">下載 JSON</button>
  <button id="reset">全部清除</button>
  <span class="muted" id="status"></span>
</nav>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
"use strict";
const PAIRS = JSON.parse(document.getElementById("data").textContent);
const STORE = "__STORE__";
const fresh = () => ({ choices: {}, ms: {}, started: new Date().toISOString(), page: STORE });
let state;
try { state = JSON.parse(localStorage.getItem(STORE)) || fresh(); } catch (e) { state = fresh(); }
let gi = Math.min(state.pos || 0, PAIRS.length - 1), shownAt = Date.now();
let paused = false, sitMs = 0;          // sitMs: rating time of this visit, pauses not counted
const SIT_HINT_MS = 10 * 60000;
const sessionEnd = PAIRS.findIndex(p => p.session === 2);

function save() {
  try { localStorage.setItem(STORE, JSON.stringify(state)); }
  catch (e) { document.getElementById("status").textContent = "無法存檔：" + e.message; }
}
function flushTime() {
  const g = PAIRS[gi], now = Date.now();
  if (!paused) {
    state.ms[g.gid] = (state.ms[g.gid] || 0) + (now - shownAt);
    sitMs += now - shownAt;
  }
  shownAt = now;
}
function setPaused(p) {
  flushTime(); paused = p;
  document.body.classList.toggle("is-paused", p);
  document.getElementById("pause").textContent = p ? "繼續 (空白鍵)" : "暫停 (空白鍵)";
  save(); render();
}
function sitHint() {
  return sitMs >= SIT_HINT_MS ? "這次已評 10 分鐘。可以休息：按空白鍵暫停，或直接關掉，下次從這裡繼續。" : "";
}
function updateClock() {
  flushTime();
  document.getElementById("clock").textContent =
    `用時：第一段 ${minutes(1)} 分，第二段 ${minutes(2)} 分，這次 ${(sitMs / 60000).toFixed(1)} 分`;
  const m = document.getElementById("done-msg");
  if (!m.dataset.fixed) m.textContent = sitHint();
}
function minutes(session) {
  let t = 0;
  PAIRS.forEach(p => { if (p.session === session) t += state.ms[p.gid] || 0; });
  return (t / 60000).toFixed(1);
}
function render() {
  const g = PAIRS[gi];
  const t = document.getElementById("target");
  t.textContent = g.target;
  const sm = document.createElement("small"); sm.textContent = g.reading; t.appendChild(sm);
  document.getElementById("left-text").textContent = g.left;
  document.getElementById("right-text").textContent = g.right;
  const v = state.choices[g.gid];
  document.getElementById("left").className = "side" + (v === "left" ? " on" : "");
  document.getElementById("right").className = "side" + (v === "right" ? " on" : "");
  document.getElementById("same").className = "same" + (v === "same" ? " on" : "");
  const done = PAIRS.filter(p => state.choices[p.gid]).length;
  const s1 = PAIRS.filter(p => p.session === 1);
  const s1done = s1.every(p => state.choices[p.gid]);
  document.getElementById("progress").textContent =
    `第 ${g.session} 段 · 第 ${gi + 1} / ${PAIRS.length} 組 · 已選 ${done} 組`;
  let msg = "";
  if (done === PAIRS.length) msg = "全部選完了，請按「下載 JSON」。";
  else if (s1done && g.session === 1) msg = "第一段選完了。請按「下載 JSON」交回，休息一下。";
  const m = document.getElementById("done-msg");
  if (msg) m.dataset.fixed = "1"; else delete m.dataset.fixed;
  m.textContent = msg;
  state.pos = gi; save();
  updateClock();
}
function choose(v) {
  if (paused) return;
  const g = PAIRS[gi];
  state.choices[g.gid] = v;
  state.updated = new Date().toISOString();
  if (gi + 1 < PAIRS.length && gi + 1 !== sessionEnd) go(gi + 1); else render();
}
function go(i) {
  if (i < 0 || i >= PAIRS.length) return;
  flushTime(); gi = i; render(); window.scrollTo(0, 0);
}
function firstOpen() {
  const i = PAIRS.findIndex(p => !state.choices[p.gid]); if (i >= 0) go(i);
}
function download() {
  flushTime(); state.downloaded = new Date().toISOString(); save();
  const blob = new Blob([JSON.stringify(state, null, 1)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "fit-answers-" + state.downloaded.slice(0, 19).replace(/:/g, "") + ".json";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === " " || e.key === "Escape") { setPaused(e.key === " " ? !paused : true); e.preventDefault(); return; }
  if (paused) return;
  if (e.key === "ArrowLeft" || e.key === "1") choose("left");
  else if (e.key === "ArrowRight" || e.key === "2") choose("right");
  else if (e.key === "ArrowDown" || e.key === "0") choose("same");
  else if (e.key === "n" || e.key === "Enter") go(gi + 1);
  else if (e.key === "p") go(gi - 1);
  else if (e.key === "f") firstOpen();
  else return;
  e.preventDefault();
});
document.getElementById("left").onclick = () => choose("left");
document.getElementById("right").onclick = () => choose("right");
document.getElementById("same").onclick = () => choose("same");
document.getElementById("prev").onclick = () => go(gi - 1);
document.getElementById("next").onclick = () => go(gi + 1);
document.getElementById("first-open").onclick = firstOpen;
document.getElementById("download").onclick = download;
document.getElementById("pause").onclick = () => setPaused(!paused);
setInterval(updateClock, 15000);
document.getElementById("reset").onclick = () => {
  if (confirm("確定清除所有選擇？（建議先下載 JSON）")) { state = fresh(); gi = 0; save(); render(); }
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
    q = sp.add_parser('plan')
    q.add_argument('out')
    q.add_argument('--per-word', type=int, default=4)
    q.add_argument('--seed', type=int, default=2261)
    q = sp.add_parser('run')
    q.add_argument('plan')
    q.add_argument('outdir')
    q.add_argument('--url')
    q.add_argument('--key-file')
    q.add_argument('--fake', action='store_true')
    q.add_argument('--workers', type=int, default=8)
    q.add_argument('--batch', type=int, default=50)
    q.add_argument('--max-tokens', type=int, default=300)
    q = sp.add_parser('counts')
    q.add_argument('outdir')
    q.add_argument('--opencc-dict')
    q.add_argument('--per-word', type=int, default=4)
    q = sp.add_parser('rating')
    q.add_argument('outdir')
    q.add_argument('--plan', required=True)
    q.add_argument('--page', required=True)
    q.add_argument('--key', required=True)
    q.add_argument('--opencc-dict')
    q.add_argument('--pairs', type=int, default=150)
    q.add_argument('--repeats', type=int, default=15)
    q.add_argument('--seed', type=int, default=2262)
    q = sp.add_parser('score')
    q.add_argument('answers')
    q.add_argument('key')
    q.add_argument('--session', type=int, choices=(1,))
    a = p.parse_args(argv)
    if a.cmd == 'plan':
        rows = make_plan(a.per_word, a.seed)
        um = os.umask(0o077)
        try:
            with open(a.out, 'w', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
        finally:
            os.umask(um)
        print(f'{len(rows)} draws')
    elif a.cmd == 'run':
        if not a.fake and not (a.url and a.key_file):
            sys.exit('run wants --url and --key-file, or --fake')
        key = None if a.fake else open(os.path.expanduser(a.key_file),
                                       encoding='utf-8').read().strip()
        plan = read_jsonl(a.plan)
        s = run(plan, a.outdir, a.url, key, a.fake, a.workers, a.batch, a.max_tokens)
        print(json.dumps({k: s[k] for k in ('status', 'stop_reason', 'items', 'new',
                                            'final_measure')}, ensure_ascii=False))
        if s['status'] == 'diversity-stop':
            sys.exit(3)
    else:
        {'counts': cmd_counts, 'rating': cmd_rating, 'score': cmd_score}[a.cmd](a)


if __name__ == '__main__':
    main()
