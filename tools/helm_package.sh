#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Package the Helm chart for a release (#42; server.yml, job `release-assets`).
#
#   VERSION=X.Y.Z OWNER=name [PUBLISH=true] tools/helm_package.sh RELEASE_DIR
#
# The package gets VERSION as version and appVersion and ghcr.io/<owner>/ as image.prefix, and is
# rendered once to check both. PUBLISHING IS OFF unless PUBLISH is exactly `true` (the repository
# variable PUBLISH_HELM_CHART): only then is the package put into RELEASE_DIR, with its line in
# SHA256SUMS-server.txt, which is what the upload step takes. Needs helm on PATH.
set -euo pipefail

: "${VERSION:?}" "${OWNER:?}"
release="${1:?usage: helm_package.sh RELEASE_DIR}"
repo="$(cd "$(dirname "$0")/.." && pwd)"
owner="${OWNER,,}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp -R "$repo/deploy/helm/whisper-server" "$work/whisper-server"
sed -i -e "s|^  prefix: \"\"\$|  prefix: ghcr.io/${owner}/|" "$work/whisper-server/values.yaml"
grep -qxF "  prefix: ghcr.io/${owner}/" "$work/whisper-server/values.yaml"

helm package "$work/whisper-server" --version "$VERSION" --app-version "$VERSION" \
    --destination "$work" > /dev/null
package="whisper-server-${VERSION}.tgz"
helm template check "$work/$package" --set backendKey.existingSecret=check > "$work/rendered.yaml"
grep -qF "image: \"ghcr.io/${owner}/whisper-server-gateway:${VERSION}\"" "$work/rendered.yaml"
grep -qF "image: \"ghcr.io/${owner}/whisper-server:${VERSION}-cuda\"" "$work/rendered.yaml"

if [ "${PUBLISH:-}" = true ]; then
    mkdir -p "$release"
    cp "$work/$package" "$release/$package"
    (cd "$release" && sha256sum "$package" >> SHA256SUMS-server.txt)
    echo "chart packaged: $package, to be attached to the release"
else
    echo "chart packaged and checked: $package. Not attached: PUBLISH_HELM_CHART is not 'true'."
fi
