#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#223: a teacher model writes spoken zh-TW sentences around homophone-prone target words;
deterministic filters decide which sentences are kept.

  teacher_sentences.py prompts OUT.jsonl [--per-word 25] [--per-request 8] [--seed 223]
  teacher_sentences.py run PROMPTS.jsonl RAW.jsonl --url URL --key-file PATH [--workers 8]
                       [--limit N] [--max-tokens 700]
  teacher_sentences.py filter RAW.jsonl OUTDIR [--opencc-dict DIR] [--moe-text PATH]
                       [--n 8] [--near 0.7]
  teacher_sentences.py moe-control MOE_TEXT [--plant 200] [--n 8] [--seed 0]
  teacher_sentences.py report OUTDIR [--seed 0] [--accepted 30] [--rejected 10]

`prompts` builds one chat request per (target word, situation, register, length) draw, with a
fixed sampling seed per request derived from --seed, so a run can be repeated.
`run` sends them to an OpenAI-compatible llama-server (reasoning off), several at a time, and
appends one record per response to RAW.jsonl; requests already in RAW.jsonl are skipped, so an
interrupted run resumes. The API key is read from --key-file, never taken as an argument.
`filter` splits every response into lines and applies, in this order, each with a dropped count:
  1. script     a character that is Simplified-only (derived from OpenCC's own STCharacters and
                TWVariants tables, the same derivation as the maintainer's zh-TW reply checker;
                a per-character s2t round trip flags 干, 只, 了 ... falsely), or a Mainland term
                from MAINLAND_TERMS. The sentence is dropped, never converted.
  2. format     one sentence, sane length, mostly Han, no numbering, markup, chatter or
                letters of a third script
  3. moe        shares N consecutive Han characters with the private dictionary text
                (skipped, and reported as not measured, without --moe-text)
  4. dedup      exact (after removing punctuation and spaces) and near (character-bigram
                Jaccard >= --near, MinHash candidates checked exactly); the first one is kept
  5. target     the target word is present, not only quoted or talked about as a word, and the
                word it is confused with is absent
Kept sentences go to OUTDIR/accepted.jsonl, dropped ones with their reason to rejected.jsonl,
counts to stats.json.
`moe-control` is the positive control for stage 3: it plants --plant lines of the dictionary text
itself and reports how many the check removes (all of them, if it works).
`report` prints pass rates, sentences per hour, the diversity measure (distinct character
4-grams / all character 4-grams over the kept sentences) and random samples.

The corpus and the dictionary text stay on the machine that runs this; nothing here is meant to
be committed. Standard library only, except numpy for stage 3.
"""
import argparse
import collections
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
import urllib.request

# --- target words ----------------------------------------------------------------------------
# Minimal pairs taken from src/whisperwriter/evalset/confusion_script.txt (#91): homophones and
# Taiwan-accent near-homophones (zh/z ch/c sh/s, -n/-ng, f/h, r/l, n/l). Each word is a target;
# its partner is the word it must not be confused with.
PAIRS = [
    ('詩人', '私人'), ('山腳', '三角'), ('散光', '閃光'), ('師長', '司長'), ('主力', '阻力'),
    ('支援', '資源'), ('早到', '找到'), ('栽花', '摘花'), ('成就', '陳舊'), ('一層', '一成'),
    ('推遲', '推辭'), ('魚刺', '魚翅'), ('初步', '粗布'), ('人生', '人參'), ('清蒸', '親征'),
    ('金銀', '經營'), ('開飯', '開放'), ('反問', '訪問'), ('航空', '防空'), ('開發', '開花'),
    ('福利', '狐狸'), ('入口', '路口'), ('旅客', '女客'), ('老子', '腦子'), ('南部', '藍布'),
]


def targets():
    """(target, partner) for both words of every pair, in a fixed order."""
    out = []
    for a, b in PAIRS:
        out.append((a, b))
        out.append((b, a))
    return out


# --- prompts ---------------------------------------------------------------------------------
SITUATIONS = [
    '在公司的群組聊天裡回覆同事', '傳訊息給家人或朋友', '幫自己記一則待辦或備忘',
    '開會時口述會議重點', '和同事討論程式、部署或測試，句子裡夾著英文技術名詞',
    '跟客服或店家講電話', '描述週末的生活或出遊', '在通勤路上口述一則行程安排',
    '向主管報告工作進度', '跟朋友聊吃的、買東西或看的影片', '口述一封簡短的電子郵件',
    '講述剛剛發生的一件小事', '討論新聞或社會上的話題', '在課堂或讀書會上發言',
]
REGISTERS = ['輕鬆口語', '客氣有禮', '簡短直接', '帶點情緒（開心、抱怨或著急）', '平鋪直敘']
LENGTHS = [('短', '8 到 15 個字'), ('中', '15 到 30 個字'), ('長', '30 到 50 個字')]

SYSTEM = ('你是在臺灣長大的人，只用臺灣的繁體中文和臺灣的用語說話。'
          '你寫的是一個人對著手機語音輸入時會說出口的句子。')


def build_prompt(target, partner, situation, register, length, k, reading=None):
    """The user message. With k == 1 (the teacher comparison) it asks for one sentence; with a
    `reading` (zhuyin) it names the reading after the word. Neither changes pilot 1's prompts
    (k = 8, no reading). Only the headword and its reading are given, never a definition."""
    word = f'「{target}」（讀音：{reading}）' if reading else f'「{target}」'
    if k == 1:
        return (f'請寫 1 個句子，句子必須自然地用到{word}這個詞，'
                f'用的是「{target}」本來的意思。\n'
                f'情境：{situation}。語氣：{register}。長度：大約 {length}。\n'
                f'規則：只寫這一句，不要編號，不要引號，不要解釋，不要任何開場或結尾的話；'
                f'不要用到「{partner}」；不要把「{target}」當成一個詞來討論；'
                f'英文技術名詞照英文寫。')
    return (f'請寫 {k} 個不同的句子，每個句子都必須自然地用到{word}這個詞，'
            f'用的是「{target}」本來的意思。\n'
            f'情境：{situation}。語氣：{register}。長度：每句大約 {length}。\n'
            f'規則：每行一句，不要編號，不要引號，不要解釋，不要任何開場或結尾的話；'
            f'句子之間的人物、事情和說法都要不同；'
            f'不要用到「{partner}」；不要把「{target}」當成一個詞來討論；'
            f'英文技術名詞照英文寫。')


def make_prompts(per_word, per_request, seed):
    rng = random.Random(seed)
    out = []
    for target, partner in targets():
        for i in range(per_word):
            situation = rng.choice(SITUATIONS)
            register = rng.choice(REGISTERS)
            band, length = rng.choice(LENGTHS)
            out.append({
                'id': f'{target}-{i:03d}', 'target': target, 'partner': partner,
                'situation': situation, 'register': register, 'length': band,
                'seed': rng.randrange(1, 2 ** 31), 'k': per_request,
                'messages': [{'role': 'system', 'content': SYSTEM},
                             {'role': 'user', 'content': build_prompt(
                                 target, partner, situation, register, length, per_request)}],
            })
    return out


# --- run -------------------------------------------------------------------------------------
def post(url, key, prompt, max_tokens, timeout=300):
    body = {'messages': prompt['messages'], 'temperature': 1.0, 'top_p': 0.95,
            'seed': prompt['seed'], 'max_tokens': max_tokens, 'reasoning_effort': 'none',
            'chat_template_kwargs': {'enable_thinking': False}}
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers={
        'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def cmd_run(a):
    key = open(os.path.expanduser(a.key_file), encoding='utf-8').read().strip()
    prompts = [json.loads(x) for x in open(a.prompts, encoding='utf-8')]
    done = set()
    if os.path.exists(a.raw):
        done = {json.loads(x)['id'] for x in open(a.raw, encoding='utf-8') if x.strip()}
    todo = [p for p in prompts if p['id'] not in done]
    if a.limit:
        todo = todo[:a.limit]
    lock = threading.Lock()
    it = iter(todo)
    out = open(a.raw, 'a', encoding='utf-8')
    counts = collections.Counter()

    def worker():
        while True:
            with lock:
                p = next(it, None)
            if p is None:
                return
            t0 = time.time()
            rec = {k: p[k] for k in ('id', 'target', 'partner', 'situation', 'register',
                                     'length', 'seed')}
            try:
                r = post(a.url, key, p, a.max_tokens)
                ch = r['choices'][0]
                rec.update(content=ch['message'].get('content') or '',
                           finish=ch.get('finish_reason'),
                           tokens=r.get('usage', {}).get('completion_tokens'))
            except Exception as e:  # noqa: BLE001 -- a failed request is recorded, not fatal
                rec.update(content='', finish='error', error=type(e).__name__)
            rec.update(t_start=t0, t_end=time.time())
            with lock:
                out.write(json.dumps(rec, ensure_ascii=False) + '\n')
                out.flush()
                counts[rec['finish']] += 1

    threads = [threading.Thread(target=worker) for _ in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    out.close()
    print(json.dumps({'sent': len(todo), 'finish': counts}, ensure_ascii=False), flush=True)


# --- filters (pure functions) ----------------------------------------------------------------
HAN_RE = re.compile('[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')

# Mainland terms written in Traditional glyphs. The maintainer's reply checker's list, plus the
# unambiguous Mainland side of tools/zh_lm_pilot.py VOCAB. Left out on purpose because they are
# also correct Taiwan usage, or a substring of a Taiwan word: 程序 質量 數據 信息 算法(演算法)
# 函數 對象 地鐵 自行車 土豆 帖子.
MAINLAND_TERMS = {
    '視頻': '影片', '軟件': '軟體', '硬件': '硬體', '網絡': '網路', '屏幕': '螢幕', '鼠標': '滑鼠',
    '服務器': '伺服器', '數據庫': '資料庫', '內存': '記憶體', '默認': '預設', '接口': '介面',
    '硬盤': '硬碟', '打印機': '印表機', '互聯網': '網際網路', '分辨率': '解析度',
    '出租車': '計程車', '酸奶': '優酪乳', '菠蘿': '鳳梨', '博客': '部落格', '短信': '簡訊',
    '圓珠筆': '原子筆', '公交車': '公車', '變量': '變數', '線程': '執行緒', '字節': '位元組',
    '數碼': '數位', '優盤': '隨身碟', '光盤': '光碟', '寬帶': '寬頻', '激光': '雷射', '納米': '奈米',
    # Found in the pilot: 入職 and 網遊 by the maintainer, the rest in a manual pass of 200
    # accepted sentences and an OpenCC TWPhrases scan of all of them (2026-12-21).
    '入職': '到職', '網遊': '線上遊戲', '轉化率': '轉換率', '營銷': '行銷', '對接': '串接',
    '卡頓': '卡卡', '發貨': '出貨', '郊游': '郊遊', '緩存': '快取', '遠程': '遠端', '圖標': '圖示',
    '光標': '游標', '界面': '介面',
}
# A Mainland term that is also a substring of ordinary Taiwan text in these contexts is not a hit
# there: 經營銷售, 世界面臨. (Left out entirely for the same reason: 的士 in 他的士兵, 高清 in
# 提高清晰, 交互 as in 交互作用, 調用 as in 調用人力, 在線 in 在線上.)
MAINLAND_OK_CONTEXTS = {'營銷': ('經營銷',), '界面': ('世界面',)}


def mainland_terms(text):
    """The Mainland terms in `text`, ignoring occurrences inside MAINLAND_OK_CONTEXTS."""
    found = []
    for term in MAINLAND_TERMS:
        masked = text
        for ctx in MAINLAND_OK_CONTEXTS.get(term, ()):
            masked = masked.replace(ctx, '\0' * len(ctx))
        if term in masked:
            found.append(term)
    return found


def load_simplified_only(dict_dir):
    """Simplified-only character -> Taiwan form, from OpenCC's text dictionaries: a character is
    Simplified-only when its own STCharacters candidates do not include it and it is not a
    Taiwan standard form in TWVariants (the derivation of gen-zhtw-simplified-only)."""
    tw = {}
    with open(os.path.join(dict_dir, 'TWVariants.txt'), encoding='utf-8') as f:
        for line in f:
            if line.strip():
                k, v = line.rstrip('\n').split('\t')
                tw[k] = v.split()[0]
    tw_forms = set(tw.values())
    table = {}
    with open(os.path.join(dict_dir, 'STCharacters.txt'), encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            k, v = line.rstrip('\n').split('\t')
            cands = v.split()
            if k in cands or k in tw_forms or k in TAIWAN_STANDARD:
                continue
            table[k] = tw.get(cands[0], cands[0])
    return table


# Characters the derivation above calls Simplified-only that are Taiwan's standard form all the
# same. Each was found as a hit in the pilot and checked by hand: 霉 (發霉; OpenCC maps it to 黴).
TAIWAN_STANDARD = {'霉'}


def find_opencc_dict():
    """The text dictionary directory of an importable opencc package that ships one."""
    try:
        import opencc
    except ImportError:
        return None
    d = os.path.join(os.path.dirname(opencc.__file__), 'dictionary')
    return d if os.path.exists(os.path.join(d, 'STCharacters.txt')) else None


def script_check(text, simplified_only):
    """None when the text is zh-TW, else a reason with the offending characters or terms."""
    hits = sorted({c for c in text if c in simplified_only})
    if hits:
        return 'script:simplified', ''.join(hits)
    terms = mainland_terms(text)
    if terms:
        return 'script:mainland', ' '.join(terms)
    return None


NUMBERING_RE = re.compile(r'^\s*(?:[(（]?\d+[.、)）:：]|[-*•·]|第[一二三四五六七八九十\d]+[句個])')
# The model talking about its answer. Only framing phrases: 好的, 當然 and 希望 are ordinary
# spoken words (the pilot's first filter run dropped 152 good sentences on 希望 and 好的).
CHATTER_RE = re.compile(r'^以下|以下是|這些句子|句子如下|如下[：:]|[：:]$')
MARKUP_RE = re.compile(r'[*#`_\[\]<>|]')
# Letters that are neither ASCII nor Han, kana excluded too: Vietnamese, Cyrillic, Korean ...
# (one generated line carried a Vietnamese word).
FOREIGN_RE = re.compile(r'[^\x00-\x7f\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\uffef'
                        r'\u2018-\u201d\u2026\u2014\u00b7]')
TERMINAL = '。！？!?'
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")


def format_check(text, min_han=6, max_chars=80):
    """None when the line is one plain spoken sentence, else a reason."""
    s = text.strip()
    if not s:
        return 'format:empty'
    if MARKUP_RE.search(s):
        return 'format:markup'
    if NUMBERING_RE.match(s):
        return 'format:numbered'
    if CHATTER_RE.search(s):
        return 'format:chatter'
    if FOREIGN_RE.search(s):
        return 'format:foreign-script'
    han = len(HAN_RE.findall(s))
    if han < min_han or len(s) > max_chars:
        return 'format:length'
    latin = len(LATIN_WORD_RE.findall(s))
    if latin > han:
        return 'format:not-mostly-han'
    if s[0] in '「『"“\'‘' and s[-1] in '」』"”\'’':
        return 'format:quoted'
    if any(c in TERMINAL for c in s.rstrip(TERMINAL + '」』"”')):
        return 'format:several-sentences'
    return None


def han_only(text):
    return ''.join(HAN_RE.findall(text))


def ngram_hashes(text, n):
    """64-bit hashes of every run of n consecutive Han characters (punctuation removed first)."""
    h = han_only(text)
    return [int.from_bytes(hashlib.blake2b(h[i:i + n].encode('utf-8'), digest_size=8).digest(),
                           'little') for i in range(len(h) - n + 1)]


class MoeIndex:
    """Sorted 64-bit hashes of every N-character Han run of the dictionary text."""

    def __init__(self, lines, n):
        import numpy as np
        self.np = np
        self.n = n
        hs = []
        for line in lines:
            hs.extend(ngram_hashes(line, n))
        self.hashes = np.unique(np.array(hs, dtype=np.uint64))

    def overlaps(self, text):
        q = self.np.array(ngram_hashes(text, self.n), dtype=self.np.uint64)
        if not len(q):
            return False
        i = self.np.searchsorted(self.hashes, q)
        i[i >= len(self.hashes)] = 0
        return bool((self.hashes[i] == q).any())


PUNCT_RE = re.compile(r'[\s\W_]+', re.UNICODE)


def dedup_key(text):
    return PUNCT_RE.sub('', text).lower()


def bigrams(text):
    k = dedup_key(text)
    return {k[i:i + 2] for i in range(len(k) - 1)} or {k}


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 1.0


class NearDedup:
    """First-seen-wins exact and near duplicate detection (MinHash LSH, exact check)."""

    def __init__(self, threshold, perms=32, bands=16):
        self.threshold = threshold
        self.rows = perms // bands
        self.seeds = [hashlib.blake2b(str(i).encode(), digest_size=8).digest()
                      for i in range(perms)]
        self.bands = bands
        self.exact = set()
        self.buckets = collections.defaultdict(list)
        self.kept = []

    def _sig(self, grams):
        return [min(int.from_bytes(hashlib.blake2b(g.encode('utf-8'), digest_size=8,
                                                   key=s).digest(), 'little') for g in grams)
                for s in self.seeds]

    def check(self, text):
        """None if new (and remembers it), else 'dedup:exact' or 'dedup:near'."""
        key = dedup_key(text)
        if key in self.exact:
            return 'dedup:exact'
        grams = bigrams(text)
        sig = self._sig(grams)
        bkeys = [(b, tuple(sig[b * self.rows:(b + 1) * self.rows])) for b in range(self.bands)]
        seen = set()
        for bk in bkeys:
            for j in self.buckets.get(bk, ()):
                if j in seen:
                    continue
                seen.add(j)
                if jaccard(grams, self.kept[j]) >= self.threshold:
                    return 'dedup:near'
        self.exact.add(key)
        j = len(self.kept)
        self.kept.append(grams)
        for bk in bkeys:
            self.buckets[bk].append(j)
        return None


META_RE_TMPL = (r'[「『"“\']{t}[」』"”\']|{t}(?:這個|這兩個|兩個)(?:字|詞)|'
                r'(?:的|是){t}[，,]\s*不是|不是{t}的')


def target_check(text, target, partner):
    """None when the target word is present and used, else a reason."""
    if target not in text:
        return 'target:absent'
    if re.search(META_RE_TMPL.format(t=re.escape(target)), text):
        return 'target:mentioned-as-word'
    if partner in text:
        return 'target:partner-present'
    return None


def split_lines(content):
    return [x.strip() for x in content.splitlines() if x.strip()]


STAGES = ['script', 'format', 'moe', 'dedup', 'target']


def run_filters(records, simplified_only, moe=None, near=0.7):
    """Yield (record, line, reason-or-None) for every line, stages applied in STAGES order."""
    dd = NearDedup(near)
    for rec in records:
        for line in split_lines(rec.get('content', '')):
            reason = script_check(line, simplified_only)
            reason = reason[0] if reason else None
            if reason is None:
                reason = format_check(line)
            if reason is None and moe is not None and moe.overlaps(line):
                reason = 'moe:overlap'
            if reason is None:
                reason = dd.check(line)
            if reason is None:
                reason = target_check(line, rec['target'], rec['partner'])
            yield rec, line, reason


def cmd_filter(a):
    d = a.opencc_dict or find_opencc_dict()
    if not d:
        sys.exit('no OpenCC text dictionary found: pass --opencc-dict')
    simp = load_simplified_only(d)
    moe = None
    if a.moe_text:
        with open(a.moe_text, encoding='utf-8') as f:
            moe = MoeIndex(f, a.n)
    os.makedirs(a.outdir, exist_ok=True)
    os.chmod(a.outdir, 0o700)
    recs = [json.loads(x) for x in open(a.raw, encoding='utf-8') if x.strip()]
    stage_in = collections.Counter()
    dropped = collections.Counter()
    reasons = collections.Counter()
    script_hits = collections.Counter()
    acc = open(os.path.join(a.outdir, 'accepted.jsonl'), 'w', encoding='utf-8')
    rej = open(os.path.join(a.outdir, 'rejected.jsonl'), 'w', encoding='utf-8')
    for rec, line, reason in run_filters(recs, simp, moe, a.near):
        stage = reason.split(':')[0] if reason else None
        for s in STAGES:
            if s == 'moe' and moe is None:
                continue
            stage_in[s] += 1
            if s == stage:
                break
        row = {'prompt_id': rec['id'], 'seed': rec['seed'], 'target': rec['target'],
               'text': line}
        if reason:
            dropped[stage] += 1
            reasons[reason] += 1
            if stage == 'script':
                sc = script_check(line, simp)
                for x in sc[1].split(' ') if sc[0] == 'script:mainland' else sc[1]:
                    script_hits[f'{sc[0]}:{x}'] += 1
            row['reason'] = reason
            rej.write(json.dumps(row, ensure_ascii=False) + '\n')
        else:
            acc.write(json.dumps(row, ensure_ascii=False) + '\n')
    acc.close()
    rej.close()
    stats = {'responses': len(recs),
             'finish': collections.Counter(r.get('finish') for r in recs),
             'stages': [{'stage': s, 'in': stage_in[s], 'dropped': dropped[s],
                         'kept': stage_in[s] - dropped[s]} for s in STAGES
                        if not (s == 'moe' and moe is None)],
             'moe_measured': moe is not None, 'n': a.n, 'near': a.near,
             'reasons': reasons, 'script_hits': script_hits.most_common(),
             'simplified_only_table_size': len(simp)}
    with open(os.path.join(a.outdir, 'stats.json'), 'w', encoding='utf-8') as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats['stages'], ensure_ascii=False))


def cmd_moe_control(a):
    lines = [x.strip() for x in open(a.moe_text, encoding='utf-8')]
    idx = MoeIndex(lines, a.n)
    eligible = [x for x in lines if len(han_only(x)) >= a.n]
    planted = random.Random(a.seed).sample(eligible, min(a.plant, len(eligible)))
    removed = sum(idx.overlaps(x) for x in planted)
    print(json.dumps({'planted': len(planted), 'removed': removed,
                      'index_ngrams': int(len(idx.hashes)), 'n': a.n}))


# --- report ----------------------------------------------------------------------------------
def char4_diversity(texts):
    """(distinct character 4-grams, all character 4-grams) over the Han text of `texts`."""
    seen, total = set(), 0
    for t in texts:
        h = han_only(t)
        for i in range(len(h) - 3):
            seen.add(h[i:i + 4])
            total += 1
    return len(seen), total


def cmd_report(a):
    stats = json.load(open(os.path.join(a.outdir, 'stats.json'), encoding='utf-8'))
    acc = [json.loads(x) for x in open(os.path.join(a.outdir, 'accepted.jsonl'), encoding='utf-8')]
    rej = [json.loads(x) for x in open(os.path.join(a.outdir, 'rejected.jsonl'), encoding='utf-8')]
    raw = [json.loads(x) for x in open(a.raw, encoding='utf-8') if x.strip()]
    span = (max(r['t_end'] for r in raw) - min(r['t_start'] for r in raw)) / 3600
    total_lines = stats['stages'][0]['in']
    distinct, total = char4_diversity(r['text'] for r in acc)
    rng = random.Random(a.seed)
    print('## Stages\n')
    print('| stage | in | dropped | kept | pass rate |')
    print('|---|---|---|---|---|')
    for s in stats['stages']:
        rate = s['kept'] / s['in'] if s['in'] else 0
        print(f"| {s['stage']} | {s['in']} | {s['dropped']} | {s['kept']} | {rate:.1%} |")
    if not stats['moe_measured']:
        print('| moe | not measured | | | |')
    print(f"\nresponses {stats['responses']}, finish {stats['finish']}")
    print(f'candidate lines {total_lines}, accepted {len(acc)} ({len(acc) / total_lines:.1%})')
    print(f'wall time {span:.2f} h: {total_lines / span:.0f} lines/h, {len(acc) / span:.0f} '
          f'accepted/h')
    print(f'diversity: {distinct} distinct / {total} character 4-grams = {distinct / total:.3f}')
    print('\n## Reasons\n')
    for k, v in sorted(stats['reasons'].items(), key=lambda kv: -kv[1]):
        print(f'- {k}: {v}')
    print('\n## Script hits\n')
    for k, v in stats['script_hits'][:40]:
        print(f'- {k}: {v}')
    print(f'\n## {a.accepted} random accepted\n')
    for r in rng.sample(acc, min(a.accepted, len(acc))):
        print(f"- [{r['target']}] {r['text']}")
    by = collections.defaultdict(list)
    for r in rej:
        by[r['reason']].append(r)
    for reason in sorted(by):
        print(f'\n## {reason}: {min(a.rejected, len(by[reason]))} random of {len(by[reason])}\n')
        for r in rng.sample(by[reason], min(a.rejected, len(by[reason]))):
            print(f"- [{r['target']}] {r['text']}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('prompts')
    q.add_argument('out')
    q.add_argument('--per-word', type=int, default=25)
    q.add_argument('--per-request', type=int, default=8)
    q.add_argument('--seed', type=int, default=223)
    q = sp.add_parser('run')
    q.add_argument('prompts')
    q.add_argument('raw')
    q.add_argument('--url', required=True)
    q.add_argument('--key-file', required=True)
    q.add_argument('--workers', type=int, default=8)
    q.add_argument('--limit', type=int, default=0)
    q.add_argument('--max-tokens', type=int, default=700)
    q = sp.add_parser('filter')
    q.add_argument('raw')
    q.add_argument('outdir')
    q.add_argument('--opencc-dict')
    q.add_argument('--moe-text')
    q.add_argument('--n', type=int, default=8)
    q.add_argument('--near', type=float, default=0.7)
    q = sp.add_parser('moe-control')
    q.add_argument('moe_text')
    q.add_argument('--plant', type=int, default=200)
    q.add_argument('--n', type=int, default=8)
    q.add_argument('--seed', type=int, default=0)
    q = sp.add_parser('report')
    q.add_argument('outdir')
    q.add_argument('raw')
    q.add_argument('--seed', type=int, default=0)
    q.add_argument('--accepted', type=int, default=30)
    q.add_argument('--rejected', type=int, default=10)
    a = p.parse_args(argv)
    if a.cmd == 'prompts':
        ps = make_prompts(a.per_word, a.per_request, a.seed)
        with open(a.out, 'w', encoding='utf-8') as f:
            for x in ps:
                f.write(json.dumps(x, ensure_ascii=False) + '\n')
        print(f'{len(ps)} prompts, {len(ps) * a.per_request} sentences asked for')
    else:
        {'run': cmd_run, 'filter': cmd_filter, 'moe-control': cmd_moe_control,
         'report': cmd_report}[a.cmd](a)


if __name__ == '__main__':
    main()
