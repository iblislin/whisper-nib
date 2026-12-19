#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#62 / #104: how well does a small causal LM handle Traditional Chinese (zh-TW)? Public data only.

  zh_lm_pilot.py items CV_TSV ITEMS.json [--sentences 800] [--seed 0] [--min-count 20]
  zh_lm_pilot.py score MODEL ITEMS.json OUT.json [--device cpu|cuda] [--dtype f16|bf16|f32]
                 [--threads 8] [--batch 8]
  zh_lm_pilot.py report OUT.json [OUT.json ...]

`items` reads the `sentence` column of a Common Voice zh-TW transcript TSV (CC0 sentences), keeps
distinct all-Han sentences of 6-30 characters, samples --sentences of them with --seed, and for each
sentence makes up to three corrupted copies, each replacing ONE Han character:
  homophone-tone     a character with the same main pinyin reading, tone included
  homophone-notone   the same main reading without tone, but a different tone
  near-tw            not a homophone, but the same syllable under the Taiwan-accent mergers
                     zh/z ch/c sh/s (initial) and -ing/-in -eng/-en (final)
each twice: once with a random substitute ("random") and once with a substitute that forms, with a
neighbouring character, a pair found at least twice in the TSV's sentences ("hard": a locally
plausible word, as real decoder errors are).
Substitutes are, by their main reading, Big5 level-1 characters that OpenCC s2tw leaves unchanged and
that occur at least --min-count times in the TSV's sentences (everyday characters, as a decoder would
write); the original character may match through any of its readings.
Pairs that are spelling conventions rather than errors are never made (他/她/它, 的/得/地, 做/作,
了/瞭, 那/哪, glyph variants that OpenCC t2s maps to one character). Some corruptions will still be
acceptable text; the benchmark measures preference, not a gold correction.

`score` runs one model (Hugging Face id or path) over the items. Every text is scored as the sum of
log P(token) after a fixed neutral prefix; no text is generated. It reports
  tokenizer          characters per token, and the share of distinct Han characters that need more
                     than one token (byte fallback), for the Traditional sentences and their OpenCC t2s
                     Simplified version
  bits_per_char      -log2 P(sentence) / characters, over the original sentences (tokenizer-independent)
  homophone          per kind and random/hard: share of items where the original sentence scores higher than the
                     corrupted one, with a 95 % Wilson interval (random choice: 50 %)
  script             share of sentences where the Traditional form scores higher than OpenCC t2s
  vocabulary         share of (Taiwan word, mainland word) pairs, both written in Traditional
                     characters and placed in the same carrier sentences, where the Taiwan word scores
                     higher (per pair: the sum over the carrier sentences)
  speed              ms per scored sentence (batch --batch), load time, peak GPU memory
`report` prints a Markdown table of several OUT.json files.

Needs torch, transformers, pypinyin and opencc (not the app's dependencies; use a separate venv).
"""
import argparse
import collections
import json
import math
import random
import sys
import time

PREFIX = '以下是一段繁體中文：'
KINDS = ('homophone-tone', 'homophone-notone', 'near-tw')
CONVENTION_GROUPS = ['他她它牠祂', '的得地', '做作', '了瞭', '那哪', '妳你', '裡裏', '著着', '台臺',
                     '麼么', '於于', '佈布', '週周', '劃畫', '覆復', '只隻', '采採', '游遊', '份分']
CONVENTION = {c: set(g) for g in CONVENTION_GROUPS for c in g}
INITS = ['zh', 'ch', 'sh', 'b', 'p', 'm', 'f', 'd', 't', 'n', 'l', 'g', 'k', 'h', 'j', 'q', 'x', 'r', 'z',
         'c', 's', 'y', 'w']
I_ALT = {'zh': ['z'], 'z': ['zh'], 'ch': ['c'], 'c': ['ch'], 'sh': ['s'], 's': ['sh']}
# (Taiwan, mainland), both in Traditional characters, so the comparison is about wording only
VOCAB = [('軟體', '軟件'), ('資料', '數據'), ('程式', '程序'), ('網路', '網絡'), ('品質', '質量'),
         ('預設', '默認'), ('介面', '接口'), ('影片', '視頻'), ('硬碟', '硬盤'), ('滑鼠', '鼠標'),
         ('螢幕', '屏幕'), ('印表機', '打印機'), ('伺服器', '服務器'), ('記憶體', '內存'),
         ('資訊', '信息'), ('網際網路', '互聯網'), ('解析度', '分辨率'), ('計程車', '出租車'),
         ('捷運', '地鐵'), ('腳踏車', '自行車'), ('優酪乳', '酸奶'), ('鳳梨', '菠蘿'),
         ('馬鈴薯', '土豆'), ('部落格', '博客'), ('簡訊', '短信'), ('原子筆', '圓珠筆'),
         ('公車', '公交車'), ('演算法', '算法'), ('變數', '變量'), ('函式', '函數'), ('物件', '對象'),
         ('執行緒', '線程'), ('位元組', '字節'), ('數位', '數碼'), ('隨身碟', '優盤'), ('光碟', '光盤'),
         ('寬頻', '寬帶'), ('雷射', '激光'), ('奈米', '納米'), ('貼文', '帖子')]
CARRIERS = ['我們今天要討論的是{}。', '他說那個{}有一點問題。', '請大家先看一下這個{}。']


def is_han(c):
    return '\u4e00' <= c <= '\u9fff'


# --- pinyin --------------------------------------------------------------------------------

def _readings(c, style):
    from pypinyin import pinyin
    return {x.replace('ü', 'v') for x in pinyin(c, style=style, heteronym=True, errors=lambda x: [x])[0]}


def toneless(c):
    from pypinyin import Style
    return _readings(c, Style.NORMAL)


def toned(c):
    from pypinyin import Style
    return _readings(c, Style.TONE3)


def split(syl):
    for i in INITS:
        if syl.startswith(i):
            return i, syl[len(i):]
    return '', syl


def tw_near(syl):
    """Syllables equal to ``syl`` under the Taiwan-accent mergers (``syl`` itself excluded)."""
    i, f = split(syl)
    fins = [f]
    if f in ('ing', 'eng'):
        fins.append(f[:-1])
    elif f in ('in', 'en'):
        fins.append(f + 'g')
    return {a + b for a in [i] + I_ALT.get(i, []) for b in fins} - {syl}


def common_char(c):
    try:
        b = c.encode('big5')
    except UnicodeEncodeError:
        return False
    return len(b) == 2 and 0xA440 <= int.from_bytes(b, 'big') <= 0xC67E


def primary(c):
    """The main toneless reading of a character (pypinyin, no heteronyms)."""
    from pypinyin import lazy_pinyin
    return lazy_pinyin(c)[0].replace('ü', 'v')


def inventory(freq, min_count):
    """{toneless syllable: set of Traditional characters} by each character's MAIN reading, for the
    Big5 level-1 characters that OpenCC s2tw leaves unchanged and that occur at least ``min_count``
    times in ``freq`` (the corpus the sentences come from), so substitutes are everyday characters."""
    import opencc
    from pypinyin import pinyin_dict
    s2tw = opencc.OpenCC('s2tw')
    inv = collections.defaultdict(set)
    for cp in pinyin_dict.pinyin_dict:
        c = chr(cp)
        if is_han(c) and common_char(c) and s2tw.convert(c) == c and freq.get(c, 0) >= min_count:
            inv[primary(c)].add(c)
    return inv


def substitutes(ch, inv, t2s):
    """{kind: sorted candidate characters} for one character, by its main reading (pypinyin)."""
    from pypinyin import Style, lazy_pinyin
    bad = CONVENTION.get(ch, set()) | {ch}
    syl = primary(ch)
    same = inv.get(syl, set())
    near = set().union(*(inv.get(s, set()) for s in tw_near(syl)))
    tone = lazy_pinyin(ch, style=Style.TONE3)[0]
    out = {k: [] for k in KINDS}
    for c in sorted(same - bad):
        if t2s(c) == t2s(ch):
            continue
        same_tone = lazy_pinyin(c, style=Style.TONE3)[0] == tone
        out['homophone-tone' if same_tone else 'homophone-notone'].append(c)
    out['near-tw'] = [c for c in sorted(near - bad) if t2s(c) != t2s(ch)]
    return out


# --- items ---------------------------------------------------------------------------------

def read_sentences(tsv):
    import csv
    out, seen = [], set()
    freq, pairs = collections.Counter(), collections.Counter()
    with open(tsv, encoding='utf-8', newline='') as f:
        for row in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE):
            s = (row.get('sentence') or '').strip()
            if s in seen:
                continue
            seen.add(s)
            freq.update(c for c in s if is_han(c))
            pairs.update(s[i:i + 2] for i in range(len(s) - 1))
            if 6 <= len(s) <= 30 and all(is_han(c) for c in s):
                out.append(s)
    return out, freq, pairs


def make_items(sentences, freq, pairs, n, seed, min_count):
    import opencc
    t2s = opencc.OpenCC('t2s').convert
    inv = inventory(freq, min_count)
    rnd = random.Random(seed)
    picked = rnd.sample(sentences, min(n, len(sentences)))
    items = []
    for sid, s in enumerate(picked):
        positions = list(range(len(s)))
        rnd.shuffle(positions)
        for kind in KINDS:
            for hard in (False, True):
                for p in positions:
                    cands = substitutes(s[p], inv, t2s)[kind]
                    if hard:
                        # the substitute forms a character pair with a neighbour that the corpus has
                        # at least twice, i.e. a locally plausible word, as decoder errors usually are
                        cands = [c for c in cands if (p > 0 and pairs[s[p - 1] + c] >= 2)
                                 or (p + 1 < len(s) and pairs[c + s[p + 1]] >= 2)]
                    if cands:
                        c = rnd.choice(cands)
                        items.append({'sid': sid, 'kind': kind, 'hard': hard, 'pos': p, 'orig': s[p],
                                      'sub': c, 'sentence': s, 'corrupt': s[:p] + c + s[p + 1:]})
                        break
    return picked, items


# --- scoring -------------------------------------------------------------------------------

class Scorer:
    def __init__(self, model, device, dtype, batch):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(model)
        self.model = AutoModelForCausalLM.from_pretrained(model, dtype=dtype).to(device).eval()
        self.device, self.batch = device, batch
        # only the start tokens this tokenizer adds itself: forcing a BOS the model was not trained
        # with (Granite 4.0 with <|end_of_text|>) costs ~10 bits per character
        full, bare = self.tok('x').input_ids, self.tok('x', add_special_tokens=False).input_ids
        start = full[:len(full) - len(bare)] if full[-len(bare):] == bare else []
        self.head = start + self.tok.encode(PREFIX, add_special_tokens=False)
        pad = self.tok.pad_token_id
        self.pad = pad if pad is not None else (self.tok.eos_token_id or 0)
        self.count = 0
        self.seconds = 0.0

    def logprob(self, texts):
        """Natural-log probability of each text after the prefix, in input order."""
        torch = self.torch
        out = [0.0] * len(texts)
        order = sorted(range(len(texts)), key=lambda k: len(texts[k]))
        t0 = time.perf_counter()
        with torch.no_grad():
            for s in range(0, len(order), self.batch):
                idx = order[s:s + self.batch]
                enc = [self.head + self.tok.encode(texts[k], add_special_tokens=False) for k in idx]
                width = max(map(len, enc))
                ids = torch.full((len(enc), width), self.pad, dtype=torch.long)
                mask = torch.zeros((len(enc), width), dtype=torch.long)
                for r, e in enumerate(enc):
                    ids[r, :len(e)] = torch.tensor(e)
                    mask[r, :len(e)] = 1
                ids, mask = ids.to(self.device), mask.to(self.device)
                logits = self.model(input_ids=ids, attention_mask=mask).logits
                lp = torch.log_softmax(logits[:, :-1].float(), -1).gather(-1, ids[:, 1:, None])[..., 0]
                if not torch.isfinite(logits).all():
                    raise FloatingPointError('non-finite logits: use --dtype f32 or bf16 for this model')
                m = mask[:, 1:].clone()
                m[:, :len(self.head) - 1] = 0
                for r, v in enumerate(torch.where(m.bool(), lp, torch.zeros_like(lp)).sum(-1).tolist()):
                    out[idx[r]] = v
        if self.device == 'cuda':
            torch.cuda.synchronize()
        self.seconds += time.perf_counter() - t0
        self.count += len(texts)
        return out


def wilson(k, n, z=1.96):
    if n == 0:
        return None, None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return 100 * p, 100 * (c - h), 100 * (c + h)


def tokenizer_stats(tok, texts):
    chars = sum(len(t) for t in texts)
    tokens = sum(len(tok.encode(t, add_special_tokens=False)) for t in texts)
    han = sorted({c for t in texts for c in t if is_han(c)})
    multi = sum(1 for c in han if len(tok.encode(c, add_special_tokens=False)) > 1)
    return {'chars_per_token': chars / tokens, 'han_types': len(han), 'han_multi_token_pct': 100 * multi / len(han)}


def score(a):
    import opencc
    import torch
    torch.set_num_threads(a.threads)
    t2s = opencc.OpenCC('t2s').convert
    data = json.load(open(a.items, encoding='utf-8'))
    sentences, items = data['sentences'], data['items']
    dtype = {'f16': torch.float16, 'bf16': torch.bfloat16, 'f32': torch.float32}[a.dtype]
    if a.device == 'cuda':
        torch.cuda.reset_peak_memory_stats()
    t0 = time.perf_counter()
    sc = Scorer(a.model, a.device, dtype, a.batch)
    load_s = time.perf_counter() - t0
    simp = [t2s(s) for s in sentences]
    out = {'model': a.model, 'device': a.device, 'dtype': a.dtype, 'threads': a.threads, 'load_s': load_s,
           'params': sum(p.numel() for p in sc.model.parameters()),
           'tokenizer': {'traditional': tokenizer_stats(sc.tok, sentences),
                         'simplified': tokenizer_stats(sc.tok, simp)}}
    lp_orig = sc.logprob(sentences)
    chars = sum(len(s) for s in sentences)
    out['bits_per_char'] = -sum(lp_orig) / math.log(2) / chars
    lp_simp = sc.logprob(simp)
    differ = [i for i, (s, t) in enumerate(zip(sentences, simp)) if s != t]
    k = sum(1 for i in differ if lp_orig[i] > lp_simp[i])
    out['script'] = {'n': len(differ), 'traditional_preferred': wilson(k, len(differ))}
    lp_bad = sc.logprob([it['corrupt'] for it in items])
    by = collections.defaultdict(lambda: [0, 0])
    for it, lb in zip(items, lp_bad):
        ok = lp_orig[it['sid']] > lb
        tag = 'hard' if it.get('hard') else 'random'
        for key in (f"{it['kind']}/{tag}", f'all/{tag}'):
            by[key][0] += ok
            by[key][1] += 1
    out['homophone'] = {key: {'n': n, 'accuracy': wilson(k, n)} for key, (k, n) in by.items()}
    tw_texts = [c.format(tw) for tw, _ in VOCAB for c in CARRIERS]
    cn_texts = [c.format(cn) for _, cn in VOCAB for c in CARRIERS]
    lt, lc = sc.logprob(tw_texts), sc.logprob(cn_texts)
    m = len(CARRIERS)
    wins = sum(1 for i in range(len(VOCAB)) if sum(lt[i * m:(i + 1) * m]) > sum(lc[i * m:(i + 1) * m]))
    out['vocabulary'] = {'n': len(VOCAB), 'taiwan_preferred': wilson(wins, len(VOCAB))}
    out['speed'] = {'sentences': sc.count, 'ms_per_sentence': 1000 * sc.seconds / sc.count, 'batch': a.batch}
    out['peak_gpu_mib'] = torch.cuda.max_memory_allocated() / 2**20 if a.device == 'cuda' else None
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ('model', 'bits_per_char', 'homophone', 'script', 'vocabulary',
                                          'speed')}, ensure_ascii=False))


def fmt(t):
    return '–' if t is None or t[0] is None else f'{t[0]:.1f} [{t[1]:.1f}, {t[2]:.1f}]'


def report(paths):
    cols = [f'{k}/{t}' for t in ('random', 'hard') for k in KINDS + ('all',)]
    print('| model | params | chars/token (trad / simp) | Han >1 token % (trad / simp) | bits/char | '
          + ' | '.join(cols) + ' | script trad % | vocab TW % | ms/sentence |')
    print('|' + '---|' * (9 + len(cols)))
    for p in paths:
        r = json.load(open(p, encoding='utf-8'))
        t, s = r['tokenizer']['traditional'], r['tokenizer']['simplified']
        h = r['homophone']
        print(f"| {r['model']} ({r['device']}, {r['dtype']}) | {r['params'] / 1e6:.0f}M | "
              f"{t['chars_per_token']:.2f} / {s['chars_per_token']:.2f} | "
              f"{t['han_multi_token_pct']:.0f} / {s['han_multi_token_pct']:.0f} | {r['bits_per_char']:.2f} | "
              + ' | '.join(fmt(h[k]['accuracy']) if k in h else '–' for k in cols)
              + f" | {fmt(r['script']['traditional_preferred'])} | "
              f"{fmt(r['vocabulary']['taiwan_preferred'])} | {r['speed']['ms_per_sentence']:.1f} |")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('items')
    p.add_argument('tsv')
    p.add_argument('out')
    p.add_argument('--sentences', type=int, default=800)
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--min-count', type=int, default=20,
                   help='a substitute must occur this often in the TSV\'s sentences (default 20)')
    p = sub.add_parser('score')
    p.add_argument('model')
    p.add_argument('items')
    p.add_argument('out')
    p.add_argument('--device', default='cpu')
    p.add_argument('--dtype', default='f32')
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--batch', type=int, default=8)
    p = sub.add_parser('report')
    p.add_argument('outs', nargs='+')
    a = ap.parse_args(argv)
    if a.cmd == 'items':
        sentences, freq, pairs = read_sentences(a.tsv)
        picked, items = make_items(sentences, freq, pairs, a.sentences, a.seed, a.min_count)
        with open(a.out, 'w', encoding='utf-8') as f:
            json.dump({'seed': a.seed, 'min_count': a.min_count, 'sentences': picked, 'items': items}, f,
                      ensure_ascii=False)
        c = collections.Counter(f"{it['kind']}/{'hard' if it['hard'] else 'random'}" for it in items)
        print(f'{len(picked)} sentences, {len(items)} items', dict(c), file=sys.stderr)
    elif a.cmd == 'score':
        score(a)
    else:
        report(a.outs)


if __name__ == '__main__':
    main()
