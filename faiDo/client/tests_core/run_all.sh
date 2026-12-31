#!/usr/bin/env bash
# Run every core action test against the private test server (fai-do-test, UDP 34210).
cd "$(dirname "$0")/.."
for t in t02_mine t03_build t04_machines t05_research t06_combat t07_terrain t08_misc t09_decon t10_bootstrap; do
  echo "===== $t"
  python acttest.py tests_core/$t.py --secs 120 2>&1 | grep -E "^   (PASS|FAIL)|^---- client|Traceback|rror:"
done
