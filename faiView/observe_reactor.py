"""Observe what happens when the AI shoots a hot nuclear reactor (isolated destructive test).

Uses only the AI's own perception (hp.call state/events) and atomic actions (select_gun, shoot).
Records independently of shoot()'s own return value.

  python observe_reactor.py <unit> [--stand x,y] [--gun 1] [--after 90]
"""
import argparse
import collections
import json
import math
import os
import sys
import threading
import time

sys.path.insert(0, os.environ.get("FAIDO_CLIENT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "faiDo", "client")))
import hp  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REGION = (0, -30, 45, 10)        # x0, y0, x1, y1 watched around the reactors
INTEREST = ("reactor", "entity-ghost", "fire", "character", "character-corpse", "heat-pipe", "boiler")

ap = argparse.ArgumentParser()
ap.add_argument("unit", type=int)
ap.add_argument("--stand", default=None)
ap.add_argument("--gun", type=int, default=1)
ap.add_argument("--after", type=float, default=90)
ap.add_argument("--target_temp", type=float, default=999.5)
o = ap.parse_args()

os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
stamp = time.strftime("%Y%m%d-%H%M%S")
LOG = open(os.path.join(HERE, "logs", f"reactor-{stamp}.jsonl"), "w", encoding="utf-8")
T0 = time.time()
