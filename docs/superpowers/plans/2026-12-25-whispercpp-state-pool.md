# Several speakers on one set of weights: a pool of states in `whisper-server` (#335, step 1)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax. One failing test at a time.

**Status (2026-12-26):** the part in `whisper-server` is built: patches 0033 to 0040 (section 5). The gateway, the backend service, the settings and every measurement on a card are not. Section 2 was written against 16 patches; its last column now says which patch did it. The number of states is decided by the maintainer (2026-12-25): 4 on a card at least as capable as a V100, 2 below, and a number set by the admin always wins. The maintainer also accepts that one crash ends every running request; the server then starts again by itself (section 10). It continues the [plan of #305](2026-12-25-server-whispercpp.md) (called "the plan" below) and rests on the trial of #335.

**Goal:** `whisper-server` decodes for N people at the same time with the weights in the card's memory once. With N = 1 nothing changes.

**Not in it:** batches of windows (steps 2 and 3 of #335: measured or calculated, rejected), several preview streams (#181), personal adapters (#336). The design leaves a place for the last two.

`whisper.cpp`, `server.cpp`, `stream-routes.h`, `httplib.h` and `ggml-cuda.cu` mean whisper.cpp v1.9.6 with our patches. **Line numbers are of the first 16** (tree `eb1186209b341ec0a459b717b68eee3f24e57555`); names of functions still fit. [read] = read in that source; [measured] = the trial, RTX 5060 Ti, r7.1 q8_0; [supposed] = neither.

---

## 1. Answer in short

| Question | Answer |
|---|---|
| Is it worth building? | Yes, for a server that several people use at once: 404 MiB for each further decode instead of 1,384, and 1.28 times the sound per second with two [measured] |
| What must change in the engine? | One fault (voice detection writes into the wrong state) and one missing entry. All getters exist already |
| What must change in the server? | The one lock becomes a pool; the rest is calling the `_from_state` functions |
| How many states? | A setting for the admin. By default a short self-test at the start decides: 4 on a card at least as fast as a V100, 2 below, fewer when the memory is not free. Fixed while the server runs. Section 4 |
| Where is the queue? | In the gateway, as today. The server refuses instead of queueing deep |
| When is one process for each speaker better? | Section 6: other models, other cards, small models, a merged personal model, or when a crash must not touch the others |
| Step 2, the encoder's batch? | No. Section 8 says which two measurements could change that |

---

## 2. What stands in the way

### In the engine

| Place [read] | What happened | Done by |
|---|---|---|
| `whisper.cpp:8189` `whisper_vad` | it takes a `state`, but wrote the list of speech segments to **`ctx->state->vad_segments`** (`:8223`, `:8224`, `:8297`). Two requests on two states then change one `std::vector` from two threads: memory corruption, and one person's times in another's answer. With a context without a state of its own it is a null pointer. Upstream's master (`c331e9ca3`) has the same three lines | **0027. S1 needs no patch of its own any more**: nothing in `whisper_vad` uses `ctx` now |
| `whisper.cpp:9332` `whisper_full` | the only entry with voice detection for one processor; works on `ctx->state` | 0034 |
| `whisper.cpp` `whisper_full_parallel` | the server calls this one, because of `--processors`. It works on `ctx->state` too. With several processors it also gave the text of the recording before when it found no speech | 0034 |
| `whisper.cpp:8350` `whisper_full_with_state` | ignores `params.vad`, and does not clear the table of times of the recording before (only `whisper_full` does, `:9352`). It must stay so: `whisper_full_parallel` calls it (`:9424`) **after** voice detection, with `params.vad` still true | left as it is; the new entry stands above it |
| `whisper.cpp:8380` against `:8525` | the language is detected **before** `exp_n_audio_ctx` is set, so it uses the window length of the request before. On a pool that is another person's request | 0033 |
| `whisper.cpp:8741`, #339 | the no-speech probability came from the scores of the decode before. On a pool: from another person's | 0025 |
| a call with no sample [read] | `whisper_full_with_state` keeps the spectrogram of the call before and decodes it. The server does not get there: it answers an empty WAV file with 400 | 0035 |
| a silent recording, or one under 0.1 s [measured] | the language of the answer, and the language probabilities, were those of the recording before | 0035 |
| `whisper_lang_auto_detect` | it takes only the first beam out of the text cache, so the cells of the other beams of the request before stay | 0035 |
| `whisper.cpp:8696` to `:8720` | the first request with a beam replaces the text cache by a larger one (10 to 70 MiB [measured]). It can fail in the middle of a decode | 0040 warms every state at the start |
| `whisper.cpp:5623`, `:9499` to `:9744` | functions without `_from_state` / `_with_state` use `ctx->state` | not used any more; every one that the server needs has its counterpart in `whisper.h` |
| `whisper.cpp:953` `g_state` | one log callback for the process; lines of several requests mix | nothing; the backend service passes on only allowed lines |

Read and found harmless: the weights, the vocabulary and the filter table are only read after loading. `static int iter` (`:2136`) is never written. Each state has its own backends (so its own CUDA stream and pool), caches, compute buffers, random generators (seeded again for each call, `:8455`, `:8468`) and its own voice detection model, loaded at the first use, on the processor.

### In the server

| Place [read] | What happened | Done by |
|---|---|---|
| `server.cpp:660`, `:863` | one mutex for the whole request, taken **before** the form is read and the sound is decoded | 0036: read first, then wait. The mutex is gone, `compute_pool` (0032) gives the turns |
| `server.cpp:398` to `:476`, `:1034` to `:1210` | the run, the getters and the language probabilities use the context's own state | 0037 |
| `server.cpp:1217` `/load` | takes the mutex and replaces the context | 0039: it runs alone, when all states are free. The backend service never calls it |
| `server.cpp:1292` error handler | turned every status except 400 and 500 into **404** "File Not Found", also a 503 | 0038 |
| `httplib.h:129`, `:6299` | a fixed number of threads (at least 8). A request that waits holds one, so enough waiting requests would leave none for `/health` | 0040: states + allowed waiting + 4, and never fewer than before. Threads that only wait cost little since 0032 |
| `server.cpp:306` `generate_temp_filename` | a shared random generator without a lock, only with `--convert` | 0036 puts a lock there, for requests are read side by side now. So `--convert` is **not** refused with several states |
| `--processors` | it makes more states for each request | 0040 refuses it together with `--states` |

### The preview's stream

- It does not touch `ctx->state` during a take: `stream-routes.h` drives `whisper-stream.cpp`, whose encoder and decoder have their own backends, caches and buffers (`whisper.cpp:4244`, `:4944`) [read]. So a take runs beside the pool as it runs beside the one state today.
- There is **one** stream (`stream_routes::stream`, `take`). Several speakers with a preview need one each, about 311 MiB [measured in #189, Vulkan]. That is #181, not this document. Both take from the same memory, so the budget of section 4 counts the stream.
- Its start-up run (`stream_routes::start_inference`) makes the larger cache of the first state early. It stays: the program reads its lines in the log. The other states are made after the stream, so the memory that they find free no longer holds the stream's part.

### The adapter

- `whisper_lora` is only read after `whisper_lora_load` [read]. Any number of states or streams may use one.
- A personal adapter for the final text (#336) belongs to a **state**. The lease sets it when it takes the state and removes it when it gives the state back. Two people with two adapters then decode at the same time: tried on the processor in the trial of #336, 12 of 12 texts equal.

### Callbacks

- **Abort.** Each request passes its own `httplib::Request` (`server.cpp:1027`), so with one state for each request there is nothing to separate. On a card it is asked only after an encoder pass and after each decoder pass (`whisper.cpp:2529`, `:3051`) [read]: a cancelled request keeps its state for up to one encoder pass, 78 ms [measured].
- A request that is still **waiting** for a state has no callback. So `compute_pool` looks at `is_connection_closed` itself, ten times a second (0039).
- **Progress and new segment.** Their data lies on the stack of the request. `whisper_print_segment_callback` reads the segments through `ctx`; it must use the state that it is given.

### What a crash of one does to the others

| Failure | Today | With a pool |
|---|---|---|
| ggml or CUDA reports an error: `ggml_cuda_error` calls `GGML_ABORT` (`ggml-cuda.cu:103`) [read] | the process ends; one request is lost | the process ends; **all** N requests and the preview are lost |
| ggml's own pool cannot get memory during a decode: `CUDA_CHECK(err)` after one retry (`:551`) [read] | the same | the same. The warm-up makes it unlikely, another program on the card can still cause it |
| a cache cannot grow, `whisper_full` returns an error | 500, the state is restored (`:8711`) | 500 for that request only |
| a C++ exception, for example `bad_alloc` | 500 | 500 for that request only; the state is thrown away and made again |
| the card hangs | the request hangs until the service ends the child | the same, for all |

A pool saves memory by giving up the wall between requests. No design inside one process can bring it back.

---

## 3. The design

```
gateway: key, limits, queue (DecodeQueue); lets in as many as the backend says
   -> backend service of #305: fields, sound, watches the child, tells the gateway the number
        -> whisper-server --states auto | N        (MAX_CONCURRENT_DECODES)
              pool: [state 0] [state 1] ...      one whisper_context, weights once
              stream (preview), as today
```

### In the engine: one new entry

```c
// whisper_full for a given state: voice detection (params.vad), then whisper_full_with_state.
// Everything that a request leaves behind is in `state`.
WHISPER_API int whisper_full_vad_with_state(struct whisper_context * ctx, struct whisper_state * state,
                                            struct whisper_full_params params, const float * samples, int n_samples);
```

`whisper_full(ctx, ...)` is a call of it with `ctx->state`, so there is one path and the desktop program tests it every day.

Two more came with it:

- `whisper_full_parallel_with_state`: the server lets the user choose the processors.
- `whisper_clear_state`: drops what the calls so far left in a state (rule 5 below). The next call then gives what it gives on a new state.

### In the server: who hands out states

Two small classes, each in a file of its own and without any HTTP in it.

**Changed when it was built:** there is no lease. Since 0032 a `compute_pool` runs the requests, first come, first served, as many at once as there are states. So **worker i of it owns state i**, and nothing has to be handed out or given back.

| `examples/server/compute-pool.h` | Does |
|---|---|
| `run(work, closed)` | runs the work on a free worker; or says "busy" or "client gone" |
| `run_alone(work)` | for `/load`: in its turn, when no other work runs, and none begins |
| after each work | asks the state pool (`settle`) whether the worker still has a state |

| `examples/server/state-pool.h` | Does |
|---|---|
| `first()`, `rest(model)` | make and warm the states, one after the other; self-test; check of the memory before each |
| `settle(i)` | cleans state i after a request; makes it again if the decode threw or returned an error other than "aborted" |

It knows neither whisper nor the card: the server gives it five functions. So a test can pretend both.

Rules:

1. **The context has no state of its own** (`whisper_init_from_file_with_params_no_state`). A forgotten use of `ctx->state` then fails at once in the first test. With a hidden shared state it would only mix two people's texts now and then.
2. **N is fixed at the start.** No growing under load: a state that is made during decodes can end the process (section 2), and loading is the only moment when nobody loses anything.
3. **Everything is warmed**, but not with `--states 1`: there the start stays as it is for the desktop program. Each state loads its voice detection model and decodes one second of silence with the largest beam that our programs ask for (5, or more if the server's options say so) and with language detection. This makes the larger text cache, ggml's pool and the CUDA kernels. After that a decode should need no new memory; test T7 checks it.
4. **A spoilt state is made again** before it is used again. If that fails, the pool is one smaller and says so in the log. An empty pool ends the process with exit code 4, and the service starts a new one. The only state of `--states 1` is kept and cleaned, as before.
5. **A state is cleaned when it comes back**: segments, tokens, spectrogram, signal energy, scores, prompt, list and table of the voice detection. The next request clears most of it anyway. This is so that nobody's words lie in memory longer than needed, and so that a forgotten clearing cannot show them to the next person.
6. `no_context` stays true for every request. With false, the text of the request before would be the prompt of the next (`whisper.cpp:8474`). The server has no form field for it, and must not get one.

### Queue and refusal

The gateway has the queue already (`server/gateway/limits.py`, `DecodeQueue`): N at a time, 8 waiting, 60 s, then 503 with `Retry-After`. It is fair by arrival, knows the keys and books the wait as `queue`. A second deep queue behind it would hide the wait inside `decode`.

| Case | `whisper-server` answers |
|---|---|
| a state is free | decodes |
| none free, fewer than `--states-waiting` wait | waits. The default is 8, and with `--states 1` any number, as before |
| more | 503 `{"status":"busy"}` at once |
| the client goes away while it waits | leaves the queue; no decode |

### What the gateway and the operator see

- **Nothing new in the contract.** `/v1/capabilities`, `/v1/models` and all answers stay.
- The plan's rule 5 ("the backend starts that many children") becomes: **one child with that many states**.
- **There is one number, and the backend owns it.** `MAX_CONCURRENT_DECODES` goes to the backend; the gateway follows what the backend really has. Section 4 has the setting.
- The child says at its start how many states it has. For the service: `whispernib-states: ready 4, wanted 4 (auto), 404 MiB each`. No text, no name of a file. The head of `state-pool.h` lists all lines. With `--states 1` there is none.
- `/health` of the child answers while all states are busy.

---

## 4. How many: the card's memory

All [measured] on the RTX 5060 Ti with q8_0; the V100's process was 1,522 MiB, and its states were not measured.

| | MiB |
|---|---:|
| Process with one state | 1,384 |
| Each further state | 404 |
| of it buffers / ggml's pool / cuBLAS / not separated | 292 / 12 / 32 / 68 |
| One preview stream (Vulkan, #189) | about 311 |
| Reserve, always free | 500 (proposal) |

| States | Process | With one preview stream and the reserve | N processes instead |
|---:|---:|---:|---:|
| 1 | 1,384 | 2,195 | 1,384 |
| 2 | 1,788 | 2,599 | 2,768 |
| 3 | 2,192 | 3,003 | 4,152 |
| 4 | 2,596 | 3,407 | 5,536 |

**The check at the start.** After the first state is warm, the server asks the card for its free memory (`ggml_backend_dev_memory`) before and after, so it knows what a state costs **on this card with this model**. It makes the next one only if that much plus the reserve is free. A table in the source would be wrong for every other model.

### What sets the upper limit

**Memory, but seldom.** `N <= 1 + (free after the first state - preview stream - reserve) / cost of a state`. With the figures above, a V100 of its own with 16 GB has room for about 35, a card with 8 GB for 15, with 4 GB for 5 [calculated]. So memory lowers the number mostly where other programs use the card.

**The wait, almost always.** More states do not make the card faster. Seconds of sound decoded in one second: 38.2 with one, 49.0 with two, 52.2 with four; about 55 is the end [measured, RTX 5060 Ti]. The people share this. A pool also spreads the wait differently from a queue:

| Four short dictations at the same moment, 0.14 s each alone | first ready | median | last ready |
|---|---:|---:|---:|
| one state, in turn [calculated] | 0.14 s | 0.35 s | 0.56 s |
| four states [measured median, 4 always busy] | | 0.41 s | |

So four states bring the **last** one forward and hold the first ones back; the median does not get better. The large gain is another case: a short dictation no longer waits behind somebody's long recording. That is the reason for the number, not the throughput.

A rule of thumb follows: about as many states as short dictations fit into one second. A V100 needs 0.26 s for one (#305), which gives 4. A card that needs 0.14 s gives 7. It is [calculated], and the measurement below tests it for the V100. The default stays at 4 on faster cards too; the admin can set more.

### The default: is the card as capable as a V100?

**Decided by the maintainer (2026-12-25):** 4 at once on a card at least as capable as a V100, 2 below, fewer when the memory is short. No list of card names.

| `MAX_CONCURRENT_DECODES` | What is taken |
|---|---|
| a number | that number, without a self-test and without the reserve. Only memory that is really not there can lower it |
| `auto`, the self-test is **clearly** under the limit (at most 90 % of it) | 4 |
| `auto`, near the limit (90 % to 100 %) | 2, and the log says "near the limit" |
| `auto`, slower | 2 |
| `auto`, the self-test failed or took over 10 s | 2 |
| `auto`, no card (`WHISPERNIB_ALLOW_CPU=1`) | 1 |

Then the memory check above.

**The self-test.** The first state encodes 30 s of silence: three passes that do not count, then five, and the best one counts. Limit: **1.25 times the V100's own time**. Four are taken only when the best pass needs **at most 90 % of the limit**.

**Why a margin of 10 %.** The same card does not measure the same each time: the best passes of our RTX 5060 Ti lay between 75.8 and 80.1 ms in different runs, 6 % apart [measured]. The margin is wider than that. A card near the limit then stays at 2 most of the time, instead of changing from start to start. A V100 itself has 11 % to spare below the edge, so it gets its 4 safely. With a V100 at 77 ms the limit would be 96 ms, and 4 begin at 87 ms.

| | |
|---|---|
| Why the encoder | it is most of the card's work: 78 of 97 ms for a short dictation [measured]. And it tells cards apart. In published runs an L4 needs 1.8 times as long as a V100 for the encoder, but the same for a decoder step ([V100](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.7.0), [L4](https://github.com/ggml-org/whisper.cpp/issues/89#issuecomment-2952514727)) |
| Why silence | a pass costs the same for every sound. So no recording has to be shipped, and no text comes out |
| What it costs | about 0.7 s on a V100, 2 s on a card three times as slow [calculated]. The first pass of all is longer; without machine code for the card in the image the driver compiles for 1 to 2 minutes, but it does that today too, before the first text |
| A busy card | it measures too slow, never too fast. The best of five passes hides short disturbances. When all are slow the lower number is taken, which is the safe side |
| The model file | is part of the result, on purpose. A small model on a slow card is quick enough for four |

**While it runs the server says "starting".** It does not answer with 2 for the time being. The test takes a second or two inside a start that takes 3 to 5 s anyway, and a decode beside it would make the card measure too slow. That error would then stay until the next start. A request that comes in this time waits in the gateway's queue, whose size is still 0, and is decoded when the server is ready. That is well within the 15 s of the app. (Today it gets a 503 and the app sends again.)

**It never stops the start.** An error, or more than 10 s: 2 at once, and the reason in the log.

**Where the result is kept: in the memory of the backend service**, for each model file. The service starts the child with `--states auto` once and reads the answer. After that it passes the number itself, also after a crash and when an idle model is loaded again, so nobody waits for a second test.

| It is measured again when | because |
|---|---|
| the model file is another one | it has no result yet |
| the card, the driver or the engine is another one | each of them needs a new start of the container, and that begins with an empty memory |
| the admin asks for it | `docker compose restart backend`, with Helm `kubectl rollout restart` of the backend. No command of its own is needed. It ends running decodes, like every restart |

There is no stored file that could be out of date.

**The limit is a number in the engine's source**, with the model file, the build and the date beside it. It is right only for the engine that it was measured with. A static test (`tests/test_native_sanitizers.py`) fails when `WHISPER_CPP_SHA` in `pins.env` changes and the limit was not looked at again.

**It is not set yet:** `V100_ENCODE_US` in `state-pool.h` (0040) is 0. Until it is set, `auto` runs the self-test, prints the time and `no-reference`, and takes 2 on a card. To set it: start `whisper-server --states auto` on the free V100 with the final model file, take the milliseconds from the line `self-test done`, and write them there with the hash of the file, the build, the driver and the clocks.

### Is it right for the cards we know?

Agreed by the maintainer (2026-12-25): the self-test, and the admin is told while it runs.

| Card | Encoder pass, ms | Self-test: 4 up to about 87 ms | Right, as far as known |
|---|---:|---|---|
| V100 PCIe | 77 to 80, [published](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.7.0) with an older engine | 4 | 4, by definition |
| RTX 5060 Ti | 76 to 80 [measured] | 4 | 4: four short dictations at once take 0.41 s [measured] |
| A10 | 58 to 90 (estimate) | 4, unless it is at the slow end | 4, probably |
| RTX 4090 | 22 to 35 (estimate) | 4 | 4 |
| RTX 3060 | 97 to 145 (estimate) | 2 | 2 |
| L4 | 116 to 140 (estimate); published at 1.8 times a V100, without flash attention | 2 | 2 |
| T4 | 109 to 228 (estimate) | 2 | 2 |

The estimates scale our RTX 5060 Ti by the bandwidth of the memory and by the computing power of the data sheets: [V100](https://images.nvidia.com/content/technologies/volta/pdf/tesla-volta-v100-datasheet-letter-fnl-web.pdf) 14 TFLOPS and 900 GB/s, [RTX 5060 Ti](https://www.nvidia.com/en-us/geforce/graphics-cards/50-series/rtx-5060-family/) 23.7 (calculated) and [448](https://www.nvidia.com/en-us/geforce/graphics-cards/compare/), [A10](https://www.nvidia.com/content/dam/en-zz/Solutions/Data-Center/a10/pdf/a10-datasheet.pdf) 31.2 and 600, [RTX 4090](https://images.nvidia.com/aem-dam/Solutions/geforce/ada/nvidia-ada-gpu-architecture.pdf) 82.6 and 1,008, [RTX 3060](https://www.nvidia.com/en-us/geforce/graphics-cards/30-series/rtx-3060-3060ti/) 12.8 (calculated) and 360 (estimate), [L4](https://www.nvidia.com/en-zz/data-center/l4/) 30.3 and 300, T4 [8.1](https://nvidia.com/content/dam/en-zz/Solutions/Data-Center/tesla-t4/t4-tensor-core-datasheet-951643.pdf) and [320](https://www.nvidia.com/en-gb/data-center/tesla-t4).

**Why not these figures themselves, without a test?** They mislead between generations. Computing power alone gives an L4 four, the memory alone gives an RTX 5060 Ti and an A10 two; both are wrong. The two together fit these seven cards, but only with a limit that was picked after looking at them. And they know nothing of a power limit, a laptop version, half a card given to a virtual machine, or the model.

**Where it can go wrong:**

| | What happens | What helps |
|---|---|---|
| A card near the limit (perhaps an A10) | 2, though 4 might do. A card exactly at the edge of 87 ms can still change from start to start: the margin moves the edge away from the V100, it cannot remove it | the log says "near the limit" and how near; the admin sets a number |
| Another program works on the card during the whole test | 2 instead of 4 until the container starts again | the same. The log says when the five passes were far apart |
| The other program begins later | 4 although the card is not free | nothing. No test at the start can see it |
| A slow processor in a fast machine | the test does not see it; sampling takes longer for everybody | `threads` in "The processor" below |
| The V100 itself | with the engine of the server its time may be another than the published one, which is of version 1.7.0 | the measurement below writes it down |

**The V100's own time comes from the measurement below.** The program does exactly this self-test on the free card and writes the figure down, with the hash of the model file, the build, the driver and the clocks. Beside it stands the time of one whole short dictation, with the name of the recording. Until then no limit is set, and nothing is built on the 87 and 96 ms of this section: they come from the published 77.

### The setting for the admin

| | |
|---|---|
| Name | `MAX_CONCURRENT_DECODES` in `.env` of the Compose project; `gateway.maxConcurrentDecodes` in the Helm chart (`values.yaml`, `values.schema.json`). The names stay |
| Values | `auto` (new default) or 1 to 16. 16 is only a stop for typing errors; the memory check is the real one |
| Goes to | **the backend**, which passes it on as `--states`. Until now it went only to the gateway (`compose.yaml:44`) |
| The gateway | `WHISPERNIB_MAX_CONCURRENT` becomes `auto` as well and means "ask the backend". A number there still works and is an upper limit, for a gateway in front of another backend |
| A change | takes effect after `docker compose up -d`. Running decodes are finished first |

**An `.env` that exists already says `MAX_CONCURRENT_DECODES=1`**, because it was copied from the example. Such a server stays at 1. The upgrade notes must say: delete the line, or write `auto`.

**What the admin sees**

| Moment | Log (terminal), after `whispernib-backend:` | Page `/admin` |
|---|---|---|
| it begins | `self-test: measuring how fast this card is, about 2 s, 10 s at most` | "Self-test (calibration) is running. The server answers when it is done." |
| as fast as a V100 | `self-test: encoder 78 ms, a V100 needs 77 ms: 4 speakers at once` | "4 speakers at once. The card is as fast as a V100 (78 ms, V100: 77 ms)." |
| slower | `self-test: encoder 140 ms, a V100 needs 77 ms: 2 speakers at once` | "2 speakers at once. The card is slower than a V100 (...)." |
| near the limit | `self-test: encoder 91 ms, a V100 needs 77 ms: near the limit (96 ms), 2 speakers at once; set MAX_CONCURRENT_DECODES=4 to try more` | "2 speakers at once. The card is near the limit; you can set 4 yourself." |
| the five passes far apart | the line that applies, and `the passes differed much, the card may have been busy` | the same hint |
| it failed | warning `self-test failed (<reason>): 2 speakers at once` | "2 speakers at once. The self-test failed: ..." |
| lowered by the memory | warning `3 speakers at once instead of 4: 404 MiB each, 1,700 MiB free after the first, 811 kept for the preview and as a reserve` | "3 speakers at once instead of 4: not enough free memory." |
| set by the admin | `4 speakers at once, set by MAX_CONCURRENT_DECODES (no self-test)` | "4 speakers at once, set by the administrator." |

The 77 stands for the V100's own time, which is not measured with our engine yet.

**How it gets there**

| Step | Who | How |
|---|---|---|
| 1 | `whisper-server` | measures, and prints `whispernib-states:` lines when it begins and ends |
| 2 | the backend service | is the one that **knows the state**. It reads the child's log anyway. It writes the lines above into its own log and adds the facts to its `/health`: running, done or failed, the milliseconds, the number, the number wanted, a short reason. `/health` answers with these facts also while it says 503 |
| 3 | the gateway | asks `/health` of the backend every 2 s until it is ready, and again after each time that it was not. It takes the number for its queue, writes one line into its own log, and puts the facts with the time into one row of a new table `server_status` in the key database. The table comes when #357 is in |
| 4 | the account service | reads that row for `/admin`. It cannot ask the gateway, but it has the same database open already. It makes the sentence, in the reader's language. Without this service there is only the log |

- The page has no scripts (its security header forbids them). While the self-test runs it is sent with `Refresh: 5`, so it changes by itself; afterwards not.
- A row that says "running" and is older than a minute is shown as "no news from the server since ...".
- An older version ignores the new table, so the way back stays open.
- The public `/health` of the gateway says nothing of all this. The apps are not told; for them nothing changes but the wait.
- With telemetry on, a gauge shows the number of slots.

### How the gateway follows

The number comes with the facts of step 2. After a crash another program may hold the memory, so it can be a different one than before. Until the first answer the queue lets nobody in: requests wait, 8 at most, as always.

`DecodeQueue` uses an `asyncio.Semaphore` of a fixed size (`server/gateway/limits.py:70`). It has to become a counter with a list of waiting requests, so that the size can change: larger lets the next ones in at once; smaller lets the running ones finish. Order of arrival, the limit of 8 waiting and the 60 s stay. While an idle model is unloaded the last number stays valid.

### Could the self-test also choose between f16 and f32?

The maintainer's idea. Two rules: a choice that changes the texts is not the self-test's to make, and only what can be chosen while the program runs can become a step of it. These are all the places [read]:

| Place | Now | Where it is chosen | Changes the texts? | For the self-test |
|---|---|---|---|---|
| The model's file: f16, q8_0, q6_k | the admin's file | when it is converted | yes [measured] | no. The admin chooses it |
| Weights of the two convolutions | f16 | with the file (`whisper.cpp:1703`); their input is always f16 (`ggml_conv_1d`) | in the last digits | no: not at run time |
| Caches for text and sound, pad, the preview's caches | f16 | a constant, `whisper_context::itype` (`:935`), never set anywhere | in the last digits | no. f32 would take twice the memory and win nothing: flash attention turns f32 keys and values into f16 before it computes (`ggml_cuda_flash_attn_ext` in `fattn.cu`) |
| Mask of the attention | f16 | fixed (`:2586`), flash attention wants it so | | no |
| Results between the steps, scores, spectrogram | f32 | fixed | | no |
| Products through cuBLAS | the card decides: f16 where the card is quick at it, else f32 | **at run time**: `GGML_CUDA_CUBLAS_COMPUTE_TYPE`, for the whole process | in the last digits, so some texts can change | no, see below |
| Products of a quantized model | the weights as they are in the file, times 8-bit numbers | fixed for q8_0 and q6_k. `GGML_CUDA_MMQ_PREC` only concerns two other formats | | no |
| Personal adapters (#336) | f16 | **at run time**, when the adapter is loaded; not built yet | in the last digits; not counted | **perhaps later** |

**Why the cuBLAS switch is no step.** With q8_0 or q6_k almost no product takes that way, only the two convolutions. With an f16 file all projections do, but f32 would convert each weight again for each product, and ggml chooses by the card already (`fast_fp16_hardware_available`): f32 for the GTX 10 series and what is older than Pascal, f16 for the others. A V100 even skips the way back from f16 without being told (`prefer_f32_output`).

**Cards without quick f16.** None of the cards that we name: V100, T4, A10, RTX 3060, L4, RTX 4090 and RTX 5060 Ti all have it. The GTX 10 series lacks it, and there ggml takes f32 by itself.

**So nothing is left today, and the self-test stays the one measurement of the encoder.** It measures the card with the formats that ggml chose for it. The adapters are the only candidate: f32 in the card's memory may save the conversions (`docs/research/lora-final-text.md`, M1). It becomes a step only if M1 shows a gain **and** cards differ in it **and** the texts stay equal. If the texts change, one format is taken for all cards. The step would be five more passes with each format, under 2 s.

### Measuring the V100 before the pool exists

It can be done now. The server cannot do it, since it has one lock. But the states can be used by whisper.cpp's public functions, so a small program holds them itself, with the library that is built already. Voice detection runs before each decode in the program, because the engine's own was not safe with several states when it was written (section 2; it is since 0027).

- 1, 2, 4 and 8 speakers stop at the same moment, with 1, 2, 4 and 8 states: all short (about 5 s), all long (29 s), and one short behind long ones. One state is today's server.
- First the self-test of the section above, 30 passes, for the limit of `auto`. So no second run is needed for it.
- For each: median, 99th percentile and worst wait, sound per second, memory of each state, and every result compared with the recording alone.
- At most 28 minutes on the card. The program was tried on the processor with a synthetic model.

**4 is good when**, written before the run: four short ones wait at most 1.0 s (99 %), a short one behind three long ones at most 2.0 s and half as long as in a queue, the median of four short ones is at most 0.2 s longer than in a queue, the sound per second is not lower than with 2 states (0.95), every result is equal, and the memory fits. One second is the known limit up to which people do not lose their thread while a program works (Miller 1968, Nielsen 1993).

If it is not good, nothing is changed by itself: the numbers go to the maintainer. What the program leaves out: HTTP, the gateway, the network and a preview at the same time.

**The processor.** Each decode uses 4 threads for the spectrogram and the sampling, and voice detection runs there too. N states want up to 4 N threads. The service passes `threads = max(1, min(4, cores / N))`.

**A cheap gain, separate:** the decoder's buffer has room for scores of 448 tokens, though only the last row of a prompt is read. Scores for the asked rows only would save about 80 MiB for each state [measured with a hack: 93 to 15]. It is a patch of its own, after the pool.

---

## 5. Patches, in order

| | In the series | Patch | Alone useful? |
|---|---|---|---|
| before | 0025 | #339, the no-speech probability from the right scores | yes; the pool needs it |
| S1 | 0027 | `whisper_vad` writes into the given state. It was in the series before this work began | yes; a fault of upstream too, to be offered there |
| S2 | 0033 | the window length is set before the language is detected | yes |
| | 0034 | `whisper_full_vad_with_state`, `whisper_full_parallel_with_state` | yes |
| | 0035 | `whisper_clear_state` | yes |
| S3 | 0036 | server: a request is read before it waits | yes, with one state |
| | 0037 | server: the state is passed by hand, and cleaned after each request | yes, with one state |
| | 0038 | server: an answer with a body keeps its status | yes, with one state |
| S4 | 0039 | server: the queue knows its clients, a limit, and a work that runs alone | yes: a client that left while it waited is not begun |
| | 0040 | server: `state-pool.h`, `--states` with `auto` and its self-test, `--states-waiting`, warm-up, memory check, log lines | |
| later | | adapter for each state (#336); several streams (#181); scores for the asked rows only | |

S1 to S4 touch no file below `ggml/`. That matters: the plan's image builds the CUDA library apart (section 6 there), and a static test forbids patches in `ggml/`.

In this repository, the server's side:

| | Change | Size without tests (estimate) |
|---|---|---:|
| G1 | **issue #357**: the gateway notices that a client has gone, and stops waiting and decoding for it (section 10). A repair of today's server, needed with or without the pool. It lands before everything else here | 40 |
| G2 | `DecodeQueue` can change its size; the gateway asks the backend for the number | 80 |
| G3 | the setting, the sentence for the admin in the logs and on the page: `compose.yaml`, `.env.example`, Helm values and schema, README, upgrade notes; `--states` in `server/backend/engine.py` (T2 of the plan) | 180 |
| G4 | after a crash the gateway sends the running recordings once more (section 10); needs #357 and G2 | 40 |

**Tasks**

- [ ] #339 is in the series.
- [ ] S1 with test T1 and its control.
- [ ] S2 with T2 and T3. Answers of a server with one state are the same bytes as before.
- [ ] S3 with T4 and T5.
- [ ] S4 with T6 to T10 and T12.
- [ ] **#357 lands first**: the gateway of today keeps working for clients that have gone. It is G1 above, a repair for every server in use, and G2 and G4 build on it.
- [ ] The measurement of section 4 on the V100. It needs none of the patches. If 4 is not good there, stop and ask. Its self-test figure, times 1.25, becomes the limit of `auto`.
- [ ] M3 and M4 with the finished pool. S1 to S3 and #357 stay whatever comes out, they are repairs.
- [ ] G2 (with T11), G3 (with T13 to T15).
- [ ] The service starts a crashed child again (T2 of the plan of #305). **Required.** Then G4.
- [ ] The backend service uses one child with N states; the documents name the memory.

---

## 6. When one process for each speaker is the better answer

| Case | Why |
|---|---|
| **A crash must not touch the others** | one process is one fate (section 2). With N processes a CUDA error costs one request |
| **Two different models** | a context holds one model. Nothing is shared, so nothing is saved |
| **Several cards** | the weights lie on one card. One process for each card, and inside it a pool |
| **A small model** | the saving is the weights plus about 150 MiB for the process. For large-v3-turbo that is about 1 GB; for `tiny` the weights are under 100 MiB, and the wall between requests is worth more |
| **A personal model merged into the weights** (#336) | its weights are nobody else's |
| **Before 0.5.0 has the pool** | the plan's way with several children needs no patch at all. It stays as the fallback |

For one speaker at a time both are the same, and the pool brings nothing.

Two processes are **slower** than two states: 43.6 against 49.0 [measured]. So where neither memory nor crashes decide, states win.

---

## 7. Tests

### Without a card

The tools exist: `tools/streaming-d/tiny_model.py` makes a model from the vocabulary, `wcpp_server_test.py` drives the server, `tools/native-sanitizers.sh` builds with AddressSanitizer or ThreadSanitizer, and its `--control` puts one fault back and must find it.

**Where they are:** T1, T2, T5, T6 and T9 are the case `states` of `wcpp_server_test.py`, T3 is `leftovers`, T7 and T8 `states_memory`, T4 `same` (by hand, with `--before` and another build of the server). T10 and the server's half of T12 are `state_pool_test.cpp`. T11 and T13 to T15 belong to the gateway and the service and are not written.

| | Test | Proves | Control: must fail |
|---|---|---|---|
| T1 | two states, two threads, voice detection on, different recordings, under ThreadSanitizer | no shared writing | S1 taken out: the sanitizer reports `whisper_vad` |
| T2 | the list of speech segments of each state after T1 equals the one alone | no mixing | the same |
| T3 | request A with a marker as prompt, `audio_ctx` 500 and voice detection; then B on the same state | B's answer equals B alone, **also the probabilities** | the cleaning and the early window length taken out |
| T4 | `--states 1`: a set of requests, the whole answer compared with the server without S3 and S4 | nothing changed for the desktop | |
| T5 | a long request, then a short one, with 2 states | the short one ends first | with 1 state it ends last |
| T6 | 2 states, 3 may wait, 8 clients | 5 answers, 3 times 503 with a body (not 404); `/health` answers meanwhile | |
| T7 | after the warm-up, large allocations are made to fail (the test has a library for it) | every decode still works: nothing new is needed | without the warm-up the larger cache fails |
| T8 | an exception and a failed allocation in one of two decodes | the other text is right; the next request on the spoilt state too | |
| T9 | a client leaves while it decodes, and another while it waits | the state is back within a second; the waiting one never decodes | |
| T10 | `auto` with a pretended time: at 80 %, exactly 90 %, 91 %, 100 % and 110 % of the limit, a failed and an endless self-test, no card; a number set by the admin; free memory for 4, 3, 1 and 0 more | 4, 4, 2, 2, 2 (the third and fourth with "near the limit"), 2, 2, 1; the admin's number without a test; then fewer, with the sentence that says why; an error when not even one fits | |
| T11 | the gateway with a backend that says 4, then 2, then 4, under load | never more than the number, nobody lost, order kept | with the old fixed queue it lets in 4 while 2 are there |
| T12 | the child ends and starts again; an idle model is loaded again; another model file | no second self-test, the same number; a test of its own for the other file | |
| T13 | the backend service with a pretended child that is in the self-test, ends it, fails, hangs | the log lines of the table; `/health` gives the facts with 503, then with 200; after 10 s it goes on with 2 | |
| T14 | the gateway against that service | a request during the test waits and gets its text afterwards; then the number holds; the row in the database follows each change | with a first size of 2 the request is decoded during the test |
| T15 | `/admin` with each kind of row, an old one, and none; both languages | the sentences; `Refresh` only while it runs; not shown to people who are no admins | |

T1 needs a model for voice detection that is small and may be used in tests; the pinned Silero file is under 1 MB. Whether it runs under ThreadSanitizer in a useful time is [supposed].

The tests do not show anything about CUDA: its streams, its pool and the driver exist only on a card.

### On a card

The rules are written before the run. Same fields as the app sends, voice detection **on**, by turns with one state, at least five rounds.

| | What | Rule |
|---|---|---|
| **M1** | the measurement of section 4: waits with 1, 2, 4 and 8 speakers on the V100 | the six conditions there |
| M2 | memory of each further state on the V100 | told by the same run; more than 500 MiB: look for the reason |
| M3 | 500 decodes with 2 and with 4 at a time, retries and language detection included | every text and probability equal to the clip alone |
| M4 | one preview take beside 2 busy states | the take's text equals the take alone; its step time p90 is reported, no rule yet (#181 sets it) |

The trial measured speed, memory and equal texts on the RTX 5060 Ti, but without voice detection and language detection, and no retry happened there.

---

## 8. Step 2, the encoder's batch: which measurement decides

**It has decided: no.** The rule was written before the run: four single passes have to take at least 1.25 times as long as one pass of four. The result was 0.82 with q8_0 and 0.84 with q6_k. The pass with four windows is slower than four passes.

One window is 1,500 rows, so the matrices are full already, and the steps that only move memory got more than four times slower. The likely reason is the card's cache [supposed].

Only two things could open it again. Both use the same number and the same rule, about 10 minutes each with the program of the trial:

1. **The V100**, if a server there is really short of speed. Its cache is much smaller, so the loss may be absent. A gain is not expected.
2. **A model for short windows (#145).** With windows of 8 to 10 s, four of them are about 1,600 to 2,000 rows, as much as one window today. The reason against the batch would be gone. Measure 4 windows of 500 rows in one pass against 4 passes, once such a model is accepted, and not before.

Below 1.25 in both: step 2 stays closed. Step 3, the decoder's batch, would gain 13 % at best and needs a second cross-attention cache for each speaker; it stays closed as well.

What gains more than any batch is a faster single decode: #145 for the encoder (78 of 97 ms on the card), #338 for the processor's part (40 of 140 ms).

---

## 9. What this changes in the plan of #305

| There | Now |
|---|---|
| Section 3, "Several `whisper_state`": "a few hundred MB [supposed]" | 404 MiB [measured] |
| Section 3, "Batching the windows ... least [memory]" | measured: slower, closed |
| Rule 5: as many children as `MAX_CONCURRENT_DECODES` | one child with that many states, once S4 is in; children until then. The number comes from the backend, `auto` by default |
| P7: two children only if they bring 1.3 times one | replaced by the waits of section 4: with states that cost 404 MiB the question is who waits how long, not only how much sound per second |
| Question 1 (second copy of the model in 0.5.0?) | until the pool is there, the default is 1. With it, the default is `auto`. The pool does not have to wait for #181 |

The plan's text itself is not changed by this document.

---

## 10. After a crash

**Decided by the maintainer (2026-12-25):** one crash may end every running request.

| | |
|---|---|
| **Required** | the server is started again by itself. The backend service does it (rule 2 and T2 of the plan of #305) |
| **Advised** | the gateway sends the running recordings **once** more, one at a time |
| The other way | the gateway answers 503, and the user or the app sends again. It needs no code |

**Why the repeat, and not the other way:** it is cheap, about 40 lines without tests (estimate), and no more memory. And the other way is not quiet: the app sends again by itself after a 503, up to three times, all recordings together. After most crashes that works. But a recording that kills the server would do so up to four times, and take the others with it each time. The repeat replaces this by one try with a clear end.

If it grows well beyond this size when it is built, leave it out: the 503 stays, and the server's README says that a dictation can fail after a crash and has to be sent again.

### Is the sound still there?

| Kind of request | At the moment of the crash [read] |
|---|---|
| A dictation | **yes.** The gateway reads the whole upload into memory (`server/gateway/app.py:475`) and keeps it until the decode returns (`:513`) |
| A long file | **yes.** It is the same route. The limit is 25 MiB, about 13 minutes of plain WAV |
| A live preview | **no**, and there is no such route in the gateway yet (#181, phase 2). It should not be repeated either: the final text is a request of its own, with all the sound |

**Cost in memory: nothing.** The bytes are held today for as long as the request runs. At most `(N + 8 waiting) x 25 MiB` lie there, 300 MiB with N = 4.

### What the client sees and when it gives up

| Who waits | How long [read] |
|---|---|
| **The app** | **15 s** without an answer, then it sends the recording again, up to 3 more times (`transcription.py:143`). It also sends again after every answer from 500 on |
| Gateway to backend | 300 s (`REQUEST_TIMEOUT_S`) |
| Waiting for a slot | 60 s (`QUEUE_TIMEOUT_S`) |
| HTTPS proxy | 420 s (`PROXY_TIMEOUT_S`) |

So the 15 s of the app decide. A new child takes 3 to 5 s [measured in the spike, with one state]; warming four adds perhaps 1 to 2 s [supposed]. A repeat fits, and the person only sees a dictation that takes some seconds longer. Two restarts are the edge: about 12 s.

**Today** a crash gives each app a 503 with `Retry-After: 5`, and each app sends its recording again, up to three times. The repeat exists already, but nobody controls it: **a recording that kills the server is sent four times today, and would be sent eight times if the gateway repeated as well.** So the end of the repeat must be an answer after which the app does not send again.

**A fault of today that comes first (#357).** The gateway does not notice when a client has gone. Shown with the gateway of this branch and a fake backend: the client gave up, and its decode kept the slot; a second one that was only waiting stayed in the queue and was decoded later for nobody. Together with the 15 s of the app this makes a busy server busier: whoever waits longer than 15 s is in the queue twice, then three times. A repeat after a crash must not work for people who have gone, so this is needed first.

### Which recording was it?

With four running, nobody knows which one killed the server. Sent again together, the bad one kills the other three a second time. So they go one at a time:

1. The child has ended. The backend service answers the requests that were running with **502**; everything else that it cannot do now stays 503. That is how the gateway knows a crash. A broken connection counts as one too.
2. The gateway lets no new request in (the size of G2 is 0 for them). The running ones keep their slots and their sound.
3. It waits until the backend is ready again, 10 s at most. If that takes longer: 503 for all.
4. They go again under one lock, one after the other. A client that has gone is left out (#357).
5. **One that is alone when the server dies again is the bad one.** It is not sent a third time. The next one waits for the next start.
6. Then new requests are let in again.

| | What it gets |
|---|---|
| The three innocent ones | their text, some seconds late. Each was repeated once |
| The bad one | a plain error, after two crashes in all: **422** with a code of its own, `recording_failed`. 422 and not 503, because the app's library repeats from 500 on and stops at 422 (`_should_retry` of openai 2.52.0) [read] |
| The same recording sent again by hand | the same again: two crashes, then 422. Left out on purpose: remembering bad recordings would need more code than such a case is worth. The rule in the next row is the stop |
| The card is broken | the plan's rule: more than 3 crashes in 5 minutes end the container, and requests get 503 |

The quota is charged once: a repeat happens inside one request. The time of both tries is booked as `decode`.

**Where.** In the gateway, around its one call to the backend (`app.py:513`). It holds the sound and the slots, so nothing has to be handed over. An earlier version of this section preferred the backend service, which sees the crash directly; the 502 gives the gateway the same knowledge in one line.

Tests, all without a card, with the fake server that can crash (T2 of the plan):

- [ ] Four run, one kills: three texts, one 422, two crashes, no recording sent more than twice.
- [ ] The control: sent again together, the innocent ones fail.
- [ ] One runs and kills: 422 after the second crash.
- [ ] The crash was not a recording's fault: four texts, one crash.
- [ ] The server is not ready within 10 s: 503 for all, no recording is blamed.
- [ ] A new request during the repeats: it waits, and is decoded after them.
- [ ] A client goes during the restart: its recording is not sent.
- [ ] A marker in every field: not in the log.

**What it does not solve:** a decode that hangs instead of ending, and other apps that wait less than the restart takes.

## Questions for the maintainer

| | Question | Advice |
|---|---|---|
| 1 | How many states? | **Decided 2026-12-25:** 4 on a card at least as capable as a V100, 2 below, fewer when the memory is short; the admin's number wins. Found out by a self-test at the start. The desktop program stays at 1 |
| 2 | May one crash end all running requests? | **Decided 2026-12-25:** yes. The server starts again by itself; the repeat is built if it stays cheap (section 10) |
| 3 | Offer S1 to whisper.cpp? | Not asked yet. Nothing here waits for it. Advice: yes, three lines and a real fault |

## Not checked

- No server and no card was started for this document. One probe ran: the gateway of this branch with a fake backend, for #357. The line numbers are of the patched tree named above.
- The faults of section 2 were found by reading. None was provoked; T1 does that.
- Whether making a spoilt state again stalls the other decodes. Freeing a CUDA backend waits for recordings of graphs in other threads (`ggml-cuda.cu:915`) [read].
- The encoder times of T4, A10, L4, RTX 3060 and RTX 4090 with our engine: estimates. No data sheet was found for the speed of the RTX 3060's memory.
- How the app words a 422 with the new code.
- Whether the time of a restart holds with four states and on a V100.
- Vulkan with several states. The server is for NVIDIA only.
- Upstream, looked up: the master has one lock and the fault of S1. An older request for several decodes in the server ([#1803](https://github.com/ggml-org/whisper.cpp/issues/1803)) and a pull request with several instances ([#2549](https://github.com/ggml-org/whisper.cpp/pull/2549)) are closed. [#3617](https://github.com/ggml-org/whisper.cpp/pull/3617) is open and gives a state its voice detection model from outside. It could replace the loading at the first use. No report of the fault of S1 was found; that is a search, not a proof.
