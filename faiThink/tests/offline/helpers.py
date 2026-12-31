import gzip
import json
from pathlib import Path

from faiThink.config import settings
from faiThink.core.blackboard import World


def frame(name):
    with gzip.open(Path(__file__).parents[1] / "fixtures" / (name+".json.gz")) as f:
        return json.load(f)


def world(name="start"):
    wm = World(settings())
    wm.observe(**frame(name))
    return wm


def own(wm, name, pid):
    row = next(e for e in wm.view["entities"] if e["name"] == name)
    wm.registry.installed(wm.surface, row, pid, wm.tick)
    wm.registry.refresh(wm)
    return row
