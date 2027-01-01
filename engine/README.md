<!-- Copyright 2027 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whispernib-engine

WhisperNib's own recognition server around the whisper.cpp library (#465). It replaces the patched example server
`whisper-server` step by step. It has no HTTP and no open port: a Unix socket that only this user can reach.

State: step 3 of #465: recognition and the live preview. The program does not use it yet (step 4). The Windows pipe
comes in step 5. It is built beside `whisper-server` and is not in any package yet (step 5 puts it into the packages).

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
    [-t 4] [-ng] [-dev 0] [-fa | -nfa] [--stream-adapter adapter.gguf [--stream-language zh]]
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
| 4 | with `--stream-adapter`: the first recognition, which the preview's start makes, failed; the model cannot transcribe |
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
| `too_large` | a `feed` of more than 60 s of sound |
| `no_stream`, `no_take`, `stale_take`, `cancelled` | the preview's refusals: see "Preview" |
| `timeout` | the caller paused too long in the middle of its request |
| `failed` | the library could not recognise the sound (whisper-server's 500); for a `feed` also `stream_code` |
| `stopping` | the engine is ending |

The engine goes on for the other callers after each of them.

### Limits

| What | Limit | Why |
|---|---|---|
| Connections served at once | 8 | the Windows pipe needs a fixed pool of instances (step 0, trial 6); 8 is whisper-server's smallest pool of caller threads: a transcript's pieces, a dictation, a feed, its cancel and an `info` at once. The ninth caller waits |
| Pause of a caller inside a request, or while its answer is sent | 10 s | the program writes a request in one go; a pause of seconds is a caller that stands still. The recognition itself does not count |
| Whole request | the pause plus its bytes at 16 MiB/s | a caller that sends a byte every few seconds would hold a connection for ever |
| Header | 1 MiB | fits two prompts of 64 KiB written as `\u` escapes |
| Sound | 1 to 24 h of samples | the program's longest: a dictation of `recording_options.max_duration` (at most 1 h, or no limit when it is 0); transcripts send pieces of at most 10 s (`segmenter.MAX_SENTENCE_S`). 24 h is whisper-server's limit (patch 0037) and about two thirds of what whisper_full's int counts |
| A preview's `feed` | 0 to 60 s of samples; more is `too_large` before a byte of sound is read | whisper-server's `max_feed_bytes`; the program sends what came since its last feed, about 2 s, and never more than 60 s (`whisper_stream_wcpp.MAX_FEED`) |
| `take` | 1 to 2^63-1 | every number `begin` gives is below it |
| `--stream-language` | 32 bytes | the longest name of the library has 16; the library logs an unknown one |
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
 "features": ["start_prompt", "char_probs"],
 "operations": ["info", "transcribe", "begin", "reset", "feed", "cancel"], "parallel": 1, "testing": false,
 "stream": {"status": "ready", "api": 3, "adapter": true, "ftype": 7, "language": "zh", "sample_rate": 16000,
            "format": "s16le", "max_feed_bytes": 1920000}}
```

- `features`: the optional fields of a request that whisper.cpp's own server has not (the rule of patch 0030).
- `device.name`: the device that the library takes for these options. Whether it could start it, its log says.
- `operations`: what the engine can be asked.
- `stream`: the preview's state, whisper-server's `/stream/info` answer word for word: `ready`; `off` without
  `--stream-adapter`; `failed` with `code` (enum `whisper_stream_status`), `step` and `error` when it could not be made.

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

### Preview: `begin`, `reset`, `feed`, `cancel`

The live preview of a recording (#208): a block-causal stream of the same model with an encoder adapter. The engine
has it when it was started with `--stream-adapter` (and `--stream-language`, default `zh`), the options of
whisper-server. Its rules are whisper-server's `/stream/*` routes (patches 0015, 0032, 0046), one operation for each:

| Operation | Header | Sound | Answer |
|---|---|---|---|
| `begin` | `{"op": "begin"}` | - | `{"status": "ok", "take": N}`: a new take; the one before ends |
| `reset` | `{"op": "reset"}` | - | the same, but `no_take` before the first `begin` |
| `feed` | `{"op": "feed", "take": N, "samples": S}` | S samples, 0 to 960,000 (60 s) | `{"status": "ok", "take": N, "committed": "...", "provisional": "...", "steps": [...]}` |
| `cancel` | `{"op": "cancel", "take": N}` | - | `{"status": "ok", "cancelled": true}` when N is the current take, which has ended now; `false` for any other number |

- **`feed`** runs every step that is due on the sound it brings and answers when they are done. `steps` holds one
  `{"event": "block" \| "cut", "piece": P, "step": K, "block_ms": x, "decoder_ms": y, "passes": n}` for each.
  `samples: 0` only asks for the text. `committed` only grows; `provisional` may still change.
- **`take`** is a JSON whole number from 1 to 2^63-1. Only `begin` and `reset` say it (patch 0046): how many takes
  there were, shifted by 40 bits, and 40 random bits. A later take has a higher number.
- **Refusals**, besides those of every request: `no_stream` (no preview: `stream` in the answer says why, as `info`),
  `no_take` (no take was begun), `stale_take` (not the current take; no text, no number), `cancelled` (the take was
  cancelled or ended; `begin` or `reset` starts the next), `too_large` (more than 60 s), `failed` with `stream_code`
  (a step failed; the take is over).
- The sound is s16le as for `transcribe`; divided by 32768, as whisper-server does.

whisper-server's HTTP answers, for step 4: 200 is `ok`; 400 `bad_request`; 409 `no_take`, `stale_take`,
`cancelled`; 413 `too_large`; 500 `failed` (its `code` is here `stream_code`); 503 `no_stream` (its body is here
`stream`). 403 has no counterpart: the socket takes only this user.

**Threads and locks.** The preview has a compute queue of its own, as whisper-server's stream has its own compute
pool (patch 0032): a `feed` never waits behind a `transcribe`, and neither behind the other. Each feed computes on a
thread that ends with it. `begin`, `reset` and `feed` hold the preview's lock while they work, so two feeds run one
after the other; `cancel` and `info` never wait for it. `transcribe` never takes it: it uses the context's own state,
which the stream never touches. Measured (tiny model, `-t 2`, release build): 14 threads at rest (8 of them wait for
callers), 16 with a feed beside a recognition, 14 again after. A connection is one of the 8 places; with four
recognitions held (one computes, three wait for it) a cancel is still answered at once.

**Ends.**

| What | whisper-server | Engine |
|---|---|---|
| The caller leaves while it sends the sound | the body is read first, without the lock: nothing is fed | the same |
| The caller leaves during the steps | the next decoder pass stops, the take is over (409 to nobody) | the same; log `the caller left: its feed was given up, the take is over` |
| A take that is never ended | stays, with its stream, until the next `begin` or the end | the same: the stream is made once at the start and reused; a take holds no more memory |
| `begin` during a feed | the feed stops at its next decoder pass (`cancelled`), then the new take begins | the same |
| SIGTERM during a feed | the running request is finished and answered, then the server ends | the feed stops at its next decoder pass and is told `stopping`; the take is over. As for `transcribe`: the program kills 1 s after SIGTERM |
| The end | the take is cancelled, the stream freed before the model | the same |

**Start-up.** With `--stream-adapter` the engine writes whisper-server's lines on standard error, which the program
reads (`whispercpp_preview.StartupLog`): `whispernib-stream: allocating STEP` and `allocated STEP` for `model`,
`inference` (a recognition with a beam of 5 on silence, which makes room before the stream takes memory), `adapter`,
`stream`, `buffers`, `warmup`; then `whispernib-stream: ready`, or `whispernib-stream: failed CODE STEP: TEXT`. Only
then comes `whispernib-engine: ready`. A stream that cannot be made leaves the engine running without a preview;
a failed `model` is exit 3, a failed `inference` exit 4. A signal during the start is seen between its steps and by
the library's abort callbacks (the first recognition, the warmup's decoder): the engine ends with exit 0 at the next
of them, without a failure line. A step itself (loading the adapter, making the stream) cannot be interrupted.

**Differences from whisper-server**, each on purpose:

- SIGTERM gives a running feed up (see above) instead of finishing it.
- A feed header that says more than 60 s is refused before its sound is read (whisper-server read the body to its
  end, then answered 413). The client reads the answer after a failed send, as for every refusal.
- The take is a JSON number, not a query parameter of 1 to 18 digits.
- `--stream-language` longer than 32 bytes, and an adapter path longer than 900, are a wrong command line (exit 2):
  the library logs them, and its log line of 1,024 bytes or more ends the process.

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
