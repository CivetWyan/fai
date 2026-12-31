#!/usr/bin/env bash
# Rebuild replaypipe.so (LD_PRELOAD shim used inside the mirror container) from replaypipe.c.
# Only needed if the .so is lost; uses a throwaway gcc container (glibc-compatible with the factorio image).
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"
HERE="$(pwd -W 2>/dev/null || pwd)"
docker run --rm -v "$HERE:/src" -w /src gcc:12 gcc -shared -fPIC -O2 -o replaypipe.so replaypipe.c -ldl
ls -l replaypipe.so
