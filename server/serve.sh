#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# faster-whisper 語音轉文字常駐服務管理（whisper-writer 的遠端 API 後端）。
# 用法: bash serve.sh start | stop | status
#
# 安全性（比照 other-gpu-project/40-serve.sh）：
#   - 只綁 127.0.0.1，不對外服務
#   - API key 存在掛載進容器的 .api_key 檔，不進 docker run 的 argv
#     （/proc/*/cmdline 全機可讀，這是共用機器）
set -u
W="${W:-$HOME/whisper-server}"
IMG=whisper-server:cuda12.4
CTR=whisper-server-srv
PORTFILE="$W/.port"
GPUS="${GPUS:-1}"          # GPU 0 留給別人，預設只用第 1 張卡

# large-v3-turbo 跟本機 Linux 那份 config.zh-TW.yaml 的 local.model 一致；
# faster-whisper 1.0.2 的簡稱表（tiny/base/small/medium/large-v3/...）比
# turbo 模型發布還早，沒收錄這個名字，所以直接給 HF repo id 讓它照 repo id
# 當普通模型下載（faster-whisper 的 download_model 對表外字串就是這樣處理）。
MODEL="${WHISPER_MODEL:-deepdml/faster-whisper-large-v3-turbo-ct2}"

# The key file is created by mktemp (mode 0600 from the first byte, whatever the umask)
# inside a 0700 directory, filled, checked, then renamed into place -- it is never
# readable by others, not even for an instant, and a half-written key never lands
# under the final name. Any failure aborts; the key value is never printed.
ensure_key() {
    [ -s "$W/.api_key" ] && return 0
    mkdir -p -m 700 "$W" || { echo "無法建立 $W，中止"; return 1; }
    local tmp key
    tmp=$(mktemp "$W/.api_key.XXXXXX") || { echo "無法在 $W 建立 key 檔，中止"; return 1; }
    if ! (set -o pipefail; head -c 32 /dev/urandom | od -An -tx1 | tr -d " \n" > "$tmp"); then
        rm -f "$tmp"; echo "產生 API key 失敗，中止"; return 1
    fi
    key=$(cat "$tmp")
    if [ "${#key}" -ne 64 ]; then
        rm -f "$tmp"; echo "產生的 API key 長度不對，中止"; return 1
    fi
    mv -f "$tmp" "$W/.api_key" || { rm -f "$tmp"; echo "無法寫入 $W/.api_key，中止"; return 1; }
    echo "已產生新的 API key（權限 600），key 檔：$W/.api_key"
    echo "讀取方式：cat \"$W/.api_key\"（key 本身不會顯示在這裡，也不會進 log）"
}

find_port() {
    for p in $(seq 18180 18200); do
        if ! (exec 3<>/dev/tcp/127.0.0.1/"$p") 2>/dev/null; then echo "$p"; return; fi
        exec 3>&- 2>/dev/null || true
    done
    echo ""; return 1
}

case "${1:-status}" in
start)
    if docker ps --format '{{.Names}}' | grep -q "^$CTR$"; then
        echo "已在執行中（port $(cat "$PORTFILE" 2>/dev/null)，模型 $MODEL）"
        exit 0
    fi
    ensure_key || exit 1
    mkdir -p "$W/logs" "$W/hf-cache"
    chmod 700 "$W/logs"
    PORT=$(find_port)
    [ -z "$PORT" ] && { echo "18180-18200 皆被佔用"; exit 1; }

    # 同名的「已停止」容器會讓 docker run --name 靜默失敗，啟動前先清掉
    # （同一個坑，40-serve.sh 已經記過一次）。
    docker rm -f "$CTR" >/dev/null 2>&1 || true

    docker run -d --name "$CTR" --gpus all -e CUDA_VISIBLE_DEVICES="$GPUS" \
        -e WHISPER_MODEL="$MODEL" \
        --device-cgroup-rule="c 195:* rmw" \
        --device-cgroup-rule="c 505:* rmw" \
        -v "$W":/work -v "$W/hf-cache":/root/.cache/huggingface \
        -p 127.0.0.1:"$PORT":8000 "$IMG" \
        > "$W/logs/server.log" 2>&1
    if [ $? -ne 0 ]; then
        echo "docker run 本身就失敗了（容器從未建立）："
        cat "$W/logs/server.log"
        exit 1
    fi

    echo "$PORT" > "$PORTFILE"
    printf "啟動中（第一次啟動要下載 %s 模型，可能要幾分鐘）" "$MODEL"
    for i in $(seq 1 180); do
        if curl -s -m 2 "http://127.0.0.1:$PORT/health" 2>/dev/null | grep -q '"status"'; then
            echo " 就緒  port=$PORT  模型=$MODEL  GPU=$GPUS"
            echo "注意：/health 過了不代表第一個真實請求一定成功，務必送一個真的音檔驗證一次"
            exit 0
        fi
        docker ps --format '{{.Names}}' | grep -q "^$CTR$" || { echo " 容器已退出"; docker logs "$CTR" 2>&1 | tail -30; exit 1; }
        printf "."; sleep 2
    done
    echo " 逾時"; docker logs "$CTR" 2>&1 | tail -30; exit 1
    ;;
stop)
    docker rm -f "$CTR" >/dev/null 2>&1 && echo "已停止" || echo "本來就沒在跑"
    rm -f "$PORTFILE"
    ;;
ensure-key)
    ensure_key
    ;;
status)
    if docker ps --format '{{.Names}}' | grep -q "^$CTR$"; then
        echo "執行中  port=$(cat "$PORTFILE" 2>/dev/null)  模型=$MODEL"
        echo "監聽位址（應只有 127.0.0.1）:"
        (ss -tln 2>/dev/null || netstat -tln) | grep "$(cat "$PORTFILE" 2>/dev/null)" | sed 's/^/  /'
    else
        echo "未執行"
    fi
    ;;
*)
    echo "用法: $0 start | stop | status"; exit 1;;
esac
