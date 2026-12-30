# The candidate list for everybody (#275): design

For 0.5.0. Nothing of it lands before 0.4.0 is final. Related: #242 (the list), #224 (the personal dictionary), #229 (language models and
the costs of sounds), #274 (packed downloads), #62.

**[M]** = measured for this document on 2026-12-24; **[E]** = an estimate.

## Decided before, not reopened here

- Everybody gets the list in 0.5.0. Everything runs on the user's computer.
- No automatic correction. The list never changes text by itself, and one key undoes a choice.
- The dictionary is CC-CEDICT, with its attribution, in a compact form of our own.
- Word cutting also serves the personal dictionary.
- The n-gram gets a reader of our own and is an optional download. No code of KenLM is used.
- A user without the n-gram gets the list ordered by how common the words are, with an offer to download the model (the maintainer,
  2026-12-24).

## What the first measurement says

Section "How a list is measured" has the rule. The figures of today's engine, double click, a new user without corrections, on the `test`
part (2,442 wrong places) [M]:

| Ranking | Homophones: right word in the first 3 | All wrong places: in the first 5 | Seconds saved per place | Clicks on a right word that select too much |
|---|---:|---:|---:|---:|
| sound only (what 0.4.0 has) | 26.4 % [23.2, 29.8] | 19.5 % | −0.80 | 13.9 % |
| trigram, 63 MB | 59.8 % [55.5, 64.3] | 36.0 % | −0.39 | 1.7 % |
| 4-gram, 249 MB | 65.3 % [61.4, 69.5] | 37.5 % | −0.34 | 1.5 % |

Three things follow, and they shape the design:

1. **Without a model the list is not good enough.** Three of four homophones are not in the first three, and one click in seven on a right
   word selects more than the word. "Works, but could be better" is not true.
2. **The frequency of the words doubles it.** One byte per word in the dictionary file (0.12 MB) puts 53.3 % of the homophones of `dev` into
   the first three instead of 26 % [M]; on `test` it is 42.4 % (part (f)).
3. **Almost half of the wrong places have another sound** (47 %: 1,151 of 2,442). Today's list can never have the right word there. The
   costs of confusion of #229 bring some of them in, but the first form of them also pushes right words out, so there is no table to ship
   yet (part (d)).

### Two figures, and which one a user feels

The issue says "about 80 % in the first three"; the table above says 65 %, and the experiment of #229 says 33 % in the first five. They do
not contradict each other. They have different denominators:

| Denominator | Whose errors | 4-gram | In the first |
|---|---|---:|---:|
| homophones only | the maintainer's 93 corrections, without learning (#229) | 78.5 % | 3 |
| homophones only | Common Voice, r8, quiet: 160 places | **78.1 %** [71.6, 84.5] | 3 |
| homophones only | the same, with noise at 5 and 0 dB | 76 % | 3 |
| homophones only | FormosaSpeech, r6: old names, rare words | 58.3 % [53.7, 63.2] | 3 |
| **every** Han place, 1 to 4 characters | Common Voice, r8, quiet and noise: 1,109 places | 33.8 % (#229: 33.5 %) | 5 |

- **For the same kind of error both sources give the same figure.** What differs is how many errors are homophones: 41 % of these 1,109
  places (noise makes other sounds), against 84 % of the replaced Han characters in the maintainer's dictations (#62).
- **The span is not the reason.** A click and an exact selection differ by half a point (33.8 and 33.3 %).
- **What a user feels** per wrong Chinese word that is clicked in an ordinary dictation: about two of three in the first three (0.84 × 0.785
  = 66 %) [E]. Over *everything* that is wrong in a dictation it is about two of five (0.53 × 0.785 = 42 %) [E], because English words,
  left-out and added words have no list.
- So a help text must not say "80 %". The real share on corrections can be counted by the maintainer: `candidate_hit_rate.py` already prints
  `han_substitutions` beside the homophones.

## Parts

New modules are in `src/whispernib/`. "Order" is the order to build them.

| Part | Module | On disk | In memory | Order |
|---|---|---:|---:|---:|
| (a) compact dictionary | `lexicon.py`, `tools/build_lexicon.py` | 2.4 MB | about 3 MB | 1, built |
| (b) word cutting | `word_cutting.py` | – | – | 2, built |
| (i, j) attribution | licence files, 「關於」 page | – | – | with 1 |
| (g) personal dictionary | `personal_dictionary.py`, `text_words.py` | – | – | 3; whole words built, frequent words off |
| (e) n-gram reader | `char_ngram.py`, `tools/build_char_ngram.py` | 50 MB (trigram) | 2.3 MB, and the pages in use | 4, built |
| (f) ranking | `homophone_candidates.py`, `word_frequency.py` | – | – | 5; 5a, the order without a model, built |
| (c, d) sound costs, only if judged good | `sound_costs.py`, a table file | under 300 KB | under 2 MB [E] | 6 |
| (i) download and removal | `candidate_model.py` | – | – | 7 |
| (h) the window | `ui/correction_panel.py`, `ui/widgets/candidate_popup.py` | – | – | 8 |

Each step keeps the tests of the step before, and `tools/candidate_measure.py` on `dev` must not get worse. The list stays in developer mode
until step 8, so a half-built state is never in front of a user. Steps 3, 4 and 6 do not need each other and can change places. Step 6 can
fall away without harm to the others.

### (a) The compact dictionary

`Lexicon` today: 117,114 words, 87 MB, 1.9 s to load [M]. All characters are in the Basic Multilingual Plane, so a character is two bytes.

**Built** (2026-12-24). One file, `lexicon-1.bin` (the 1 is the version): a fixed part (magic `WNLEXICN`, version, length of the head,
CRC-32), a head in JSON (the date and the SHA-256 of the CC-CEDICT file, the notice, the syllables, the places of the blocks), then the
blocks, all little-endian. The docstring of `lexicon.py` is the full description.

| Block | Content | Size [M] |
|---|---|---:|
| words 1 to 4 | per length: the words sorted, each as **one number** (16 bits per character), so that `bisect` compares numbers in C | 620 KB |
| beyond | per word one u16: how many readings the words before it have beyond one each; this gives its first reading | 234 KB |
| readings | per reading one u16 per character: the number of the toned syllable (1,560 of them) | 575 KB |
| flags, lines | per word one byte: offered or not, number of dictionary lines up to 127 | 117 KB |
| frequency | per word one byte: how common it is, in steps of 1/8 nat; left out when there are no counts | 117 KB |
| sound index | the offered words as u32, sorted by their merged syllables | 443 KB |
| fused index | the same for the two-character words by their fused syllable | 204 KB |
| head | syllables, merged keys, places | 43 KB |

2,353,736 bytes; less than the 3 to 5 MB that were expected. No hash table: a look-up is a binary search in a memory map. The Zhuyin parts
of (d) are not in it: they follow from the text of the syllable. The questions a reader may ask are the class `Words`; both forms answer it:

    class CompactLexicon(Words):
        def __init__(self, source): ...          # a path (mapped) or bytes; checks version and lengths
        def __contains__(self, word) -> bool     # touches only the word blocks
        def lines(self, word) -> int             # today's `senses`
        def frequency(self, word) -> float       # nats; 0.0 for the most common word; None without counts
        def readings_of(self, word) -> list      # today's Reading tuples
        def words_of(self, key) -> list          # today's `index[key]`
        def fused_words(self, key) -> list       # today's `fused1[key]`
        def is_offered(self, word) -> bool

- **Time** [M]. Opened in 0.7 ms. One question: is it a word 0.8 µs (0.2 in the dict), its readings 2.0 µs (0.4), the words of a sound 9.4
  µs (0.3). A whole list: see (b).
- **Memory** [M]. 2.4 MB after opening and 3.3 MB after three lists, against 82 MB.
- **It ships** (2026-12-26, #373): `src/whispernib/lexicon-1.bin`, with the frequencies of the mixed `s2tw` counts, 2,353,904 bytes. `lexicon.SHIPPED` names the file
  and the CC-CEDICT it was made from; the same input gave the same bytes again. `homophone_candidates.lexicon_path` is the one place that says where the file lies. Only when
  the shipped one is missing or damaged does the program make one from a downloaded CC-CEDICT, without frequencies.
- **Tests.** Over the whole CC-CEDICT, `tools/build_lexicon.py check`: 0 answers differ for every word, reading, line count, one neighbour
  of each word, every key of both indexes and every pair of merged syllables. In the suite the same comparison runs over a made-up
  dictionary, because CC-CEDICT is not in the repository. A cut file, another version and a wrong length are refused. Two builds from one
  input are the same bytes. `Lexicon` stays as the reference and as what the builder reads.
- **Frequency** comes from the text that the n-gram is made of: Chinese Wikipedia, dump of 2026-12-01, converted with OpenCC (CC BY-SA 4.0,
  the licence of the dictionary). `segment` cuts it; 401 million words were counted, 108,856 of the 117,114 occur [M]. Its reader is
  `word_frequency.py`, part (f).

### (b) Word cutting

`word_cutting.py` takes `segment`, `MEASURED`, `dictionary_word`, `is_han` and `unit_at` out of `homophone_candidates.py`. It asks the
dictionary only for `word in lexicon` and `lexicon.lines(word)`, so the readings are never read from the disk. Its two readers import it and
not each other.

- **Built** (2026-12-24). The module imports nothing else of the program. `homophone_candidates` hands its names on, so its readers did not
  change.
- Time: 81 characters in 0.36 ms with the compact dictionary, 0.19 ms before [M]. A click on the GUI thread cuts at most 81 characters.
- Same result as before: the pinned examples, and the same cuts of 10,000 public sentences (352,598 characters) as the code before step 1.
- A whole list with the 4-gram, the same 2,000 clicks: 6.5 ms in the median and 17 ms at 95 %, with the old dictionary 4.5 and 11 ms [M]. If
  a slow computer needs it, the answers by sound can be kept for the length of one list.
- The frequency as a better tie-break than the number of dictionary lines is a later experiment, judged against the ICU figure of
  `candidate_hit_rate.py --node`. It is not part of the move.

### (c) Candidates from the sound

As today: same toneless syllables, the Taiwan mergers, two syllables run together. That list stays the first part of every list.

**What #229 found** (`homophone-sound-costs.md`; judged once on 1,109 places of 701 speakers): with costs the right word is in the first
five in 40.8 % instead of 33.3 %, +7.5 [+3.9, +11.1]; with a double click +3.5 [−0.2, +7.0]. But of the 406 errors that today's list can put
right, 38 fell out of the first five and 4 came in. The condition "no loss" was not met. **So no table ships with this design.**

**The first thing to try in step 6:** today's first *m* rows stay where they are, and the words that only the costs find come below them. On
the first half of that data *m* = 3 gave +11.6 [+7.6, +15.9] and +0.5 [−5.2, +6.4] for the errors of today's list. The idea came after the
second half was seen, so only the reserved clips can judge it.

    def near_words(lexicon, costs, span, limit, most) -> [(word, cost)]
    def below(today, more, keep=3) -> suggestions       # `more` never changes the first `keep` rows

- The cost of a word is the sum over its characters. An unchanged character costs nothing.
- Every word of the length is compared at once with numpy (95 % of the queries under 26 ms on one core of a server). A way without numpy:
  for each character the syllables below the limit, and their ranges in the sound index.
- Fused syllables stay as they are. They are rare: 9 of 2,442 places [M].

**Built, a small form of it** (2026-12-26, #406): 卡住 for 卡出. One syllable of the selected text may differ in aspiration, and only when that text is no word
(`close_sounds.NARROW`). No numpy, no file.

**Changed by the maintainer on 2026-12-29:** the tenth row stands next to the word, before the nine and not behind them.

**Changed by the maintainer on 2026-12-29 (#543): up to three close words among the nine rows,** only in the narrow case below (the text is no word, only
aspiration differs). Each takes the place of a fused row, the weakest first. They stand last, best first, without the limit of 2 nats. No other row gives way, nor a fused
word that the person wrote, taught or chose. Row 0 keeps its rule, and its word is not there twice.

- **The guard: no right word may leave the list.** Old list against new, trigram, nine rows as shown:

  | | lists | changed | right in the nine, before / after | lost | won | lost from the first five |
  |---|---|---|---|---|---|---|
  | the maintainer's corrections, same sound, selected | 103 | 1 | 94 / 94 | 0 | 0 | 0 |
  | the same, any sound, selected | 171 | 4 | 94 / 94 | 0 | 0 | 0 |
  | public `dev`, selected | 13,325 | 691 | 5,601 / 5,604 | 0 | 3 | 0 |
  | public `dev`, a click | 19,307 | 646 | 6,010 / 6,011 | 0 | 1 | 0 |
  | public `test`, selected | 1,634 | 110 | 692 / 693 | 0 | 1 | 0 |
  | public `test`, a click | 2,346 | 66 | 738 / 738 | 0 | 0 | 0 |

- **The gain on real errors is small:** 5 right words in 36,612 public lists. The reason for the rows is the report from daily use. Of its 13 invented sentences with 初音, 注音 is in the
  list in 12, before in 5.
- **No price for a tone that differs too.** On 43 invented errors in 86 sentences, prices of 0.75, 1.5 and 3 nats put no right word into the first three and none out of them (77 of 86
  with each), so by the rule written before there is none.
- **Time:** the same (mean 19.0 ms for each list, old and new by turns).

**Added on 2026-12-30 (#543): the counted exchanges, both ways, for every selection** (`close_sounds.ALWAYS`: s/c, q/x, l/r, an/en, ong/ou). Reason: 實作 was heard as 持作 and
not offered, although s/c is a counted exchange. In 0.6.0 the list has pages, so there is room.

- **Selection that is a word:** up to three of them are the LAST rows of the list (25 to 27 of a full one). Page 1 and row 0 stay as they are, which is what the judgement of
  2026-12-26 below was about. Fused rows behind page 1 make room, then the last rows. No word of the person does.
- **Selection that is no word:** they join the aspirated words, in one order by the gain in the sentence. First row 0, then up to three rows of page 1 in the place of fused ones, then the last rows.
- **Counted by a rule written before,** each pair on top of the ones before it. 182 invented cases (drawn words, one sentence each), and the public `dev` lists (32,632, selected and clicked):

  | | own new cases offered (before: 2 of 182) | right words that come into `dev`'s lists / leave them | right words of the same sound that leave page 1 |
  |---|---|---|---|
  | s/c | 63 of 64 | 118 / 6 | 0 |
  | + q/x | 48 of 48 | 235 / 6 | 0 |
  | + l/r | 22 of 23 | 326 / 6 | 0 |
  | + an/en | 23 of 23 | 473 / 11 | 0 |
  | + ong/ou | 24 of 24 | 607 / 11 | 0 |

- **What page 1 gets is small:** on `dev` 48 right words come to it, 5 leave it. All 5 are close words that better ones push to the last rows. 554 of the 607 come in where a word was selected, so on
  the last rows: two pages away in a full list.
- `dev` is a part of the speech on which the exchanges were counted, so it favours them. The invented cases are common words with a fitting sentence: real errors are harder.
- **Row 0 without the right word** on a selected wrong place: 2.3 % before, 4.3 % after (limit 33.3 %).
- **Time:** 1.02 and 1.03 times (a selection, a click); the control, old against old, 1.00 and 0.99.

**Decided by the maintainer on 2026-12-26: a tenth row, the key 0.** (The nine rows: changed by the paragraph above.) The nine rows are exactly those of the list without close sounds. At most ONE close word stands
behind them, a little apart, and only when it is clearly better than the selected text. The first form put close words among the nine rows. It broke the fifth condition
of #229 (below), and that was found only after `test` had been opened.

**Judged once on 2026-12-26: six more exchanges, counted ones (`close_sounds.PRICES`), did NOT pass and are not offered.** The data: 200 recordings of FormosaSpeech that no model
of ours had decoded, written down by r7.1 q6_k, 694 wrong places. The rule was written before, and the program was frozen. Trigram:

| | narrow case only (it ships) | with the counted exchanges | limit |
|---|---|---|---|
| A. lists whose nine rows or selection changed | 0 of 5,462 | 0 of 5,462 | 0 |
| B. the row on right text, a click / a selected word | 0.05 / 0.00 % | 0.84 / 0.62 % | 5 % |
| C. the row on a wrong place without the right word, a click / a selected word | 4.21 / 5.74 % | 14.25 / 16.64 % | 33.3 % |
| D1. it holds the right word, when it is there | 2 of 80 | 2 of 247 | not below row 9: 6 of 1,605 |
| D2. the ordinary tenth word would be right in the same lists | 0 of 80 | **2 of 247** | **fewer than D1** |
| D3. places that no row of the nine puts right | 2 | **2** | **5** |

- **The narrow case is thin.** The row held the right word in 2 of 80 lists. D was no condition for it, because it rests on a report from daily use and not on a count.
- The counted exchanges added no right word: both places come from the narrow case.
- **The fall from `dev` is not explained.** There the row with both kinds was right in 6.70 % of its lists, here in 0.81 % [0.10, 2.89]; the narrow case 5.48 % and 2.50 % [0.30, 8.74].
- The data are weak in one point: read passages, a kind of speech that `dev` has too. They say little about dictation.
- The result is final for this form. The 200 recordings are used up.
- By word frequency the nine rows did not change either (0 of 5,503). The row was there in 2 lists and right in 1 (narrow), 16 and 1 (with the counted ones).

What follows is the way there. "Both kinds" is the form that did not pass.

- **The table is counted** from r7.1 and r8.1, each alone, with `tools/sound_exchanges.py`; its docstring has the rule, written before the
  count. 72,646 syllables of Common Voice zh-TW, FormosaSpeech and NTUML2021; 269 and 273 cases. Six exchanges came in, said > written:
  ㄑ > ㄒ, ㄘ/ㄔ > ㄙ/ㄕ, ㄙ/ㄕ > ㄘ/ㄔ, ㄌ > ㄖ, -ong > -ou, -an > -en.
- **ㄓ > ㄔ, the example of the issue (卡住 written 卡出), did not come in:** 1 case in 6,723 for either model, no more than chance. With so few
  cases that is not proof of a rare exchange: it is "not shown".
- **When the row is there:** the sentence with the word, the price of its exchange and the user's own use of the word together gain more than 2 nats over the text as it is
  (`CLOSE_MARGIN`). The number was written down before the row was measured, and it is not tuned. The narrow case goes before a counted exchange. An order that knows neither
  the sentence nor how common words are has no such row. Close words have 200 places of their own in the call of the ranker, beside the 400: a click has 386
  replacements of the same sound in the middle.
- **Its key** is 0, its rank in the correction record 10, whatever the number of rows before it. A digit without a row, 0 or another one, closes the list and types nothing; the next digit is typed. With too little room on the
  screen it is the first row to go.
- **The narrow case, `close_sounds.NARROW`.** Its reason is the maintainer's report (卡住 written 卡出), not the count. When the text to replace has two to four
  characters and is no word, neither of the dictionary nor of the user, the pairs that differ in aspiration count too: ㄓㄔ, ㄗㄘ, ㄐㄑ, ㄅㄆ, ㄉㄊ, ㄍㄎ, both ways. The
  candidate has to be a word of the same length. The whole selection counts, not a part of it. A double click takes one character of 卡出, so the word is reached by
  dragging over both. With the trigram 卡住 is the tenth row in 8 of 10 sentences made up for it; **ordered by word frequency in none of them.**
- **Why not among the nine rows.** That form was judged once on `test` (#275 had looked at that part before, for its own lists), and `test` is used up for #406. Right words among the
  nine rows, rows 4 to 9 of the list before:

  | | asked | before | after | lost of rows 4 to 9 | won |
  |---|---|---|---|---|---|
  | counted pairs, a click, trigram | 2,346 | 738 | 744 | 2 of 156 | 8 |
  | counted pairs, a click, frequency | 2,346 | 635 | 636 | 0 of 199 | 1 |
  | counted pairs, the word selected, trigram | 1,558 | 658 | 660 | **5 of 157** | 7 |
  | narrow case, the word selected, trigram | 1,558 | 660 | 663 | 0 of 159 | 3 |
  | narrow case, the word selected, frequency | 1,558 | 635 | 635 | 0 of 210 | 0 |

  The first three rows were the same in every place. The rule decided by clicks for the counted pairs, and there the limit is kept; for a selected word it is **not** kept
  (3.2 %). On `dev` (13,325 places) the counted pairs lost 6 of 766 and won 181 with the trigram, 0 and 42 with the frequencies. So on `test` the gain is small, and so is `test`.
  Without two brakes the trigram had lost 72 of 766 on `dev`, and keeping more rows did not help.
- **The fifth condition of #229 is NOT met by the counted pairs with the trigram:** "of the errors that today's list puts right, no fewer are in the first five". Same sound, a click, first five:
  671 before and 666 after on `test`; −0.45 points [−0.96, −0.15] on `dev`. Rows 4 and 5 may hold a close word. Ordered by frequency nothing is lost. The rule of #406 did not have this
  condition: it was overlooked and found only after `test` had been opened. In places on `dev`, trigram, a click: both together lose 43 of 5,630, the narrow case alone 5.
- **The tenth row on `dev`** (rule written before; 13,325 wrong places, 19,307 clicks and 12,865 selected words, and about 2,000 places where nothing is wrong), trigram:

  | | narrow case only | both kinds | limit |
  |---|---|---|---|
  | lists whose nine rows or selection changed | 0 of 36,127 | 0 of 36,127 | 0 |
  | the row on right text, a click / a selected word | 0.30 / 0.00 % | 1.22 / 0.76 % | 5 % |
  | the row on a wrong place without the right word, a click / a selected word | 3.79 / 3.70 % | 10.81 / 11.78 % | 33.3 % |
  | it holds the right word, when it is there (row 9: 0.40 %) | 5.48 % | 6.70 % | above row 9 |
  | the ordinary tenth word would be right in the same lists | 0.55 % | 0.36 % | below |
  | places that no row of the nine puts right | 54 | 147 | 5 |

  So when the row is there, the right word is in it about once in 15 times. By word frequency it appears seldom (0.2 % of the clicks, 1.2 % of the selected words) and holds the
  right word in 42 of 193 cases; the nine rows never changed.
- **Time,** one process on one core of a busy test host (load 60), median and 95 % of the lists: a click 22.3 and 46.4 ms with the trigram (with both kinds 23.5 and 50.7), 18.3 and
  55.7 ms with the frequencies (19.7 and 62.6). On a slow computer it is not measured. The list is made on the thread `candidates` (`CorrectionPanel._candidate_work`), never on the
  thread of the window. The window goes on meanwhile, a little slower, because the worker holds the interpreter lock (the real correction panel, 2 x 400 lists, load 52): the longest
  stop during one list was 12 ms in the median and 30 ms at most, also during the longest lists (82 to 117 ms: 10 to 23 ms); without a list at most 11 ms. One key typed and painted
  took 6 to 8 ms instead of 1, 12 ms at 95 %; one key of 1,250 took 144 ms, not explained.

**Since 2026-12-29 the person's words have fixed places** (#537; `dictionary_federation.py`, which states the order): the best one in row 0, further ones from row 2, everybody's best word always
in row 1, also when it is an own one. The next part describes what was there before, a single row, and its measurement; what it says of dictionary words, of the length of a selected piece and of a piece that is an own word
already does not hold any more.

**A word of the person in the same row** (#440, for #439 too; until 0.5.0). A name that somebody added by hand was mostly not among the nine rows. The n-gram
has never seen it and puts it far down: four invented names stood at 5, 30, 35 and 197. After a double click none of them was offered, because the list then replaces one or two
characters of a wrong name.

- **When it is there.** The word has two to four Han characters and is not in our dictionary. It has the sound of a whole piece of the text, under the mergers of the list. Tones may differ.
- **The piece.** The whole selection, or, on a click, any row of two to four characters that holds the character. The row replaces its own piece, which may be longer than that of the nine rows.
- **Not there** when the piece is a word of the person already, when the word is blocked, or when one of the nine rows gives the same text.
- **At most one,** the key 0, before a close word. Of several: the longer one, the same sound without the mergers, the same tones, the later used, then by the text. Only the personal
  dictionary knows a time that can be compared; a word without one comes after a word with one.
- **No limit in nats.** The model cannot judge a name that it has never seen. What keeps the row rare is the sound of the whole piece.

Measured on development data with `tools/taught_row_measure.py`; the rule was written before the first count. 200 invented names in 200 public sentences; other invented words as the
person's; 2,000 places where nothing is wrong and half of the real errors of `dev`. Trigram:

| | 100 words | 1,000 words | limit (100 / 1,000) |
|---|---|---|---|
| lists whose nine rows changed | 0 of 24,055 | 0 of 24,055 | 0 |
| needless on right text, a click / a selected word | 0.15 / 0.00 % | 1.90 / 0.80 % | 1 / 5 % |
| needless on a real error, a click / a selected word | 0.22 / 0.05 % | 2.02 / 0.54 % | 2 / 10 % |
| the right name in a visible row, a click / selected | – | 98.8 / 98.5 % | 90 / 95 % |

**Judged once, on 2026-12-26, with the program frozen before (1b86903b): every condition passed.** 400 other invented names, 2,000 other places, the other half of the real errors.
Only the names and the places were new: the sentences had been used by earlier measurements.

| | 100 words | 1,000 words | limit (100 / 1,000) |
|---|---|---|---|
| lists whose nine rows changed | 0 of 20,101 | 0 of 20,101 | 0 |
| needless on right text, a click / a selected word | 0.30 / 0.30 % | 2.00 / 0.60 % | 1 / 5 % |
| needless on a real error, a click / a selected word | 0.38 / 0.09 % | 1.63 / 0.32 % | 2 / 10 % |
| the right name in a visible row, a click / selected | – | 97.7 / 97.2 % | 90 / 95 % |

- The weakest group are names of two characters: 90.0 % of 200 clicks (limit 85 %).
- With 5,000 words a click on right text has a needless row in 9.4 % of the lists. 210 of 216 needless rows with 1,000 words have two characters.
- The time: 16.7 ms in the median instead of 16.3, 38 ms for 95 % of the lists.
- For information: 14 of 148 dictionary words added by hand were not among the nine rows.

About both tables, with the other figures of the development data:

- **"The right name is found" is nearly true by construction:** the wrong text is made with characters of the same sound. A real recogniser also writes other sounds. What could fail were the
  needless rows.
- **The limits, and 100 words for an ordinary person, are our choice.** Nobody has counted.
- Nearly all needless rows are words of two characters: 315 of 321 with 1,000 words. With 5,000 words a click on right text has one in 9.7 % of the lists.
- Not to begin or end a piece inside a dictionary word halves the needless rows of a click, and costs names: 90.2 % instead of 98.8 %. It is not used.
- The time: 18.9 ms in the median instead of 18.5, 58 ms for 95 % of the lists, on one core of a busy test host.
- For information: 7 of 157 words that a person adds and that ARE in our dictionary were not among the nine rows. The row does not help there.

**Words that somebody taught Chewing** (#439; `input_method_words.py`). They come into the same row, as a second source of the engine, and nowhere else: not to the model, not into the
personal dictionary.

- **Off until it is switched on,** on the page 「詞庫」, tab 「我的詞」. Off, no file is opened; the page only asks whether one is there. It says how many words can be offered, never which.
- **The files are read by code of ours.** Chewing's library creates files in the folder that it opens. Known forms: `v4/user_dict.csv` (0.14, Windows since 26.11.724) and `chewing.dat` (before).
  Another form gives no words, and the page says so. The older `chewing.sqlite3` is not read and counts as "no dictionary".
- **Chewing must be able to save meanwhile.** On Windows it could not while a file was open the way Python opens it, and the word that had just been taught was lost (measured with two
  versions). So the file is opened with `FILE_SHARE_DELETE`, and a test holds it there.
- **The file is read again only when it has changed,** on the worker of the list, with rests. With 10,000 words on a fast computer: a look at an unchanged file 0.01 ms, a full
  reading about 20 ms, the index by sound 150 ms. With 100 words: 0.01, 0.4 and 2 ms.
- **No fault of the file gets out.** Broken, locked, half-written, changed while it was read, over 20 MB or over 100,000 words: no words, no error for the person, and one line in the log
  with the class of the error. `ChewingWords.terms()` and `state()` never raise. A reading that failed is tried again at the next call.
- **Not measured with the words of real people.** The numbers above are for invented words. A person may have taught many more than 100.

**Words that somebody taught Microsoft Bopomofo** (#439; `bopomofo_export.py`, `ui/bopomofo_block.py`). Beside Chewing's, joined by `input_method_words.TaughtWords`. Windows only.

- **From a file that the person exported and chose.** The input method is never asked: that disturbed the person's own typing. No file chosen: nothing is read.
- **A switch, as for Chewing** (maintainer, 2026-12-27: both alike, no heading; `ui/widgets/switch_with_line.py`). On without a file asks for one, and cancelling leaves it off. Off keeps the path and
  opens nothing. The setting `misc.bopomofo_words` is on by itself, so a path that was stored before there was a switch is used. A file that is missing, cannot be read or has another form is a red line with its name.
- **The form is known from one version** (the tool of Windows Server 2022, in the text of the module). A line that does not fit is counted and shown as a number, never guessed at.
- **The sound of the file stands alone** (`Term.sounds_only_so`), for the person taught it. Other terms keep the sounds of their characters too.
- **The tool writes into the old file.** While that looks cut, the words read before stay, until nothing has moved for 10 s. They also stay when the file is gone or cannot be opened.
- **The disk is touched by a thread of its own,** for the person chooses the place and a network drive can hang. The list waits 0.1 s at most, the window not at all.

### (d) The table of confusion costs

The best form in #229: costs of whole syllable pairs over patterns of their changed parts, and **no cost for the tone**. The file has to
carry that, and simpler forms too. It is text, `sound_costs.tsv`, UTF-8, tabs, at most 300 KB (10,643 pairs were found, 6,957 of them once).
Lines that begin with `#` are comments, except the first.

    #whispernib-sound-costs 1
    @model     whisper-turbo-zhtw-r8
    @data      Common Voice 25 zh-TW, other recognisers
    @tone      none
    @default   initial 5.5   medial 5.0   final 5.2
    @same      0.9
    pattern    initial          1.4
    pattern    initial+final    2.6
    initial    ㄙ    ㄕ    0.9
    final      ㄣ    ㄥ    1.1
    medial     ㄨ    -     2.1
    syllable   ㄙㄜ  ㄕㄜ  1.7

The numbers above only show the form; none is a result.

- **Units.** Zhuyin: `initial`, `medial` (ㄧ ㄨ ㄩ) and `final`; `-` is a part that is not there. With `@tone cost` there are also `tone` lines
  (1 to 5, 5 is neutral) and the syllables carry their tone; with `@tone none` a tone never costs anything. A filter by tone is not possible
  in the format: it lost 126 errors.
- **Meaning.** Nats: −ln P(B was written | A was said, and the character is wrong). Larger is rarer. The first column is what was **said**,
  the second what was **written**. The condition "is wrong" fits a list, because the user has pointed at an error.
- **Not symmetric.** ㄙ is written as ㄕ four times as often as the reverse (#229). There is no switch for symmetry: a symmetric table lists
  both directions.
- **The sum:** the `pattern` line of the parts that changed, plus one line for each changed part. A `syllable` line replaces the whole sum.
  The builder does all statistics and writes a `syllable` line wherever the sum is more than 0.25 nats away from its own result; the reader
  only adds.
- `@same`: the cost of a wrong character with the right syllable. It is the zero of the ranking.
- **A missing entry** takes the `@default` of its part; a missing `@default` or `pattern` means that this change is not offered. An empty
  table gives the same syllables only.
- **No table, or one that cannot be read:** today's list, and one line in the log. A higher version counts as "cannot be read"; an unknown
  `@` line is ignored.
- The engine takes a new table without a code change. `@model` goes into the correction record. In memory: 433 × 433 toneless syllables,
  under 1 MB.
- Before a table made from the output of another recogniser ships, the licence of that recogniser has to allow it (#229, open).
- Tests: the reader (each rule above), and exactly today's result without a table.

### (e) The n-gram: file and reader

A character n-gram of Wikipedia text: 0.36 million kinds of units, 4.3 million pairs, 19.9 million triples, 31.9 million groups of four.
Three layouts were compared, the third as a working draft on the real 4-gram:

| Layout | Size, 4-gram | Look-up in Python | Risk |
|---|---:|---|---|
| KenLM "probing" (hash tables) | 1,112 MB (its own estimate) | one probe per order, but its 64-bit hash of the words has to be written again | too large to download |
| KenLM "trie", quantised (today's file) | 249 MB | fields of odd bit widths, a big-integer cut for each step of the search; not measured | the layout is defined by its source, not by a document; a new version can change it |
| **ours: sorted flat arrays, quantised** | 242 MB, 139 MB packed [M] | **2.3 µs per character** [M] | we have to test it ourselves; done below |

**Our layout** is a tree in flat arrays. Level *n* holds every group of *n* units, sorted by its first *n* − 1 units and then by the last
one:

| Array | Type | Meaning |
|---|---|---|
| `word` | u16 | the last unit |
| `prob` | u8 | number of the probability in a table of 256 values for this level |
| `backoff` | u8 | the same for the back-off weight (not on the last level) |
| `begin` | a **count** (u16) per entry, and a u32 per 64 entries | how many continuations the group has; the u32 says where those of the block begin on the next level (not on the last level). An offset from the u32 would not fit into 16 bits |

- 65,535 units are kept, the most frequent; the rest are `<unk>`. This drops 0.1 % of the triples and groups of four [M]. Level 1 keeps its
  values as float32, because 256 steps are too rough there (an error up to 3.1 in log10) [M].
- **No numpy is needed.** `bisect.bisect_left(view, unit, low, high)` searches a `memoryview` of the memory map in C. numpy is pinned in
  both packages, Windows and Linux, but the reader does not have to load it.
- Time inside a whole list, median: ours 6.7 ms with the trigram and 7.9 ms with the 4-gram, KenLM's own code 3.8 and 3.4 ms [M]. The limit
  is 50 ms at 95 %; ours are at 12.5 and 14.1 ms. Together with the compact dictionary, two such runs at once: 10.1 and 12.0 ms, at 95 %
  23.9 and 29.5 ms.

**The back-off arithmetic is exact.** For the unit *w* after the context *c*₁…*c*ₖ (*k* ≤ order − 1): take the longest end of the context
for which the group with *w* exists; the result is its probability plus the back-off weights of all longer ends of the context that exist.
The reader's state is the list of the nodes of those ends, so one unit costs one search per level. The draft gives the same as KenLM on
114,979 units, half of them from shuffled sentences so that much backing off happens: largest difference 0.000001 in log10 [M].

**The test for equality** is a tool for a developer's machine, `tools/build_char_ngram.py check`, with KenLM as the reference: (1) without
quantisation, 1 million units, no difference above 0.00001; (2) with it, no difference above the sum of the step errors that the builder
writes into the head. In the suite: a model of 20 units in ARPA text, with every probability worked out by hand.

**Built** (2026-12-24, `char_ngram.py`, `tools/build_char_ngram.py`). Over 1 million units the exact form differs from KenLM by at most
0.0000013 in log10, and the quantised one stays inside its bound.

**Which file: the trigram is offered** (decided 2026-12-24). It is a download of 28 MB and 50 MB on the disk; the 4-gram is 138 and 243 MB.
On `dev` the 4-gram puts 2.4 points [1.1, 3.8] more homophones into the first three, and a 5-gram only 1.0 [0.1, 2.0] more than that [M].
The 4-gram stays possible: the reader takes any order.

**Memory of the trigram, 49.6 MB on the disk** [M, 2026-12-26, Linux, lists at real wrong places of `dev`, three runs that agree to 0.1 MB]:

| After | Our own memory, before | Our own memory, now | Pages of the file |
|---|---:|---:|---:|
| opening | 7.8 MB | 0.5 MB | 0.7 MB |
| 1 list | 7.8 MB | 0.5 MB | 3.4 MB |
| 10 lists | 8.2 MB | 0.8 MB | 43.3 MB |
| 50 lists | 8.6 MB | 1.3 MB | 47.0 MB |
| 200 lists | 9.0 MB | 2.2 MB | 47.3 MB |
| 1,000 lists | 9.3 MB | 2.3 MB | 47.3 MB |

- **The pages of the file are not our own.** They are a read-only map: the system takes them back when it needs memory, and does not write them out.
  A task manager may still count them as ours. The file was in the system's cache already, and Linux then maps the neighbours of a page too, so the
  third column is an upper figure.
- **What was our own** were 65,535 strings, their numbers and the dictionary around them. `char_ngram.Units` keeps the list as one string of bytes
  and a table of the single characters, and looks a unit up when a list asks for it. It keeps 8,192 units at most. All 65,535 numbers are the same,
  and so are 30,770 lists of `dev`, scores included.
  The time of a list, old and new by turns: 1.6 % and 1.0 % more in all (a click, a selected word), no difference in the median.
- **Closing the correction page gives nothing back:** the list has one engine for the whole program, and the map stays open until the program ends.
- **On Windows it is not measured.**

**Both are built again from the `s2tw` text** (rule written on 2026-12-24, before the run): the same dump, the same sentences, prunes and
format; only the conversion is another. The new trigram replaces the old one when, on `dev` of the new ruler, it is not worse for the
homophones in the first three (the upper end of the paired 95 % interval of new minus old is not below 0) and no condition of the list that
the old one meets breaks. The old files stay until the new ones are accepted.

    class CharNgram:
        def __init__(self, path)                  # maps the file, checks the head
        order: int
        def begin(self) -> state                  # the start of a sentence
        def nothing(self) -> state                # no context
        def step(self, state, unit) -> (log10 probability, state)

`NgramRanker` takes the place of `KenLMRanker` in the program with the same `rank`. `KenLMRanker` moves to `tools/`.

### (f) Ranking

    score = context (n-gram) + today's prior of the sound + the user's own words and corrections

- `Ranker` stays the contract, and only the ranker has to be exchanged for another model. `rank(left, right, candidates, earlier)` also gets
  the text before the sentence: the earlier segments, one on a line, and what stands before in this one, at most 500 characters. Today's
  rankers ignore it. `suggest(..., earlier=)` takes it from the caller, and `candidate_measure.py` from a field `earlier` of its rows. The
  correction window does not pass the segments before yet.
- **Without the n-gram file** `word_frequency.FrequencyRanker` orders the list (built, step 5a). A candidate is worth the most probable way
  to cut it into dictionary words, together with three characters on either side; a word's probability is its share of the counted text. So
  事 comes before 是 after 故. This counts 0.4 against the priors of the sound. All was chosen on `dev`:

| Order | Homophones, first 1 / 3 / 5 | All places, first 1 / 3 / 5 | Too wide | ms, median / 95 % |
|---|---:|---:|---:|---:|
| sound only, a click never wider | 11.1 / 23.9 / 39.5 % | 5.7 / 12.4 / 20.5 % | 0 | 2.4 / 7.1 |
| frequency, Wikipedia, weight 1 | 37.0 / 53.3 / 60.8 % | 19.2 / 27.7 / 31.6 % | 0 | 8.9 / 22.0 |
| frequency, Wikipedia, weight 0.4 | 39.2 / 55.6 / 64.0 % | 20.3 / 28.8 / 33.2 % | 0 | 8.3 / 22.0 |
| **frequency, Wikipedia + 0.2 Common Voice sentences, weight 0.4** | 39.1 / **58.6** [56.2, 61.0] / 65.0 % | 20.3 / 30.4 / 33.7 % | 0 | 8.2 / 20.8 |
| trigram | 51.2 / 68.1 / 73.3 % | 26.6 / 35.4 / 38.0 % | 1.7 % | 7.0 / 16.8 |
| 4-gram | 55.0 / 70.5 / 75.6 % | 28.6 / 36.6 / 39.2 % | 1.2 % | 7.3 / 18.1 |

  (Times: a workstation with five of these runs at once; the n-grams through KenLM.)

- **The check of the maintainer's choice.** At least 50 % of the homophones in the first three, and at most 2 % of the clicks on a right
  word that select too much. **On `test`, the second development figure, the first half fails:**

| Order, on `test` | Homophones, first three (953) | Common Voice (121) | FormosaSpeech (805) | Too wide |
|---|---:|---:|---:|---:|
| sound only | 22.4 % [19.5, 25.6] | 19.0 % | 22.4 % | 0 |
| **frequency as chosen** | **44.2 %** [40.4, 48.2] | 50.4 % [37.3, 63.8] | 42.9 % [38.8, 47.0] | 0 |
| frequency, Wikipedia alone | 44.1 % [40.4, 48.1] | 50.4 % | 43.1 % | 0 |
| trigram | 55.4 % [50.7, 60.3] | 72.7 % | 52.0 % | 2.1 % |
| 4-gram | 61.1 % [56.9, 65.8] | 76.0 % | 58.3 % | 2.1 % |

  Most of `test` is long read passages with old names. The figures go to the maintainer; nothing is switched. The reserved part decides, all
  its homophones together, the two sources also shown apart.
- **How Wikipedia fails for spoken Taiwan Chinese.** (1) It does not write what people say to each other: 你 is 145 times, 妳 17 times (11
  uses only), 得 3 times, 這邊 2,427 times, 對不對 3,066 times and 這樣子 1,311 times as frequent in a small sample of read and spoken Taiwan text
  (118,000 words) as in Wikipedia. On `dev` the word 妳 is missed at all 170 places (written 你), 牠 at 7 of 7 (他), 哪 at 7 of 12 (那), 醬 at 7 of
  7 (這樣). (2) A common one-character word often beats the right one, although the neighbours speak for the right one: 地 written 的, 仍 written
  人, 倒 written 到, 佑 written 有, 工 written 公. That is not the source; it needs the sentence, so the n-gram. (3) Words that no text has often:
  names and rare verbs (樸, 吠, 崙豐). Words that Wikipedia hardly has at all (below 0.1 in a million) are only 0.2 % of that text: the fault is
  in the shares, not in missing words.
- **A second text.** Common Voice sentences (CC0 1.0, written and read by volunteers in Taiwan), 4,186 sentences without those that are read
  in `dev`, `test` or the reserved part: +3.0 points [2.3, 3.8] on `dev`, all of it on Common Voice (+3.5) and none on FormosaSpeech (+0.4
  [−0.8, 1.6]). So part of the gain is the kind of sentence, and on `test` there is none (44.2 against 44.1 %). Taken because the rule said
  `dev` decides. Lectures (NTUML2021, licence not confirmed, for the diagnosis only): +0.5 [0.2, 0.9]. **Speeches of the Legislative Yuan
  were not counted:** they were approved for measuring only, and a frequency table that ships is more than that (question 5).
- **A fault in the text, found on 2026-12-24: OpenCC `s2twp` also exchanges words.** The Wikipedia text was converted with it, so 支持 (now
  支援), 項目 (專案), 設備 (裝置), 消息 (訊息), 聯繫 (聯絡) and 台灣 (臺灣) stand almost nowhere in it, although people in Taiwan say them every day. The
  recommended configuration of the program uses `s2tw`, so these words are in the texts of the users. Converted again with `s2tw`,
  characters only, and with the spellings of a word counted together (`build_lexicon.py pool`), the order by frequency is as good on `dev`
  (58.7 against 58.6 %; 1.4 % of its sentences are themselves changed by `s2twp`, so it cannot show the gain). **The file that ships should
  be made from the `s2tw` text. The n-grams, the trigram of 28 MB too, are trained on the `s2twp` text and should be built again before they
  are offered.**
- **What else used `s2twp`:** the language models and correctors of #229 (`lm3s`, `lm4s`, `lm5`, the LSTM, encoder and corrector files) were
  trained on the exchanged text, and its two rulers were converted in the same way, so their figures have the same fault. The live n-gram
  file of developer mode is one of them. The labels of the speech models are hardly touched: the text that r8 was trained on has 支持 127
  times and 支援 88 times. The error rates (MER, CER) convert both sides and are not touched here.
- **"Made here" loses this order.** A dictionary that the program makes on the user's computer has no counts, so the list falls back to the
  sound: 23.9 instead of 58.6 % on `dev`.
- **A click never selects more than its word without the n-gram file.** Common words alone take in a neighbour in 17 to 37 % of the clicks
  on a right word [M]. So a ranker says whether it `widens`; the order by sound alone does not either. With the n-gram today's rule stays.
  The price is small: 2.1 points of the first three, measured with the sound only.
- **Two repairs of the order with the trigram, one try** (rule written on 2026-12-24, before the run; an earlier rule with (b) alone was
  replaced before anything was run). In the drawn examples a candidate of another length often stood high and was hardly ever right (管 → 拐彎,
  你 → 哪裡), and in some the order by frequency was better than the trigram.
  - *Arms:* (a) one more cost for a candidate of another length made by two syllables run together: 1, 2, 3, 4, 6 or 10 nats on top of
    today's
    2. (b) The trigram's score + *w* × ln of the most probable cut into words, with three characters on either side (the figure of
    `FrequencyRanker` without its 0.4), *w* 0.05, 0.1, 0.2, 0.3, 0.4 or 0.6. (c) Both, with the two numbers as (a) and (b) chose them.
    Everything else stays, also that a click may widen. The trigram is the one that the rule in part (e) accepts.
  - *Choice:* on one half of `dev` (new ruler), split by the sentence that was read: SHA-256 of `275-mix:` and the sentence, first byte
    even; the most homophones in the first three, at a tie the smaller number.
  - *Report:* once on the other half, paired, 95 % by speaker: homophones and all wrong places, first three and first one; apart, the places
    whose right answer *is* of another length, with their number; the clicks on right words that select too much.
  - *Which wins:* the order of simplicity is "as it is", (a), (b), (c). An arm takes the place of the simpler one that leads only when the
    whole interval of its gain over that one, homophones in the first three, is above 0; the first one is not surely worse; and at most 2 %
    of the clicks on a right word select too much. The loss at answers of another length is shown and does not decide: these places are in
    the total already. No other form or number is tried.
  - (A speaker can stand in both halves, and the examples that gave the idea are in `dev`. So the reserved clips have the last word.)
- All constants (`PRIOR*`, `SURE_NATS`, `EXTEND_NATS`) are chosen again on `dev`, once, when (e) is there. If (d) comes later, its weight
  and limit order only the rows below the kept ones.

### (g) The personal dictionary

`docs/personal-dictionary-design.md`, "Chinese words", has the rules as built. Points 1 and 5 are built and used as soon as a dictionary
file **with word frequencies** is on the computer (without them the dictionary got worse on the public history: 我們 and 這個 came in, so such a
file is not used here); point 2 is built and **switched off**, because its rule found no number; point 4 is the next step.

1. **A corrected span becomes whole words** (built). The Han row around the change is cut with `segment`. New against the first plan: a word
   that everybody uses (more than 30 in a million, about the 5,000 most common) does not enter this way, and a word that the user really
   changed to stays when it also stands alone. Without the first rule 23 words a person came in, 我們 and 這個 among them.
2. **Frequent Chinese words** (built, off). A word enters when it stands in at least three texts, the first and the last at least a day
   apart, and the lower 95 % limit of the Poisson rate for its *n* texts is above *R* × *N* × *p* (*N* pieces in all texts, *p* the share in
   the language). A row of two to four single characters is a possible name; its *p* is the one of its rarest character.
3. **The rule for *R* gave no number** (2026-12-24, Legislative Yuan speeches, 21 speakers who choose; written down before the run). The
   target was: at most 5 % of the entries are also entries of a tenth of the other speakers.

| *R* | Entries per speaker | Shared by a tenth of the others (target 5 %) | Said again later | Among the 5,000 most common words |
|---:|---:|---:|---:|---:|
| 1 | 151 | 60.1 % | 77.7 % | 66.0 % |
| 10 | 53 | 39.4 % | 67.8 % | 25.4 % |
| 50 | 14 | 28.8 % | 63.2 % | 4.3 % |
| 200 | 4 | 21.0 % | 54.8 % | 0.0 % |
| 1000 | 1 | 30.8 % | 51.3 % | 0.0 % |

   The most shared words at a high *R* are 萊豬, 紓困, 跳電, 缺電: legislators speak about the same things in the same months. So the rule measures
   a shared subject as well as common language, and no *R* can meet it. The other 11 speakers were not looked at.

   **The second and last try** (written on 2026-12-24, before the 11 speakers were opened). The first criterion failed, because subjects
   that a parliament has in common count as common words. The new one was chosen *after* the table above was seen, and so was *R* = 50.
   Therefore it is judged on the 11 speakers whom nobody has seen, **once**. The rule: the same texts, the same first half of each speaker's
   speeches, the same frequency file (`s2tw`, spellings together, 0.2 Common Voice sentences), *R* = 50. Of all entries of the 11 speakers
   together, at most **5 %** are among the 5,000 words with the highest frequency in that file (single characters count among the 5,000).
   The share itself decides; its 95 % interval, drawn by speaker, stands beside it. *Met:* point 2 may be switched on together with the
   dictionary file that ships with frequencies. *Not met:* point 2 stays off, and there is no third try on these data. The lectures of
   NTUML2021 come after it and are reported, not judged.

   **Result: not met.** 9 of the 145 entries of the 11 speakers are among the 5,000 most frequent words: 6.2 % [2.5, 14.5]. (The 21
   speakers: 4.3 %.) So point 2 stays off (`text_words.UNUSUAL = None`), also when the dictionary file ships, and *R* is not tried again on
   these data. The interval is wide: 11 speakers with a median of 6 entries cannot tell 5 % from 6 %, and neither result would have been
   sure. The lectures, reported only: 66 entries from 4 weeks, 4.5 % among the 5,000, 68 % said again in the other 4 weeks. Another try
   needs other data, for example the maintainer's answer to question 3.
4. **The list reads the dictionary** through `terms.TermSource` (built, `own_terms.py`): its terms are candidates when their sound is near,
   with the term's weight in nats; `blocked()` words are never offered. A name that the pronunciation dictionary does not have gets its
   readings from its characters. A Latin term needs a reading in pinyin (`ke lao de`), which only the user can give; no page asks for one
   yet. The weight and the user's corrections come from the same texts, so the larger of the two counts, not the sum. Not built: two
   syllables run together for an own term. Without the n-gram a click takes only its word, so a name of three characters has to be selected.
   *Time* [M]: none that can be measured. 3,000 made-up terms, 592 lists on one core of a workstation: 10.7 ms in the median and 19.8 ms at
   95 %, against 10.3 and 19.0 ms without a dictionary; the index of the 3,000 is made in 42 ms, once after each change.
5. **Only new texts are cut** (built). 34,000 characters in 4,181 texts, on a core held to 30 %: 0.53 s the first time and 0.43 s the next,
   against 0.26 and 0.23 s without cutting. All of it on the page's worker thread.

**A dictionary that exists already**, on a public history (48 made-up users of 900 Common Voice sentences each, what the recogniser wrote
against what was read): of 15.6 Chinese entries 14.4 stay, 1.2 fall out and 7.0 come in. Three quarters of what falls out are pieces (星聚,
腮而立, 入非非) and joined words (行使權利); the rest are words that never stand without the longer one (演算 in 演算法). What comes in is a word of the
dictionary in 95 of 100 (個資, 語音, 積體電路, 健保), but also plain ones (那種, 不行, 女人). The words offered for the recogniser's vocabulary go from 4.8
to 6.4. What the user added, excluded or put into the vocabulary was the same for all 48.

### (h) The window

What is there today stays: double click or selection opens the list; 1 to 9, Alt+1 to 9, Enter, the arrow keys, Esc; the menu key asks at
the caret; a pick is one undo step.

- **Someone who has never heard of it.** Two moments: (1) one line under the correction box, 「按兩下錯字，可以從清單挑同音的字」, until the first pick or
  until it is closed, then never again; (2) the first time the list opens, its last row says 「直接打字也可以」. No tour, no window of its own.
- **To build with step 8: a place for the reading of an English word.** The list takes one for a term with Latin letters (part (g), point
  4), and the file of the personal dictionary keeps it, but no page asks for it. It belongs to the chosen word on the page 「詞庫」.
- **Never in the way of typing.** Typing replaces the selection and closes the list, as today. The list never takes the focus. It never
  opens by itself: not while typing, not at a caret, not because the recogniser is unsure. A test types a sentence at full speed over an
  open list and compares the text with a box that has no list.
- **An input method** gets every key first. Only when nothing is being composed do the digits belong to the list; for Zhuyin the hint says
  Alt+digit.
- **Undo.** Ctrl+Z right after a pick brings back the text and the selection, and the record of the pick is taken out. After a pick the
  caret is behind the new word.
- **Screen readers.** The focus stays in the box, so the list has to speak through it: when it opens, an announcement
  (`QAccessibleAnnouncementEvent`) says how many suggestions there are and reads the first; an arrow key reads the new row with its number
  and its kind (「2，問題，同音」). The popup has the role *list* and each row a name. A pick reads 「已換成 問題」. To be tried with NVDA and Orca on real
  computers.
- **Switching it off.** One setting on the correction page, on by default. Off means that no file is opened and a double click behaves as in
  any text box.
- **No suggestions**: 「沒有建議，直接打字」, as today.

### (i) The model file: with the program, or a download

**Decided by the maintainer on 2026-12-24, after the examples and the sizes: way 1.** The trigram of the `s2tw` text ships with the program
in 0.5.0, together with the small dictionary. The 4-gram stays the optional download (way 2). The order by frequency is only the way out for
a missing or damaged file. Built after 0.4.0 is final and after the two verdicts of part (f).

**How the two files get there** (built on 2026-12-26; the 「關於」 page does not name them yet):

| | Trigram, 49.6 MB | Dictionary, 2.4 MB |
|---|---|---|
| Place at run time | beside `char_ngram.py` in `src/whispernib/` (`.gitignore`d) | beside `lexicon.py` in `src/whispernib/` |
| Comes from | an asset of a release of this repository; the address and the SHA-256 in `packaging/linux/pins.env`, which both builds read, as for the voice-activity model | git, as a plain file |
| Why | a clone is 35 MB today: in git it would add 28 MB, and as much again for each new version. Git LFS keeps the clone small, but every CI checkout counts against the traffic of the account, and someone without LFS gets a pointer file that looks like the model | 1.3 MB in a clone, changes hardly ever, and someone who runs from source has it without a network |
| From source | one command of `docs/dev-setup.md` fetches it by digest; without it the order by frequency | nothing to do |

One commit brings: the dictionary and the pins, `NOTICE`, both languages of `LICENSING.md`, the 「關於」 page, a row in `docs/model-lineage.md`
and the lines in `.claude/rules/repo-layout.md`, and a test: whenever a file is there, in the checkout or in a package, its notice is there.
The asset is in the release `data-candidates-1` since 2026-12-26.

**Way 1: the trigram ships with the program.** Everybody has the better order from the first minute, without a network and without a
question.

- **What the packages grow by** (the dictionary ships in both ways):

| | Today (0.4.0-rc.3) | Trigram | Dictionary |
|---|---:|---:|---:|
| Windows installer without a speech model | 89.4 MB | about +32 MB | +1.3 MB |
| Windows portable zip | 91.3 MB | about +32 MB | +1.3 MB |
| Windows installer / zip with the speech model | 956 / 1,013 MB | about +32 MB | +1.3 MB |
| Linux AppImage | 111.2 MB | about +27 to +32 MB | +1.2 MB |
| on the disk, installed | – | +49.6 MB | +2.4 MB |

  (Measured by packing the file alone with each package's kind of compression: deflate 31.7 MB, zstd 27.3 MB at level 19. The real packages
  were not built. The AppImage is mounted, not unpacked, so on the disk it grows by the compressed size only.)
- **The price is paid again with each update,** because an update downloads the whole package: about a third more for the small ones.
- **It lies there unpacked,** not in the packed form of #274: the installer compresses it already, and the program can map it at once. No
  second copy in the user's data folder, no unpacking at the first start, nothing to remove. The user cannot save the 50 MB, only by taking
  another package.
- **Where it comes from:** not from git (50 MB). The file is a release asset with its SHA-256 pinned, as the other downloads of the builds
  are (`packaging/linux/pins.env`, the Windows build). A test fails a package that has the file without its notice, or no file.
- **Linux from source, without a package:** there the file is missing. The program then orders by frequency and offers the download of way
  2, or the user puts the file there by hand (`docs/dev-setup.md`). So the download of way 2 is still needed, but only for these users, and
  it can come later than 0.5.0: a line in the guide with the address and the digest is enough at first.
- **What falls away:** the line on the correction page that offers the download, its progress, the removal page, and the free space check,
  for everybody who has a package. `lexicon_path()` gets a second function beside it, `model_path()`, which names the shipped file, then the
  downloaded one.
- **The order by frequency stays** as the way out for a missing or damaged file, not as something that a normal user sees.

**Way 2: a download.**

- **What is offered: the 4-gram,** 138 MB (part (e)). The sizes and the wording below were written for the trigram.
- One more entry in the list of model files, with the same way as the preview files: `resumable.Download` (goes on after an interruption),
  the packed form of #274, the SHA-256 of the release, a check of the free space before.
- **Where the user meets it:** a line on the correction page: 「清單還可以更準：下載語言模型（約 28 MB）」 with one button. No question at the start of the
  program. During the download the list goes on with the frequency; afterwards the next list uses the model, without a restart.
- **Removal** on the page of the models, with its size. On Windows a mapped file cannot be deleted: the engine closes the map first, and
  `CharNgram` has a `close()` for it.
- A damaged file: the head has the length and a CRC-32 per array. The length is checked at each start, the CRC once after the download. A
  bad file is not used, and the page offers the download again.
- Older programs ignore the new file; a new version of the layout gets a new file name.

### (j) Attribution and licences

| What | Made by | Licence | What we owe |
|---|---|---|---|
| CC-CEDICT | volunteers; published by MDBG | CC BY-SA 4.0 | name, link, licence, "changed: only words of 1 to 4 Han characters, without the English", and the same licence for `lexicon.bin` |
| Chinese Wikipedia (n-gram and frequency) | volunteers; the Wikimedia Foundation (USA) hosts it | CC BY-SA 4.0 | the same, for the model file and the frequency; the date of the dump and the recipe |
| the table of costs, if one ships | us, from Common Voice (CC0) and the output of recognisers | open: see (d) | – |

- Both data files keep CC BY-SA 4.0 and are separate files; the program stays Apache-2.0. `LICENSING.md` (both languages), `NOTICE` and the
  third-party notices of the Windows and Linux packages name them. The full licence text is in both packages. The head of each file has its
  own notice.
- In the program: 「關於」 → the list of third parties, and one line in the help of the list.
- A test: a package with `lexicon.bin` and without its notice fails the build, as for the fonts.

## How well CC-CEDICT covers the words used in Taiwan

What can be said now: of the homophone errors in the public test part, 84 % can be put right with a word of the dictionary (the right word
is anywhere in the list) [M]. That is an upper limit for the ranking, not a measure of Taiwan words.

| Word list, made in Taiwan | Made by | Licence | Use |
|---|---|---|---|
| 《國語辭典簡編本》, 《重編國語辭典修訂本》 | Ministry of Education | [CC BY-ND 3.0 TW](https://depart.moe.edu.tw/ED2400/cp.aspx?n=D509C3C9F6F496FD) | **the first choice for the check**: compare locally, publish only counts; nothing of it goes into the program |
| Word list of the TBCL levels, about 14,400 words | National Academy for Educational Research | none found; its [page](https://coct.naer.edu.tw/page.jsp?ID=1) says "All rights reserved" | the better list, because every word is common; ask first (question 4) |

**The check.** (1) Share of the list's words of two to four characters that CC-CEDICT has, by length. (2) The same, weighted by how often
each word stands in public Taiwan text (Legislative Yuan speeches). (3) For words in both: does CC-CEDICT have the Taiwan reading? It marks
many as "Taiwan pr."; the reader of today ignores that mark. (4) A sample of 200 missing words, sorted by hand: name, old word, real gap.
**Target:** at least 97 % by (2). Real gaps go to CC-CEDICT as proposals; a small list of our own, written by us, is the second way.

**Two sources beside it (#553, #556, 2026-12-30).** `word_sources.py` puts them behind the dictionary.

| | Computer terms | List by hand |
|---|---|---|
| From | two open data sets of the National Academy for Educational Research | us, 40 words at most |
| New words | 53,364 | 40 |
| Sounds | made from CC-CEDICT, at most 4 forms; right in 100 of 100 drawn terms | Zhuyin by hand, a test compares it with CC-CEDICT |
| Right words that left the first page, both together (public dev set) | 1 of 11,688, and 15 came | the same run |
| Right words that left the list | 3 of 12,969, and 17 came | the same run |
| New words found on the first page, in invented sentences | 58 of 60 | 37 of 40 |

- The new words have no frequency. The trigram orders them like all others.
- One with the sound of the whole selection that stands behind the first page takes the place of a fused row there, before a close word.
  Without that 「贅字」 for 「罪字」 was in none of 10 lists; with it, on row 7 in 10 of 10.
- What a double click selects is cut with CC-CEDICT alone. The better replacement can still widen it: another piece in 61 of 19,307 clicks.
- The limits were written before the count. One of them counted right rows as wrong and was corrected after the figures were seen.
- The invented sentences are easy ones. They show that the words are found, not how often somebody needs them.

The 「Taiwan pr.」 readings should be read by `tools/build_lexicon.py` too. That changes the results, so it is a step of its own after the
equality test of (a).

## How a list is measured

`tools/candidate_measure.py`; the full rule is at its top. It was written, and its hash noted, before the first result.

- **A case**: one place where the recognised text differs from what was read, Han on both sides, one to four characters, lengths within one.
- **The question** (`click`): a double click on *one* wrong character; the engine finds the span. Each character of the place is clicked and
  the mean counts. Nothing of the answer is used. `select` (the exact wrong characters) is shown as an upper limit for the list alone.
- **Reported**: first 1, 3, 5; milliseconds in the median and at 95 %; intervals from whole speakers, lectures or recordings.
- **`dev` and `test`** share no speaker. Common Voice uses the halves of the #229 experiment. On its second half `select` gives the same as
  the separate program of that experiment: 33.3 % in the first five.

**The ruler was changed on 2026-12-24, and this was written before the new numbers.** Until then both texts of a case went through OpenCC
`s2twp`. That also exchanges words, so an error in 支持 or 項目 became one in 支援 or 專案, or no error, and an order made from a text with the same
exchange looked better than it is. No user sees `s2twp`: the recommended configuration is `s2tw`. From now on:

- **What was read stays as it was written.** Checked for each source: Common Voice 17 and 25, FormosaSpeech and NTUML2021 are in Traditional
  characters. `s2tw` would change 4 % of the Common Voice sentences and a third of the FormosaSpeech passages, nearly always 台 to 臺 and 里 or
  裏 to 裡, and sometimes wrongly (了 to 瞭, 公布 to 公佈). The measure takes two forms of a character as equal, so nothing is won by it. A few
  stray Simplified characters (内, 宠) are covered by the same rule.
- **What the recogniser wrote gets what the program does:** `s2tw` with the built-in list of words to keep (`postprocess.convert_keeping`),
  from the raw output.
- The old cases stay beside the new ones under their old name (`cases-2.jsonl`; the new ones are `cases-3.jsonl`), with the same clips,
  parts and speakers. The reserved clips get the new recipe when their time comes.
- Constants that were chosen on the old `dev` are not chosen again (three characters of context, weight 0.4, share 0.2). The conditions and
  limits stay.

**Good enough for everybody**, on `test` of the old ruler, all four:

| | Condition | Sound only | Trigram | 4-gram |
|---|---|---|---|---|
| 1 | never slower than typing: seconds saved over *all* places above 0, whole interval | no | no | no (−0.34 [−0.43, −0.24]) |
| 2 | homophones in the first three: lower end at least 60 % | no | no | yes (61.4 %) |
| 3 | 95 % of the lists below 50 ms (test host), below 100 ms (slowest computer) | yes | yes | yes (9 ms, a workstation; a slow computer is not measured) |
| 4 | at most 2 % of the clicks on a right character select too much | no | yes | yes |

Condition 1 uses the keystroke-level model (0.28 s per key, 1.35 s per decision). It is a model, not a measurement of people. Among the
homophones alone the 4-gram saves 0.57 s [0.46, 0.68] per place. The balance is at about 50 % in the first five. Even the costs of #229
(37.1 % with a click) do not reach that on noisy Common Voice; an ordinary dictation, with 84 % homophones, would [E]. With step 6 a fifth
condition comes from #229: of the errors that today's list puts right, no fewer are in the first five.

**The public data** is not one uniform sample. The cases come from 11,051 decodes with at least one; those of `test` from 542 different
clips:

| Source | Recogniser | Cases dev / test | What it is |
|---|---|---:|---|
| Common Voice 17 zh-TW test (CC0), quiet and with noise | r8, r7.1 | 2,379 / 1,109 | read single sentences, many speakers |
| Common Voice 25 zh-TW (CC0) | our large teacher model | 9,199 / – | the same, one other recogniser |
| FormosaSpeech test (open government data) | r6 | 1,634 / 1,286 | long read passages, many old names and rare words |
| NTUML2021 test | r8, r7.1 | 15 / 47 | spontaneous lecture, one teacher, Chinese with English; too few to say anything |

**Not like a dictation.** They are read aloud and not made up while speaking; they hold hardly any English; many cases are the same clip
with other noise. About 7 % of them (`dev`) only swap 他, 她 and 它, or 你 and 妳, which no sentence can decide. The final judge stays the real
corrections.

### What is used up, and the reserved part

`test` has been looked at: its 1,109 Common Voice cases by #229, and all of it here with today's engine. **From now on `test` is a second
development figure.** The new list is judged on the reserved part, **once**, when steps 5 and 6 are done.

| Clips | Speakers | State |
|---|---:|---|
| `dev`: Common Voice 17 test, first half; Common Voice 25; half of our 300 clips each of FormosaSpeech and NTUML2021 | 509 + others | development, constants are chosen here |
| `test`: Common Voice 17 test, 303 cases of the second half; the other half of FormosaSpeech (1,286) and NTUML2021 (47) | 199 + others | second development figure |
| the other 806 cases of the second half | 502 | put aside, used for nothing: these are the speakers of the reserved part |
| **reserved: 1,587 clips of Common Voice 17 test** (1.7 h) | 500 | never decoded by r8, r7.1, our teacher model or Cohere Transcribe 2, as far as the runs on the test host show; neither clip nor sentence is in the training data of r8 |
| **reserved: 96 passages of the FormosaSpeech test split** (47 min, under 45 s each) | not named | not among our 300, neither text nor passage number; the longer ones are left out, because the measurement of long read passages used them. A speaker can also be in our 300 |

- **The list** is `reserved.tsv`, 1,683 lines `<set><tab><clip>`, sorted, kept with the report of this task. SHA-256:
  `6ac2124717a61f423ae4fd4fdb487f2e669d8acc03aab8034fd0ed158f8d528b`. It had 1,750 lines at first; 67 clips were taken out on the same day,
  before anything of it was decoded, because the measurement of #283 had fixed them earlier.
- **255 of these clips are left out (2026-12-26, before the reserved part is opened).** Two test sets of r8.1 held them: 205 clips in the one with
  look-alike words in its list, 51 in the one with names, one clip in both. r7.1, r8 and r8.1 have decoded them, and figures of those sets were read. So the sentence "never
  decoded" is not true for them. They judge nothing here. The reserved part is now `reserved-2.tsv`: 1,428 lines, 1,332 clips of Common Voice and the 96 passages, SHA-256
  `250eb21a8ec1b95dc778b6960162871f455030943243b8ccef5e8dfd0a5172d7`. They were compared by number only. Other clips of the same speakers stay, so some voices were heard
  before by a recogniser; the list never saw them. The old file stays beside it. The numbers of expected places below were worked out for 1,587 clips: for 1,332 they are about a
  sixth lower [E].
- **There are enough.** 930 clips in quiet, 5 dB and 0 dB gave 1,109 cases, so 1,587 should give about 1,900 [E]: a gain of the first five
  is then known to about ± 2.8 points [E]. FormosaSpeech adds about 900 cases in 96 recordings [E].
- **What is not possible.** No whole speaker of Common Voice 17 test is unused. In Common Voice 25 only 35 clips of 12 speakers are free of
  the training data. NTUML2021 has 14,616 more test clips, but one teacher, and 300 clips gave 30 cases: it stays out. 189 of the 502
  speakers have other clips in Common Voice 25, so the recogniser may know the voice; the list does not.
- FormosaSpeech was recorded in Taiwan. Some of its passages are from novels and web pages written elsewhere, so it is only used for
  measuring.
- **The order:** freeze the list, write the conditions, decode, judge once, all arms in the same run: the list by frequency, the trigram,
  the 4-gram, **and each of them with the near sounds below the first three rows** (part (c)). Nobody decodes a reserved clip before that.
- **The one number that decides** (fixed on 2026-12-24, before any reserved clip was decoded). All homophones of the reserved part in one
  pool; every place counts the same, whatever its source or noise; Common Voice in quiet, 5 dB and 0 dB, FormosaSpeech as it is. The limit
  of 50 % in the first three is for the share itself; the interval stands beside it, and so do the two sources and the quiet clips alone. By
  the counts of `test` about 780 of these places will come from Common Voice and 570 from FormosaSpeech [E].
  - **Which source is nearer to a dictation:** Common Voice, by the kind of text: single sentences of today's Chinese. FormosaSpeech has
    long passages, many of them from novels a hundred and more years old. But neither is a dictation: both are read from a page, and nobody
    chose the words while speaking.
  - **Why this gives no weight:** the difference in the texts is a reason for *some* weight, but not for any one value, and the results by
    source were known before the question was asked. Every weight for Common Voice would raise the figure. So the pool stays as it was
    written first. What the list gives the maintainer is judged on their own voice (question 3), not by a weight here.
- **The near sounds are an arm of every measurement from now on**, on `dev` too: 47 % of the places have another sound, so they may be worth
  more than a larger model.

### Condition 1 is judged on texts that the maintainer reads aloud (question 3)

**Said openly.** This replaces a condition *after* its figures were seen. Condition 1 was written on 2026-12-24 before the first result, and
every order then missed it on the public data (the best one: −0.34 s per place). The proposal is easier to meet, and something about its
answer is known: with the 4-gram, 87.1 % of the maintainer's 93 homophone errors had the right word in the first five (#229). Not known are
all Han places together, and any figure for the order that everybody gets.

**The rule of 2026-12-24, the maintainer's own idea.** It takes the place of an earlier rule of the same day, by which 100 places of the
maintainer's daily corrections, made after 2026-12-24 on at least 20 days, were to decide. Nothing had been counted by that rule. Why the
new one is better: there is an answer without waiting until the middle of January; the right text is known, while a user also changes words
that were heard correctly; and the set can judge each later speech model too. The 100 places and the 50 % stay.

| | Fixed on 2026-12-24, before the first recording |
|---|---|
| The texts | ordinary prose on many subjects, written by Claude in another session, *without* looking at what any model gets wrong and without choosing words for their sound. One line is one recording. A batch is never changed after its first recording |
| How many | the first batch has 5 subjects, 35 lines and 1,288 characters. It measures the rate of wrong places, and from that follows the number of further batches: the aim is 100 wrong places, about 20 subjects. The results of the first batch count, whatever they are |
| Free speech | about a quarter of the whole set: the maintainer speaks freely on a given subject and corrects the text. It is shown apart and never added: its reference comes from correcting the model's own text, so an error that was overlooked is missing. **Only the read lines count** toward the 100 places and the 50 % |
| The speech model | **r7.1**, which the program recommends and the maintainer uses. r8 is shown beside it and decides nothing |
| What was said | a place that was read differently from the text is no error of the model: the maintainer confirms it, and the reference is set to what was said |
| A place | as in `tools/candidate_measure.py`: one to four Han characters on both sides, lengths within one, two forms of one character are equal. Each place counts once, as the mean over a double click on each of its wrong characters. The output of the recogniser gets the conversion of the program. Other differences are counted and shown, and do not judge |
| Personal learning | none: no earlier corrections and no personal dictionary. The first day of a new user |
| What is judged | the list that ships, as frozen, with the trigram. The order by frequency stands beside it and does not judge. The output names the list by the digests of its two files and of its code |
| Limit | the right word in the first five in **50 %** of the wrong places, or more. The share itself decides; its interval stands beside it: 95 %, 10,000 draws of whole subjects |
| Smallest number | 100 wrong places. With fewer there is **no verdict**, neither yes nor no |
| Once | judged once, when the set is complete. The share after the first batch is shown and decides nothing |
| Kept out | the set is never used for training, for tuning the list or for choosing between versions of it. The programs that build, tune or compare the list refuse its folder (`tools/kept_out.py`, with a test); who tunes the list does not open it |
| Private | the recordings and what the models write stay on the maintainer's computer; only counts leave it. `tools/reading_count.py` prints counts and shares, never a text, a word, the id of a line, a subject or a file name; it was tested on invented data only |
| If it reaches 50 % | the list may ship, when conditions 2 to 4 hold too |
| If it misses | the list stays in developer mode for everybody in 0.5.0, and the figures go to the maintainer. No other limit or order is tried on the same set |

What stays weak: it is one person, so it says what the list is worth to that person, not to everybody. And what counts is read from a page,
so it is nearer to the public data than a dictation is; the free speech, shown apart, is the nearest to one.

### The list is opened, and the rule is changed openly (2026-12-27)

**The maintainer's answer on 2026-12-27: yes, the list is for everybody in 0.5.0, and it is judged by the errors of the same sound.** That is
what it is made for. The rule above, all wrong Han places in texts read aloud, was not carried out and is no longer waited for.

**Said openly.** The rule was changed *after* the figures below were seen. By the older measure, all Han places, the list lies just below the
limit of 50 %, so by that one it could not have been opened. Whoever quotes 83.5 % says "errors of the same sound" with it.

Counted on 2026-12-27 in the maintainer's own corrections, by a rule that was written before the count: only places where the wrong and the
right text have the same length, 1 to 4 Han characters, and the same sound; the wrong characters selected; no earlier corrections and no
personal words, as for a new user.

| | Places | The right word in the first five |
|---|---:|---:|
| **Errors of the same sound (this judges; limit 50 %, at least 100 places)** | 103 | **83.5 %** [76.0, 90.4] |
| Control: a random other word of the same sound | 98 | 13.3 % [7.1, 20.0] |
| All wrong Han places, any sound, the mean of the double clicks (does not judge) | 171 | 49.4 % [41.3, 57.8] |

What is weak:

- **One person**, and only the errors that this person corrected.
- **Older models.** Only 12 of the 103 places come from r7.1, the model that the program recommends.
- **No unseen test.** About 93 of the errors were used as a measure while the list was built. How much that helps is not known.
- 103 places is only just enough.

So the texts for users promise no more than this: the list is for characters that **sound the same**, and it never changes a text by itself.
There is no developer mode for it any more, and no setting that turns it off.

## Open questions for the maintainer

1. **Where does the compact dictionary come from?** (A) Shipped in the program: 2.3 MB, works without a network, one version for everybody;
   the packages then contain a CC BY-SA 4.0 file. (B) Made on the user's computer from the MDBG download: nothing to ship, 3 s once, needs
   the network, and MDBG gets a request from each user. **Answered on 2026-12-24: A, it ships.**
2. **What does a user without the n-gram file get?** Answered on 2026-12-24: the list ordered by how common the words are, with an offer to
   download. After our check failed (part (f)) the maintainer said on the same day: below 50 % is too poor. **Decided after the examples:
   the trigram ships with the program** (part (i)); the frequency is only the way out for a missing or damaged file. Closed, as question 1
   is.
3. **Condition 1 counts all wrong places, and on public data it will probably stay unmet**, with the costs of #229 too. (A) The list ships
   when conditions 2 to 4 hold and the maintainer's own corrections, all Han places counted, reach 50 % in the first five. That changes a
   condition after public figures were seen. (B) It waits for condition 1. **Answered on 2026-12-24: A,** and later that day, by the
   maintainer's own idea, with texts read aloud in the place of the corrections. The rule stands above, before these questions. **Changed on
   2026-12-27: the errors of the same sound judge, and the list is opened** (the part before these questions). Closed.
4. **May we write to the National Academy for Educational Research** and ask for its word list for measuring? (A) Yes. (B) No, the
   Ministry's dictionary is enough. *Advice: B now, A when the check leaves doubts.* Blocks nothing.
5. **May the speeches of the Legislative Yuan be counted for the word frequencies?** They are the spoken Taiwan Chinese that Wikipedia
   lacks; 1,080 speeches (555 of term 10, 525 of term 11), dataset 7, 國是論壇, of the open data platform of the Legislative Yuan, fetched on
   2026-12-22. [Open Government Data License 1.0](https://data.gov.tw/license). **Answered on 2026-12-24: yes, they may be counted.** The
   conditions: the attribution statement of the licence's annex (agency, year, title and version of the dataset) in `NOTICE`, `LICENSING.md`
   and 「關於」 in the *same* commit as the table, never after it, with a test; the names of the speakers are taken out before counting, from
   the field and from the texts; the table holds counts only, and is a data file under its own licence, not Apache-2.0. **Is it worth a
   third licence? One choice on `dev`** (rule written on 2026-12-24, before any count): the speeches get the share 0.2, the one that the
   Common Voice sentences got, beside those; nothing else is tried. It is judged in the ranker that ships: if the winner of the three arms
   in part (f) uses the frequency, then there; and always in the order by frequency alone. It is taken only when the whole paired interval
   for the homophones in the first three is above 0 *in the ranker that ships*. If that ranker does not use the frequency, the speeches
   could only help the way out, and are left out without a run.
