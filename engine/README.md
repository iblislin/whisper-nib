<!-- Copyright 2027 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whispernib-engine

WhisperNib's own recognition server around the whisper.cpp library (#465). It replaces the patched example server
`whisper-server` step by step. It has no HTTP and no open port: a Unix socket that only this user can reach.

State: step 2 of #465. The program does not use it yet (step 4). Preview operations come in step 3, the Windows pipe
in step 5. It is built beside `whisper-server` and is not in any package yet (step 5 puts it into the packages).

## Build

The engine links against a whisper.cpp tree that carries `packaging/whisper.cpp/patches` and is built already:

```bash
cmake -S engine -B build-engine -DWHISPER_CPP_SOURCE=<whisper.cpp> -DWHISPER_CPP_BUILD=<its build>
cmake --build build-engine
```

- `packaging/linux/build-native.sh` builds it this way and puts it beside `whisper-server`.
- ggml loads its CPU code from the program's own folder. Run the engine from a folder that holds the libraries.
- `tools/native-sanitizers.sh` builds it with AddressSanitizer and ThreadSanitizer and runs `tests/engine_suite.py`.

## Start

```bash
whispernib-engine --socket /run/user/1000/whispernib/123-abc/engine.sock -m model.bin [-vm silero.bin] \
    [-t 4] [-ng] [-dev 0] [-fa | -nfa]
```

1. The folder of the socket must exist, belong to this user, and have mode 0700. A link is not taken.
2. The path has at most 107 bytes and is absolute. Nothing may be there yet.
3. The engine makes the socket with mode 0600. It removes it at its end.
4. Standard input must be a pipe that stays open. Its end ends the engine at once, also during a recognition.
5. `whispernib-engine: ready pid=<pid> protocol=<version>` on standard error: the model is loaded and the socket
   answers. Not before.

The options have the names of `whisper-server`. `WHISPER_ARG_DEVICE` works as there. `--io-limit-ms` changes the
time limit below; only tests need it. `--version` names the engine, its protocol, and whether it is a build for the
tests. A model path longer than 900 bytes is refused (exit 2): the library would log it in a line that ends the engine.

| Exit code | Meaning |
|---|---|
| 0 | ended in order after SIGTERM, SIGINT or SIGHUP |
| 1 | a second signal, or SIGQUIT: ended at once |
| 2 | wrong command line |
| 3 | the model cannot be loaded |
| 5 | the folder: missing, not a folder, not ours, or not 0700 |
| 6 | the path: too long or not absolute |
| 7 | the path is taken: draw a new name |
| 8 | standard input ended |
| 9 | the socket cannot be made for another reason |
| 10 | memory ran out before `ready` |

**The end.** The program waits 1.0 s after SIGTERM, then kills. So the first SIGTERM (or SIGINT, SIGHUP) gives up
a running recognition at the library's next check, tells a caller `stopping`, and an answer that is still being
written gets at most 100 ms more. The second signal and SIGQUIT end the engine at once. At every end the engine
removes its socket file, also at once (in the signal handler); only SIGKILL leaves it. A socket file already at the
path, also a dead one of an earlier engine, is "taken" (exit 7): the program draws a new name, and removes the old
folders of dead engines.

Every caller's user is compared with the engine's (`SO_PEERCRED`). A caller of another user is closed without a word.

A build for the tests (`-DWHISPERNIB_ENGINE_TESTING=ON`, off by default; `tools/native-sanitizers.sh` turns it on)
also reads `WHISPERNIB_ENGINE_TEST_PEER_UID`, the user that is expected, so that the tests can see the refusal. Such a
build says so in `info` (`"testing": true`) and in `--version`. The shipped build does not hold the name at all:
`packaging/linux/build-native.sh` stops when `strings` finds it.

## For the client (step 4)

- **Connect.** The engine listens with the system's longest queue (`SOMAXCONN`). A Python socket with a timeout
  connects without blocking and gets `EAGAIN` at once when the queue is full (measured with the old queue of 64: 122 of
  200 callers at once). Retry on `EAGAIN` / `ECONNREFUSED` after a short sleep within the caller's own deadline, or
  connect blocking and set the timeout after.
- **Send, then read.** The engine may answer a refusal before it has read the whole request (more sound than said,
  a wrong header) and close. `sendall` then fails with `EPIPE`, but the answer is there: read it after a failed send.
- **Do not shut down the writing side.** The engine takes a closed writing side as "the caller has gone", as
  whisper-server did, and gives the recognition up.

## Protocol

One connection carries one request and one answer. Closing it gives the request up.

**Request:** 4 bytes, the length of the header (unsigned, little endian). The header: a JSON object in UTF-8. Then
the sound, if the operation has one: `samples` samples of 16 kHz mono, signed 16 bit little endian.

**Answer:** 4 bytes, the length. Then a JSON object. Then the engine closes the connection.

An answer has `"status": "ok"`, or `"status": "error"` with `code`, `error` and, for one field, `field`:

| code | When |
|---|---|
| `bad_request` | a length, a type or a range, an unknown operation or field, a key twice, more sound than said |
| `timeout` | the caller paused too long in the middle of its request |
| `failed` | the library could not recognise the sound (whisper-server's 500) |
| `stopping` | the engine is ending |

The engine goes on for the other callers after each of them.

### Limits

| What | Limit | Why |
|---|---|---|
| Connections served at once | 4 | the Windows pipe needs a fixed pool of instances (step 0, trial 6). The fifth caller waits |
| Pause of a caller inside a request, or while its answer is sent | 10 s | the program writes a request in one go; a pause of seconds is a caller that stands still. The recognition itself does not count |
| Whole request | the pause plus its bytes at 16 MiB/s | a caller that sends a byte every few seconds would hold a connection for ever |
| Header | 1 MiB | fits two prompts of 64 KiB written as `\u` escapes |
| Sound | 1 to 24 h of samples | the program's longest: a dictation of `recording_options.max_duration` (at most 1 h, or no limit when it is 0); transcripts send pieces of at most 10 s (`segmenter.MAX_SENTENCE_S`). 24 h is whisper-server's limit (patch 0037) and about two thirds of what whisper_full's int counts |
| `prompt`, `start_prompt` | the last 64 KiB are used | the decoder takes only their last tokens (patches 0037, 0039). The log says it once for each field |

Every length is checked before memory is taken for it. The sound is read in pieces of 1 MiB and kept as floats
only: memory grows with the bytes that really come, never with what a header claims. Memory that runs out during a
request (reading, recognising, answering) is the answer `failed` with `memory ran out`; the engine goes on.

### `info`

Header: `{"op": "info"}`, nothing else. Answer:

```json
{"status": "ok", "engine": "whispernib-engine", "engine_version": "0.1.0", "protocol": 1,
 "model": {"type": "large", "multilingual": true, "n_vocab": 51866, "ftype": 7},
 "vad_model": true,
 "device": {"use_gpu": true, "gpu_device": 0, "flash_attn": true, "name": "Vulkan0", "description": "..."},
 "features": ["start_prompt", "char_probs"], "parallel": 1, "testing": false}
```

- `features`: the optional fields of a request that whisper.cpp's own server has not (the rule of patch 0030).
- `device.name`: the device that the library takes for these options. Whether it could start it, its log says.

### `transcribe`

| Field | Type, range | Absent |
|---|---|---|
| `samples` | whole, 1 to 1,382,400,000 | refused |
| `format` | `"text"` or `"segments"` | `"text"` |
| `language` | `"auto"` or a short or full name of the library's languages (from its own list, never passed to it unchecked) | `"en"` |
| `temperature` | 0 to 1 | 0 |
| `temperature_inc` | 0, or 0.01 to 1 | 0.2 |
| `beam_size` | whole, -1 to 8 | -1 |
| `best_of` | whole, -1 to 8 | 2 |
| `suppress_nst` | true, false | false |
| `max_context` | whole, -1 to 2^31-1 | -1 |
| `prompt` | string without a zero character | none |
| `start_prompt` | the same | none |
| `vad` | true, false; true needs `-vm` | false |
| `vad_threshold` | 0 to 1 | 0.5 |
| `vad_min_speech_duration_ms` | whole, 0 to 60000 | 250 |
| `vad_min_silence_duration_ms` | whole, 0 to 60000 | 100 |
| `vad_speech_pad_ms` | whole, 0 to 60000 | 30 |
| `char_probs` | true, false | false |

- The defaults are whisper-server's. The program sends every field but `char_probs`.
- Numbers are read as JSON numbers, then made `float` as the library takes them.
- Fixed: time stamps on, `carry_initial_prompt` on with a prompt and off without one, no language probabilities.
- An English-only model transcribes English, whatever `language` says (as whisper-server).

**Answer of `text`:** `{"status": "ok", "text": "..."}`. As whisper-server's text: each segment's text and a line
break. Bytes that are no UTF-8 become U+FFFD, as the program's decoding of whisper-server's answer makes them.

**Answer of `segments`:** `{"status": "ok", "segments": [{"start": 0.0, "end": 6.64, "text": " ..."}]}`. Seconds,
written as centiseconds times 0.01 like whisper-server's `verbose_json`. The library cuts a segment at 60 characters.

**`char_probs`:** with `"char_probs": true` the answer of both formats has `text`, the text of the `text` format, and
`char_probs`: one number for each Unicode code point of that `text`. It is the lowest probability of all tokens that
hold bytes of that character: a character is often split over 2 or 3 tokens. `null` where no token holds it: the
line breaks. This is whisper-server's field of patch 0047 (#568), by the same file, `src/char-probs.h`; its test is
`test/char-probs-test.cpp`. The segments stay as without the field.

Logs go to standard error, as the program reads them: the library's lines, and the progress line of whisper-server's
`-pp` (`whisper_print_progress_callback: progress =  40%`). Never the text or the sound.

## Parameters of whisper_full

Every member of `whisper_full_params`, for the requests that the program sends. "Server" is `whisper-server` with
our patches as the program starts it (`build_server_command`: `-t N -pp`, `-ng`, `-fa`/`-nfa`, `-vm`; no `-p`).

| Member | Server | Engine | Same |
|---|---|---|---|
| `strategy` | beam search when `beam_size` > 1, else greedy | the same | yes |
| `n_threads` | `-t` | `-t` | yes |
| `n_max_text_ctx` | `max_context` if >= 0, else 16384 | the same | yes |
| `offset_ms`, `duration_ms` | fields `offset_t`, `duration`, default 0 | 0, no field | yes for the program (never sends them) |
| `translate` | field, default false | false, no field | yes for the program |
| `no_context` | true | true | yes |
| `no_timestamps` | field, default false | false, no field | yes for the program (sends false) |
| `single_segment` | false (library default) | false | yes |
| `print_special` | false | false | yes |
| `print_progress` | true with `-pp` | true | yes |
| `print_realtime` | false | false | yes |
| `print_timestamps` | `!no_timestamps` = true | true | yes |
| `token_timestamps` | `verbose_json`, or `max_len` > 0, or `split_on_word` | `format` is segments | yes |
| `thold_pt` | `word_thold`, default 0.01 | 0.01 | yes |
| `thold_ptsum` | 0.01 (library default) | 0.01 | yes |
| `max_len` | `max_len` 0 becomes 60 | 60 | yes |
| `split_on_word` | field, default false | false | yes for the program |
| `max_tokens` | 0 (library default) | 0 | yes |
| `debug_mode` | false (refused from a request) | false | yes |
| `audio_ctx` | field, default 0 | 0 | yes for the program |
| `tdrz_enable` | false (refused from a request) | false | yes |
| `suppress_regex` | null | null | yes |
| `initial_prompt` | `prompt`, last 64 KiB; "" without | the same | yes |
| `carry_initial_prompt` | field, default false; the program sends true with a prompt, false without | on with a prompt, off without | yes for the program |
| `prompt_tokens`, `prompt_n_tokens` | null, 0 | null, 0 | yes |
| `start_prompt` | field, last 64 KiB; "" without | the same | yes |
| `language` | field, default "en"; "en" for an English-only model | the same | yes |
| `detect_language` | field, default false | false | yes for the program |
| `suppress_blank` | true (library default) | true | yes |
| `suppress_nst` | field, default false | the same | yes |
| `temperature` | field, default 0 | the same | yes |
| `max_initial_ts` | 1.0 (library default) | 1.0 | yes |
| `length_penalty` | -1 (library default) | -1 | yes |
| `temperature_inc` | field, default 0.2 | the same | yes |
| `entropy_thold` | 2.4 | 2.4 | yes |
| `logprob_thold` | -1.0 | -1.0 | yes |
| `no_speech_thold` | 0.6 | 0.6 | yes |
| `greedy.best_of` | field, default 2 | the same | yes |
| `beam_search.beam_size` | field, default -1 | the same | yes |
| `beam_search.patience` | -1 (library default) | -1 | yes |
| `new_segment_callback` | none (`-pr` is refused by the program) | none | yes |
| `progress_callback` | prints the progress line, every 5 % | the same line | yes |
| `encoder_begin_callback` | none | none | yes |
| `abort_callback` | the HTTP connection is closed | the caller is gone, or the engine ends | see below |
| `logits_filter_callback` | none | none | yes |
| `grammar_rules`, `n_grammar_rules`, `i_start_rule` | none, 0, 0 | the same | yes |
| `grammar_penalty` | 100 (library default) | 100 | yes |
| `vad` | field, default false | the same | yes |
| `vad_model_path` | `-vm`, "" without | the same | yes |
| `vad_params.threshold` | field, default 0.5 | the same | yes |
| `vad_params.min_speech_duration_ms` | field, default 250 | the same | yes |
| `vad_params.min_silence_duration_ms` | field, default 100 | the same | yes |
| `vad_params.max_speech_duration_s` | field, default FLT_MAX | FLT_MAX, no field | yes for the program |
| `vad_params.speech_pad_ms` | field, default 30 | the same | yes |
| `vad_params.samples_overlap` | field, default 0.1 | 0.1, no field | yes for the program |

And of `whisper_context_params`: `use_gpu` (`-ng`), `gpu_device` (`-dev`, `WHISPER_ARG_DEVICE`), `flash_attn`
(`-fa`/`-nfa`, default true) as in the server; `dtw_*` off in both (the program never passes `-dtw`).

- **The sound.** The server reads a 16 bit WAV with miniaudio: each sample times 2^-15. The engine does the same, exactly.
- **The call.** The server calls `whisper_full_parallel` with one processor, which is `whisper_full`. The engine calls
  `whisper_full`.
- **A caller that leaves.** Both give the recognition up at the library's next check and answer nobody. A caller that
  leaves while it waits for its turn is given up when the turn comes (both).
