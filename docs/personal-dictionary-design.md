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
| `blocked` | whether the user blocked it |

## Sources

| Source | What it gives |
|---|---|
| the vocabulary in the settings (`model_options.common.hotwords`) | every word |
| `corrections.jsonl`, the replaced parts of an edit | the word the user changed to: a Latin term, or a Han word of 2 to 4 characters that stands in at least 2 texts |
| `corrections.jsonl`, the text of an edit or an accept; a transcript line the user edited | a Latin term in at least 3 texts, the first and the last at least a day apart |
| the user | every word added by hand |

- Only text the user confirmed counts. Unconfirmed recognised text would teach the dictionary the
  recogniser's own mistakes. A transcript line that was not edited is therefore not a source.
- Records excluded from training (#186), weak labels and cleared texts do not count.
- A Han word from running text is not a source now: to find new Han words needs a segmentation, and
  how often the user writes an ordinary word is already in `Learned.used`.

**Reused code.** `learned_corrections.read_rows` (the last strong label of each record, exclusions
applied) and `learned_corrections.pairs_of` (the replaced parts). `Learned` stays the only learner
of "A was changed to B"; the dictionary holds words, never pairs. `prompt_budget` counts tokens.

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
| `removed` | the evidence up to `at` is forgotten; the word returns if later texts earn it again |
| `blocked` | never offered or suggested by any reader, until the user unblocks it |

- **Two writers** (a second copy of the app): every change locks a file beside it, reads the current
  file, changes one word and replaces the file. Neither writer loses the other's word.
- **Torn write:** a temporary file, `fsync`, then `os.replace`.
- **An unreadable file** is put aside as `.unreadable`, not overwritten. **A newer `format`** is left
  alone: the page says so, and no change is written.
- A word whose hand-made state is taken back leaves no line in the file.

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

## Cost

One pass over 940 records (34,000 characters, 83 days of use) takes about 35 ms. The time grows in
proportion to the records: about 3 to 4 s at 94,000 records, which is more than 20 years at the same
rate. The pass runs on a worker thread, at the first reader and not at the start of the app. A saved
correction only makes the next reader do the pass again. An unchanged source costs a few `stat`
calls. If this becomes too slow, the pass can continue from the end of the file.

## Privacy

- The file and the computed entries stay on the computer. No word goes into a log, an error text or
  a diagnostics report; those have counts only.
- The settings export does not contain the dictionary. An export of the hand-made entries needs a
  choice of its own, off by default. This is a later step.
- A word accepted into the vocabulary becomes a setting and then follows the rules of the settings:
  it is exported with them, and in API mode it is sent to the server, as the setting's help says.
