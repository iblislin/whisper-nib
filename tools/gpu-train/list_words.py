#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): which words would a person write into a word list, to be understood better? A trial list held whole
sentences and words like 「往前」 and 「晚餐」. Nobody lists those: the model writes them right without help.

  list_words.py --word-counts COUNTS --cedict CEDICT --out WORDS

Writes the dictionary words that may stand on a list, one for each line, with a tab and their class:

  name     CC-CEDICT writes every reading with a capital: a place, a person, a work
  rare     a technical noun of three characters or more outside the commonest 20,000 words of the counts, by its end or by the field
           that CC-CEDICT names: 「能量守恆」, "(physics)"
  plain    another noun that is rare in the counts. An encyclopaedia seldom has everyday words (「下午茶」), so rare there is not
           rare in speech: never listed
  common   a commoner noun: never listed

CC-CEDICT does not say which words are nouns. A word is taken for one when no meaning of it is a verb ("to ..."), an
adjective, an adverb or a phrase by the look of the English. `is_name` and `is_term` judge what is in no dictionary: a
label that is a name and nothing else, and a Latin word.

Origin: CC-CEDICT (MDBG and volunteers, CC BY-SA 4.0); the counts are of the Chinese Wikipedia (CC BY-SA 4.0), written in
Taiwan's characters and words by OpenCC and cut into CC-CEDICT's words. ORDINARY and the endings of names were written here.
"""
import argparse
import collections
import gzip
import re
import sys

HAN = "\u3400-\u9fff"
COMMONEST, TOO_COMMON, NAMES_FROM = 20000, 5000, 300      # ranks in the counts: rare from the first, no list word below the second
NO_NOUN = re.compile(
    r"\((?:adv|adj|coll|interj|prep|conj|pron|particle|idiom|verb|suffix|prefix|bound form|literary|slang|greeting|expression)"
    r"|^\(?(?:to|very|see also|not|no|be|is|in|at|on|by|from|with|without|when|if|as|also|still|all|every|each|some|this|that|such|how|what|which"
    r"|who|why|where|one|two|more|most|many|much|just|only|either|or|and|of|it|it's|he|she|you|your|we|i|my|let|please|excuse|may|can|have"
    r"|half|last|next|same|other|another|good|bad|so|too|for|like|than|until|since|after|before|during|out|up|down|over|under|between"
    r"|today|tonight|tomorrow|yesterday|now|then|here|there|[a-z]+ly)\b"
    r"|\(of |[!?]|^(?:variant|old variant|erhua|abbr) "
    # a meaning that is adjectives and nothing else: 精準 "accurate; exact", 遼闊 "vast; extensive"
    r"|^(?:[a-z-]+(?:ful|ous|ive|ic|ical|ed|able|ible|ish|less|ate|ing|ary|ent|ant|al|free|y)|sweet|exact|precise|extreme|genuine|whole|entire"
    r"|related|clear|new|old|big|small|vast|mellow|abrupt|abundant|deep|cold|warm|hot|dark|strong|weak|quick|slow|rich|poor|pure|smart|calm|sad)(?:;|,|$)", re.I)
NO_NOUN_HAN = re.compile(
    "[什有沒不很太個這那某每幾剛啊嗎呢吧嘛囉你我罷]|^[一兩二三]|的$|^(?:週|星期|禮拜)|^(?:大橋|市中|西方|老是|日本人|中國人|美國人|外國人)$|^[泰義日美中]式$|^[多違感英內在的攸全依缺無好難隨]|[性點處步時]$|^(.)\\1$|^[一二三四五六七八九十百千零]+$|^(?:昨|今|明|前|後)[天晚年日]$"
    # festivals; 「中美」 and 「日方」; peoples
    "|節$|^[中日美韓英法德俄臺台][中日美韓英法德俄臺台方]$|^[華洋]人$|^[東西]?[南北]部$")
TERM_END = re.compile("(?:主義|定律|定理|效應|方程|方程式|函數|演算法|神經|細胞|分佈|係數|電路|協定|學習|系統|矩陣|共振|守恆|失調|[率酸鈣鈉鉀鹽炎症素酶癌])$")
FIELD = re.compile(r"\([^)]*\b(?:comput|chem|physics|medic|math|bio|anatom|geolog|astronom|electr|engineer|linguist|econom|financ|law|legal|psycholog|philosoph"
                   r"|statistic|genetic|pharmac|artificial intelligence)\w*[^)]*\)", re.I)
# "Tom (name)": 「湯姆」 alone names nobody, and in 「湯姆克魯斯」 it is a piece
NO_NAME_SENSE = re.compile(r"\w \(name\)|^\(name\) \w|^(?:January|February|March|April|May|June|July|August|September|October|November|December)\b|\b\w*day\b|festival|(?:north|south)(?:east|west)\w* part|side$|month|week|language|surname|dynasty|used in|abbr\. for|variant", re.I)
NAME_END = re.compile(
    "(?:路|街|巷|橋|站|線|區|里|村|鄉|鎮|縣|市|寺|廟|宮|山|溪|湖|島|港|院|館|廳|局|署|園|交流道|隧道|公路|大道|道路|機場|大學|國小|國中|高中"
    "|中心|市場|廣場|大樓|公所|教會|車隊|公司|協會|基金會|步道|鐵道|古道|車道|水庫|瀑布|溫泉|夜市|商圈)$")
# characters and words of a sentence, not of a name
NO_NAME = re.compile(
    "[的了是在我你他她它們這那有不就也都要會可以和與很沒去來說把被讓給嗎吧呢啊走過到看找開往從先再又才請想做吃住買賣叫問用寫拍每某哪誰何幾第個條"
    "則跟對更最太好多少該將等為只因所但而且或如並及於前後左右內外旁側時能帶座針]|決定|聯絡.*城|連結|調動|鄰近|隆重|積極|無限|製作|反動")
# English that nobody lists; a lecture's own terms stay
ORDINARY = set("""abuse action actor add address amazing based best big billion bird block broke call case cat class code column corporation curve curves
    eigen example exp expert feed frame generation graph hour image implementation inner label learning machine max mean module node norm normal normalize
    notation root sample score soft standard station term tree variational window accuracy algorithm binary bug former forgetting hack law miss nips
    problem process results survey yeah
 come connected connection consistency conversion copy
    critical curiosity cycle data deadline deep default demonstrate demonstration does dot element error exceptions fat field fine fit fold foreign
    forward freestyle fully function general god growing hat head her hidden how's hundred hungry information input internal it's key kind knowledge
    language leap learn lifelong line local map match maximize million minimize minimizing model modeling modest much negative nineteen noisy noun
    open optimize output over paper parameter parameters passing patch pattern picking plus point popular positive powerful private product
    progressive public rate relationship row sauce saw say setting seven shaping sharing shift size small social soy space speaker square start
    state step structure study sum support surface tagging task ten testing thank that's thought train training transform unknown update value voice
    want warm weight weights what's wise woo work worth wouldn't zero
    additive ambiguous app apple application applications apply artifisial bag bar behavior care channel cite classes cloning coloumn compacting
    complexity component computation conditional conference confessed constant constrain context continuous cool dependent detail detection
    dimension distribution dog dominant edge enter environment equation even factor fancy feature features flexibility flexible floater focus forget
    format formulation frames framework funtion gem global guide handcrafted handle hard hey high homework ingeneral issue item iteration landscape layer
    level linear load low-dimensional mas matrix memory middle millisecond min mismatch nature network networks object objects observation operator optimal
    pair penny performance position positional power prediction prime profile pseudo query random range real really reference rescale resource
    reward rotation route scale scaling scenarios scheduling selective self sense sentence sequence sheldon show shuffle skip solution somehow somewhat
    sparse spring strime supervised switch t-shirt tips title trajectories unlabeled unpaired unsupervised variable variarional video visualize word words
    zoo aegan cos cpg echotron exp-3 filter1 filter2 filter3 filter4 gtp-3 puipui seq2seq's seq2seq2seq serendipitous sin tilde wij agan scaler regularization-based""".split())
# Terms of more than one word that people use as they stand, read out of the lectures' phrases. A run of Latin words that is none of them
# is "relu sigmoid" or "supervised learning train": only a term inside it counts.
FIXED = {" ".join(t.split()) for t in """receptive field, learning rate, error surface, saddle point, gradient descent, gradient ascent, local minima, local minimum,
    local maxima, local maximum, global minima, batch size, batch normalization, layer normalization, feature normalization, power normalization, layer norm,
    reward function, reward shaping, sparse reward, critical point, deep learning, machine learning, lifelong learning, reinforcement learning,
    inverse reinforcement learning, imitation learning, curriculum learning, continual learning, supervised learning, unsupervised learning,
    semi-supervised learning, self-supervised learning, structured learning, multi-task learning, sigmoid function, hard sigmoid, loss function,
    activation function, relu function, neural network, deep network, deep neural network, recurrent neural network, convolutional neural network, graph neural network,
    progressive neural networks, progressive networks, fully connected network, fully-connected network, fully connected layer, feed forward network, residual network,
    residual net, residual connection, convolutional layer, hidden layer, output layer, self-attention layer, catastrophic forgetting, piecewise linear,
    model bias, training data, testing data, training loss, testing loss, validation loss, eigen value, eigen vector, mean square error, root mean square error,
    root mean square, mean absolute error, inner product, dot product, one-hot vector, zero vector, feature vector, data augmentation, positional encoding,
    positional vector, feature map, standard deviation, sequence to sequence, benchmark corpora, benchmark corpus, weighted sum, kernel size,
    sentiment analysis, seq2seq model, domain knowledge, normal distribution, uniform distribution, gaussian distribution, word embedding, voice conversion,
    speech translation, back translation, pos tagging, sequence labeling, attention matrix, attention score, self attention, multi-head attention,
    multi-head self-attention, truncated self-attention, max pooling, min pooling, selective synaptic plasticity, gradient episodic memory, linear model,
    generative model, cycle consistency, google colab, learning rate decay, learning rate scheduling, adaptive learning rate, behavior cloning,
    early stopping, covariate shift, internal covariate shift, cross validation, n-fold cross validation, zero padding, big bird, moving average, conditional gan,
    dual gan, progressive gan, rectified linear unit, question answering, ntu cool, hyper parameter, ian goodfellow, turing nlg, alpha go, anomaly detection,
    cookie monster, generative adversarial network, object detection, positive definite, negative definite, video prediction, parameter sharing,
    hessian matrix, latent representation, discrete latent representation, natural language processing, computer vision, drug discovery, cross entropy,
    switch transformer, mini batch, support vector machine, pseudo label, pseudo labeling, noun phrase, random variable, efficient transformers, upper bound,
    long range arena, multi-class classification, multi-label classification, rnn transducer, natural log, memory replay, logistic regression, oriol vinyals,
    learning without forgetting, end to end, syntactic tree, public leaderboard, private leaderboard, unconditional generation, social network""".split(",")}
CODE = re.compile(r"[a-z]{1,5}\d+(?:x\d+)?|\w+--\w+|wx\d|xx\w+", re.I)      # e128, w31, x64x3, nn--kh: read out from a formula


def is_name(text, kinds={}):
    """A label that is a name and nothing else, by its end: 「國立臺北教育大學」. With `kinds` also what begins with a name of the
    dictionary: 「前鎮交流道」."""
    return bool(text not in NOT_LISTED and re.fullmatch(f"[{HAN}]{{3,10}}", text) and NAME_END.search(text) and (
        not NO_NAME.search(text) or any(kinds.get(text[:k]) == "name" for k in range(2, len(text)))))


def is_term(word):
    return word.lower() not in ORDINARY and not (CODE.fullmatch(word) and word.lower() == word)


# read in the samples: pieces of 「大英博物館」, 「哈利波特」 and 「新細明體」, an ordinary noun, three names read out in a row, and two names that Taiwan
# writes otherwise (普丁, 北韓)
NOT_LISTED = {"大英", "哈利", "細明體", "自行車道", "彩虹龍門關渡大橋", "普京", "北朝鮮"}


def terms_in(run):
    """The terms of a run of Latin words: the word itself when it stands alone, else the longest known terms in it."""
    words = run.split()
    if len(words) == 1:
        return words if is_term(words[0]) else []
    out, i = [], 0
    while i < len(words):
        n = next((n for n in range(min(4, len(words) - i), 1, -1) if " ".join(words[i:i + n]).lower() in FIXED), 0)
        out += [" ".join(words[i:i + n])] if n else []
        i += n or 1
    return out


def kind_of(word, senses, rank):
    """'name', 'rare', 'plain', 'common' or None. `senses`: [(pinyin, meaning)] of CC-CEDICT; `rank`: 0 is the commonest word."""
    if not senses or word in NOT_LISTED or NO_NOUN_HAN.search(word):
        return None
    if all(p[:1].isupper() for p, _ in senses):
        return "name" if rank >= NAMES_FROM and not any(NO_NAME_SENSE.search(m) for _, m in senses) else None
    if rank < TOO_COMMON or any(NO_NOUN.search(m) for _, m in senses):
        return None
    if rank < COMMONEST:
        return "common"
    return "rare" if len(word) > 2 and (TERM_END.search(word) or any(FIELD.search(m) for _, m in senses)) else "plain"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--word-counts", required=True)
    ap.add_argument("--cedict", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    senses, count = collections.defaultdict(list), {}
    with gzip.open(a.cedict, "rt", encoding="utf-8") as f:
        for line in f:
            found = re.match(r"(\S+) \S+ \[(.*?)\] /(.*)/", line)
            if found:
                senses[found[1]] += [(found[2], m) for m in found[3].split("/") if not m.startswith("CL:")]
    with open(a.word_counts, encoding="utf-8") as f:
        for line in f:
            part = line.rstrip("\n").split("\t")
            if line[0] != "#" and re.fullmatch(f"[{HAN}]{{2,8}}", part[0]):
                count[part[0]] = int(part[1])
    kinds = {w: kind_of(w, senses.get(w), i) for i, w in enumerate(sorted(count, key=lambda w: (-count[w], w)))}
    kinds = {w: k for w, k in kinds.items() if k}
    if not kinds:
        raise SystemExit("no words: is one of the files empty?")
    with open(a.out, "w", encoding="utf-8") as f:
        f.writelines(f"{w}\t{k}\n" for w, k in kinds.items())
    print(f"{len(kinds)} of {len(count)} words may stand on a list: {dict(collections.Counter(kinds.values()))}")
    return 0


def read_kinds(path):
    with open(path, encoding="utf-8") as f:
        return dict(line.rstrip("\n").split("\t") for line in f)


if __name__ == "__main__":
    sys.exit(main())
