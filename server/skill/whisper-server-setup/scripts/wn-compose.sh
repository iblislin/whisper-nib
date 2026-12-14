#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Run `docker compose` for a WhisperNib deployment directory with the overlay files chosen at
# install time, from any working directory. Agent shells do not keep variables or the current
# directory between commands, so `FILES="-f ..."` and `cd` (README.md of the Compose bundle)
# cannot be relied on; this reads the choice from a file instead.
#
#   wn-compose.sh <deployment dir> <docker compose arguments...>
#   wn-compose.sh /srv/whispernib ps
#   wn-compose.sh /srv/whispernib --profile setup run --rm model-fetch
#
# <deployment dir>/overlays.txt holds the compose files, in order, separated by spaces or
# newlines, for example:  compose.yaml compose.cuda.yaml compose.accounts.yaml
#
# Never run `config` through it: that command expands the env file and prints the values.
set -euo pipefail

if [ "$#" -lt 2 ]; then
    echo "usage: $0 <deployment dir> <docker compose arguments...>" >&2
    exit 2
fi
dir=$1
shift
if [ ! -f "$dir/overlays.txt" ]; then
    echo "$0: $dir/overlays.txt is missing (list the compose files, in order)" >&2
    exit 2
fi
if [ "${1:-}" = "config" ]; then
    echo "$0: refusing 'config': it prints the expanded environment, which can hold secrets" >&2
    exit 2
fi

flags=()
for f in $(cat "$dir/overlays.txt"); do
    if [ ! -f "$dir/$f" ]; then
        echo "$0: $dir/$f is listed in overlays.txt but does not exist" >&2
        exit 2
    fi
    flags+=(-f "$dir/$f")
done
exec docker compose --project-directory "$dir" "${flags[@]}" "$@"
