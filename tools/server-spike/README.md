# Server spike harness (#18)

Compose files that run the two candidate upstream servers on CPU with tiny Whisper models, so
`tools/contract_check.py` can be pointed straight at each one, with no gateway in front. This is
the CPU arm of the #18 spike (server plan Task 7); the findings are in
[`docs/server-spike-report.md`](../../docs/server-spike-report.md). Nothing here is a deployment:
the shipped Compose project is `deploy/compose/` (server plan Task 18).

| File | What it runs |
|---|---|
| `compose.speaches-cpu.yaml` | speaches v0.8.3 CPU image + `Systran/faster-whisper-tiny` (CT2, int8) |
| `compose.localai-cpu.yaml` | LocalAI v5.2.0 + its whisper.cpp backend image (`v5.2.0-cpu-whisper`) + `ggml-tiny.bin` |
| `localai-models/whisper-tiny.yaml` | LocalAI's model config for `ggml-tiny.bin` |

Every image is pinned by digest (the comments in each file give the tag and upstream commit the
digest belongs to). Each file reads a registry prefix from the environment
(`SPEACHES_REGISTRY`, `LOCALAI_REGISTRY`, `LOCALAI_BACKEND_REGISTRY`) that defaults to the public
registry, for pulling through a mirror.

## Models and licences

| Model | Licence | Size | Pinned by |
|---|---|---|---|
| `Systran/faster-whisper-tiny` | MIT (model card), as OpenAI's Whisper weights | 75 MB | Hub revision `d90ca5fe260221311c53c58e660288d3deb8d356` |
| whisper.cpp `ggml-tiny.bin` | MIT (model card of `ggerganov/whisper.cpp`) | 78 MB | sha256 `be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21` (Hub revision `5359861c739e955e79d9a303bcbc70fb988958b1`) |
| `jfk.wav` (test audio) | public domain speech; file from whisper.cpp `samples/` | 352 KB | whisper.cpp tag `v1.9.6`, sha256 `59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e` |

Nothing is committed: models and audio live in a cache directory outside the repository
(`<cache-dir>` below; any path, for example `~/.cache/wn-spike-models`).

## Running it

```bash
CACHE=<cache-dir>
mkdir -p "$CACHE/audio" "$CACHE/ggml" "$CACHE/hf" \
         "$CACHE/localai/backends" "$CACHE/localai/data" "$CACHE/localai/configuration"
curl -fL -o "$CACHE/audio/jfk.wav" \
  https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.6/samples/jfk.wav
curl -fL -o "$CACHE/ggml/ggml-tiny.bin" \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-tiny.bin
sha256sum "$CACHE/audio/jfk.wav" "$CACHE/ggml/ggml-tiny.bin"   # compare with the table above

# One random key, in a file only you can read. Never put it on a command line.
umask 077
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > <key-file>
python3 -c 'import json,sys; print(json.dumps([open(sys.argv[1]).read().strip()]))' <key-file> \
  > "$CACHE/localai/configuration/api_keys.json"
```

speaches (port 18001 on loopback; the one-shot `model-fetch` service downloads the pinned model
revision, then the server runs with `HF_HUB_OFFLINE=1`):

```bash
export SPIKE_CACHE="$CACHE" SPIKE_API_KEY="$(cat <key-file>)"
docker compose -p wn-spike-speaches -f tools/server-spike/compose.speaches-cpu.yaml up -d
python tools/contract_check.py --url http://127.0.0.1:18001 --key-file <key-file> \
  --audio "$CACHE/audio/jfk.wav" --model Systran/faster-whisper-tiny
docker compose -p wn-spike-speaches -f tools/server-spike/compose.speaches-cpu.yaml down -v
```

LocalAI (port 18002 on loopback; the one-shot `backend-install` service installs the pinned
whisper backend image into `$CACHE/localai/backends`, the key comes from `api_keys.json`):

```bash
export SPIKE_CACHE="$CACHE"
docker compose -p wn-spike-localai -f tools/server-spike/compose.localai-cpu.yaml up -d
python tools/contract_check.py --url http://127.0.0.1:18002 --key-file <key-file> \
  --audio "$CACHE/audio/jfk.wav" --model whisper-tiny
docker compose -p wn-spike-localai -f tools/server-spike/compose.localai-cpu.yaml down -v
```

Both services run as the invoking user (`SPIKE_UID`/`SPIKE_GID`, default `1000`), are limited
to 8 CPUs and 4 GB, and publish their port on `127.0.0.1` only. `down -v` leaves no container,
network or volume behind (the cache directories are bind mounts and stay on the host).

## Caveats

- speaches reads its API key from the environment (`API_KEY`); v0.8.3 has no file option. That
  is acceptable for a loopback spike and is one of the reasons the 0.3.0 server puts its own
  gateway in front (keys from a file or the key store, never the environment).
- The contract suite's `test_extension_fields_accepted` only sends a field the server lists in
  `GET /health` `capabilities`, and neither upstream has that endpoint shape, so the per-field
  matrix in the report comes from direct requests (one per field and value, comparing the
  output with a baseline), not from the suite.
