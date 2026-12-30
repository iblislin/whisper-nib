# Behavioural specification: `src/whispernib/transcription.py`

Module names in this document are relative to the `whispernib` package since #18 (the
module `x` is `whispernib.x`, and tests patch `whispernib.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (GitHub issue #2). This document describes
what the module must do, in our own words, so that a new implementation can be written without
reading the current one. The executable form of this document is
`tests/rewrite_specs/test_transcription_spec.py`; where the two disagree, the tests win and this
text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test so that changing it
is a visible, deliberate decision.

## 1. Purpose

Turns one recording (16 kHz mono int16 samples) into the text that gets typed. It:

1. optionally saves the recording as a WAV file and logs it in `index.tsv`;
2. sends the audio to one of two engines: a resident whisper.cpp server or an OpenAI-compatible
   HTTP API (0.5.0, #272: the in-process faster-whisper model is gone);
3. runs a fixed post-processing pipeline over the raw text (OpenCC script conversion with a keep
   list, the replacements DSL, punctuation repair, CJK–Latin spacing, trailing period/space,
   lower-casing).

It also exports the individual passes, which other modules call directly.

Since the server plan (#19, Task 3) the *content* steps (everything in the pipeline except the
trailing period, trailing space and lower-casing) live in `postprocess`, a module with no
application imports that the server shares. This module re-exports every name that moved
(`apply_replacements`, `convert_keeping`, `convert_with_opencc`, the other passes, the
`REPLACEMENT_*` codes, `OPENCC_CLI_TIMEOUT_SECONDS`, the private OpenCC helpers the tests use), so
callers and tests keep using `transcription.<name>`. Two things follow from the move. A test
that replaces an internal the passes call (for example `convert_with_opencc` inside
`convert_keeping`) patches `postprocess.<name>`, because the call is looked up there. The passes
log through a sink that `postprocess.set_logger` installs, and this module installs one that
calls `_say`, so a patched `_say` or `ConfigManager.console_print` still sees every message.
Standalone, `postprocess` logs nothing.

## 2. Dependencies and environment

- Imported at module load: `numpy`, `soundfile` (as `sf`), `openai.OpenAI` (imported by name),
  `config_models.SAMPLE_RATE` (16000), `utils.ConfigManager`, `postprocess`, and the standard
  library modules `io os shutil subprocess sys time` plus `datetime.datetime` (imported by name;
  `shutil`, `subprocess` and `sys` are used by `postprocess` now, and stay imported here because
  the tests reach them as `transcription.shutil` and so on).
- Imported lazily, inside functions only:
  - `whispercpp_backend` — only for the local engine.
  - `opencc` (PyPI package) — only when the OpenCC command line tool is not used.
  - `app_paths` — in `recordings_dir()`.
- External program: `opencc` on `PATH` (optional).
- Environment variables: `OPENAI_API_KEY` (API key of the OpenAI API ONLY, #132: for api.openai.com it wins over the credential store, for any other server it is not used; `credentials.effective_key`), `WHISPER_RECORDINGS_DIR` (via `app_paths`). `OPENAI_ORG_ID`, `OPENAI_PROJECT_ID` and `OPENAI_CUSTOM_HEADERS` are read by the openai library itself and are cancelled for any server that is not the OpenAI API (§5.8).

The tests replace `OpenAI`, `datetime`, `time`, `shutil.which`, `subprocess.run` and the
`transcribe_api` / `transcribe_local` / `save_recording` functions in the module namespace, and
inject fake `whispercpp_backend` and `opencc` modules through `sys.modules`. A
rewrite should keep these names and the lazy imports patchable in the same way.

## 3. Public constants

| name | value | meaning |
|---|---|---|
| `TEMPERATURE_FALLBACK_STEP` | `0.2` | step of the temperature ladder |
| `TEMPERATURE_FALLBACK_MAX` | `1.0` | highest temperature of the ladder |
| `REPLACEMENT_MALFORMED` | `'malformed'` | problem code: no `=>`, or empty left side |
| `REPLACEMENT_LOOSE_NON_ASCII` | `'loose_non_ascii'` | problem code: `~` rule with a non-ASCII left side |
| `RECORDINGS_DIR_ENV` | `'WHISPER_RECORDINGS_DIR'` | name of the override variable (shared with `ui.correction_popup`) |

## 4. Configuration read

| key | read by |
|---|---|
| `misc.save_recordings` (int, 0 = off; falsy → 0) | `transcribe` |
| `model_options.use_api` (bool) | `transcribe` |
| `recording_options.normalise_audio` (bool, default true; #83) | `levelled`, called by `transcribe_local` and `transcribe_api` |
| `model_options.local.{condition_on_previous_text, vad_filter}` | `transcribe_local`, `transcribe_api` |
| `model_options.common.{language, initial_prompt, temperature, hotwords}` | `transcribe_local`, `transcribe_api` |
| `model_options.api.{model, base_url}` | `transcribe_api` |
| the whole `model_options` section | handed to `whispercpp_backend.parse_options` |
| `post_processing.{opencc_config, opencc_keep, replacements, fullwidth_comma, numerals_to_digits, exclamation_to_period, collapse_punctuation, cjk_latin_spacing, remove_trailing_period, add_trailing_space, remove_capitalization}` | `post_process_transcription` |

`model_options.api.api_key` is **not** read here (it is never stored in the configuration, #48): the
settings window puts the key into the credential store (`credentials.store`, one entry per server
origin), and this module reads `credentials.effective_key(base_url)`: for the OpenAI API (an empty
`base_url`, or an https URL whose parsed host is `api.openai.com`: `server_version.is_openai`) a
real, non-empty `OPENAI_API_KEY` of the process environment first, else the stored key of that
origin; for any other server only the stored key of its origin (#132: a key exported for OpenAI is
never sent to another server). Nothing copies
a saved key into `os.environ`, and no `.env` is loaded.

All configuration is read at call time, on every call (nothing is cached), so a settings change
applies to the next dictation.

## 5. Functions

### 5.1 `temperature_ladder(base_temperature) -> tuple[float, ...]`

The ascending temperatures to retry a segment at: start at `base_temperature`, add 0.2 each step,
and include every value up to and including 1.0 (with a tiny tolerance so that accumulated float
error does not drop 1.0). Each value is rounded to 2 decimals. If the base is already above 1.0
the result is `(base_temperature,)`. Examples: `0.0 → (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)`,
`0.5 → (0.5, 0.7, 0.9)`, `1.0 → (1.0,)`, `1.2 → (1.2,)`.

Why: faster-whisper's repetition and silence guards only act by retrying at a higher temperature,
which needs a sequence; a scalar silently disables them.

### 5.2 `convert_with_opencc(text, opencc_config) -> str`

Script conversion. Never raises and never loses the text.

1. If the process is a frozen build (`sys.frozen` truthy) **or** no `opencc` executable is found on
   `PATH` (`shutil.which`): use the PyPI package — `opencc.OpenCC(opencc_config).convert(text)` —
   and return its result unchanged (not stripped). Any exception (package missing, bad config)
   → log `opencc_config is '<config>' but neither the opencc binary nor the opencc Python package
   is usable (<error>); leaving the transcription unconverted.` and return `text`.
2. Otherwise run `['opencc', '-c', opencc_config]` with the text on stdin, keyword arguments exactly
   `capture_output=True, text=True, encoding='utf-8', timeout=10, check=True`, and return its stdout
   with surrounding whitespace stripped. On `subprocess.SubprocessError` (non-zero exit, timeout),
   `OSError` or `UnicodeError`: log `OpenCC conversion failed (<error>); using the raw
   transcription.` and return `text`.

- **[QUIRK]** the two paths treat whitespace differently: the command line result is stripped,
  the package result is not.

### 5.3 `convert_keeping(text, opencc_config, keep_spec) -> str`

OpenCC with a list of words that must come out exactly as written.

- `keep_spec` is a comma-separated list (or `None`); items are trimmed, empty items dropped.
- For each kept word (index *i*, in list order), two forms are shielded: the word itself and its
  Simplified form, obtained as `convert_with_opencc(word, 't2s')`. The Simplified lookup is cached
  per word (an LRU cache of 256 entries, exposed as `_simplified_form`; tests clear it with
  `cache_clear()`), so each word is converted to Simplified at most once per process.
- Shielding: every occurrence of each form is replaced by the private-use character U+E000 + *i*,
  longest forms first (so a longer kept word containing a shorter one is shielded whole). If two
  words share a form, the first word in the list owns it.
- Then the shielded text is converted, and each placeholder is replaced by the kept word **as
  written** (so a Simplified occurrence comes back in the Traditional spelling the user listed).
  `s2tw` and `s2twp` convert as in 5.3.1; every other configuration is
  `convert_with_opencc(text, opencc_config)`.
- **[QUIRK]** private-use characters U+E000.. that were already in the text are indistinguishable
  from placeholders and are replaced by kept words.

#### 5.3.1 Into the characters of Taiwan (2026-12-24, #303, `src/whispernib/taiwan_script.py`)

OpenCC takes its input for Simplified, and to it some Traditional characters are the Simplified form
of another one: `里長`, `岳飛`, `游先生`, `丑時` became `裡長`, `嶽飛`, `遊先生`, `醜時`. So the step from
Simplified runs only where the text is Simplified. OpenCC's own tables (`opencc_tables.json`, made by
`tools/opencc_tables.py`) say which characters exist in Simplified only (`们`, `发`) and in
Traditional only (`們`, `發`). The characters of both (`里 后 干 只 台 岳 游 丑 余 范 于`) never
start the conversion.

| the text has | what happens |
|---|---|
| Simplified only, nothing of Traditional only | `convert_with_opencc(text, opencc_config)`, the whole text, as before |
| Traditional only, nothing of Simplified only | OpenCC's last step alone: the characters of Taiwan (`裏` → `裡`) and for `s2twp` its words (`軟件` → `軟體`). OpenCC itself does not run |
| both | the Simplified parts are converted first, then as in the line above |
| neither (`后天去里面看看`) | the words that cannot be Traditional are converted first (`后天`, `里面`), then the same |

- **The unit in a mixed text is the character, decided by its neighbours.** A character of Simplified
  only is always converted. A character of both is converted if the nearest character that shows a
  script shows Simplified: the nearest in its clause, or else in the text. So a Simplified sentence is
  converted whole, and one Simplified word leaves the names around it alone.
- `庄 肴 霉 虱 苧 熏 棱 晒` are Simplified to OpenCC, but Taiwan writes them too (`南庄`, `虱目魚`): they
  count only in a text without any character of Traditional only.
- **`台` becomes `臺`**, as OpenCC does it, and as the maintainer decided on 2026-12-24, except where
  `台` is right by itself (`天台山`, `台州`, `仙台`, `控制台`, `台積電`, `郭台銘`, `龍應台`). `兄臺`, `臺端`
  and `臺啟` are no exceptions: the Ministry of Education's dictionary writes them so. `老么` stays too.
  The test over the 63 common characters that plain OpenCC changes says for each one what becomes of it.
- **Words as evidence**, only in a text that shows neither script: the phrases of OpenCC's STPhrases
  whose Traditional form is another one. Only their places change, so `岳` beside them stays, and the
  longest phrase wins (`公里` keeps its `里` in `每公里面`). Left out by `tools/opencc_tables.py`: words
  that Taiwan writes that way too (`了解`, `宣布`, `占有`, `周末`), places and names (`水里`, `于美人`).
  In a text with a character of Traditional only they mean nothing: `鄰里面對` holds `里面`.
  After the words, in the same texts, three characters that their place shows: `后` behind two
  characters or more at the end of a clause or before `的` (`晚餐后`), `于` before `台北` and the like, `丰`
  but for `丰采`, `丰姿` and `張三丰`.
- Known price: in a text that shows neither script any other character of both outside such a word
  stays (`桌游`), and in a Traditional text a stray word of such characters stays (`腦海里的聲音`).
  A name in a Simplified text cannot be told from a word: `范先生的余额` becomes `範先生的餘額`.
- The live preview keeps such a character grey until a character shows the script, for 16
  characters (`taiwan_script.WAIT`) at most.
- **The words of `s2twp` make no nonsense of a Traditional text** (2026-12-30, #567). OpenCC takes the longest
  word at each place and knows no border between words, so `在線上` became `線上上` and `的士兵` became
  `計程車兵`. The table `taiwan_kept` has about 1,500 phrases in which such a word is not meant. They stand among the
  words of the last step, so the longest phrase wins and stays. `tools/opencc_tables.py` makes them from four lists:
  - `BORDERS`: what stands before or after a word when it reaches over a border (`在|線上`, `推導|出`);
  - `WHOLE`: words and names with one of the words in them (`包羅萬象`, `數據機`, `高級中學`);
  - `MOSTLY_ANOTHER`: `奔馳`, `萬象`, `全局` and `布爾` stay, but for the places that are listed (`開奔馳`, `飛往萬象`);
  - `LONGER`: longer words of which only a part is exchanged (`用戶名稱`: `使用者名稱`).

  They are not in `opencc_builtin_keep.json`: that list works on Simplified text and on `s2tw` too, by plain
  replacement, and must not change there. A good word for another good word (`支持`: `支援`) is exchanged as before.
- Known price: the lists hold what was found. The car `奔馳` and the city `萬象` stay where nothing listed stands
  beside them (`他有兩部奔馳`). `他現在線上` stays, whichever of the two is meant.
- A text that OpenCC converts whole, which is Simplified, does not get the table: `边境的士兵` still becomes
  `邊境計程車兵`.

### 5.4 Replacements DSL: `parse_replacement_rules(spec)` and `apply_replacements(text, spec)`

The grammar and matching semantics are defined normatively by `docs/replacements-dsl.md` (v2) and
the shared case file `tests/replacements_dsl_cases.json`, which is shared byte for byte with the
iOS implementations; the rewrite must pass every case in it. Summary of the observable contract:

`parse_replacement_rules(spec) -> (rules, problems)`

- Falsy spec → `([], [])`.
- Items are separated by `,`. An item without `=>` → problem `(item.strip(), 'malformed')`.
- Split at the **first** `=>`; both sides trimmed. A left side starting with `~` is a loose rule;
  the `~` and following whitespace are removed. An empty left side → `'malformed'`. A loose rule
  whose left side is not pure ASCII → `'loose_non_ascii'`.
- Valid items become `(wrong, right, loose)` tuples in input order.

`apply_replacements(text, spec) -> str`

- Falsy spec → `text` unchanged, nothing logged.
- Each problem is logged first: `ignoring malformed replacement '<item>'` or `ignoring invalid
  loose replacement '<item>': '~' needs an ASCII pattern` (item shown with Python `repr` quoting).
- Then rules apply in order, each to the output of the previous one:
  - plain ASCII `wrong`: case-sensitive, matched only where neither neighbour is an ASCII letter,
    digit or underscore (Han characters, punctuation, whitespace and the text ends all count as
    edges);
  - plain non-ASCII `wrong`: a literal substring anywhere;
  - loose: ASCII-case-insensitive (only ASCII letters fold), each whitespace run in `wrong` matches
    zero or more whitespace characters (Unicode whitespace, including U+3000), with the same Latin
    edges.
- `right` is inserted literally (backslashes and group references are not interpreted).
- For every rule that matched, log `replaced '<wrong>' -> '<right>' x<count>`.
- Never raises on a bad spec.

### 5.5 Punctuation and spacing passes

`collapse_punctuation(text)` — every run of two or more adjacent characters from the set
`，。：；！？、,:;!?` becomes the run's **last** character. Ellipses (`…`, `.`) are not in the set
and are untouched; a space between marks breaks the run. Then `drop_unmatched_close_paren` is
applied to the result.

`drop_unmatched_close_paren(text)` — scanning left to right with a depth counter over full-width
`（` / `）`: a `）` with nothing open is removed; everything else is kept, including unclosed `（`.
ASCII parentheses are not touched.

`exclamation_to_period(text)` — `！` → `。` and `!` → `.`, everywhere.

`cjk_latin_spacing(text)` — in this order:

1. insert one space between a Han character and an immediately following ASCII letter or digit, or `#`
   that an ASCII digit directly follows (the `#` since 2026-12-27, #319, the maintainer: `看 #420`;
   a colour like `#1a2b3c` is treated the same);
2. insert one space between an ASCII letter or digit, or a `%` that directly follows an ASCII digit, and
   an immediately following Han character (the `%` since 2026-12-27, #319: the maintainer writes a
   percentage as in English, `100% 同意`, `10% 以上`);
3. remove all spaces (U+0020 only) immediately before a full-width mark;
4. remove all spaces immediately after a full-width mark.

"Han" means U+3400–U+4DBF, U+4E00–U+9FFF and U+F900–U+FAFF (kana, Hangul and full-width punctuation
are not Han). The full-width marks (changed 2026-12-10, postproc: every full-width punctuation
mark, not only the first eighteen below) are U+3001–U+3003 (`、。〃`), U+3008–U+3011 (`〈〉《》「」『』【】`),
U+3014–U+301F, U+3030, U+303D, the full-width forms of ASCII punctuation U+FF01–U+FF0F, U+FF1A–U+FF20,
U+FF3B–U+FF40 and U+FF5B–U+FF60 (`，；：？！（）＋～／％` and the like; full-width digits and letters are
not punctuation) and `…` (U+2026); the original set `，。、；：？！（）「」『』【】〈〉《》…` is inside it.
Existing spaces between Han and Latin are left as they are; underscore is not Latin here. Digits
count as Latin (`第3輪` is `第 3 輪`); no space is added next to any other punctuation mark, ASCII
included (`中文,abc`, `用%表示`, `看#標題`, `看##420` stay). The full-width `％` is a full-width mark and gets none (`10％以上`);
`numerals_to_digits` writes the ASCII `%`. A second run changes nothing.

`fullwidth_comma(text)` (new 2026-12-10, setting `post_processing.fullwidth_comma`, default on) —
every ASCII `,` whose nearest non-whitespace neighbour before it (in the text converted so far) or
after it (in the input) is CJK context (Han, kana, full-width punctuation: the class of
`exclamation_to_period`) becomes `，`, and the U+0020 spaces directly before and after that comma are
removed (a newline stays). A comma with no CJK neighbour on either side stays: `a, b`, `1,000`,
`Docker, Kubernetes` inside a Chinese sentence, `OK,` at the end. `Docker, 然後` is `Docker，然後`;
`然後,Docker` is `然後，Docker`; `好,,然` is `好，，然` (collapse then reduces the run).

`numerals_to_digits(text, keep_spec)` (new 2026-12-18, #5 layer 3, setting
`post_processing.numerals_to_digits`, default on; the rules live in `whispernib.numerals`) —
writes Chinese numerals as Arabic digits by the maintainer's eight rules of 2026-12-18 (issue #5).
A numeral is a maximal run of `零〇一二兩三四五六七八九十百千萬億`; a run that is not exactly one
well-formed number (`兩三`, `三四十`, `十兩`) is left alone. Spaces are not added: `cjk_latin_spacing`
does that later.

1. `一` with a measure word stays (`一個`, `一次`, `一分鐘`, `一天`). Fixed words never change, and a
   run that touches one is left whole: `五四三`, `七七八八`, `四周`, `十字`, `這兩天`, `那兩天`,
   `前兩天`, `過兩天`, `這一`, `那一`, `哪一` (`numerals.NUMERAL_FIXED_WORDS`), and the words of the
   user's `opencc_keep`.
2. 2–9 and `兩` with a general measure word stay (`兩個`, `五條`, `三年級`); with a unit of time or
   measurement they become digits (`五分鐘` → `5分鐘`, `三天`, `兩頁`, `三個月`, `八 GB` → `8 GB`).
3. 10 and above with any measure word or unit become digits (`十九床` → `19床`, `一百二十頁` →
   `120頁`); a round `萬` / `億` stays (`十五萬塊` → `15萬塊`; `三萬五千筆` → `35000筆`), and so do both
   together (`一億兩千萬人` → `1億2000萬人`, #472). Without a
   measure word nothing changes (`十分重要`, `十萬火急`).
4. After `第`: a place in a document (`頁章節行列欄段篇冊卷集版`) becomes digits (`第六頁` → `第6頁`,
   `第七第八章` → `第7第8章`); any other ordinal stays (`第一個`, `第二點`, `第十二個`).
5. A month (`十二月` → `12月`, 1–12, `一月` too), a day before `號` (1–31) or before `日` after a
   month, and an hour before `點` (0–24) become digits. The hour needs a part of the day right before
   it (`早上 上午 中午 下午 晚上 凌晨 傍晚 半夜 清晨 早晨 夜裡`), or `半` / `整` / `鐘` / minutes with
   `分` after `點`, or to start or end a range of such times (`九點到九點半` → `9點到9點半`).
   Minutes become digits with `分`, or without it after a part of the day when they have two digits
   (`晚上八點二十` → `晚上8點20`; `下午三點一起` keeps `一起`). A run right after `拜 期 週 周` is a
   weekday and stays whole (`禮拜五`, `下週二`, `週二十點半`).
6. Approximations and ranges stay: a run with `幾 多 餘 來` after it or `幾 數` before it, a run
   on either side of `到 至 ～ ~ 、` with another numeral on the other side, a list of counts of the
   same measure word (`三週四週五週`), the sides of a decimal (`三點五`) and of a fraction (`三分之二`).
7. Three or more of `零〇一二三四五六七八九`, nothing else, are digits read one by one
   (`六三七` → `637`, `二〇二六年` → `2026年`), except counting up by one (`一二三`, `四五六`).
8. `百分之` X becomes X% (`百分之五` → `5%`, `百分之百` → `100%`, `百分之三點五` → `3.5%`), unless X is
   an approximation or a range.
9. (#319; digits are the rule, Chinese numerals the exception) A number of 10 or more that stands
   alone (no rule above changes or holds it, no measure word after it) becomes digits, round or not
   and also said the short way (`二十九` → `29`, `兩百` → `200`, `一百八` → `180`, `兩千三百萬` →
   `2300萬`). It stays when it is `十` alone, a short form behind `版本`, has `億` with a rest, is followed
   by `世` (not `世紀`) or by `姨 郎 哥 叔 爺 娘 嬸 姑 妹 莊 庄 路 街`, stands after `初 《 〈 正月 臘月`, or
   is part of a word of `numerals.STANDING_WORDS` (idioms, titles and names). In the middle of a
   clause it also needs a counter after it (`席`, `世紀`, `分` ...) or a naming word before it (`附件`,
   `房號是` ...; `numerals._says_what`). And where another number of its clause stays in Chinese, it
   stays too (`十五加五`). Behind `ticket issue PR MR 井字號 編號 號碼` the last two do not apply.
   `井字號` with a number right behind it becomes `#` and the number (`井字號四百二` → `#420`, `井字號五`
   → `#5`), not before `下 次 個`; without a number the word stays (`井字號一定要加`, `井字號兩邊`).
   Rule 4 also writes an ordinal of 100 or more in digits (`第兩百九十一張` → `第291張`), when a measure
   word, a counter, a mark or the end follows it (`第一百貨公司`, `第一千萬不要` stay), and
   `五十步笑百步` is a fixed word of rule 1.
   - **Where the number ends.** The run is greedy, so it can hold the first character of the next word
     (`兩百一起買`, `附件三千萬不要`). Rule 9 changes a number only when what follows shows that it ends
     there: a mark, a space, a Latin letter, the end, a counter, or a character of the closed list
     `numerals._AFTER_A_NUMBER` (a shorter one behind `一`). A noun may also follow a number of `萬` or
     `億` (`五百萬選民`), unless `萬` and that character make a word (`萬能`). A number with `萬` behind a
     name that carries a number stays (`方案一百萬預算`), and so does one end of a range (`一分到一百分`)
     and the number of a heading (`十一、`).
   - The rules above follow the same idea with a list of words (`numerals._WORDS_FROM_A_DIGIT`):
     `分機六三七一直`, `百分之五十一定`, `下午三點二十一起` keep the numeral. A short form before a measure
     word is two numbers and stays (`十萬一個月`, `一百三個`; `台幣` may follow it).
   - In doubt the number stays. The value never changes (`tests/test_numerals.py`, `TheValueNeverChanges`).

A version with dots (`版本三點二` → `版本3.2`, `零點四點十二` → `0.4.12`) becomes digits when `版`, `版本`,
`rc`, `r` or `v` stands directly before it (`r`, `v`, `rc` not after a Latin letter) or `版` or `rc`
after it, and when what follows shows that it ends, as in rule 9 (`新版一點一滴` stays). Beside `版` or
`版本`, two parts that can be read as a time stay (`正式版九點三十上線`); `版本三點十二` becomes `版本3.12`.

Each call that changes something logs one line, `numerals to digits: '五' -> '5' (rule 2), ...`.
The step is linear in the text (the gateway runs it on a stranger's text).

### 5.6 `post_process_transcription(transcription) -> str`

Reads the `post_processing` section, then applies, **in this order**:

1. remove every U+FFFD (replacement character), then strip surrounding whitespace — the only strip
   in the pipeline;
2. OpenCC: if `opencc_config` (missing → `'off'`) is truthy and not `'off'`,
   `convert_keeping(text, opencc_config, opencc_keep)`;
2b. if `numerals_to_digits`: `numerals_to_digits(text, opencc_keep)` (after 2 because its rules
   are written in Traditional characters, before 3 so a replacement's output is never changed);
3. `apply_replacements(text, replacements)` — so rules see the converted (e.g. Traditional) text;
3b. if `fullwidth_comma`: that pass (after 3 so a rule sees the model's own `,`, before 4 and 5 so a
   run it makes, `，,`, is collapsed);
4. if `exclamation_to_period`: that pass;
5. if `collapse_punctuation`: that pass (after 4, so `！。` ends as a single `。`);
6. if `cjk_latin_spacing`: that pass;
7. if `remove_trailing_period` and the text ends with an ASCII `.`: remove that one character
   (`。` is not removed; `..` loses only one dot);
8. if `add_trailing_space` and the text is not empty: append one space;
9. if `remove_capitalization`: lower-case the whole text.

The three keys of steps 7–9 are required: a missing one raises `KeyError`. The others default to
off when missing.

- **[QUIRK]** step 6 can create a run of punctuation that step 5 already passed over: `好， ，好`
  becomes `好，，好` with both passes on.
- **[QUIRK]** `.` is not collapsible, so with steps 4 and 5 on, `Wow!!` becomes `Wow..`.
- **[QUIRK]** a replacement that produces leading/trailing whitespace keeps it (step 1 has
  already run).
- **Built-in OpenCC keep list** (2026-12-10): in step 2, when `opencc_config` starts with `s2`
  (a conversion into Traditional), the words of `src/whispernib/opencc_builtin_keep.json` are
  shielded exactly like the user's `opencc_keep` words, listed after them, with placeholders
  U+F000 and up (the user's start at U+E000). The list is data shipped with the program, never
  part of the stored settings. It holds words OpenCC damages although they are right (`是只有` is
  turned into `是隻有`, `說明了` into `說明瞭`, `別名表` into `別名錶`); each entry carries its Simplified
  spelling and a short example, and `tests/test_postprocess.py` re-proves every entry against the
  installed OpenCC. Known price: a Simplified measure word directly followed by a listed word
  (`一只有趣的猫`) keeps its `只`.

#### 5.6.1 The same steps on the live preview (#238, `src/whispernib/preview_text.py`)

The preview of a take goes through the same steps before it is shown, so that it looks like the
text that will be pasted. `result_thread.start_preview` is the one place that does it, for both
previews (whisper-server's stream, the partials), on the preview worker's thread.

An engine gives a committed part, which only grows, and a provisional part. What is shown is the
result for both together; of it, the characters that no later sound can change are drawn as settled
and the rest in grey. A character shown as settled stays, always.

| step | committed part | provisional part | what waits in grey |
|---|---|---|---|
| drop U+FFFD, strip | yes | yes | spaces at the end |
| OpenCC with the keep lists | yes | yes | the last 4 Han characters since the last mark (a phrase may go on: 头 / 头发); an unfinished kept word; 后, 里 and the like until a character says which script it is (#303) |
| numerals to digits | yes | yes | a numeral until 8 characters or a clause mark follow it (三天 / 三天到五天) |
| replacements | yes | yes | an end that is the beginning of a rule's left side, wherever the engine's border cuts it |
| full-width comma, exclamation to period, collapse | yes | yes | marks at the end |
| CJK-Latin spacing | yes | yes | a `#` behind a Han character, until it is known whether a digit follows (`看 #4`); else nothing: a space comes in front of the next character |
| remove the trailing period | no | yes | the `.` at the end, left out while it is the last character |
| add a trailing space | no | no | not shown: the box collapses spaces |
| lower case | yes | yes | nothing |
| a result of only punctuation is dropped (#231) | - | - | nothing is shown until there is a word |

- When a dependency is longer than the wait (0.3 % of the phrases in OpenCC's dictionaries look
  further ahead than 4 characters, long names mostly), the settled text stays as it was shown and
  the text goes on after it; the final text corrects it.
- The preview's passes log nothing and always use the OpenCC package, never the command line tool
  (0.1 s a call, 0.3 s on a slow core). The two carry the same dictionaries only when their versions
  agree, so a distribution's `opencc` of another version can make a rare word differ in the final text.
- The work per update does not grow with the take: only a window of at most about 70 settled
  characters and the unsettled end is processed; the text before it is kept. While a `（` is open the
  window may grow to 256.
- The partials have no committed part. The last 64 characters are processed; the label shows 16.

Measured with `tools/preview_text_bench.py` (synthetic takes from public sentences, half of them in
Simplified characters, 21,788 updates):

| what is shown | updates that changed settled text | updates that differ from the pasted text of the same raw text |
|---|---|---|
| the engine's text (before #238) | 0 | 21,278 |
| the pipeline on each part, without the waits | 1,248 | 0 |
| `preview_text` | 0 | 0 |

The price is grey text: 7.9 characters per update instead of 3.9. One update takes 0.2 to 0.4 ms
(median) on one core limited to 30 %, for takes of 100 to 6,400 characters; without the window the
last updates of the longest take need 11 ms.

### 5.7 Local engine

**Changed in 0.5.0 (#272)**: whisper.cpp is the only local engine. The faster-whisper engine, its
retry on the CPU after a CUDA failure (#69) and `local_backend()` are gone.

`create_local_model()`

- Log `Starting whisper.cpp server...`; `opts = whispercpp_backend.parse_options(<the
  model_options section>)`; return `whispercpp_backend.WhisperCppBackend(opts,
  log=ConfigManager.console_print)`. (Starting and supervising the server is that module's job;
  see `docs/whispercpp-backend.md`.) Without a model on the computer: log it and return `None`.

`transcribe_local(audio_data, local_model=None) -> str`

- **Added in #83**: the audio first goes through `levelled(audio_data)`: when
  `recording_options.normalise_audio` is true (the default) it is `audio_gain.peak_normalise`d,
  otherwise it is the very same array. Everything below receives that audio. `transcribe_api`
  does the same before it writes the WAV (§5.8). The recording saved by `save_recording` is never
  normalised (`transcribe` saves before any engine function runs).
- **The text before (`context`, continuous mode and transcripts; #283,
  tests/test_prompt_context_budget.py).** It is joined to the configured prompt with one space.
  Only its end goes along: at most `CONTEXT_MAX_CHARS` (200) characters, as
  `context_to_send(prompt, context, count, limit)` returns it. With `count`, the joined string
  has at most `limit` tokens, the configured part is never cut, and a configured part that
  takes `limit` tokens or more by itself gets no context. Per engine:
  - whisper.cpp: the prompt is `hotwords`, the limit 223, counted by `whispercpp_tokens` with
    the vocabulary of the model file, the string as sent; without a readable vocabulary, the
    UTF-8 length in bytes (never lower than the token count). No request is made to count.
  - API: the prompt is `initial_prompt`, the limit 223, counted with the bundled
    `assets/whisper-tokenizer.json` (bytes when it cannot be loaded). Without an initial prompt
    only the 200-character limit applies.
- If no model is given, one is created with `create_local_model()` (each call — the caller is
  expected to pass the resident model).
- Compute `parse_options(model_options)`; if it differs (`!=`) from the model's
  `opts` attribute, call `local_model.update_options(new_opts)`; return
  `local_model.transcribe(audio_data, 16000)` unchanged.
- The dev switch (`simulate.py`, `--simulate-error`): `simulate.fire('cuda-oom', 'cuda-device')`
  runs before the decode, `simulate.fire('model-load')` before the server is started and
  `simulate.fire('network')` in `transcribe()` before the engine is chosen.
  Nothing armed: nothing happens.

### 5.8 API engine: `transcribe_api(audio_data) -> str`

1. Client: `OpenAI(api_key=<`credentials.effective_key(base_url)`: for the OpenAI API a non-empty
   `OPENAI_API_KEY` of the environment, else the key stored for that server (#132: for any other
   server the stored key only), or, if there is neither, the placeholder or an error (#129, see the
   end of this section)>, base_url=<api.base_url, or
   'https://api.openai.com/v1' if empty or null>, timeout=httpx.Timeout(15.0, connect=2.0), max_retries=3)`. A new client per
   call. (#86: null is the default of `api.base_url`; the settings window shows OpenAI's address
   as the empty field's placeholder.) **(0.3.2, #132)** For a server that is not the OpenAI API the
   client also gets `default_headers` that cancel what the openai library would read from the
   environment on its own: `OpenAI-Organization` and `OpenAI-Project` (`OPENAI_ORG_ID`,
   `OPENAI_PROJECT_ID`) and every header named in `OPENAI_CUSTOM_HEADERS` are `Omit()`; a custom
   `Authorization` line is overwritten with the key of this call (omitting it would drop the real
   key, measured). The OpenAI API gets the client exactly as before. `OPENAI_ADMIN_KEY` and
   `OPENAI_WEBHOOK_SECRET` are read by the library but never become part of a transcription
   request (`tests/test_env_key_scope.py` records the request a local server receives).
   The short timeout plus retries is deliberate: a request stuck in a stalled ssh tunnel is
   resent instead of hanging for the SDK's 600 s default. **(0.4.1, #357)** A server that is only
   slow must not get the same recording again at once: after a TIMEOUT the client waits 5 s, then
   10 s, and then raises the timeout; a recording above 30 s is sent again only once. For a
   recording above 15 s, the timeout's `read` is its length in seconds, at most 120. Every other
   retry stays with the SDK (a 503 waits for its `Retry-After`).
   **Whether the server is there** is decided beside the request (`api_watch.Watch`, which runs the
   SDK call on a thread of its own; the caller waits). Connecting takes at most 2 s for each address
   of the name (they are tried one after the other) and 4 s in all, the name lookup and TLS
   included; a ping connects within the same limits. While the answer is awaited, `GET /health` is asked every 3 s, with 2 s for the reply, without key
   or cookie; two in a row without a health answer end the wait and close the connection. Both raise
   `APIConnectionError('The server does not answer: ...')`, with no further try. Only a server
   whose `/health` says `"quick": true` (our gateway from 0.4.1) is judged so: known from
   `server_version`, or found out by the first ping. Any other answer (404, 401, a redirect,
   another health, an older gateway's) means that it is never pinged again
   in this process; a first ping without any answer is repeated by the next requests, 3 in all; one
   that got a server error (5xx) is repeated by each request until there is an answer (#389). The
   OpenAI API is never pinged.
   **A server that promises to be quick and answers its pings is waited for**: `read` and the waits
   above do not count, and the recording is sent once. That wait ends after 300 s from the first
   sending, or after the recording's length when that is longer: an `APIConnectionError` with
   `server_too_slow`. A 504 or 524 that comes 15 s or more after the sending is not tried again, a
   502, 520 or lost connection then only once more: `server_cut_off`. `error_log` has words of
   their own for both. The caller's `api_watch.Waits` is told once that the wait goes past `read`,
   and can end it (`WaitEnded`, which nobody reports). The recording is kept or not as in every
   failure: `misc.save_recordings` decides, and it has no row in index.tsv. One that is kept has the
   sign of `unfinished.py` with `failed`, also after a `WaitEnded` by the user, so it is listed with a
   button that transcribes it again (#296).
2. Body: the samples (after `levelled`, #83: peak-normalised to -1 dBFS unless
   `recording_options.normalise_audio` is off) written as a WAV file in memory (16000 Hz, mono, 16-bit PCM — the soundfile
   default for int16 data), uploaded as `file=('audio.wav', <bytes stream>, 'audio/wav')`.
3. Extension fields (`extra_body`): sent only when `api.base_url` is non-empty **and** is not the
   OpenAI API (`server_version.is_openai`, see the end of this section). Then `extra_body` is a dict of strings:
   - `vad_filter`: `'true'` / `'false'` from `local.vad_filter`;
   - `condition_on_previous_text`: `'true'` / `'false'` from `local.condition_on_previous_text`;
   - `temperature_fallback`: the temperature ladder of `common.temperature`, each value `str()`-ed
     and joined with `,` without spaces (e.g. `0.6,0.8,1.0`);
   - `hotwords`: `common.hotwords`, only if it is truthy.
   Otherwise `extra_body=None`. These are the four fields the self-hosted whisper-server reads to
   decode the way local mode does.
   **(0.5.0, #383)** What the server says about its model (`server_details.details`) is read once for
   each request. Of these four, `prompt` and `temperature`, those that the model has no use for are
   left out, which the log says once for each server, model and set of fields. The text before is cut to
   the limit of the model's prompt. A server that says nothing, and OpenAI, get the request as it was.
   `transcribe` does not send a recording that is longer than the server says it takes
   (`RecordingTooLong`), when it is kept with its sign: `failed too-long` (#296). A 413 has the same words.
4. Request: `client.audio.transcriptions.create(model=api.model, file=…, language=common.language,
   prompt=common.initial_prompt, temperature=common.temperature, extra_body=…)` — `temperature` is
   the scalar, not the ladder. Return `response.text`.
5. **(0.3.0, #47) A self-hosted server also gets a trace and is timed.** When step 3 sent the
   extension fields (`extra_body` is not None), the call is
   `client.audio.transcriptions.with_raw_response.create(<the same arguments>,
   extra_headers={'traceparent': '00-<32 hex trace id>-<16 hex span id>-01'})`, answered by
   `.parse()` for the response and `.headers` for the reply's headers. The trace id is new for
   every `transcribe_api` call (the SDK's retries resend the same header, so they share it). The
   app's monotonic clock is read just before and just after that call; the reply's
   `Server-Timing` (`queue;dur=<ms>, decode;dur=<ms>`) gives the server's own durations; the
   split (`api_timing.split`: network = total − queue − decode, told only when both were
   reported, never below 0) is noted on the calling thread (`api_timing.note`, taken by the
   recorder with `api_timing.take`, emitted as the `api` key of the status timing), added to the
   decode note (`trace_id`, `total_s`, `queue_s`, `decode_s`, `network_s`, so decode.jsonl rows
   carry them) and printed as one console line `API timing, trace <id>: total …, network …`.
   OpenAI itself (`extra_body=None`) is sent exactly the request of step 4: no header, no timing.
   `transcribe()` clears the API note before the engine call, like the decode note.

Errors from the SDK (network, HTTP status, timeout after retries) propagate to the caller.

- **(0.3.2, #132; was a [QUIRK]) OpenAI detection is by the parsed host.** `server_version.is_openai`
  is true for an empty or null `base_url` and for a URL whose scheme is `https`, whose host (urllib's
  parse, any case) is `api.openai.com` and whose port is absent or 443. It is false for everything
  else: a look-alike (`https://api.openai.com.evil.example/`, `https://evil.example/api.openai.com/v1`),
  a user-info trick (`https://api.openai.com@evil.example/`; any `@` in the authority is refused), a
  backslash, a space or a control character anywhere (urllib and httpx read those differently), and
  **plain `http://api.openai.com`**: the key would cross the network in the clear, so it is "a server
  of one's own": no `OPENAI_API_KEY`, the extension fields and the trace header like any other server,
  and its own stored key if the user entered one for that exact address. A proxy URL that merely
  contains `api.openai.com` is no longer OpenAI (it used to get no extension fields). This one
  function also decides the extension fields, the probe of /health, the key checks and the pages that
  say where the key comes from.
- **(0.3.1, #129) Without any key** (neither the environment variable nor a stored one) the SDK
  would raise a missing-credentials error at construction (measured 2026-12-06), even for a
  self-hosted server that needs no key. So: for the OpenAI API (an empty `base_url`, or one for which
  `is_openai` is true) `transcribe_api` raises `ApiKeyMissing` (plain words: a key is needed; error_log
  code `no-key`) before any request; for any other server the client gets the placeholder
  `NO_KEY_PLACEHOLDER` (`'no-key-needed'`) as its key, which is never stored, never shown and never
  logged, and `key_source` stays `None`. A 401 from such a request is re-raised marked
  `server_needs_key` (error_log code `server-needs-key`: this server needs a key and none is
  set) and is **not** passed to `key_health` (nothing was refused: no key was sent). A key from
  the store is sent as before to the server it was stored for.
- **(0.3.2, #132) The environment's key goes to OpenAI only.** Before, an `OPENAI_API_KEY` was sent
  to whatever server `base_url` named (over plain http too). Now another server gets its own stored
  key, or the placeholder (the #129 path). Someone who relied on the variable for a server of their
  own gets that server's 401 marked `server_needs_key` **and** `env_key_withheld` when the variable
  is set, which error_log words as code `server-needs-key-env`: the server needs a key and none is
  set for it, `OPENAI_API_KEY` is only sent to api.openai.com, and the server's key is entered in
  Settings › Model options (Recognition: API) (no new environment variable). The diagnostics page's "API key" row says the same
  (value not set, source: only sent to api.openai.com); the settings window and the account panel
  speak of the environment variable only for an address where it applies
  (`credentials.env_key_applies`, `credentials.env_key_withheld`).

### 5.9 Recordings: `recordings_dir()`, `save_recording(audio, keep)`, `log_recording(name, seconds, text)`

`recordings_dir() -> str` — delegates to `app_paths.recordings_dir()`: `$WHISPER_RECORDINGS_DIR`
if set and non-empty, else the configured `misc.recordings_dir` (as given to
`app_paths.configure`), else the platform default.

`save_recording(audio_data, keep) -> str`

1. Create the directory (with parents) if needed.
2. Name = local time `YYYYmmdd-HHMMSS-mmm.wav` (milliseconds, truncated from microseconds), from
   `datetime.now()`.
3. Write the samples as a 16 kHz WAV (16-bit PCM for int16 input).
4. Prune: list the directory's files whose names end in lower-case `.wav`, sort by name, delete all
   but the last `keep`. Other files (including `index.tsv` and `.WAV`) are not touched.
5. Return the name (not the path).

**Changed in 0.4.0 (#247)**: `save_recording(audio_data, keep, original=None, folder=None, name=None)`.

- `original` is a `capture.Original(samples, rate)`: the same sound as the microphone gave it. It is
  written instead of the 16 kHz samples, as a 16-bit FLAC at its own rate, with the suffix `.flac`.
- A clip is written to `<name>.part` and renamed, so a file of a recording's name is always whole; a
  failure removes the `.part`. Once per run, a `.part` of ours older than a minute is removed first.
- Two recordings of one millisecond get two names (the later one a millisecond on), whatever their
  suffixes.
- Pruning counts `*.wav` as above and `.flac` files whose whole name is a timestamp of ours: a FLAC
  the user put there is never deleted.
- `transcribe()` does not call it: `hand_in_recording(audio, keep, original)` fixes the folder and
  the name and gives the work to one writer thread. `finish_recordings(timeout)` waits for that
  thread; `main.cleanup` calls it, and a normal exit of the interpreter waits as well.
  `writing_recordings()` says without waiting whether that thread still has something to do; an
  update does not begin to end the program while it has (`update_blockers.find`, #250).

- **[QUIRK]** pruning is by name, over every `*.wav` in the folder: a file whose name sorts after
  the timestamp names (e.g. `zz.wav`) outlives newer recordings, and with a small `keep` the
  recording just written can be deleted at once — its name is still returned and logged.
- **Changed in 0.4.0 (#354)**: a file that cannot be removed does not stop the pruning of the others.
  It is logged once per run and tried again after each recording; its decode row stays with it.
- **Changed in 0.5.0 (#296)**: the newest 50 recordings without a text yet (those with a sign,
  `unfinished.py`) do not count for `keep` and are never deleted by it. All others, with a text or
  without, count together in the order of their names. So 50 is no limit: with a large `keep` nothing
  goes, however many wait. A sign goes with its recording.

`log_recording(name, seconds, text)` — append one line to `<recordings_dir>/index.tsv`, UTF-8,
`\n` line ending on every platform: `<name>\t<seconds with 2 decimals>\t<text>\n`, where tabs and
`\n` inside the text are replaced by spaces (a `\r` is not replaced). The file is created if
missing; the directory is not. When the file ends in a line that was cut off, that line is ended first
(`line_files.append`, #354; also for sessions.tsv, decode.jsonl and prompts.jsonl).

**Added in rc.5 (item 26)**: `transcribe(audio, local_model=None, context=None, session=None)`.
`session` is a `SessionSegment(session_id, number)` given only by the continuous recorder; when a
recording was saved, `log_session_segment(name, session_id, number, context)` first appends
`<name>\t<session id>\t<number>\t<context>\n` to `<recordings_dir>/sessions.tsv` (same flattening
as index.tsv; `context` is the end of the text before that was really sent to the model
(`context_to_send`, #283; the engine's note carries it as `_context_sent`, which is not written
to decode.jsonl), `''` when none, and when that text is of a segment that was deleted meanwhile
(`record_delete.context_to_log`, #354)), then the index line is written as above, unchanged. An `OSError` there is
logged as `could not update recordings/sessions.tsv (<error>).` and ignored. A WAV absent from
sessions.tsv is a single take.

**Added in 0.2.1 (issue #46)**: `recordings/decode.jsonl` and `recordings/prompts.jsonl`
(`src/whispernib/decode_log.py`), written after the index line, by `log_decode(name, decoded_with)`.

- `decode.jsonl`: one JSON object per saved WAV, UTF-8, `\n` endings, appended open-append-close.
  Keys: `v` (1), `wav`, `backend` (`whispercpp` | `api`; `ctranslate2` in rows written before 0.5.0), `model` (the model
  path or name the engine used; the API model for `api`), `language`, `temperature` (what the decoder
  was given: a number; in a ctranslate2 row the fallback ladder as a list),
  `condition_on_previous_text` (null where the engine has no such switch: OpenAI; whisper.cpp
  records the setting since 0.3.0, where it chooses the request's `max_context`),
  ctranslate2 rows only: `previous_text_budget_tokens` (#51: how many tokens of previous text a window
  may carry next to the hotwords, 223 minus the hotwords' tokens and never below 0; 0 while
  `condition_on_previous_text` is off; null when the model's tokenizer cannot say),
  `vad`, `previous_context` / `previous_context_chars` (the previous segment's text really passed
  in continuous mode, as the end of it that `context_to_send` left (#283); the text itself is in
  sessions.tsv), `initial_prompt_sha`, `hotwords_sha` (null when the engine was given none;
  whisper.cpp has only the hotwords string as its prompt, OpenAI gets no hotwords), `profile`
  (`ConfigManager.active_profile`, null for none) and `app_version`. The shas are of the
  configured text, not of text plus context. A row of a self-hosted API server also has
  `trace_id` (the W3C trace id the request carried, to look the dictation up in the server's
  traces, #47) and the durations `total_s`, `queue_s`, `decode_s`, `network_s` (seconds, null
  where the server did not report them). Local and OpenAI rows have none of these keys.
- `prompts.jsonl`: `{"sha", "text"}`, one line per distinct text. The sha is the first 16 hex digits
  of the SHA-256 of the UTF-8 text, or all 64 when a different text already holds that prefix.
- The engines report what they pass through `decode_log.note_decode()` (a thread-local note, so
  `transcribe_local` / `transcribe_api` keep their signatures); `transcribe()` clears it before the
  engine call and reads it after. An engine that notes nothing (a test double) leaves no row.
- Written only when the WAV was saved and is still in the folder (a small cap can prune it at
  once). An `OSError` is logged as `could not update recordings/decode.jsonl (<error>).` and
  ignored.
- `save_recording`, after deleting WAVs for the cap, calls `decode_log.prune(folder, deleted)`:
  the rows of the deleted WAVs are dropped (except a WAV that still exists under `labeled/`),
  the file rewritten through `decode.jsonl.tmp` and an atomic replace, and prompts.jsonl loses the
  texts no row refers to (before the rows go, so that a run cut short is repeated, #354). Nothing is created or touched when there is no decode.jsonl.
- index.tsv and sessions.tsv are unchanged. Why a new file and not an index.tsv column: see the
  `src/whispernib/decode_log.py` docstring (index.tsv readers split a row on tabs into a fixed column set).

### 5.10 `transcribe(audio_data, local_model=None) -> str` — the entry point

1. `audio_data is None` → return `''` immediately, reading no configuration.
2. `keep = misc.save_recordings or 0`. If `keep` is not 0: the recording is handed to the writer
   thread (§5.9, #247), and nothing here waits for it. Any error there is logged as `could not save
   the recording (<error>); transcribing anyway.`, and there is no index line. (Until 0.4.0 it was
   saved here, and an error other than `OSError` ended the dictation without a text.)
3. Start a monotonic timer (after handing over, so the logged time is the engine time plus
   post-processing).
4. `use_api` truthy → `transcribe_api(audio)`; else `transcribe_local(audio, local_model)`.
   Exceptions propagate (ResultThread turns them into its `'error'` status).
5. `result = post_process_transcription(raw)`.
6. If a recording was saved: `log_recording(name, elapsed, result)` — the **post-processed** text;
   an `OSError` is logged as `could not update recordings/index.tsv (<error>).` and ignored. The rows
   of all files (sessions, index, decode) are written before the return when the clip is complete by
   then, which is the normal case; otherwise the writer thread writes them as soon as it is (#247).
   So a row never names a file that is not there.
   `on_saved` (#289; default `None`) is called as `on_saved(name, has_text)`. For a result with words: with
   `(name, True)` right before the rows, on the thread that writes them, so whoever sees the row can know its
   window; with `(None, True)` when the recording is not kept. When the recognition failed: with
   `(name, False)` before the list hears of it (#296). For a result without words it is not called.
7. Return `result`.

## 6. Logging

All through `ConfigManager.console_print` (printed only when `misc.print_to_terminal` is on). The
exact messages are quoted in §5; the replacement log lines are what makes a false-positive rule
visible to the user.

## 7. Threading and timing

- `transcribe` runs on the `ResultThread`; `create_local_model` runs on the GUI thread at start-up
  (`main.py`) or in `selftest` / `evalset.score` workers. No locking in this module.
- Blocking calls: OpenCC CLI (≤10 s timeout), the HTTP request (up to minutes, §5; its owner can end it),
  the local model.

## 8. Platform differences

- Frozen (MSI) builds always use the OpenCC Python package, never a CLI found on `PATH`.
- `index.tsv` is written with `\n` line endings on Windows too (a `\r` once leaked into labels).
- The CLI is called with explicit UTF-8, because the Windows console code page cannot carry
  Chinese.

## 9. Dependents (call sites, 2026-12-06)

- `src/whispernib/result_thread.py`: `transcribe(audio, local_model)`.
- `src/whispernib/main.py`: `create_local_model()` at start-up (and on restart).
- `src/whispernib/selftest.py`: `local_backend`, `create_local_model`, `transcribe_local`,
  `post_process_transcription` (including the OpenCC probe text).
- `src/whispernib/evalset/score.py`: `create_local_model`, `transcribe_local`, `post_process_transcription`
  (deliberately never `transcribe`, which would save recordings and append to `index.tsv`).
- `src/whispernib/evalset/store.py`: reads `index.tsv` column 1 (the wav name).
- `src/whispernib/ui/correction_popup.py`: reads `index.tsv` and the recordings folder (same
  `WHISPER_RECORDINGS_DIR`).
- `src/whispernib/config_models.py`: `parse_replacement_rules`, `REPLACEMENT_LOOSE_NON_ASCII` (validation).
- `src/whispernib/ui/settings_widgets.py`: lazy `from whispernib import transcription` for the replacements rule editor.
- `src/whispernib/whispercpp_backend.py`: mirrors `TEMPERATURE_FALLBACK_STEP` in a comment/constant.
- `tools/make_drafts.py`: mirrors the post-processing pipeline (a copy, must be kept in step).
- Tests: `test_replacements_dsl.py`, `test_windows_default_config.py`, `test_whispercpp_backend.py`,
  `test_config_rc4d.py`, `test_settings_widgets.py`,
  `test_evalset_score.py`, `test_licensing.py` — they patch `transcription.shutil`,
  `transcription.subprocess`, `transcription.sys` and call `_simplified_form.cache_clear()`, so
  those names should survive a rewrite.
