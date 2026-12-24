#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): one form for the few characters that our labels write in two ways, the form that the program writes.

  one_form.py --mix MIX --out MIX2 --summary S.json [--off]

1,534 of the labels had 台 and 1,844 had 臺. A label with 台 whose word stands on a list as 臺 teaches not to follow the list, and a list
with 台 would say "this is spoken". PAIRS holds only characters that mean the same and that postprocess.convert_keeping changes too;
its whole conversion also changes words (文件 to 檔案) and names (甲后線 to 甲後線), so it is not used here. The words around 台
were read: KEEP names those in which 台 is right by itself. The old label stays beside the new one as `label_before`; --off copies
the list as it is. Prints counts only.
"""
import argparse
import collections
import json
import re
import sys

from build_train_mix_r4 import read_jsonl, write_jsonl

PAIRS = {"台": "臺", "裏": "裡", "爲": "為", "祕": "秘", "污": "汙"}
# forms of address, old names of places, and a person who writes the name so
KEEP = ("兄台", "台端", "台啟", "台鑒", "台甫", "台照", "台駕", "天台山", "天台宗", "台州", "郭台銘")
# Labels that a conversion from Simplified characters has damaged although they were Traditional: 「晴空萬裡」. All public labels were searched for the
# characters that such a conversion writes, and these are the wrong places that were read. Whole pieces only: 「萬裡」 alone is right in 「千萬裡面」.
# No conversion runs over a label, a list or a text here; OpenCC's t2s only compares.
DAMAGED = {"參選裡長": "參選里長", "晴空萬裡": "晴空萬里", "裡奧納托": "里奧納托", "公路水裡玉山": "公路水里玉山", "而不是隻靠": "而不是只靠", "還是隻讓": "還是只讓",
           "有隻發錯": "有只發錯", "濃鬱": "濃郁", "範律師": "范律師", "範老師": "范老師", "準許": "准許", "甲後線": "甲后線", "後豐大橋": "后豐大橋",
           "後豐交流道": "后豐交流道"}
# Labels written wrong by the people who wrote the sentences, and a few Simplified or old characters. Found in two ways: pairs that no word covers and
# that make a common word with another character of the same sound (the first 330 were read), and rare characters that no word covers (all 843 read).
# Only what is certain: 「老樹企鵝烏鴉」 and 「training data e」 (e is the error of a formula) are said so.
MISWRITTEN = {"非州": "非洲", "統冶": "統治", "民冶": "民治", "政冶革命興社會革命": "政治革命與社會革命", "政冶": "政治", "不平的精砷": "不平的精神", "新彊": "新疆", "化過裎中": "化過程中",
              "所幫肋": "所幫助", "極權玫治": "極權政治", "一昧地": "一味地", "一昧的": "一味的", "仿間還": "坊間還", "栩詡如生": "栩栩如生", "瓦愣紙": "瓦楞紙", "醃制": "醃製",
              "燒不到癢處": "搔不到癢處", "成果丶議題": "成果、議題", "身份証": "身份證", "活力和靭性": "活力和韌性", "什麽": "什麼", "先説": "先說", "値得": "值得", "羡慕": "羨慕",
              "白居易诗集": "白居易詩集", "内": "內", "綫": "線"}
REPAIRS = {**DAMAGED, **MISWRITTEN}
_KEEP = re.compile("|".join(sorted((*KEEP, *REPAIRS), key=len, reverse=True)) + "|[" + "".join(PAIRS) + "]")


# Names of the lectures as people write them. lecture_case.py gives the capitals that its tables are sure of; these are names whatever the sentence
# is. The other clips' texts, from which decoys come, had them small beside our labels (bert 23 times, BERT 6): a list would have told by the spelling what is spoken.
NAMES = """Adam Adagrad AlexNet BERT BigGAN CycleGAN CIFAR-10 COVID-19 ELMo ERNIE GAN GNN GoogLeNet GPT Hessian IBM ICML iCaRL IRL JudgeBoi Megatron Microsoft PackNet RAdam
    Realtek ReLU RMSProp RNN RWalk SGAN Transformer Transformers VAE VQVAE
    API Asian BatchNorm CNN CPG Echotron EWC FC GEM GitHub Google ImageNet Jewish Linformer ML NIPS NumPy Performer PhD PM2 Python Reformer RMS RNNs Sheldon
    Switchboard T5 TA VGG Wolowitz""".split() + [          # the second group: words that were small everywhere, all 859 read. Not `ai`: it is a formula's a_i too
    "Alpha Go", "Big Bird", "Cookie Monster", "Efficient Transformers", "Gaussian", "Google Colab", "Ian Goodfellow", "Long Range Arena", "NTU COOL", "Oriol Vinyals", "POS tagging",
    "Progressive GAN", "RNN Transducer", "Switch Transformer", "Turing NLG"]
_SMALL = {n.lower(): n for n in NAMES}
_NAME = re.compile(r"(?<![A-Za-z0-9\-])(?:" + "|".join(sorted(map(re.escape, _SMALL), key=len, reverse=True)) + r")(?![A-Za-z0-9])")


def one_form(text):
    return _KEEP.sub(lambda m: REPAIRS.get(m[0]) or PAIRS.get(m[0], m[0]), text)


def names_right(text):
    """The names of the lectures with their capitals; only what stands there in small letters is changed. For public texts, never for the user's own."""
    return _NAME.sub(lambda m: _SMALL[m[0]], text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--off", action="store_true")
    a = ap.parse_args(argv)
    rows, changed, by = read_jsonl(a.mix), collections.Counter(), collections.Counter()
    if any("segments" in r for r in rows):
        raise SystemExit("joined rows are made from the rows that this step has written, not the other way round")
    for r in rows if not a.off else ():
        new = one_form(r["text"])
        new = new if r["src"] == "user" else names_right(new)
        if new != r["text"]:
            by[r["src"]] += 1
            changed.update({f"{x} {y}" for x, y in zip(r["text"], new) if x != y})
            r.update(text=new, label_before=r["text"])
    write_jsonl(a.out, rows)
    out = {"on": not a.off, "labels changed": sum(by.values()), "by source": dict(by),
           "labels by pair": {k: n for k, n in changed.items() if not k.isascii()}, "letters made capitals": sum(n for k, n in changed.items() if k.isascii()),
           "labels with a word that keeps 台": sum(any(w in r["text"] for w in KEEP) for r in rows)}
    with open(a.summary, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
