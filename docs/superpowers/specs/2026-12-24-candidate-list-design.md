# The candidate list for everybody (#275): design

For 0.5.0. Nothing of it lands before 0.4.0 is final. Related: #242 (the list), #224 (the personal
dictionary), #229 (language models and the costs of sounds), #274 (packed downloads), #62.

**[M]** = measured for this document on 2026-12-24; **[E]** = an estimate.

## Decided before, not reopened here

- Everybody gets the list in 0.5.0. Everything runs on the user's computer.
- No automatic correction. The list never changes text by itself, and one key undoes a choice.
- The dictionary is CC-CEDICT, with its attribution, in a compact form of our own.
- Word cutting also serves the personal dictionary.
- The n-gram gets a reader of our own and is an optional download. No code of KenLM is used.

## What the first measurement says

Section "How a list is measured" has the rule. The figures of today's engine, double click, a new user
without corrections, on the `test` part (2,442 wrong places) [M]:

| Ranking | Homophones: right word in the first 3 | All wrong places: in the first 5 | Seconds saved per place | Clicks on a right word that select too much |
|---|---:|---:|---:|---:|
| sound only (what 0.4.0 has) | 26.4 % [23.2, 29.8] | 19.5 % | −0.80 | 13.9 % |
| trigram, 63 MB | 59.8 % [55.5, 64.3] | 36.0 % | −0.39 | 1.7 % |
| 4-gram, 249 MB | 65.3 % [61.4, 69.5] | 37.5 % | −0.34 | 1.5 % |

Three things follow, and they shape the design:

1. **Without a model the list is not good enough.** Three of four homophones are not in the first three, and
   one click in seven on a right word selects more than the word. "Works, but could be better" is not true.
2. **The frequency of the words alone doubles it.** With the frequency of the candidate and no context, the first three hold 48 to 52 %
   of the homophones instead of 26 % (`dev` part) [M]. That is one byte per word: 0.12 MB in the dictionary file.
3. **Almost half of the wrong places have another sound** (47 %: 1,151 of 2,442). Today's list can never have
   the right word there. That is why even the 4-gram costs more time than it saves over all places. The costs of
   confusion (d) are not a refinement; they decide whether condition 1 below can be met.

## Parts

New modules are in `src/whisperwriter/`. "Order" is the order to build them.

| Part | Module | On disk | In memory | Order |
|---|---|---:|---:|---:|
| (a) compact dictionary | `lexicon.py`, `tools/build_lexicon.py` | about 2.2 MB | the pages in use | 1 |
| (b) word cutting | `word_cutting.py` | – | – | 2 |
| (i, j) attribution | licence files, 「關於」 page | – | – | with 1 |
| (g) personal dictionary | `personal_dictionary.py` | – | – | 3 |
| (e) n-gram reader | `char_ngram.py`, `tools/build_char_ngram.py` | 48 to 242 MB | the pages in use | 4 |
| (f) ranking | `homophone_candidates.py` | – | – | 5 |
| (c, d) sound costs | `sound_costs.py`, a table file | under 50 KB | under 10 MB [E] | 6 |
| (i) download and removal | `candidate_model.py` | – | – | 7 |
| (h) the window | `ui/correction_panel.py`, `ui/widgets/candidate_popup.py` | – | – | 8 |

Each step keeps the tests of the step before, and `tools/candidate_measure.py` on `dev` must not get worse.
The list stays in developer mode until step 8, so a half-built state is never in front of a user. Steps 3, 4
and 6 do not need each other and can change places.

### (a) The compact dictionary

`Lexicon` today: 117,114 words, 87 MB, 1.9 s to load [M]. All characters are in the Basic Multilingual Plane, so a
character is two bytes.

One file, `lexicon.bin`: a head (magic `WNLEXICN`, version, table of the blocks with offset and length, the date
and the SHA-256 of the CC-CEDICT file), then the blocks, little-endian unless said otherwise:

| Block | Content | Size [M] |
|---|---|---:|
| words 1 to 4 | per length: the words sorted, UTF-16 **big-endian**, so that byte order is word order | 571 KB |
| first reading | per word one u16: its first reading, counted from the start of its length | 234 KB |
| readings | per reading one u16 per character: the number of the toned syllable (1,560 of them) | 575 KB |
| flags, senses | per word one byte: offered or not, number of dictionary lines up to 127 | 117 KB |
| frequency | per word one byte: how common it is, in steps of 1/8 nat | 117 KB |
| sound index | the readings of offered words as u32, sorted by their merged syllables | 445 KB |
| fused index | the same for the two-character words by their fused syllable | 204 KB |
| syllables | the text of each toned syllable, its merged key and its Zhuyin parts | under 30 KB [E] |

About 2.3 MB; less than the 3 to 5 MB that were expected. No hash table: a look-up is a binary search in a
memory map.

    class CompactLexicon:
        def __init__(self, path): ...            # maps the file; checks head, version and lengths
        def __contains__(self, word) -> bool     # touches only the word blocks
        def lines(self, word) -> int             # today's `senses`
        def frequency(self, word) -> float       # nats; 0.0 for the most common word
        def readings_of(self, word) -> list      # today's Reading tuples
        def words_of(self, key) -> list          # today's `index[key]`
        def fused_words(self, key) -> list       # today's `fused1[key]`
        def is_offered(self, word) -> bool

- **Time.** A word look-up: 6.5 µs against 0.3 µs in a dict [M]. A query looks at a few hundred words, so 1 to 2 ms
  more [E]. Loading: under 5 ms [E].
- **Where the file is made.** By `tools/build_lexicon.py` in our build, and shipped in the program (question 1). The
  program then needs no network for the list, and `ensure_cedict` goes away.
- **Tests.** Over the whole dictionary: every word, every reading, every key of both indexes gives what `Lexicon`
  gives, as sets; every absent neighbour (one character changed) is absent. A cut file, a wrong version and a wrong length are
  refused with one message. Two builds from one input are the same bytes. `Lexicon` stays as the reference
  in the tests and the build tool.
- **Frequency** comes from the text that the n-gram is made of: `segment` cuts it, the words are counted.
  That text is Wikipedia (CC BY-SA 4.0), the same licence as the dictionary.

### (b) Word cutting

`word_cutting.py` takes `segment`, `MEASURED`, `dictionary_word`, `is_han` and `unit_at` out of
`homophone_candidates.py`. It asks the dictionary only for `word in lexicon` and `lexicon.lines(word)`, so the readings are
never read from the disk. Its two readers import it and not each other.

- Time: 81 characters in 0.8 ms with binary search, 0.12 ms with today's dict [M]. A click on the GUI thread cuts
  at most 81 characters.
- Same result as today: the pinned examples, and equality with today's `segment` on 10,000 public sentences.
- The frequency as a better tie-break than the number of dictionary lines is a later experiment, judged against the ICU
  figure of `candidate_hit_rate.py --node`. It is not part of the move.

### (c) Candidates from the sound

As today: same toneless syllables, the Taiwan mergers, two syllables run together. New, when the table of (d) is
there: every dictionary word of the same length is a candidate whose cost is below a limit.

    def near_words(lexicon, costs, span, limit, most) -> [(word, cost)]

- The syllables of the span give one row of the cost table each. The total cost of a word is the sum over its characters.
  An unchanged character costs nothing.
- The merged index is not enough for this search. The experiment of #229 compares the span with every word of the length, with
  numpy. A slower way without numpy: take the syllables below the limit for each character, and read their ranges
  from the sound index. Which one is used is decided by the time on a slow computer.
- The tone is a cost, never a filter. Of the homophones in the test part, 17 % have another tone [M].
- Fused syllables stay as they are. They are rare: 9 of 2,442 places [M].

### (d) The table of confusion costs

The numbers come from another task (#229). The file is a small text file in the program, `sound_costs.tsv`, UTF-8, tabs, at most
50 KB. Lines that begin with `#` are comments, except the first line.

    #whispernib-sound-costs 1
    @model     whisper-turbo-zhtw-r8
    @data      Common Voice 17 zh-TW test, first half
    @symmetric no
    @default   initial 4.6    medial 4.2    final 4.4    tone 2.9
    @same      0.9
    initial    ㄓ    ㄗ    1.2
    final      ㄥ    ㄣ    1.4
    medial     -     ㄨ    3.8
    tone       2     3     1.9
    syllable   ㄓㄜ4 ㄗㄜ4  0.8

The numbers above only show the form; none is measured.

- **Units.** Zhuyin: `initial`, `medial` (ㄧ ㄨ ㄩ), `final`, and the tone apart as 1 to 5 (5 is the neutral
  tone). `-` stands for a part that is not there. A `syllable` line has the whole syllable with its tone.
- **Meaning of a cost.** Nats: −ln P(the recogniser wrote B | A was said, and the character is wrong). So 0 is certain and larger is rarer. The condition
  "is wrong" is right for a list, because the user has pointed at an error. The first column is what was **said**, the
  second what was **written**.
- **Direction.** Not symmetric: a recogniser can write ㄗ for ㄓ more often than the reverse. `@symmetric yes` allows a table that
  lists each pair once.
- **The sum.** The cost of a syllable is the sum of its parts that changed. A `syllable` line replaces the sum for its pair.
  `@same` is the cost of a wrong character with the same syllable and tone; it is the zero of the ranking.
- **A missing entry** takes the `@default` of its part. A missing `@default` means that this change is not offered. So an empty
  table gives the same syllables only.
- **No table, or one that cannot be read:** today's mergers with today's priors, and one line in the log. A higher version
  number counts as "cannot be read". An unknown `@` line is ignored.
- The engine takes a new table without a code change. `@model` goes into the correction record beside the ranker's name.
- Tests: the reader (each rule above), and today's result without a table.

### (e) The n-gram: file and reader

A character n-gram of Wikipedia text: 0.36 million kinds of units, 4.3 million pairs, 19.9 million triples, 31.9 million
groups of four. Three layouts were compared, the third as a working draft on the real 4-gram:

| Layout | Size, 4-gram | Look-up in Python | Risk |
|---|---:|---|---|
| KenLM "probing" (hash tables) | 1,112 MB (its own estimate) | one probe per order, but its 64-bit hash of the words has to be written again | too large to download |
| KenLM "trie", quantised (today's file) | 249 MB | fields of odd bit widths, a big-integer cut for each step of the search; not measured | the layout is defined by its source, not by a document; a new version can change it |
| **ours: sorted flat arrays, quantised** | 242 MB, 139 MB packed [M] | **2.3 µs per character** [M] | we have to test it ourselves; done below |

**Our layout** is a tree in flat arrays. Level *n* holds every group of *n* units, sorted by its first *n* − 1 units and then by the last one:

| Array | Type | Meaning |
|---|---|---|
| `word` | u16 | the last unit |
| `prob` | u8 | number of the probability in a table of 256 values for this level |
| `backoff` | u8 | the same for the back-off weight (not on the last level) |
| `begin` | u16, and a u32 per 64 entries | where the group's continuations begin on the next level (not on the last level) |

- 65,535 units are kept, the most frequent; the rest are `<unk>`. This drops 0.1 % of the triples and groups of four [M].
  They are mostly rare Latin words. Level 1 keeps its values as float32, because 256 steps are too rough there (an error up to 3.1 in log10) [M].
- **No numpy is needed.** `bisect.bisect_left(view, unit, low, high)` searches a `memoryview` of the memory map in C.
  numpy is pinned in both packages, Windows and Linux, but the reader does not have to load it.
- A list of 150 candidates with four units each to score takes about 1.5 ms [E]. Today's whole query with KenLM takes
  4.3 ms in the median, 9.3 ms at 95 % [M].

**The back-off arithmetic is exact.** For the unit *w* after the context *c*₁…*c*ₖ (*k* ≤ order − 1): take the longest end of the
context for which the group with *w* exists; the result is its probability plus the back-off weights of all longer ends of the
context that exist. The reader's state is the list of the nodes of those ends, so one unit costs one search per
level. The draft gives the same as KenLM on 114,979 units, half of them from shuffled sentences so that much backing off happens:
largest difference 0.000001 in log10 [M].

**The test for equality** is a tool for a developer's machine, `tools/build_char_ngram.py check`, with KenLM as the
reference: (1) without quantisation, 1 million units, no difference above 0.00001; (2) with it, no difference above the sum of the
step errors that the builder writes into the head. In the suite: a model of 20 units in ARPA text, with every probability worked out by hand.

**Which file.** On the `dev` part the 4-gram puts 2.4 points [1.1, 3.8] more homophones into the first three than the trigram; the 5-gram (732 MB)
only 1.0 [0.1, 2.0] more than the 4-gram [M]. A trigram in our layout is about 48 MB, about 30 MB packed [E]. The steps between them (4-grams pruned harder)
are the first thing to measure after the reader is there. The packed form is the one of #274.

    class CharNgram:
        def __init__(self, path)                  # maps the file, checks the head
        order: int
        def begin(self) -> state                  # the start of a sentence
        def nothing(self) -> state                # no context
        def step(self, state, unit) -> (log10 probability, state)

`NgramRanker` takes the place of `KenLMRanker` in the program with the same `rank`. `KenLMRanker` moves to `tools/`.

### (f) Ranking

    score = context (n-gram) − weight × cost of the sound + the user's own words and corrections

- `Ranker` stays the contract. `rank` and the choice of the span (`word_at`) do not change with step 5.
- **Without the n-gram file** `FrequencyRanker` takes the frequency from the dictionary. On `dev`: homophones in the first three 48.2 % with
  today's bonus for longer words, 52.3 % without, against 26.0 % [M]. This stand-in used the n-gram's own score of the word alone; the real one byte per word has to be measured.
- **A click never selects more than its word without the n-gram file.** Frequency alone selects too much in 17 to 37 % of the clicks on a right word [M].
  With the n-gram today's rule stays. The price is small: 2.1 points of the first three, measured with the sound only.
- All constants (`PRIOR*`, `SURE_NATS`, `EXTEND_NATS`, the weight and the limit of the costs) are chosen again on `dev`, once, when (d) and (e) are there.

### (g) The personal dictionary

1. **A corrected span becomes whole words.** Today a change of two characters inside a word of four gives these two. New: cut the Han run
   of the corrected text around the change with `segment`; take every word that holds a changed character. A word of one
   character is dropped. If the change lies only in characters that belong to no longer word (a name), the changed characters stay
   as they are today, two to four of them. The two-texts rule (`MIN_HAN_TEXTS`) stays.
2. **Frequent Chinese words enter.** The units are the dictionary words of `segment`, and rows of two to four
   single characters that stand together in at least three texts (names). A word enters when all of this holds: at least three texts; first and last
   at least a day apart (both as for Latin words); and it is **unusual for the language**: its count is above
   what its general frequency explains. In numbers: *n* uses in *N* words, general share *p* (the frequency byte): enter when
   the lower 95 % limit of the Poisson rate for *n* is above *R* × *N* × *p*. *R* is the one number to find. A row of single characters has no
   frequency byte; its share is the one of the rarest word in the dictionary.
3. **The rule for *R*, on public text.** One speaker's speeches, in the order of time, play the user (Legislative Yuan,
   approved for measuring, with its attribution; the lectures of NTUML2021 as a second kind of text). Learn from the first half. Two figures: *common words let in* = the share of
   the entries that also are entries of at least one tenth of the other speakers (target: at most 5 %); *worth* = the share
   of the entries that the speaker says again in the second half. Take the smallest *R* that meets the target on half
   of the speakers; report it on the other half.
4. **The list reads the dictionary** through `terms.TermSource`: its terms are candidates when their sound is near, with the term's weight in nats. `blocked()`
   words are never offered. A Latin term needs a reading, which only the user can give today; the others come later.
5. **Time.** Cutting 34,000 characters takes about 0.35 s with (a) [E], against 35 ms for the whole pass today. So the words of a text
   are kept by the text's record until it changes; only new texts are cut.

Tests: spans inside, across and at the end of a word; names; the time-ordered replay gives the same entries as one pass.

### (h) The window

What is there today stays: double click or selection opens the list; 1 to 9, Alt+1 to 9, Enter, the arrow
keys, Esc; the menu key asks at the caret; a pick is one undo step.

- **Someone who has never heard of it.** Two moments: (1) one line under the correction box, 「按兩下錯字，可以從清單挑同音的字」,
  until the first pick or until it is closed, then never again; (2) the first time the list opens, its last row says 「直接打字也可以」. No
  tour, no window of its own.
- **Never in the way of typing.** Typing replaces the selection and closes the list, as today. The list never takes the focus. It never opens by
  itself: not while typing, not at a caret, not because the recogniser is unsure. A test types a sentence at full speed over an
  open list and compares the text with a box that has no list.
- **An input method** gets every key first. Only when nothing is being composed do the digits belong to the list; for Zhuyin the hint says Alt+digit.
- **Undo.** Ctrl+Z right after a pick brings back the text and the selection, and the record of the pick is taken out. After
  a pick the caret is behind the new word.
- **Screen readers.** The focus stays in the box, so the list has to speak through it: when it opens, an announcement (`QAccessibleAnnouncementEvent`)
  says how many suggestions there are and reads the first; an arrow key reads the new row with its number and its kind
  (「2，問題，同音」). The popup has the role *list* and each row a name. A pick reads 「已換成 問題」. To be tried with NVDA and Orca on real computers.
- **Switching it off.** One setting on the correction page, on by default. Off means that no file is opened and a double click behaves as in any text box.
- **No suggestions**: 「沒有建議，直接打字」, as today.

### (i) The model file: download, check, removal

- One more entry in the list of model files, with the same way as the preview files: `resumable.Download` (goes on after an interruption), the packed form
  of #274, the SHA-256 of the release, a check of the free space before.
- **Where the user meets it:** a line on the correction page: 「清單還可以更準：下載語言模型（約 NN MB）」 with one button. No question at the start of the
  program. During the download the list goes on with the frequency; afterwards the next list uses the model, without a restart.
- **Removal** on the page of the models, with its size. On Windows a mapped file cannot be deleted: the engine closes the map first,
  and `CharNgram` has a `close()` for it.
- A damaged file: the head has the length and a CRC-32 per array. The length is checked at each start, the CRC once after the download.
  A bad file is not used, and the page offers the download again.
- Older programs ignore the new file; a new version of the layout gets a new file name.

### (j) Attribution and licences

| What | Made by | Licence | What we owe |
|---|---|---|---|
| CC-CEDICT | volunteers; published by MDBG | CC BY-SA 4.0 | name, link, licence, "changed: only words of 1 to 4 Han characters, without the English", and the same licence for `lexicon.bin` |
| Chinese Wikipedia (n-gram and frequency) | volunteers; the Wikimedia Foundation (USA) hosts it | CC BY-SA 4.0 | the same, for the model file and the frequency; the date of the dump and the recipe |
| the table of costs | us, from Common Voice (CC0) | Apache-2.0 | – |

- Both data files keep CC BY-SA 4.0 and are separate files; the program stays Apache-2.0. `LICENSING.md` (both languages), `NOTICE` and the third-party notices
  of the Windows and Linux packages name them. The full licence text is in both packages. The head of each file has its own notice.
- In the program: 「關於」 → the list of third parties, and one line in the help of the list.
- A test: a package with `lexicon.bin` and without its notice fails the build, as for the fonts.

## How well CC-CEDICT covers the words used in Taiwan

What can be said now: of the homophone errors in the public test part, 84 % can be put right with a word of the
dictionary (the right word is anywhere in the list) [M]. That is an upper limit for the ranking, not a measure of Taiwan words.

| Word list, made in Taiwan | Made by | Licence | Use |
|---|---|---|---|
| 《國語辭典簡編本》, 《重編國語辭典修訂本》 | Ministry of Education | [CC BY-ND 3.0 TW](https://depart.moe.edu.tw/ED2400/cp.aspx?n=D509C3C9F6F496FD) | **the first choice for the check**: compare locally, publish only counts; nothing of it goes into the program |
| Word list of the TBCL levels, about 14,400 words | National Academy for Educational Research | none found; its [page](https://coct.naer.edu.tw/page.jsp?ID=1) says "All rights reserved" | the better list, because every word is common; ask first (question 4) |

**The check.** (1) Share of the list's words of two to four characters that CC-CEDICT has, by length. (2) The same, weighted by how often each word
stands in public Taiwan text (Legislative Yuan speeches). (3) For words in both: does CC-CEDICT have the Taiwan reading? It marks many
as "Taiwan pr."; the reader of today ignores that mark. (4) A sample of 200 missing words, sorted by hand: name, old word, real gap.
**Target:** at least 97 % by (2). Real gaps go to CC-CEDICT as proposals; a small list of our own, written by us, is the second way.

The 「Taiwan pr.」 readings should be read by `tools/build_lexicon.py` from the start. It is a change of the results, so it comes as its own step after the equality test of (a).

## How a list is measured

`tools/candidate_measure.py`; the full rule is at its top. It was written, and its hash noted, before the first result.

- **A case**: one place where the recognised text differs from what was read, Han on both sides, one to four characters, lengths within one.
- **The question** (`click`): a double click on *one* wrong character; the engine finds the span. Each character of the place is clicked and the mean counts. Nothing of the
  answer is used. `select` (the exact wrong characters) is shown as an upper limit for the list alone.
- **Reported**: first 1, 3, 5; milliseconds in the median and at 95 %; intervals from whole speakers, lectures or recordings.
- **`dev` and `test`** share no speaker. Common Voice uses the halves of the #229 experiment, so its table can be judged on `test` too.

**Good enough for everybody**, on `test`, all four:

| | Condition | Sound only | Trigram | 4-gram |
|---|---|---|---|---|
| 1 | never slower than typing: seconds saved over *all* places above 0, whole interval | no | no | no (−0.34 [−0.43, −0.24]) |
| 2 | homophones in the first three: lower end at least 60 % | no | no | yes (61.4 %) |
| 3 | 95 % of the lists below 50 ms (test host), below 100 ms (slowest computer) | yes | yes | yes (9 ms, a workstation; a slow computer is not measured) |
| 4 | at most 2 % of the clicks on a right character select too much | no | yes | yes |

Condition 1 uses the keystroke-level model (0.28 s per key, 1.35 s per decision). It is a model, not a measurement of people. Among the homophones alone the
4-gram saves 0.57 s [0.46, 0.68] per place.

**The public data** is not one uniform sample. The cases come from 11,051 decodes with at least one; those of `test` from 542 different clips:

| Source | Recogniser | Cases dev / test | What it is |
|---|---|---:|---|
| Common Voice 17 zh-TW test (CC0), quiet and with noise | r8, r7.1 | 2,379 / 1,109 | read single sentences, many speakers |
| Common Voice 25 zh-TW (CC0) | our large teacher model | 9,199 / – | the same, one other recogniser |
| FormosaSpeech test (open government data) | r6 | 1,634 / 1,286 | long read passages, many old names and rare words |
| NTUML2021 test | r8, r7.1 | 15 / 47 | spontaneous lecture, one teacher, Chinese with English; too few to say anything |

**Not like a dictation.** They are read aloud and not made up while speaking; they hold hardly any English; many cases are the same clip with other noise.
About 7 % of them (`dev`) only swap 他, 她 and 它, or 你 and 妳, which no sentence can decide.
In the maintainer's dictations 84 % of the replaced Han characters were homophones or near ones (#62); here it is 53 % of the places. So the public figure for *all* places is too dark for a
dictation, and the figure for homophones is the one that carries over. The final judge stays the real corrections.

## Open questions for the maintainer

1. **Where does the compact dictionary come from?** (A) Shipped in the program: 2.3 MB, works without a network, one version for everybody; the packages then contain a CC BY-SA 4.0 file.
   (B) Made on the user's computer from the MDBG download: nothing to ship, 3 s once, needs the network, and MDBG gets a request from each user. *Advice: A.* Blocks step 1.
2. **What does a user without the n-gram file get?** (A) The list with the frequency of the words, and the offer to download. (B) The list only after the download. (C) A trigram inside the packages, about 30 MB more
   to download for everybody. *Advice: A, if condition 4 holds and the first three reach 50 % on `test`; else C.* Blocks steps 5 and 7.
3. **Condition 1 counts all wrong places.** If the costs of the sounds do not lift it above zero: (A) the list ships all the same, judged by the homophones and by real corrections; (B) it waits. *Advice: A:* the
   public data has far more errors of another sound than a dictation, and nobody has to use the list. Blocks step 8 only.
4. **May we write to the National Academy for Educational Research** and ask for its word list for measuring? (A) Yes. (B) No, the Ministry's dictionary is enough. *Advice: B now, A when the check leaves doubts.* Blocks nothing.
