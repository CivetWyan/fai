#!/usr/bin/env bash
# In-game regression on the LOCAL TEST server (faiDo/server_test, RCON). FAIDO must point at faiDo.
set -u
export FAIDO=${FAIDO:-$(cd "$(dirname "$0")/../faiDo" && pwd -W 2>/dev/null || pwd)}
cd "$(dirname "$0")"
run() { echo "=== $*"; python -X utf8 ingame_test.py "$@" 2>&1 | tail -2; }
run electronic-circuit 60 60
run rail 20 60
run engine-unit 10 60
run advanced-circuit 10 60
run logistic-science-pack 30 120
run heavy-armor 2 120
TIER=1 run iron-plate 60 60 -iron-plate
BUILD=place run engine-unit 10 60
# fluids (pipes + pipe-to-ground headers; the test feeds/drains fluid ports with infinity pipes)
run sulfur 60 60 -sulfur
run plastic-bar 60 60 -plastic-bar
run battery 30 90 -battery,-sulfur,-sulfuric-acid
run petroleum-gas 300 60 -petroleum-gas,-light-oil,-heavy-oil
run processing-unit 6 120
run rocket-fuel 6 90 -rocket-fuel,-solid-fuel
run flying-robot-frame 10 400
# just-unlocked research, compact layout (test server researches only those technologies)
RESEARCHED=min LAYOUT=compact run chemical-science-pack - 600
RESEARCHED=min LAYOUT=compact run electric-mining-drill - 240
RESEARCHED=min LAYOUT=compact run logistic-science-pack - 300
# main bus (needs logistics); EXISTING=1: hook onto a pre-built bus, built by hand from 'place'
RESEARCHED=min,logistics LAYOUT=bus run chemical-science-pack - 600
RESEARCHED=min,logistics LAYOUT=bus run rail - 180
RESEARCHED=min,logistics LAYOUT=bus EXISTING=1 run chemical-science-pack - 600
# fluids on the bus (pipe-to-ground lanes for petroleum gas / water, chemical plants fed from them)
RESEARCHED=min,logistics LAYOUT=bus run chemical-science-pack - 600 -sulfur,-plastic-bar
# any direction: ORIENT=<bus flow>-<side of the machines>; mirrored + existing bus with a pipe lane
RESEARCHED=min,logistics LAYOUT=bus ORIENT=east-north run chemical-science-pack - 600 -sulfur,-plastic-bar
RESEARCHED=min,logistics LAYOUT=bus ORIENT=south-west EXISTING=1 run chemical-science-pack - 600 -sulfur,-plastic-bar
RESEARCHED=min,logistics LAYOUT=bus ORIENT=north-west EXISTING=1 run chemical-science-pack - 600 -sulfur,-plastic-bar
