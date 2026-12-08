# `replacements` DSL — specification (v2, 2026-12-02)

The `post_processing.replacements` setting repairs words the recogniser reliably mis-hears. It is
a tiny domain-specific language. **This file is the single source of truth**: the desktop Python
(`src/whisperwriter/transcription.py: apply_replacements`), the iOS Swift package (`ios/TextProcessing`) and the
iOS repo's Python reference port (`scripts/postprocess.py`) must all implement exactly this, and
must all pass the shared cases in `tests/replacements_dsl_cases.json` (copied byte-identical into
the iOS repo's `testdata/`).

## Two forms of a spec

- **The list form** (desktop `post_processing.replacements`, from configuration schema 4, rc.8):
  a YAML list, **one rule per item**. There is no comma restriction inside an item: `a,b=>c`
  is one rule whose `from` is `a,b`. Blank items are ignored.
- **The comma-separated string** is the exchange format: the iOS settings file
  (`ios-settings.json`, which the phone still reads) and the shared cases in
  `tests/replacements_dsl_cases.json` use it. A string is split on every `,` first, and each piece
  is then one item of the list form. The desktop still reads a string written by hand (it is split
  the same way), but a rule that contains a comma cannot be written in this form, so the iOS export
  refuses such a rule instead of publishing a file the phone would read differently.

## Grammar

```
spec  := rule ( "," rule )*          (string form; the list form has one rule per item)
rule  := ws* [ "~" ] from ws* "=>" ws* to ws*
from  := one or more chars, not containing "=>"  (and not "," in the string form)
to    := zero or more chars                      (and not "," in the string form)
```

- Items are split on `,` in the string form; each item is split on the **first** `=>`.
  Leading/trailing whitespace of `from` and `to` is trimmed.
- An item without `=>`, or with an empty `from` (after removing `~` and trimming), is **ignored**
  (desktop logs `ignoring malformed replacement …`). It never raises.
- A literal comma cannot appear in a rule of the string form. There is no escaping — by design;
  the list form is how a rule with a comma is written.
- Rules are applied **in order, left to right**, each to the output of the previous one.

## Matching

Let `F` be `from` with the optional leading `~` removed.

| rule kind | when | how `F` matches |
|---|---|---|
| **plain ASCII** | no `~`, `F` is all ASCII | exact, **case-sensitive**; must not be preceded or followed by `[A-Za-z0-9_]` (the "Latin edge" — Han characters, punctuation, spaces and start/end of text all count as an edge) |
| **plain non-ASCII** | no `~`, `F` contains any non-ASCII char | exact substring, anywhere, no edge check |
| **loose** | `~` prefix, `F` is all ASCII | **case-insensitive** (ASCII letters only); every run of whitespace inside `F` matches **zero or more** whitespace characters in the text; same Latin-edge check as plain ASCII at both ends |
| loose + non-ASCII | `~` prefix, `F` contains non-ASCII | **invalid → ignored** (logged). Case-folding and spacing rules for Han text are deliberately not defined. |

- "Whitespace" = Unicode whitespace (`str.isspace()` / Swift `Character.isWhitespace`), which
  includes U+3000 ideographic space.
- Case-insensitivity covers ASCII `A–Z`/`a–z` only, so behaviour is identical across Python `re`
  and ICU regardless of locale.

## Replacement

- `to` is inserted **literally**. No back-references, no escapes: a backslash or `$` in `to` is
  just that character. (v1 desktop passed `to` as a regex template; v2 removes that.)
- Matches are non-overlapping, scanned left to right; after a replacement, scanning resumes after
  the inserted text (the inserted text is not re-matched by the same rule).
- A match whose text already **equals** `to` is not a substitution: the desktop skips it (no
  change, not counted, no log line; rc.6). The output is identical either way, so the shared cases
  do not depend on it; it only keeps `~glab=>glab` from logging `glab -> glab` on every correct use.

## Why the design is this narrow

- **Case-sensitive by default**: the mis-hearing arrives capitalised like a proper noun (`Darker`)
  while the real English word arrives lowercase (`a darker shade`). Loose matching is opt-in, per
  rule, for words the user never says in their mis-heard form.
- **No general regex**: three implementations on two regex engines (Python `re`, ICU) disagree on
  details — Han characters as word characters, lookbehind, case folding. A wrong regex can also
  rewrite large amounts of correct text. Every feature here is something both engines do
  identically, and every implementation may build its matcher however it likes as long as the
  shared cases pass.

## Examples

```
Darker=>Docker              # "Darker image" -> "Docker image"; "a darker shade" untouched
收按=>提案                   # anywhere
~cloud code=>Claude Code    # "Cloud Code", "cloudcode", "CLOUD   CODE" -> "Claude Code";
                            # "Cloudflare", "cloud 上的 code" untouched
~clode=>Claude              # "CLODE 的 MD" -> "Claude 的 MD"
```
