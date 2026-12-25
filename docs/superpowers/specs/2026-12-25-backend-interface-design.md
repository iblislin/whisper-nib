<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# One interface for every speech backend: each model says what it can do (#383)

Status: design, 2026-12-25. No code is written. Lines are those of main at `17fd43a4` (0.4.1-rc.1).

Marks: **[read]** seen in the source or the issue. **[measured]** run for this document. **[guess]** not checked.

## 1. In ten lines

1. `GET /v1/capabilities` gets one new optional member, `model_details`: one entry for each model.
2. An entry has at most ten facts. Each of them has a reader in 0.5.0 or 0.6.0.
3. Every fact has three states: **not there** = nothing said, do as today; **`false`** = the model cannot; **a value** = it can.
4. So an older server, OpenAI and an unknown server go on as today, and no server has to be changed.
5. The list `capabilities` in `/health` stays. It says which fields the server takes; the new entry says what the model does with them.
6. `whisper-server` does not answer the new route. The program describes it, in the same form, from the model file and a short list of features in the server's `/health`.
7. The same Python file describes the model in our own server (#305), so the two cannot differ.
8. Questions about **where** the engine runs (files, process, key) stay as they are. They are not questions about the model.
9. Cost: seven steps for 0.5.0, one of them large. One waits for #305, two wait for #272, #315 or the patch series.
10. Not taken over from the issue's list, because nobody would read them yet: instruction, draft to correct, memory (question 1).

## 2. Every place that asks for a backend by name

### How I searched, and what I may have missed

| Search over `src/whisperwriter` and `server` | Finds |
|---|---|
| `whispercpp`, `whisper_cpp`, `use_api`, `ctranslate2`, `backend ==`, `is_openai`, `capabilities`, `server_version` | names |
| `vendor`, `device_name`, `running_model`, `serves_preview`, `prompt_bpe`, `hasattr(engine` | questions by an attribute of the engine |
| `223`, `PROMPT_CAP`, `WINDOW_S`, `context_window`, `language_options`, `gpt-`, `whisper-1`, `.en` | facts of Whisper that are taken for granted |
| `BACKEND_`, `is_openai` a second time with another pattern, as a check of the first | nothing new about models |

May be missing: `tests/`, `tools/` and `bin/` (not listed here); places that take a fact of Whisper for granted without a number or a name;
translated texts, which were searched only by engine names. The branches for 0.5.0 that are not merged were not
searched, except the commit of #315.

### 2.1 Questions about the model: the new answer replaces them

| Place (`src/whisperwriter/`) | What it really wants to know | New member |
|---|---|---|
| `transcription.py:494`, `:737` `PROMPT_TOKEN_CAP` | how much text before fits | `prompt.limit` |
| `transcription.py:812` `_server_context` | the same for a server. Counts prompt and text before, **not the word list** | `prompt.shared_with_word_list` |
| `transcription.py:945` | which tokenizer counts | `prompt.unit` |
| `transcription.py:1078` `_extension_fields` | which optional fields are of use | `request_fields`, `word_list` |
| `transcription.py:1027` `transcribe_timed` | does the text come with times | `timestamps` |
| `prompt_budget.py:33` `PROMPT_CAP` | how long the word list may be | `word_list.limit`, `.unit` |
| `prompt_budget.py:58` `kept_end` | which end of a list that is too long is kept | `word_list.keeps` |
| `prompt_budget.py:94` `hotwords_sent` | is there a word list at all | `word_list` is `false` |
| `prompt_budget.py:113` `leading_space` | how the text is counted | `word_list.unit` |
| `ui/token_budget.py:72`, `:146`, `:160`, `:163` | the four above, for the counters | the same |
| `ui/app_window.py:779`, `:785`, `:787` | the same, for the dictionary page | the same |
| `ui/dictionary_page.py:87`, `:703`, `:705` | limit of the list; a text names `api.openai.com` | `word_list` |
| `config_models.py:1092`, `:1100` | which end is kept, by engine name, in the setting and its text | `word_list.keeps` |
| `config_models.py:1064`, `whisper_languages.py:50` | which languages can be chosen | `languages` |
| `config_models.py:267`, used at `:1223` and for `vad_filter` | does the model use this setting | `request_fields` |
| `whispercpp_preview.py:32`, `:126` `LANGUAGE = 'zh'` | languages of the preview | `streaming_preview.models[].languages` (there today) |
| `whispercpp_preview.py:248`, `:262` | does the server speak a preview that we know | `streaming_preview.protocol` (there today) |
| `whispercpp_preview.py:314`, `:316`; `result_thread.py:178` | is there a preview | `streaming_preview` is there |
| `main.py:2476`, `:2491`; `ui/transcripts_view.py:85` | can a transcript be made | `timestamps`. The rule "only on this computer" stays beside it |
| `transcripts/context_window.py:52` | seconds of sound in one request | `window_s` |
| `transcription_timing.py:18`, `transcribe_progress.py:29` | the same, fixed at 30 | `window_s` |
| `whispercpp_backend.py:116` | 223 "for every Whisper model" | `prompt.limit`, from the file's header |

In the server:

| Place (`server/gateway/`) | What it really wants to know | New member |
|---|---|---|
| `backends.py:199`, `:234`; `app.py:498` | which optional fields the engine honours | `request_fields`, `word_list`, asked from the backend |
| `app.py:214` | the language is passed on unchecked | `languages` (422 for others; planned in #305, task T8) |
| `app.py:371` | the list of models, without what they can do | passes `model_details` on, cut to what the key may use |
| `config.py:59` `max_concurrent` | how many decodes the backend can run. Set by hand today; #335 lets the server measure it | `parallel_transcriptions` |

### 2.2 Questions about where the engine runs: they stay

They ask "is there a process, a file or a key that this program has to look after". After #272 they all mean "not the API",
so one helper `runs_local_engine(options)` can take the place of the pair `use_api` / `backend`.

| Places | What they want to know |
|---|---|
| `models.py:463`, `model_check.py:48`, `model_notice.py:98`, `model_delete.py:173`, `load_times.py:67`, `shipped_files.py:201`, `diagnostics.py:252` and `:272`, `selftest.py:122` | are there model and program files of ours to check |
| `main.py:693`, `:996`, `:1816`, `:2229`, `:2231` | is there an engine to load or to start again |
| `transcription.py:850`, `:1037`, `:1588` | which way the request goes (process here, or HTTPS with a key) |
| `config_models.py:254` to `:275`, `ui/settings_window.py:426` | which settings of the installation are shown |
| `main.py:2497` | does the engine compute on the processor (a hint that it is slow) |
| all other uses of `is_openai`: `transcription.py:1205`, `:1220`, `credentials.py:493`, `key_health.py:119`, `api_watch.py:165`, `ui/api_account.py:216` | whose key may be sent where, and may the server be asked. **A matter of safety: never answered by a server** |
| `transcription.py:1176` | does the server do the post-processing. `/health` says it today |

### 2.3 Names that are only labels or go with #272

| Places | What happens |
|---|---|
| `main.py:1956`, `:2506`, `app_info.py:75`, `model_ids.py:108`, `transcripts/chunk_timing.py:51`, `transcription.py:376` | a label or a key for statistics. It may stay a name |
| `transcription_timing.py:69` | counts the tokens of the result with the model file. No model file, no count, as today |
| `main.py:2499`, `:3014`, `result_thread.py:181`, `config_models.py:272`, `:758` and all of `ct2_*` | removed by #272 |

### 2.4 Three faults found on the way (not repaired here)

- `prompt_budget.py:100` looks for `api.openai.com` anywhere in the address. The request uses the strict `is_openai`. For a
  look-alike address the counter says "not sent" while the words are sent [measured: both functions called with `http://api.openai.com/v1`].
- `_server_context` leaves the word list out of its count. With #305 both share 223 tokens on the server, and its plan cuts
  the **start** of `prompt`: that is the user's initial prompt, the fault of #283 again [read].
- The program sends `vad_filter` and `condition_on_previous_text` to a server (`transcription.py:1083`), but the settings
  window hides both in API mode (`config_models.py:1137`) [read]. See question 3.

## 3. What a model says about itself

### Three states

| In the entry | Means | The program |
|---|---|---|
| member not there | the server does not say | does what 0.4.1 does |
| `false` | the model cannot do it | does not send it; the settings say so (0.6.0) |
| a value | the model can, up to the limits given | uses it |

An entry that is missing, a value of a wrong type and an unknown word (`unit`, `timestamps`, `format`) count as **not
there**. One bad member never spoils the others.

### The members of an entry

| Name | Type | Meaning | Not there means | Filled in by | Read by |
|---|---|---|---|---|---|
| `id` | string | the name in `transcription_models` | (required) | server | the program, to find its model. 0.5.0 |
| `aliases` | list of strings | other names that mean this model (#305) | no other names | gateway, from `MODEL_ALIASES` | the program: its stored name may be an old one. 0.5.0 |
| `languages` | list of codes | what the model was made for. ISO 639-1; 639-3 where that has none | every language of Whisper | file header (`en` for an English-only file), else the catalogue | gateway, to refuse others. 0.5.0. The settings' list. 0.6.0 |
| `punctuation` | boolean | the text has punctuation | it has | catalogue | the model page and the post-processing page say it. 0.6.0 |
| `word_list` | `false` or `{limit, unit, keeps}` | takes `hotwords`; how much; which end of a longer list is kept (`start`, `end`) | sent as today, 223 tokens, the server decides which end | file header | counters, dictionary page, request. 0.5.0 |
| `prompt` | `false` or `{limit, unit, shared_with_word_list}` | takes `prompt`: the initial prompt and the text before. The end of a longer one is kept. The last member: one limit for both | sent as today, 223 tokens, a limit of its own | file header and server features | `context_to_send`, `_server_context`, counters. 0.5.0 |
| `request_fields` | list of strings | which of `temperature`, `temperature_fallback`, `vad_filter`, `condition_on_previous_text` change something | the list in `/health` | backend | gateway. 0.5.0. The settings. 0.6.0 |
| `window_s` | `false` or number | seconds the model hears at once. `false`: it has no window | 30 | file header (`context_window.py` reads it today) | progress bar, "per 30 s" on the Status page, second pass (#218). 0.6.0 |
| `max_audio_s` | number | the longest recording, sent as the app sends it (WAV, 16 kHz, mono) | not known: sent, and refused with 413 | gateway, from its upload limit | the request: says "too long" before the upload. 0.5.0 |
| `timestamps` | `false` or `"segment"` | `verbose_json` has `segments` with `start` and `end` | none are promised | backend | Transcripts page. 0.6.0 |
| `corrections` | `false` or `{format, limit}` | takes the user's evidence of #224 with the request | it does not | server features | request and dictionary page. 0.5.0, with #224 |

Notes:

- **Text before** and the initial prompt travel in one field, so they are one member.
- **`unit`** is `whisper_tokens` (the shipped multilingual tokenizer, no space in front) or `characters`. A model with another
  tokenizer says `characters`, because the program cannot count its tokens. Unknown unit: no counter, as today without a tokenizer.
- **`corrections.format`** is a version, like the protocol of the preview: `whispernib-corrections.v1`. #224 defines what is in it.
- **`corrections` is no permission.** A server elsewhere gets the evidence only if the user allows it (#224).
- **An open word, not an enum.** `docs/api/compatibility.md` calls a new enum value in an answer a breaking change. So these are strings
  with known values, like the list in `/health`.
- **`segments`** in the answer is new in the contract too (optional). The server of 0.5.0 does not send them.

### Beside the entries, for the whole server

| Name | Type | Not there means | Read by |
|---|---|---|---|
| `streaming_preview` | as in the contract today | no preview | the program. Local: 0.5.0. Server: with #181 |
| `parallel_transcriptions` | integer from 1 | 1 | **the gateway**, from the backend service, for its queue. 0.5.0 (#305, #335). A number set by the administrator wins |

### Looked at and left out

| From the issue's list | Reserved name | Why not now |
|---|---|---|
| instruction | `instruction` | only a model with a language model behind it would take one (#382). #384 ports the small one first, which has none |
| draft to correct | `draft` | the same, and no part of the program makes such a request |
| memory | none | wanted **before** a model is loaded, so the running server is the wrong one to ask. It belongs in the list of models (`models.py`) |

They are added when the first reader is written. A new optional member is a compatible change, so waiting costs nothing.

### In `openapi.yaml`

`Capabilities` gets the two optional members `model_details` and `parallel_transcriptions`. `transcription_models` stays a list of strings: another type would be a breaking change.

```yaml
ModelDetails:
  type: object
  required: [id]
  additionalProperties: true
  properties:
    id: {type: string}
    aliases: {type: array, items: {type: string}}
    languages: {type: array, minItems: 1, items: {type: string}}
    punctuation: {type: boolean}
    word_list:
      oneOf:
        - {const: false}
        - type: object
          required: [limit, unit]
          properties:
            limit: {type: integer, minimum: 1}
            unit: {type: string}
            keeps: {type: string}
    prompt:
      oneOf:
        - {const: false}
        - type: object
          required: [limit, unit]
          properties:
            limit: {type: integer, minimum: 1}
            unit: {type: string}
            shared_with_word_list: {type: boolean}
    request_fields: {type: array, items: {type: string}}
    window_s: {oneOf: [{const: false}, {type: number, exclusiveMinimum: 0}]}
    max_audio_s: {type: number, exclusiveMinimum: 0}
    timestamps: {oneOf: [{const: false}, {type: string}]}
    corrections:
      oneOf:
        - {const: false}
        - type: object
          required: [format, limit]
          properties:
            format: {type: string}
            limit: {type: integer, minimum: 1}
```

### How the program asks a server

1. The background thread that asks `/health` today asks `/v1/capabilities` next, with the stored key.
2. It asks only when `/health` is that of a WhisperNib server of 0.4.0 or later. OpenAI and other servers are never asked.
3. It follows no redirect. A 401 or any other fault means "nothing said". It is no notice, and it says nothing about the key.
4. The answer is kept for address, key and model. A dictation reads only what is kept and never waits, as with `/health` (`server_version.py:8`).
5. An answer holds for its address and key until the program ends. Another address or key is asked when settings are applied. A fault of the server is asked again then too, after a minute at the earliest.
6. A key that cannot stand in a header is not sent, here and everywhere (`credentials.sendable`): the HTTP library writes the header it refuses into its log and its exception. A host name that urllib and httpx read differently is not asked.

## 4. The local `whisper-server`

It speaks `/inference` and `/stream/*`, not our API. `whispercpp_backend.py` translates; that stays.

| | A. The server answers `/v1/capabilities` | B. The program describes the model | C. The backend service of #305 also runs on the desktop |
|---|---|---|---|
| How | a patch in C++ | Python: file header, catalogue, features of the server | our Python service between program and `whisper-server` |
| Knows about the model | the header only | header and catalogue (punctuation, languages) | as B |
| Knows how the request is built (what shares 223 tokens, the voice detection values) | no, that is Python (`build_request_fields`) | yes | yes |
| A `whisper-server` that the user built | silent, so B is needed as well | works | works |
| Our server (#305) | a second description, in Python | **the same file**, copied into the image as `whispercpp_tokens.py` will be | the same |
| Cost | one patch of about 100 lines [guess], a new tree hash in two files, each fact in two languages | one module, one very small patch | FastAPI and httpx in every package, one more process, a slower start [guess] |

**Recommended: B.** A needs B anyway, and it would put rules into C++ that the program decides.

What B reads:

| Fact | Source | There today |
|---|---|---|
| `languages` | `n_vocab` in the header: under 51865 is English only (whisper.cpp v1.9.6, `src/whisper.cpp:434`) | the header is read already, `context_window.py` |
| `prompt.limit`, `word_list.limit` | `n_text_ctx / 2 - 1` from the header | the fixed 223 |
| `window_s` | `n_audio_ctx` | yes |
| `streaming_preview` | `GET /stream/info` | yes, `whispercpp_preview.state_of_info` |
| `punctuation` | a short list of our model rounds in the module below; another file: nothing said | new |
| can the server do more than v1.9.6 (`start_prompt` of #315, `corrections` of #224) | **the small patch** | no |

**The small patch:** `/health` of our `whisper-server` answers `{"status":"ok","features":["start_prompt"]}`. The program reads `/health` before the
first request anyway and throws the body away (`whispercpp_backend.py:1088`). A server without `features` has none. It is needed: a server
that does not know a form field ignores it without a word, and the program would believe that the field worked. `version` must **not** be
in it: `server_version.classify` would take that for a WhisperNib server.

**Models that are not Whisper (0.6.0):** their program is written by us from the start (#384). It answers `/health`,
`/v1/capabilities` and `/v1/audio/transcriptions` itself. Then the program needs no translation for it, only a process to start.

One module holds it all: `src/whisperwriter/model_details.py`, standard library only, no Qt.

| Function | Gives |
|---|---|
| `from_answer(body, model)` | the entry of a server's answer, checked member by member, found by `id` or alias |
| `of_whisper_file(path, features)` | the entry for a ggml file |
| `OPENAI`, `UNKNOWN` | fixed entries: OpenAI, and nothing said |

## 5. The answers written out

### Our server of 0.4.x

Unchanged, so nothing is said about the model.

```json
{"version": "0.4.1", "transcription_models": ["example-model"]}
```

### Our server of 0.5.0

One model with one old name, two decodes at once, 25 MiB for an upload. The model file is one of ours, so `punctuation` is known.
The program sends its key and gets this:

```json
{
  "version": "0.5.0",
  "transcription_models": ["example-model"],
  "parallel_transcriptions": 2,
  "model_details": [{
    "id": "example-model",
    "aliases": ["example/old-name"],
    "punctuation": true,
    "word_list": {"limit": 223, "unit": "whisper_tokens", "keeps": "end"},
    "prompt": {"limit": 223, "unit": "whisper_tokens", "shared_with_word_list": true},
    "request_fields": ["temperature", "temperature_fallback", "vad_filter", "condition_on_previous_text"],
    "window_s": 30,
    "max_audio_s": 819,
    "timestamps": false,
    "corrections": false
  }]
}
```

`819`: 25 MiB are 26,214,400 bytes, a second is 32,000. `languages` is not there, because the model knows all of Whisper's.
`keeps` is `end` since question 2 is settled. `corrections` gets a value when #224 is in the server.

### The local whisper.cpp with r7.1

Made by the program after the engine has started, with the preview's adapter. It is never sent anywhere.

```json
{
  "version": "0.5.0",
  "transcription_models": ["ggml-whisper-turbo-zhtw-r7.1-q8_0.bin"],
  "parallel_transcriptions": 1,
  "model_details": [{
    "id": "ggml-whisper-turbo-zhtw-r7.1-q8_0.bin",
    "punctuation": true,
    "word_list": {"limit": 223, "unit": "whisper_tokens", "keeps": "end"},
    "prompt": {"limit": 223, "unit": "whisper_tokens", "shared_with_word_list": true},
    "request_fields": ["temperature", "vad_filter", "condition_on_previous_text"],
    "window_s": 30,
    "timestamps": "segment",
    "corrections": {"format": "whispernib-corrections.v1", "limit": 500}
  }],
  "streaming_preview": {
    "protocol": "whispernib-local-stream.v3",
    "url": "/stream/",
    "models": [{"id": "ggml-whisper-turbo-zhtw-r7.1-q8_0.bin", "languages": ["zh"]}],
    "max_streams_per_key": 1
  }
}
```

The preview here is not the WebSocket of `asyncapi.yaml`, so its protocol has a name of its own; `v3` is the API version that `/stream/info` reports. The limit 500 is an
example, #224 decides it. With an unpatched `whisper-server`, `corrections` is `false` and `streaming_preview` is not there.

### OpenAI's API

OpenAI is never asked. The program holds this entry, chosen by the address:

```json
{"id": "whisper-1", "word_list": false, "request_fields": ["temperature"], "max_audio_s": 780, "corrections": false}
```

- `word_list` and `request_fields` say what the program does today (`transcription.py:1078`) [read].
- "Files can be up to 25 MB" and a prompt of 224 tokens for `whisper-1` [read, OpenAI's speech-to-text guide, 2026-12-25]. `780` is rounded down from 781 s at 25,000,000 bytes.
- `prompt` is not there: the program goes on with 223. For the other names (`gpt-4o-transcribe`) the guide gives no limit.

### An unknown server that speaks OpenAI's API

`/health` is missing or has no `version`, so it is not asked further. The program holds:

```json
{"id": "name-from-the-settings"}
```

Everything is sent as in 0.4.1: word list, voice detection and the other fields, because the server may know them.

### A model without punctuation and word list (stand-in for BlackBear-Flash)

```json
{
  "version": "0.6.0",
  "transcription_models": ["bare-model"],
  "model_details": [{
    "id": "bare-model",
    "languages": ["zh"],
    "punctuation": false,
    "word_list": false,
    "prompt": false,
    "request_fields": [],
    "window_s": false,
    "timestamps": false,
    "corrections": false
  }]
}
```

This is what the tests' stand-in says. What the real Flash can do is not measured; its page says no punctuation and no word list (#382) [read].

## 6. The tests that a backend has to pass

There is a black-box suite already: `tests/contract/server_suite.py`, run by `tools/contract_check.py`. It is extended, not doubled.
`whisper-server` does not speak our API, so a **small bridge in `tests/`** puts `WhisperCppBackend` behind our three routes. Then one suite serves all.

| Case | Passes when |
|---|---|
| the entry is valid | it fits the schema; its `id` is in `transcription_models`; no entry names a model that this key may not use |
| nothing said | a server without `model_details` skips the cases below, visibly |
| `word_list` has a limit | a list at the limit and one of twice the limit both give 200 |
| `word_list` or `prompt` is `false` | the field changes nothing: same text with and without it |
| `languages` | each code gives 200; one that is not listed gives 422 with the name of the field |
| `request_fields` | each listed field gives 200 |
| `timestamps` | `"segment"`: `segments` with times that do not go back. `false`: no `segments` |
| `max_audio_s` | a recording one second longer gives 413 |
| `parallel_transcriptions` is N | N requests at once all give 200 (asked of the backend, not of the gateway) |
| `punctuation` is `false` | no punctuation in the text |
| `corrections` | the format of #224 gives 200; the evidence is in no error and no log |

The suite proves what is claimed about the interface. It does **not** prove that a word list helps; that is a measurement on a graphics card.

| Backend | Where, without a graphics card |
|---|---|
| gateway with its `FakeBackend` | `server.yml`, as today. `FakeBackend` gets `model_details` |
| **bare stand-in**: `tests/fake_bare_backend.py`, says `false` to everything, ignores every field, writes a fixed text without punctuation | unit tests |
| the same without `/v1/capabilities` | unit tests: the program sends exactly what 0.4.1 sends |
| the bridge over `tests/fake_whisper_server.py` | unit tests, on Linux and Windows |
| the bridge over a real `whisper-server` with the tiny model of `tools/streaming-d/tiny_model.py` | `native-sanitizers.yml`, which builds both already. Only when a patch changes |
| our backend service with a real transcription on the processor | `compose-smoke` (#305, task T9) |

**Controls:** a server that claims a word list and answers it with 500, one that claims `segments` and sends none, and one that lists a foreign model must each **fail**
the suite. `tests/contract/test_contract_check.py` works this way already.

**For the program:** one table of the six answers of section 5 and the exact request for each. The rows for 0.4.x, OpenAI and the unknown server are taken
from 0.4.1 **before** anything is changed.

**With a graphics card, by hand before a release:** the suite over the local engine with the real model, and over the server.

## 7. The order of the work

| Step | Content | Size | Waits for |
|---|---|---|---|
| 1 | Contract: `openapi.yaml`, the three states in `compatibility.md`, examples. Schema tests, the oasdiff gate | S | nothing |
| 2 | `model_details.py`; the bare stand-in; the table of requests, taken from 0.4.1 first. Nobody reads it yet | M | 1 |
| 3 | The program asks the server in the background and keeps the answer | S | 2 |
| 4 | The local engine describes itself; the bridge and the new cases of the suite. `features` in `/health` as one more patch | M | 2; the patch: the series for 0.5.0 (#315, #338, #339) |
| 5 | The readers of 0.5.0: counters, dictionary page, `_server_context` with the word list, which fields are sent, "too long". The faults 1 and 2 of section 2.4 | L | 3, 4, **#272** and **#315**, which change the same lines |
| 6 | Server: the backend service fills in the entry, the gateway passes it on, cuts it to the key, adds aliases and length, sets its queue | M | **#305** (T5 and T8) |
| 7 | `corrections` in the request, the entry and the page | M, inside #224 | 4, the measurement of #224; for the server also 6 |

**As built in step 4 (2026-12-26):** `WhisperCppBackend.details` is the entry, `.features` what the server's
`/health` names (patch 0030). The program does not assemble the whole answer of section 5: nobody reads it there, and
the preview's state stays in `.preview`. Only the bridge in `tests/` writes the answer, without `streaming_preview`.
`start_prompt` has no member in the entry, because `prompt` is the text before as well; step 5 reads `.features` for it.

**As built in step 5 (2026-12-26):** the length is held against `max_audio_s` only for a recording that is on the disk
with its sign (#296); any other is sent, because it would be lost here. The button on the correction page sends one that
was refused all the same. OpenAI gets every request as before: its own 780 s are not used, OpenAI refuses by itself.

**Not dependent on #305:** 1 to 5, and the local part of 7. So the contract can land first, and #305 is written against it from the start.
#305 should then **not** give `WhisperCppBackend` a fixed set of capabilities as `SpeachesBackend` has.
**#377** (new name of the package) comes after all of this.

For 0.6.0:

| Work | Size |
|---|---|
| Settings: grey what the model cannot do, with the reason; `languages`, `request_fields`, `punctuation`, `corrections` | L |
| `window_s` in the progress bar and on the Status page | S |
| The Transcripts page asks for `timestamps` | S |
| The program can start a second kind of engine that speaks our API (#384) | M |
| The client of the server's preview (#181, in the milestone 0.5.0 today): it reads `streaming_preview` and needs nothing from this document | not counted here |

## 8. Risks and questions

| Risk | What we do |
|---|---|
| A server says something false about its model | the suite asks for what is claimed; section 6 has the controls |
| "Not there" and `false` are mixed up in the code | one function reads the entry; the tests have a row for each state of each member |
| The model behind a name changes while the program runs | the old entry is used until the next start. The worst case is a list that is cut, as today |
| oasdiff calls the new `oneOf` breaking | step 1 runs the gate. It does not: three members added, 0 errors, 0 warnings [measured, oasdiff 1.42.0 against v0.4.0] |
| A server of somebody else speaks our API but has its own version number | `/health` must report the version of the contract; the program compares it with its own. Said in step 1 |
| The key travels in one more request | only to the address it is stored for, without redirects, never to OpenAI's address or a server without `version` |

### Questions for the maintainer

Settled on 2026-12-25: question 1 yes, question 2 the end, everywhere. Question 3 is open, and nothing is built for it.

1. **May instruction, draft to correct and memory stay out of the contract for now?** #383 lists all three. Nobody would read them in 0.5.0, and in 0.6.0 only if the
   full BlackBear-ASR is ported. *Recommendation:* yes. The names `instruction` and `draft` are reserved here, and memory goes into the list of models.
2. **Which end of a word list that is too long is kept?** The local engine keeps the end. The plan for #305 keeps the start, as the server does today. It would be the same engine
   with two rules. *Recommendation:* the end, everywhere. The dictionary page adds new words there. `keeps` stays in the contract for other backends. The release notes of the server say it.
3. **Shall the settings "VAD filter" and "Use previous text as context" be shown in API mode, when the server says that it uses them?** Today they are sent but hidden.
   The server of 0.4.x ignores the second one, that of 0.5.0 will follow it, so a hidden setting begins to change texts.
   *Recommendation:* yes, in 0.5.0 with step 5, only for a server that names them in `request_fields`.

### Not looked at

- Nothing was started: no engine, no server, no test of the program.
- `tests/`, `tools/` and `bin/` were not searched for names of engines; step 5 needs that list.
- The branches for 0.5.0, except the commit of #315. Their lines will differ from section 2.
- What the real BlackBear models take and give; only the text of #382 and #384.
- The iPhone app. It is another repository.
