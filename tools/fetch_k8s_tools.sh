#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Download the pinned tools of the Helm chart's CI (#42) into DEST, each checked by SHA-256
# before it is used. Linux x86-64.
#
#   tools/fetch_k8s_tools.sh DEST helm [kind] [kubectl]
set -euo pipefail

HELM_VERSION=v4.3.3
HELM_SHA256=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
KIND_VERSION=v0.33.0
KIND_SHA256=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
KUBECTL_VERSION=v1.37.4
KUBECTL_SHA256=dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8

[ "$#" -ge 2 ] || { echo "usage: $0 DEST helm|kind|kubectl ..." >&2; exit 2; }
dest="$1"
shift
mkdir -p "$dest"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

fetch() {   # fetch URL SHA256 FILE
    curl -fsSL -o "$3" "$1"
    echo "$2  $3" | sha256sum -c - > /dev/null
}

for tool in "$@"; do
    case "$tool" in
        helm)
            fetch "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz" "$HELM_SHA256" \
                "$tmp/helm.tar.gz"
            tar -xzf "$tmp/helm.tar.gz" -C "$tmp" linux-amd64/helm
            install -m 0755 "$tmp/linux-amd64/helm" "$dest/helm"
            ;;
        kind)
            fetch "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-amd64" \
                "$KIND_SHA256" "$tmp/kind"
            install -m 0755 "$tmp/kind" "$dest/kind"
            ;;
        kubectl)
            fetch "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
                "$KUBECTL_SHA256" "$tmp/kubectl"
            install -m 0755 "$tmp/kubectl" "$dest/kubectl"
            ;;
        *)
            echo "unknown tool: $tool" >&2
            exit 2
            ;;
    esac
    echo "$tool: ok"
done
