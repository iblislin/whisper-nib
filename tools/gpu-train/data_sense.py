#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The gate `.claude/rules/training-data-sense.md` asks for: does the training list teach something sensible?

Every other gate asks "is it built as designed". This one counts, from the finished list and its side file of
prompts, in what share of the uses a part HELPS: a listed word is said, the text really came before, two
sentences in one window belong together. The limits stand in a file of their own, written before the list is
built. The status is 0 only when every number is inside its limits.

It does not trust the builder: whether a word is said, whether a text is the real one and whether a decoy sounds like
something said are found again here, from the strings, the lectures' own order and the recording times.

  data_sense.py --mix M --prompts P --lectures MANIFEST --judged SETS --cedict F --limits L.json --out counts.json
  data_sense.py --mix M --old-prompts HOTWORDS TERMS ...    a list up to r8: the prompts as the trainer draws them

Prints counts only.
"""
import argparse
import collections
import functools
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "src")]
import lecture_case  # noqa: E402
from build_train_mix_r4 import read_jsonl  # noqa: E402
from list_words import is_name, is_term, read_kinds  # noqa: E402

HAN = "\u3400-\u9fff"
MARKS = "。？！.?!，,、；;：:"
PLACE = 12                  # letters that find a passage in a lecture
LONG_TEXT = 60              # characters: a text before that is longer should be speech that goes on


@functools.lru_cache(maxsize=1)
def _one_script():
    from opencc import OpenCC
    return OpenCC("t2s").convert


@functools.lru_cache(maxsize=200000)
def one_script(text):
    return _one_script()(text)


def bare(text):
    return re.sub(r"[\W_]", "", text).lower()


def spoken(word, text):
    if re.search(f"[{HAN}]", word):
        return word in text
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(word.lower()) + r"(?![A-Za-z0-9])", text.lower()) is not None


def in_both(label, prior, word=""):
    """Do label and text have six characters or Latin words in a row in common, others than in the shared word?"""
    runs = []
    for text in (label, prior, word):
        u = re.findall(rf"[a-z0-9](?:[a-z0-9'\-])*|[{HAN}]", text.lower())
        runs.append({" ".join(u[i:i + 6]) for i in range(len(u) - 5)})
    return bool((runs[0] & runs[1]) - runs[2])


def old_prompts(rows, hotwords, terms, seed=0, share=0.5):
    """The uses of a list up to r8, with the trainer's own functions."""
    import train_lora_r32 as t
    vocabulary, live = t.load_term_vocab(hotwords, terms), t.load_live_text(hotwords)
    for i, r in enumerate(rows):
        kind, x = t.prompt_kind(r["audio"], share, seed), {"row": i, "use": 0, "ts": t.is_timestamp_row(r["audio"], 0.5, seed)}
        if kind == "terms":
            x["list"] = [w.strip() for w in t.make_term_list_text(vocabulary, r["audio"], seed, live_text=live).split(",")]
        elif kind == "prev":
            x["text"] = rows[t.pick_prev_index(i, rows, seed)]["text"]
        yield x


class Truth:
    """What really came before a row: from the lectures' own numbering and the recordings' own times."""

    def __init__(self, rows, manifest):
        self.lecture = collections.defaultdict(dict)
        for r in read_jsonl(manifest):
            lecture, n = lecture_case.clip_of(r["audio"])
            self.lecture[lecture][n] = one_script(bare(r["text"]))      # a prompt may have 臺 for the 台 of a label
        self.own = {}
        for r in rows:
            if r["src"] == "user":
                self.own[os.path.basename(r["audio"])] = one_script(bare(r["text"]))
        self.names = sorted(self.own)
        self.speech, self.places = [], collections.defaultdict(list)      # each lecture as one string, and where its pieces begin
        for clips in self.lecture.values():
            whole = "".join(clips[n] for n in sorted(clips))
            for i in range(len(whole) - PLACE + 1):
                self.places[whole[i:i + PLACE]].append((len(self.speech), i))
            self.speech.append(whole)

    def goes_on(self, prior):
        """Is the text one passage of a lecture, speech that goes on and no sentences side by side?"""
        text = one_script(bare(prior))
        return any(self.speech[n].startswith(text, i) for n, i in self.places.get(text[:PLACE], ()))

    def before(self, row):
        """The letters of what came before (about 400 of them), '' when nobody knows."""
        audio, src = row.get("first_audio", row["audio"]), row.get("joined_from") or row["src"]
        out = ""
        if row["src"] == "joined" and "first_audio" not in row:         # r8's own joined rows do not say what they begin with
            return out
        if src == "ntuml":
            lecture, n = lecture_case.clip_of(audio)
            while n - 1 in self.lecture[lecture] and len(out) < 400:
                n -= 1
                out = self.lecture[lecture][n] + out
        elif src == "user" and os.path.basename(audio) in self.own:
            for name in reversed(self.names[:self.names.index(os.path.basename(audio))]):
                if len(out) >= 400:
                    break
                out = self.own[name] + out
        return out


def exact_sound(lexicon, word, text):
    """`word` has the very sound, tones too, of other characters in `text`."""
    if not re.fullmatch(f"[{HAN}]{{2,4}}", word):
        return False
    for reading in lexicon.span_readings(word):
        for i in range(len(text) - len(word) + 1):
            part = text[i:i + len(word)]
            if part != word and all(any((x.syllables[0], x.tones[0]) == want for x in lexicon.char_readings(c))
                                    for c, want in zip(part, zip(reading.syllables, reading.tones))):
                return True
    return False


def count(rows, uses, truth, judged=(), lexicon=None, names=(), kinds={}, size=None, passes=1.5):
    """kinds: {word: class} of list_words.py. size(text): its tokens; then also the loss learned under a prompt that cannot help."""
    rounds, spent = 0, functools.lru_cache(maxsize=None)(lambda t: size(t) + 1) if size else None      # the label and its end; a prompt has no loss
    labels = {bare(r["text"]) for r in rows if r["src"] != "joined"} - {""}
    c, by, names = collections.Counter(), collections.defaultdict(collections.Counter), [bare(w) for w in names]
    c["labels with a name that judges the model"] = sum(any(w in bare(r["text"]) for w in names) for r in rows)
    c["prompts with a name that judges the model"] = c["listed words that are a whole label and no name"] = 0
    judged = [bare(t) for t in judged if len(bare(t)) >= 6]
    lengths, seen, forms = collections.defaultdict(list), collections.defaultdict(set), collections.defaultdict(collections.Counter)
    before, items, near = {}, collections.Counter(), collections.Counter()
    c["made texts with six in a row of the label"] = c["listed Latin words that the label writes otherwise"] = c["listed Latin words that other public labels write otherwise"] = 0
    spelled = collections.defaultdict(set)
    for r in rows:
        if r["src"] != "user" and r.get("joined_from") != "user":
            for u in re.findall(r"[A-Za-z][A-Za-z0-9'\-]+", r["text"]):
                spelled[u.lower()].add(u)
    c["listed words that are said in another spelling"] = c["texts called shared that share no name, term or rare noun"] = 0
    for x in uses:
        r = rows[x["row"]]
        text, src, listed, prior = r["text"], r.get("joined_from") or r["src"], x.get("list") or [], x.get("text") or ""
        c["uses"] += 1
        s = by[src]
        s["uses"] += 1
        c["none"] += not listed and not prior
        c["both"] += bool(listed and prior)
        s[("none", "list", "text", "both")[bool(listed) + 2 * bool(prior)]] += 1
        c["prompts with a name that judges the model"] += any(w in part for part in (bare(prior), *map(bare, listed)) for w in names)
        joined = r["src"] == "joined"
        c["joined uses"] += joined
        c["joined uses with time stamps"] += joined and x["ts"]
        c["joined uses with a time stamp at every seam"] += joined and x["ts"] and len(r.get("segments", ())) == r["pieces"]
        if r["src"] == "user":
            seen[r["audio"]].add((tuple(listed), prior, x["ts"]))
        if listed:
            here = [w for w in listed if text and spoken(w, text)]
            c["lists"] += 1
            s["lists"] += 1
            c["lists with a said word"] += bool(here)
            s["lists with a said word"] += bool(here)
            c["listed words"] += len(listed)
            c["listed words that are said"] += len(here)
            lengths["words of a list"].append(len(listed))
            # an answer given away: the list holds the label itself
            most = max((len(bare(w)) for w in here), default=0) / max(1, len(bare(text)))
            s["lists with the whole label"] += most >= 1
            s["lists with half of the label or more"] += most >= .5
            for w in here:                                      # the same for each said word
                s["said words"] += 1
                s["said words that are the whole label"] += bare(w) == bare(text)
                s["said words that are half of the label or more"] += 2 * len(bare(w)) >= len(bare(text))
            c["listed words that are said in another spelling"] += sum(
                w not in here and re.search(f"[{HAN}]", w) is not None and one_script(w) in one_script(text) for w in listed)
            # Latin letters: the row's own label writes the word as the list does, and so do all other public labels
            c["listed Latin words that the label writes otherwise"] += sum(w not in text for w in here)
            c["listed Latin words that other public labels write otherwise"] += sum(
                u not in spelled.get(u.lower(), (u,)) for w in listed for u in re.findall(r"[A-Za-z][A-Za-z0-9'\-]+", w)) if src != "user" else 0
            items.update(set(listed))
            near.update(x.get("near", ()))
            form = "mostly Latin" if 2 * sum(not re.search(f"[{HAN}]", w) for w in listed) > len(listed) else "mostly Chinese"
            s[f"lists, {form}"] += 1
            s[f"lists with a said word, {form}"] += bool(here)
            for w in listed:
                script = "Chinese" if re.search(f"[{HAN}]", w) else "Latin"
                s[f"listed words, {script}"] += 1
                s[f"listed words that are said, {script}"] += w in here
                forms[form, w in here][script] += 1
                kind = "Latin" if not re.search(f"[{HAN}]", w) else \
                    {"name": "names", "rare": "rare nouns", "plain": "commoner nouns", "common": "commoner nouns"}[kinds[w]] if w in kinds else \
                    "names" if is_name(w, kinds) else "other"
                c[f"listed words, {kind}"] += 1
                c[f"listed words that are said, {kind}"] += w in here
                c["listed words that are a whole label and no name"] += kind == "other" and bare(w) in labels
            if lexicon is not None and text:
                alike = sum(exact_sound(lexicon, w, text) for w in listed if w not in here)
                c["lists with a word that sounds exactly like something else that is said"] += alike > 0
                c["listed words with exactly the sound of something else that is said, more than one or not on purpose"] += (
                    alike - (alike > 0 and x.get("list_kind") == "same"))
        if prior:
            c["texts"] += 1
            s["texts"] += 1
            if x["row"] not in before:
                before[x["row"]] = truth.before(r)
            real = len(bare(prior)) >= 4 and one_script(bare(prior)) in before[x["row"]]
            # a name, a term or a rare noun: 「花錢」 in both does not help
            common_piece = not real and any(spoken(p, prior) and (kinds.get(p) in ("name", "rare") or is_name(p, kinds) or not re.search(f"[{HAN}]", p) and is_term(p))
                                            for p in pieces(text))
            shared = common_piece and x.get("text_kind") == "shared"
            c["texts called shared that share no name, term or rare noun"] += x.get("text_kind") == "shared" and not common_piece
            if len(prior) > LONG_TEXT and not real:
                s["long unrelated texts"] += 1
                s["long unrelated texts that are speech"] += truth.goes_on(prior)
            c["unrelated texts that share a word by chance"] += common_piece and not shared
            c["texts that really came before"] += real
            s["texts that really came before"] += real
            c["texts that share a word"] += bool(shared)
            s["texts that help"] += bool(real or shared)
            c["texts that help"] += bool(real or shared)
            c["texts with a judged sentence"] += any(j in bare(prior) for j in judged) if judged else 0
            # six characters or Latin words in a row in both, but for the shared word: there the model could copy instead of listening
            word = x.get("shared") or ""
            run = in_both(text, prior, word if word and spoken(word, text) and spoken(word, prior) and len(word) <= 20 else "")
            made = "real" if x.get("text_kind") == "real" else "made"
            c[f"{made} texts"] += 1
            c[f"{made} texts with six in a row of the label"] += run
            s[f"{made} texts"] += 1
            s[f"{made} texts with six in a row of the label"] += run
            c["texts that hold the whole label"] += len(bare(text)) >= 3 and bare(text) in bare(prior)
            lengths["characters of a text"].append(len(prior))
            if r["duration"] < 5:
                c["texts on clips under 5 s"] += 1
                c["texts of 150 characters or more on clips under 5 s"] += len(prior) >= 150
                if not real and not shared:
                    c["unrelated texts on clips under 5 s"] += 1
                    c["unrelated texts of 150 characters or more on clips under 5 s"] += len(prior) >= 150
        if size:
            rounds, tokens = max(rounds, x["use"] + 1), spent(text)
            helps_text = bool(prior) and (real or shared)
            for who in (c, s):
                who["loss tokens"] += tokens
                who["loss tokens under a list without a said word"] += tokens if listed and not here else 0
                who["loss tokens under a text that does not help"] += tokens if prior and not helps_text else 0
        if "ids" in x:
            lengths["tokens of a prompt"].append(len(x["ids"]))
            c["prompts over 223 tokens"] += len(x["ids"]) > 223
            c["prompts that begin as whisper.cpp's do"] += x.get("style") == "whisper.cpp"
            c["prompts"] += 1
    out = {"counts": dict(c), "by source": {k: dict(v) for k, v in by.items()}}
    part = {"list: rows of 100 with a said word": ("lists with a said word", "lists"),
            "list: words of 100 that are said": ("listed words that are said", "listed words"),
            "text: of 100 that help": ("texts that help", "texts"),
            "text: of 100 that really came before": ("texts that really came before", "texts"),
            "no prompt: uses of 100": ("none", "uses"), "list and text together: uses of 100": ("both", "uses"),
            "joined: uses of 100": ("joined uses", "uses"),
            "joined with time stamps: of 100 with one at every seam": ("joined uses with a time stamp at every seam", "joined uses with time stamps"),
            "clips under 5 s: of 100 unrelated texts, 150 characters or more": (
                "unrelated texts of 150 characters or more on clips under 5 s", "unrelated texts on clips under 5 s"),
            "list: rows of 100 with a word that sounds exactly like another that is said": (
                "lists with a word that sounds exactly like something else that is said", "lists"),
            "begun as whisper.cpp's: prompts of 100": ("prompts that begin as whisper.cpp's do", "prompts")}
    share = {k: round(100 * c[a] / c[b], 3) if c[b] else None for k, (a, b) in part.items()}
    long = collections.Counter()
    for r in rows:
        if r["duration"] >= 15:
            long[r.get("joined_from") or r["src"]] += r["duration"]
            long["joined"] += r["duration"] * (r["src"] == "joined")
            long["all"] += r["duration"]
    share["rows of 15 s or more: hours of 100 that are joined"] = round(100 * long["joined"] / long["all"], 3) if long["all"] else None
    # one corpus, read in one way: its two parts count as one voice, and stand beside it
    one = by.get("cv17", collections.Counter()) + by.get("cv25", collections.Counter())
    long["Common Voice"] = long["cv17"] + long["cv25"]
    for s, v in sorted({**by, **({"Common Voice": one} if one else {})}.items()):
        for kind in ("none", "list", "text", "both"):
            share[f"{s}: uses of 100, {kind}"] = round(100 * v[kind] / v["uses"], 3)
        share[f"{s}: hours of 100 in rows of 15 s or more"] = round(100 * long[s] / long["all"], 3) if long["all"] else None
        if s != "nonspeech":
            share[f"{s}: texts of 100 that really came before"] = round(100 * v["texts that really came before"] / v["texts"], 3) if v["texts"] else None
            share[f"{s}: texts of 100 that help"] = round(100 * v["texts that help"] / v["texts"], 3) if v["texts"] else None
            share[f"{s}: lists of 100 with a said word"] = round(100 * v["lists with a said word"] / v["lists"], 3) if v["lists"] else None
            share[f"{s}: long unrelated texts of 100 that are speech that goes on"] = \
                round(100 * v["long unrelated texts that are speech"] / v["long unrelated texts"], 3) if v["long unrelated texts"] else None
            for what in ("the whole label", "half of the label or more"):
                share[f"{s}: of 100 said words, {what}"] = \
                    round(100 * v[f"said words that are {what}"] / v["said words"], 3) if v["said words"] else None
                share[f"{s}: of 100 lists with a said word, with {what}"] = \
                    round(100 * v[f"lists with {what}"] / v["lists with a said word"], 3) if v["lists with a said word"] else None
        for form in ("mostly Latin", "mostly Chinese"):
            share[f"{s}: lists of 100, {form}"] = round(100 * v[f"lists, {form}"] / v["lists"], 3) if v["lists"] else None
            share[f"{s}: lists of 100 with a said word, {form}"] = \
                round(100 * v[f"lists with a said word, {form}"] / v[f"lists, {form}"], 3) if v[f"lists, {form}"] else None
        for script in ("Latin", "Chinese"):
            share[f"{s}: listed words of 100 that are said, {script}"] = \
                round(100 * v[f"listed words that are said, {script}"] / v[f"listed words, {script}"], 3) if v[f"listed words, {script}"] else None
    for form in ("mostly Latin", "mostly Chinese"):
        for here, what in ((True, "said"), (False, "not said")):
            n = forms[form, here]
            share[f"lists {form}: words of 100 that are Latin, {what}"] = round(100 * n["Latin"] / sum(n.values()), 3) if n else None
    share["the commonest listed word: lists of 100 that have it"] = round(100 * max(items.values()) / c["lists"], 3) if items else None
    share["the commonest word that sounds alike: of 100 of them"] = round(100 * max(near.values()) / sum(near.values()), 3) if near else None
    for who, v in (("", c), *((f"{s}: ", v) for s, v in by.items())):
        n = v["real texts"]
        share[f"{who}real texts of 100 with six in a row of the label"] = round(100 * v["real texts with six in a row of the label"] / n, 3) if n else None
    if size:
        for what in ("a list without a said word", "a text that does not help"):
            share[f"loss tokens under {what}: of 100"] = round(100 * c[f"loss tokens under {what}"] / c["loss tokens"], 3)
            c[f"loss tokens under {what}, whole training"] = round(c[f"loss tokens under {what}"] * passes / rounds)
            for s, v in by.items():
                share[f"{s}: loss tokens under {what}, of 100 of all"] = round(100 * v[f"loss tokens under {what}"] / c["loss tokens"], 3)
        c["loss tokens, whole training"] = round(c["loss tokens"] * passes / rounds)
        out["counts"].update(c)
    classes = ("names","Latin", "rare nouns", "commoner nouns", "other")
    for what in ("that are said", "that are not said"):
        n = {k: c[f"listed words that are said, {k}"] if what == "that are said" else c[f"listed words, {k}"] - c[f"listed words that are said, {k}"] for k in classes}
        for k in classes:
            share[f"listed words {what}: of 100, {k}"] = round(100 * n[k] / sum(n.values()), 3) if sum(n.values()) else None
    said = [v for s in ("Common Voice", *(set(by) - {"cv17", "cv25"})) if (v := share.get(f"{s}: lists of 100 with a said word")) is not None]
    share["lists of 100 with a said word: the most of a voice less the least"] = round(max(said) - min(said), 3) if said else None
    speech = [r for r in rows if r["text"].strip()]
    seams = sum(r["pieces"] - 1 for r in rows if r["src"] == "joined")
    hours = collections.Counter()
    for r in rows:
        hours[r["src"] == "joined"] += r["duration"] / 3600
    share["joined: hours of 100"] = round(100 * hours[True] / sum(hours.values()), 3)
    glued = re.compile(f"[{HAN}][A-Za-z0-9]|[A-Za-z0-9][{HAN}]")
    english = [w for r in rows if (r.get("joined_from") or r["src"]) == "ntuml" for w in re.findall(r"[A-Za-z]{2,}", r["text"])]
    copies = collections.Counter(r["audio"] for r in rows if r["src"] == "user")
    out["counts"].update({"rows": len(rows), "seams": seams, "hours": round(sum(hours.values()), 2),
                          # a seam that glues, not a label that is written so (「宅D」); without `segments` nobody can tell them apart
                          "joined rows with Han and Latin glued": sum(
                              any(glued.search(a[2][-1] + b[2][0]) for a, b in zip(r["segments"], r["segments"][1:])) if r.get("segments")
                              else bool(glued.search(r["text"])) for r in rows if r["src"] == "joined"),
                          "lecture words": len(english), "lecture words with a capital": sum(any(ch.isupper() for ch in w) for w in english),
                          "rows that end in a mark": sum(r["text"].strip()[-1] in MARKS for r in speech),
                          "of these the user's voice": sum(r["text"].strip()[-1] in MARKS and (r.get("joined_from") or r["src"]) == "user" for r in speech),
                          "user clips": len(copies), "user clips, copies": max(copies.values(), default=0)})
    if seen:
        share["user clips: different prompts and modes for one clip, mean"] = round(sum(map(len, seen.values())) / len(seen), 3)
    out["shares"] = share
    out["lengths (10 %, median, 90 %, most)"] = {k: [sorted(v)[int(q * (len(v) - 1))] for q in (.1, .5, .9, 1)] for k, v in lengths.items()}
    return out


def pieces(text):
    """Every piece of a label that could be the shared word: Latin words, runs of 2 to 10 characters."""
    out = set(re.findall(r"[A-Za-z][A-Za-z0-9'\-]{2,}", text))
    for run in re.findall(f"[{HAN}]+", text):
        out |= {run[i:i + n] for n in range(2, 11) for i in range(len(run) - n + 1)}
    return out


def limits_of(limits):
    """The limits that always hold, and those of each choice in `recipe`: {"joined": 0.04} takes limits["joined"]["0.04"]."""
    out, recipe = dict(limits["limits"]), limits.get("recipe", {})
    if "joined" in recipe and "short_windows" in recipe and bool(recipe["joined"]) != bool(recipe["short_windows"]):
        # short windows alone leave out passages of long sound, and joined rows alone have nothing to repair (#145)
        raise SystemExit("joined rows and short windows go or stay together")
    if "lists" in limits and "lists" not in recipe:
        raise SystemExit("the recipe does not say which lists: most limits belong to that choice")
    if recipe.get("lists") != recipe.get("texts") and (recipe.get("lists"), recipe.get("texts")) != ("idle", "helping"):
        # the shares of uses are those of both together: one kind of list with another kind of text needs a set of its own, written before it is counted
        raise SystemExit(f"no limits for lists {recipe.get('lists')} with texts {recipe.get('texts')}")
    for name, choice in recipe.items():
        if name in limits:
            if not limits[name].get(str(choice)):
                raise SystemExit(f"no limits for {name} {choice}")
            out.update(limits[name][str(choice)])
    return out


def judge(result, limits):
    """[(name, value, low, high, inside)]; a number that is not there is outside."""
    out = []
    for name, (low, high) in limits_of(limits).items():
        value = result["shares"].get(name, result["counts"].get(name))
        out.append((name, value, low, high, value is not None and (low is None or value >= low) and (high is None or value <= high)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--prompts", help="the side file of row_prompts.py")
    ap.add_argument("--old-prompts", nargs=2, metavar=("HOTWORDS", "TERMS"))
    ap.add_argument("--lectures", required=True)
    ap.add_argument("--judged", required=True, nargs="+", help="manifests of the judging sets")
    ap.add_argument("--list-words", help="the dictionary words that a person would list (list_words.py)")
    ap.add_argument("--base-model", help="its tokenizer; then also the loss tokens under a prompt that cannot help")
    ap.add_argument("--names", nargs="*", default=[], help="JSON with `said` and `decoy`: the names that judge the model")
    ap.add_argument("--cedict")
    ap.add_argument("--limits", required=True)
    ap.add_argument("--passes", type=float, default=1.5, help="how often the training reads each row, in the mean")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if bool(a.prompts) == bool(a.old_prompts):
        ap.error("give --prompts or --old-prompts")
    rows = read_jsonl(a.mix)
    lexicon = None
    if a.cedict:
        from whisperwriter.homophone_candidates import load_cedict
        lexicon = load_cedict(a.cedict)
    size = None
    if a.base_model:
        from transformers import WhisperTokenizerFast
        tokenizer = WhisperTokenizerFast.from_pretrained(a.base_model)
        size = lambda t: len(tokenizer.encode(t, add_special_tokens=False))  # noqa: E731
    names, kinds = set(),read_kinds(a.list_words) if a.list_words else {}
    for path in a.names:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        names |= {*data["said"], *data["decoy"]}
    uses = read_jsonl(a.prompts) if a.prompts else old_prompts(rows, *a.old_prompts)
    result = count(rows, uses, Truth(rows, a.lectures), [r["text"] for path in a.judged for r in read_jsonl(path) if r.get("text")], lexicon, names, kinds, size, a.passes)
    with open(a.limits, encoding="utf-8") as f:
        limits = json.load(f)
    verdict = judge(result, limits)
    result["limits"] = [dict(name=n, value=v, low=lo, high=hi, inside=ok) for n, v, lo, hi, ok in verdict]
    result["recipe"] = limits.get("recipe", {})                 # the training reads it here, so that it is the one that was judged
    result["passed"] = bool(verdict) and all(ok for *_, ok in verdict)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    for name, value, low, high, ok in verdict:
        print("ok     " if ok else "OUTSIDE", f"{name}: {value} (limits {low} to {high})")
    print("DATA SENSE OK" if result["passed"] else "DATA SENSE FAILED")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
