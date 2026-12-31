"""Resume a recent local autosave only after matching the actual factory."""
from contextlib import closing
import json
import logging
from pathlib import Path
import sqlite3
import zlib

from faiThink.core.blackboard import World
from faiThink.core.registry import Registry
from faiThink.core.store import latest, save_base, save_dir
from faiThink.io.perception import Perception


def checkpoint(path, status):
    """Return a state at or before the map download, never a future snapshot."""
    start, now = status.get("map_tick"), status.get("server_tick")
    if not start or not now or start > now or not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovery'").fetchone():
            return
        row = db.execute("SELECT tick, state FROM recovery WHERE tick<=? ORDER BY tick DESC LIMIT 1",
                         (start,)).fetchone()
        if not row or start-row[0]>3600:
            return
        previous = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
        if not previous:
            return
        last = json.loads(previous[0])
        if not now < last["tick"] <= start+36000 or last.get("shared"):
            return
        try:
            state = json.loads(zlib.decompress(row[1]))
        except (zlib.error, ValueError):
            return
        if state.get("tick") != row[0] or state.get("pending"):
            return
        return state, last


def match_factory(wm, state, last):
    """The port and clock alone cannot identify a save. Match live unit numbers too."""
    if (not wm.complete or wm.surface != "nauvis" or wm.players or wm.me.get("remote_view")
            or state.get("goal") != "auto" or state.get("shared") or state.get("expedition")
            or state.get("factory_bus", {}).get("surface") != wm.surface
            or not set(state.get("research", ())) <= wm.done):
        return
    reg = Registry(state)
    seen = [e for e in reg.local(wm.surface) if e.get("unit") and wm.visible(e["pos"])]
    matched = [e for e in seen if reg.owns(wm.surface, wm.at(e["pos"],e["name"]))]
    if len(matched)<20 or len(matched)*4 < len(seen)*3 or len({e["name"] for e in matched}) < 3:
        return
    # A belt run can straddle the save tick. Recover only pieces actually
    # visible with the same unit, position, name and original self-owned job.
    found = 0
    for key, e in last.get("owned", {}).items():
        p = reg.projects.get(e["project"])
        if (not p or p.get("owner") != "self" or e["surface"] != wm.surface
                or not e.get("unit") or e["first"] <= state["tick"]
                or e["first"] > state["tick"]+5400):
            continue
        row = wm.at(e["pos"],e["name"])
        if (row and row.get("unit") == e["unit"] and not reg.owns(wm.surface,row)
                and last["projects"].get(p["id"],{}).get("confirmed",{}).get(key) == e["name"]):
            reg.installed(wm.surface,row,p["id"],wm.tick)
            found += 1
    return dict(matched=len(matched), restored=found, checkpoint=state["tick"])


async def resume_directory(cfg, client, status, slot, *, root=None):
    """Create a separate generation. Never modify the old timeline on a rollback."""
    server = cfg["server"]
    opts = {} if root is None else dict(root=Path(root))
    base = save_base(server,slot,**opts)
    tick = status["server_tick"]
    if server["host"] in ("127.0.0.1","localhost","::1") and (base/"latest.json").exists():
        old = latest(base)
        pair = checkpoint(old/"world.sqlite", status)
        if pair:
            live = World(cfg)
            await Perception(client,live).start()
            if live.status.get("map_tick") == status.get("map_tick"):
                info = match_factory(live,*pair)
                if info:
                    info.update(source=old.name,map_tick=status["map_tick"])
                    logging.info("已核对 %d 个同编号建筑，从存档前的检查点恢复",info["matched"])
                    # Use the tick at connection for directory selection, even
                    # if the game advanced while the verification was running.
                    state = pair[0]
                    state["tick"] = live.tick
                    return save_dir(server,tick,slot,recovery=(info,state),**opts)
    return save_dir(server,tick,slot,**opts)
