# The personal dictionary (#224): design

The app builds, on the user's own computer, a dictionary of the words this user says. It serves
the correction window's list of candidates (#242, #264), it suggests words for the recogniser's
vocabulary, and the user can see and change it. It never leaves the computer.

## The main decision: only the user's own decisions are stored

The words come from data that is already on the computer. So the dictionary stores **only what the
user added, removed or blocked by hand**. Everything else is computed from the sources in memory,
in one pass, each time a source has changed.

- A rebuild gives the same result by construction: there is no other way to get an entry.
- A deleted record (`record_delete`) or an excluded one (#186) is forgotten at once. No second copy
  of the user's words has to be cleaned.
- There is no stored count that can drift, and no upgrade step when a rule below changes.

The cost is one pass over the corrections at the first use; see "Cost".

## An entry

| Field | Meaning |
|---|---|
| `text` | the word as the user writes it (`GitLab`, 部署). Two spellings that differ only in capitals are one entry; the spelling comes from the strongest origin, then from the most frequent use |
| `readings` | only what the user typed by hand. A reading that can be computed (pinyin, a sound key) is not stored: the reader of the dictionary computes it and may change the method |
| `uses` | the number of confirmed texts that hold the word |
| `corrections` | how often the user changed something else to this word |
| `last_use` | the time of the newest confirmed text with the word |
| `origins` | `user`, `settings`, `correction`, `text`: every source that names it |
| `blocked` | whether the user excluded it (「不收錄」) |

## Sources

| Source | What it gives |
|---|---|
| the vocabulary in the settings (`model_options.common.hotwords`) | every word |
| `corrections.jsonl`, the replaced parts of an edit | the word the user changed to: a Latin term, or a Han word of 2 to 4 characters that stands in at least 2 texts (see "Chinese words") |
| `corrections.jsonl`, the text of an edit or an accept; a transcript line the user edited | a Latin term in at least 3 texts, the first and the last at least a day apart |
| the user | every word added by hand |

- Only text the user confirmed counts. Unconfirmed recognised text would teach the dictionary the
  recogniser's own mistakes. A transcript line that was not edited is therefore not a source.
- Records excluded from training (#186), weak labels and cleared texts do not count.
- A Han word from running text is not a source now (see "Chinese words"). How often the user writes an
  ordinary word is already in `Learned.used`.

**Reused code.** `learned_corrections.read_rows` (the last strong label of each record, exclusions
applied) and `learned_corrections.pairs_of` (the replaced parts). `Learned` stays the only learner
of "A was changed to B"; the dictionary holds words, never pairs. `prompt_budget` counts tokens.

## Chinese words (#275, 2026-12-24)

Chinese has no spaces, so the changed characters of an edit are often a piece of a word. With the
pronunciation dictionary and its word frequencies (`lexicon.py`) on the computer the text is cut into
words (`word_cutting.py`, `text_words.py`). It is never downloaded for this. Without it everything is as before.

**What an edit gives**, for each changed place (`WordCutter.whole_words`):

| The changed characters | What enters |
|---|---|
| are a word (部署) | that word |
| are a word inside a longer one (演算 in 演算法) | the longer word, when the shorter one stands nowhere else; else the shorter one |
| are a piece of words | the whole words of 2 to 4 characters that hold one of them, also when only one character was changed |
| touch a word and a character of no word (王小明) | the whole place, when the word stands nowhere else; else the word (部署, not 的部署) |
| belong to no word | the changed characters, when they are 2 to 4 |

- A word that everybody uses does not enter as a whole word: more than 30 in a million words of the
  counted text (`COMMON`). The user corrected one character of 我們, and that is nothing to remember.
  When the user changed to the whole word, it enters as before.
- **A dictionary file without word frequencies is not used here** (the one that developer mode makes itself):
  it cannot tell common words. On the public history 我們, 這個 and 一個 came in with it, and the page
  suggested 11.2 words for the vocabulary instead of 4.8.
- The word must still stand in at least 2 texts.

**Frequent words** are built and switched off (`UNUSUAL = None`): a word that this user writes far more often
than the language does. The rule that was to find the number failed; the figures are in
`docs/superpowers/specs/2026-12-24-candidate-list-design.md`, part (g).

**Never touched:** what the user added or excluded, and the words of the settings. Their text, readings
and state do not pass through any of this.

**Kept in memory:** the pieces of each text, as long as the text is there. A deleted or excluded record is
forgotten at the next pass, like everything else.

## Growth and age

- The weight of an entry falls by half in 180 days (`HALF_LIFE_DAYS`, the value `Learned` uses). Two
  weeks away from a project change it by 5 %.
- **Age changes the order, never the membership.** A word that passed the threshold stays, so a
  project that rests for months still finds its vocabulary.
- At most 2,000 computed entries; beyond that the lightest are left out. The user's own entries and
  the settings' words are never left out.

The numbers (3 texts, one day, 2,000 entries, the factor for a correction) are first choices, not
measured ones. `build()` takes the rows and the time as arguments, so a time-ordered replay (#224,
point 5) can test them.

## The file

`personal-dictionary.json` in the app's data folder (`app_paths.user_data_dir()`):

    {"format": 1, "words": [{"text": "...", "state": "added", "readings": [], "at": "<UTC time>"}]}

| `state` | Meaning |
|---|---|
| `added` | in the dictionary, whatever the sources say |
| `blocked` | excluded (「不收錄」): never offered or suggested by any reader, and no source brings it back, until the user includes it again |
| `removed` | written by 0.4.0-rc.1 only; read as `blocked`, except while the hotwords in force hold the word: the user switched it on after removing it |

The file keeps the name `blocked` and format 1, so 0.4.0-rc.1 reads it.

**Why one action** (maintainer, 2026-12-23): 0.4.0-rc.1 had 「移除」 and 「封鎖」, which differed only in
whether the word could return by itself, and 「封鎖」 read as if the model would not write the word.
「不收錄」 takes it out of the dictionary; the model can still write it.

- **Two writers** (a second copy of the app): every change locks a file beside it, reads the current
  file, changes one word and replaces the file. Neither writer loses the other's word.
- **Torn write:** a temporary file, `fsync`, then `os.replace`.
- **An unreadable file** is put aside as `.unreadable`, not overwritten. **A newer `format`** is left
  alone: the page says so, and no change is written.
- A word whose hand-made state is taken back leaves no line in the file. One exception: including
  again a word that no source names stores it as `added`, with its readings, because it would be in
  no view.

## Readers

One interface, `terms.TermSource`, agreed with #264, gives terms with weights and the blocked words.
It has no Qt and is called on a worker thread. No reader uses it yet: #264 found that likeness to
the text alone does not choose the right term often enough. The result is one immutable object until a source changes, so a reader
can keep its own index by sound as long as it gets the same object.

**Suggestions for the recogniser's vocabulary.** Words the user *corrected to* and that are not in
the setting yet, the heaviest first, as many as fit in what is left of the model's limit (223
tokens; `prompt_budget.PROMPT_CAP`). It is a list: the user accepts single words. Nothing changes the
setting by itself. A word that is only frequent is not suggested, because the recogniser already
writes it correctly.

**Later: the personal n-gram.** It can be one more reader of the same rows, with the dictionary's
terms as one word class, and one more `Ranker` for the candidate engine. Nothing here depends on it.

## One page for all words (`ui/dictionary_page.py`)

Decided with the maintainer on 2026-12-23: a user cannot tell the dictionary, the hotwords and the
replacements apart, so all three come together on the 「詞庫」 page, in two tabs. The page, the order of the
words, the profile, the scope for one model and the saving below are decided too.

**The suggestions** are above the list, for everybody (maintainer, 2026-12-23: a click is better than
typing). Nothing is switched on without that click. At most eight show at a time, in a narrow window
one row of them and a button for the rest. A replay of the recordings serves their choice and their order, and
tells whether many hotwords make the recognition worse.

**Tab 「我的詞」.** One list. Every word serves the candidates. The switch 「提示模型」 of a word says
whether it is in `model_options.common.hotwords`, which stays the only storage: no new key and no new
schema version. `settings` is then no longer shown as an origin, because the switch says it. A bar shows the
tokens used of the 223: the primary colour up to 75 %, orange above, red from 90 %, always with the number
and a line of words. The counters of the 「模型」 page use the same shares (`prompt_budget.level`). **Tab 「固定替換」** edits `post_processing.replacements` with today's rule editor
and its checks. The two old fields become one button each that opens the tab.

**Order and the limit.**

- A word that is switched on goes to the END of the list. The words that are there keep their places.
- The page never makes the list longer than the limit: a word that does not fit is refused, and the
  page offers unused words to switch off in its place. So nothing is cut, and the order decides nothing.
- A list can still be too long, from a hand-made edit or an import. Then ctranslate2 keeps the
  head and whisper.cpp the tail. The page says how many tokens are too many and allows only switching off.
- The list loses the reordering by hand that the field has today.

**Excluding** a word that is switched on takes it out of the hotwords too. One 「復原」 puts back
both, the word at its old place. The configuration is written first; if the dictionary's file then
cannot be written, the configuration is put back and the page says that nothing changed.

**Including again** is the button of an excluded word, adding it by typing, or switching it on (also
as a swap): the last one stores it in the dictionary and tells the model, with one 「復原」 for both,
and takes the hotword back when the dictionary cannot be written.

**Switching off** a word that only the setting names stores it as added, so that it stays in the
dictionary. If that cannot be stored (also after a swap or the switch for one model), the
configuration is put back in the same way, unless the user changed that word in the meantime. When it
cannot be put back, the page names the word and says that it is in neither place.

**A profile with its own hotwords.** The profile's list is in force, so the switches show that list.
They do not change anything: a click says which profile sets the words. The base file's
own words are neither shown as on nor written. A word of the profile cannot be excluded
here either, because the model would go on being told; other words can. The same holds for a profile's
replacements.

**A list for one model only** (「只用於目前的模型」, `model_overrides`). The page changes the list in force,
in the layer it comes from, as the form does today. The switch for that scope stays beside the bar.

**A new spelling.** Adding a word the model is told with other capitals replaces the item in the
hotwords at its place (one item, if it was there twice) and stores the spelling in the dictionary.
One 「復原」 brings back both.

**Saving.** A change on this page is written at once. It is a change of one word, never of the whole form:

1. Read the configuration file again. Take its list for the layer in question, and add or remove the
   one word there. An edit made outside meanwhile (by hand or by a tool) therefore survives.
2. Write the file with only that list changed, through a temporary file and one rename.
3. Put the new list into the running configuration, that key only.

| Case | What happens |
|---|---|
| Unsaved edits on other pages | They stay in the form, unsaved: neither key belongs to the form any more. 套用, 確定 and the question at closing are about the other pages only |
| 還原 | Goes back to the saved settings. Changes made here are saved, so they stay; 「復原」 is their way back |
| 套用 on another page | Writes the whole configuration from memory, but takes these two lists from the file first when they changed there and not here (built: `utils.OUTSIDE_LISTS`) |
| The running engine | No reload. The local engines read the list for each transcription and whisper.cpp's server gets it with the request; in API mode it is sent with each request. A recording that is not transcribed yet already uses the new list |
| An outside edit while the page is open | The page looks at the file's stamp when it is shown, when its window becomes active and before each change. The running configuration follows for these two lists only |
| 「復原」 after an outside edit | Undoes the one word. If the word is there again already, nothing happens |
| A configuration from a newer version | It is never written. The switches say so |
| An import of settings | Sets the lists as today; the page shows them |

**The strip at the bottom.** 「不收錄」 (or 「重新收錄」), 「復原」 and every message are in one strip under the
scrolling part, so they are in view whichever row is chosen. A right click on a row gives the same
actions.

**What was measured first** (2026-12-23, counts only, words in time order):

- The threshold for frequent words matters little. Of 65 corrections to a Latin term in the later half,
  the dictionary knew the term before in 19 with today's rule (3 texts, a day apart; 294 words), in 21
  with 2 texts (409 words) and in 17 with 5 texts (228 words).
- The suggestions are weaker than hoped. At the middle of the history 41 words would have been suggested. 17
  of them were said again later, but the user had to correct to only 2 of them again. So a word that
  was corrected twice is mostly not a word the model still gets wrong. Whether switching the words on
  helps or harms is still to be measured on the recordings.

## Cost

One pass over 940 records (34,000 characters, 83 days of use) takes about 35 ms. The time grows in
proportion to the records: about 3 to 4 s at 94,000 records, which is more than 20 years at the same
rate. The pass runs on a worker thread, at the first reader and not at the start of the app. A saved
correction only makes the next reader do the pass again. An unchanged source costs a few `stat`
calls. If this becomes too slow, the pass can continue from the end of the file.

With the cutting of Chinese words the first pass takes about twice as long, the next ones cut only new
texts (34,000 characters on a core held to 30 %: 0.53 s and then 0.43 s, without cutting 0.26 and 0.23 s).

## Privacy

- The file and the computed entries stay on the computer. No word goes into a log, an error text or
  a diagnostics report; those have counts only.
- The settings export does not contain the dictionary. An export of the hand-made entries needs a
  choice of its own, off by default. This is a later step.
- A word accepted into the vocabulary becomes a setting and then follows the rules of the settings:
  it is exported with them, and in API mode it is sent to the server, as the setting's help says.
