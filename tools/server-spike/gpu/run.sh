#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# One arm of the CUDA comparison (#41) on a GPU host with Docker. README.md in this folder says how
# to fill the work folder.
#
#   SPIKE_DIR=<work folder> SPIKE_GPU=1 run.sh ARM [bench|short|app|start|up]
#
#   ARM    base      the 0.2.x snapshot server (faster-whisper), no gateway: the baseline
#          speaches  the released CUDA image behind the released gateway
#          wcpp-q8 / wcpp-f16   our whisper.cpp server behind the released gateway
#          wcpp-preview         wcpp-q8 with the adapter of the live preview loaded (#181)
#   bench  every measurement; short: the 5-15 s clips at concurrency 1 only; app: only the runs with
#          the app's fields; start: only the start time (SPIKE_KERNEL_CACHE=1 keeps the kernels that
#          the driver compiled, in run/kernels); up: start the arm and wait for Enter (contract check by hand)
#
# SPIKE_GPU=cpu is the dry run. With a GPU it takes $SPIKE_LOCK (flock) and stops when the card is
# not empty. Every container is removed at the end; ports are on loopback only.
set -euo pipefail
D="${SPIKE_DIR:?}" GPU="${SPIKE_GPU:-cpu}" ARM="$1" MODE="${2:-bench}"
BACKEND_IMAGE="${BACKEND_IMAGE:-ghcr.io/iblislin/whisper-server:0.3.6-cuda}"
GATEWAY_IMAGE="${GATEWAY_IMAGE:-ghcr.io/iblislin/whisper-server-gateway:0.3.6}"
WCPP_IMAGE="${WCPP_IMAGE:-wn41-whispercpp:spike}" BASE_IMAGE="${BASE_IMAGE:-whisper-server:cuda12.4}"
MODEL_ID="${MODEL_ID:-local/whisper-turbo-zhtw-r7.1}"
PORT=18241 NET=wn41-private ME="$(id -u):$(id -g)" OUT="$D/out/$ARM${SPIKE_TAG:-}"
mkdir -p "$OUT"
smi() { /usr/bin/nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i "$GPU"; }

if [ "$GPU" != cpu ]; then
    exec 9>>"${SPIKE_LOCK:?}"
    flock 9
    [ "$(smi)" -lt 100 ] || { echo "GPU $GPU is not empty"; exit 4; }
    # the uvm major number is per host: grep nvidia-uvm /proc/devices
    uvm="$(awk '$2=="nvidia-uvm"{print $1}' /proc/devices)"
    DEVICE=(--gpus "\"device=$GPU\"" --device-cgroup-rule "c 195:* rmw" --device-cgroup-rule "c $uvm:* rmw")
    WCPP_FLAGS=() SERVER_PY=server.py
else
    DEVICE=(-e WHISPERNIB_ALLOW_CPU=1 -e WHISPER__CPU_THREADS=16) WCPP_FLAGS=(-ng -t 16) SERVER_PY=server_cpu.py
fi

cleanup() {
    [ -z "${sampler:-}" ] || kill "$sampler" 2>/dev/null || true
    docker rm -f wn41-gw wn41-backend wn41-bench >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup

now() { date +%s.%N; }
since() { echo "$(now) $1" | awk '{printf "%.1f", $1 - $2}'; }
backend() { docker run -d --name wn41-backend --user "$ME" --cap-drop ALL "${DEVICE[@]}" "$@" >/dev/null; }
gateway() {
    docker run -d --name wn41-gw --user "$ME" -p "127.0.0.1:$PORT:8000" \
        -v "$D/run/key:/run/secrets/whisper-api-keys:ro" -v "$D/run/key:/run/secrets/backend_key:ro" \
        -v "$D/code:/spike:ro" -e WHISPERNIB_BACKEND_KEY_FILE=/run/secrets/backend_key \
        -e WHISPERNIB_DEFAULT_MODEL="$MODEL_ID" "$@" >/dev/null
    docker network connect "$NET" wn41-gw
}

started="$(now)"
case "$ARM" in
base)
    backend -p "127.0.0.1:$PORT:8000" -e WHISPER_MODEL=/model -e HF_HUB_OFFLINE=1 -e HOME=/tmp \
        -e API_KEY_FILE=/key -v "$D/run/key:/key:ro" -v "$D/models/ct2:/model:ro" \
        -v "$D/code/$SERVER_PY:/app/server.py:ro" -v "$D/code/keyauth.py:/app/keyauth.py:ro" "$BASE_IMAGE" ;;
speaches)
    docker network create --internal "$NET" >/dev/null
    backend --network "$NET" --network-alias backend -e WHISPERNIB_BACKEND_KEY_FILE=/run/secrets/backend_key \
        -e HF_HUB_OFFLINE=1 -v "$D/run/key:/run/secrets/backend_key:ro" -v "$D/models/hf:/models/hf" "$BACKEND_IMAGE"
    gateway -e WHISPERNIB_BACKEND=speaches -e WHISPERNIB_BACKEND_URL=http://backend:8000 "$GATEWAY_IMAGE" ;;
wcpp-*)
    file=q8_0 extra=()
    # the program links the driver library, which the container runtime adds only with a GPU
    [ "$GPU" != cpu ] || DEVICE+=(-v "$(ldconfig -p | awk '/libcuda.so.1 .*x86-64/{print $NF; exit}'):/opt/whisper/lib/libcuda.so.1:ro")
    [ "$ARM" != wcpp-f16 ] || file=f16
    [ "$ARM" != wcpp-preview ] || extra=(--stream-adapter /m/adapter.gguf --stream-language zh)
    # the driver compiles the kernels for a card without machine code of its own in the image and keeps
    # them here; without a kept folder every start does it again
    [ -z "${SPIKE_KERNEL_CACHE:-}" ] || { mkdir -p "$D/run/kernels"; DEVICE+=(-e CUDA_CACHE_PATH=/kernels
        -e CUDA_CACHE_MAXSIZE=4294967296 -v "$D/run/kernels:/kernels"); }
    docker network create --internal "$NET" >/dev/null
    backend --network "$NET" --network-alias backend -v "$D/models/ggml:/m:ro" "$WCPP_IMAGE" \
        -m "/m/r7.1-$file.bin" -vm /m/vad.bin "${WCPP_FLAGS[@]}" "${extra[@]}"
    gateway -e WHISPERNIB_BACKEND_URL=http://backend:8080 -e SPIKE_MODEL_ID="$MODEL_ID" "$GATEWAY_IMAGE" \
        python /spike/whispercpp_gateway.py ;;
*) echo "unknown arm: $ARM"; exit 2 ;;
esac

# Start time: until the first transcription succeeds. The key goes through a curl config file.
clips=("$D"/clips/mid/*.wav)
clip="${clips[0]}" code=000 tries=0 health=
while [ "$code" != 200 ]; do
    tries=$((tries + 1))
    [ "$tries" -lt 3000 ] || { docker logs wn41-backend 2>&1 | tail -20; echo "never ready"; exit 5; }
    [ -n "$health" ] || ! curl -sf -m 5 "http://127.0.0.1:$PORT/health" >/dev/null || health="$(since "$started")"
    request="$(now)"
    code="$(curl -s -m 300 -o /dev/null -w '%{http_code}' -K "$D/run/curl.conf" -F "file=@$clip" \
            -F language=zh "http://127.0.0.1:$PORT/v1/audio/transcriptions" || true)"
    [ "$code" = 200 ] || sleep 0.2
done
echo "health_s=$health first_text_s=$(since "$started") first_request_s=$(since "$request")" | tee "$OUT/start.txt"

if [ "$GPU" != cpu ]; then
    echo "gpu_mib_loaded=$(smi)" | tee -a "$OUT/start.txt"
    ( exec 9>&-; while :; do smi > "$D/run/gpumem.new"; mv "$D/run/gpumem.new" "$D/run/gpumem"; sleep 0.3; done ) &
    sampler=$!
else
    echo 0 > "$D/run/gpumem"
fi

if [ "$MODE" = up ]; then
    echo "up on 127.0.0.1:$PORT; Enter ends it"; read -r _
else
    bench() {     # bench NAME SET arguments...
        local name="$1" set="$2"; shift 2
        echo "== $ARM $name"
        docker run --rm --name wn41-bench --network host --user "$ME" -v "$D:/o" --entrypoint python \
            "$GATEWAY_IMAGE" /o/code/tools/server_bench.py --url "http://127.0.0.1:$PORT/v1/audio/transcriptions" \
            --key-file /o/run/key --clips "/o/clips/$set" --refs "/o/clips/$set/refs.tsv" --language zh \
            --gpu-mem-cmd 'cat /o/run/gpumem' --label "$ARM" --out "/o/out/$ARM${SPIKE_TAG:-}/$name.json" "$@"
    }
    if [ "$MODE" = short ]; then
        bench mid mid --concurrency 1 --repeat "${REPEAT:-2}"
    fi
    if [ "$MODE" = bench ]; then
        bench mid mid --concurrency 1,4,8 --repeat "${REPEAT:-2}"
        for set in cv300 joined long; do bench "$set" "$set" --repeat 1; done
        bench overflow joined --concurrency 16 --repeat 1 --warmup 0
    fi
    if [ "$MODE" = bench ] || [ "$MODE" = app ]; then
        # the same with the fields the app sends; a server without a field drops it
        for set in cv300 mid joined long; do
            bench "$set-app" "$set" --repeat 1 --field vad_filter=true \
                --field condition_on_previous_text=false --field temperature_fallback=0.0,0.2,0.4,0.6,0.8,1.0
        done
    fi
fi

# S5: no text in the logs. Counts only; the control shows that the logs are not empty.
for c in wn41-backend wn41-gw; do
    docker logs "$c" > "$OUT/$c.log" 2>&1 || continue
    docker run --rm --user "$ME" -v "$D:/o:ro" --entrypoint python "$GATEWAY_IMAGE" \
        /o/code/log_check.py "/o/out/$ARM${SPIKE_TAG:-}/$c.log" /o/clips/*/refs.tsv | sed "s/^/$c: /" | tee -a "$OUT/logs.txt"
done
