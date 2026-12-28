# Server spike, GPU arm: the CUDA half (#41)

Measures decoding backends for NVIDIA GPUs with the same model round, the same public clips and the
same client. The results and the recommendation are in
[`docs/server-spike-report.md`](../../../docs/server-spike-report.md). Nothing here is a deployment.

| File | What it does |
|---|---|
| `run.sh` | starts one arm (backend, and the released gateway in front of it), runs `tools/server_bench.py`, removes everything |
| `prepare_clips.py` | makes the clip sets from Common Voice zh-TW (CC0) |
| `whispercpp.Dockerfile` | our patched whisper.cpp server as a CUDA image, for the measurement only |
| `whispercpp_gateway.py` | the released gateway with a prototype backend for that server |
| `compare.py` | text error of two reports, clip by clip, with a paired bootstrap interval |
| `log_check.py` | counts recognised text in a log (criterion S5) |

## The work folder

On the GPU host, `$SPIKE_DIR`:

```
code/      this folder's files; code/tools/server_bench.py; code/src/whispernib/{__init__,evalset/__init__,evalset/metrics}.py;
           server.py and keyauth.py (the baseline; see below)
clips/     made by prepare_clips.py
models/ct2/    the CTranslate2 files of the model round
models/hf/     the same files as a Hugging Face cache: models--local--<name>/{refs/main,snapshots/<rev>/...}, with a
               README.md whose header has `library_name: ctranslate2` and the tag `automatic-speech-recognition`
               (speaches refuses a model without it)
models/ggml/   r7.1-q8_0.bin, r7.1-f16.bin, vad.bin (Silero), adapter.gguf (only for wcpp-preview)
run/       key (one random key, mode 600) and curl.conf (`header = "Authorization: Bearer <key>"`, mode 600)
```

The whisper.cpp image: put the patched tree (`packaging/whisper.cpp/README.md`) into a folder as
`whisper.cpp/` and build `whispercpp.Dockerfile` with that folder as the context. It compiles for
all GPU generations of a released build, about 20 minutes with 20 jobs.

The `base` arm is the first single-file server, deleted in #467. Its `server.py`, `keyauth.py` and
the `Dockerfile` of its image `whisper-server:cuda12.4` are in the tag `v0.4.2`, folder `server/`.

## Running

```bash
SPIKE_DIR=$PWD bash code/run.sh speaches                                  # dry run on the CPU: slow, use a few clips
SPIKE_DIR=$PWD SPIKE_GPU=1 SPIKE_LOCK=<lock file> bash code/run.sh speaches     # GPU 1, about 10 minutes
python code/compare.py out/base/cv300.json out/speaches/cv300.json out/wcpp-q8/cv300.json
```

On a shared host: one named GPU, an advisory lock (`flock`) that every job takes, and a stop when the
card is not empty. The runs measure the memory of the whole card, so nothing else may use it.
