"""Local control for one save. This command never connects to the game or model."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from faiThink.config import ROOT
from faiThink.core.store import atomic_json, latest, save_base


def read_request(folder):
    file = folder/"player.request"
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        file.unlink()
    except FileNotFoundError:
        return
    except (ValueError, OSError):
        return
    if isinstance(data,dict) and data.get("command") in ("pause", "resume"):
        return data["command"]


def request(server, slot, command, root=ROOT/"run"):
    folder = latest(save_base(server,slot,root))
    uri = (folder/"world.sqlite").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        last = db.execute("SELECT kind,wall FROM journal ORDER BY id DESC LIMIT 1").fetchone()
        row = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
        if not row:
            raise FileNotFoundError(folder)
        mem = json.loads(row[0])
        item = db.execute("SELECT data FROM journal WHERE kind='intent' ORDER BY id DESC LIMIT 1").fetchone()
        step = json.loads(item[0]).get("step",{}) if item else {}
    result = dict(name=server["name"], folder=str(folder), tick=mem["tick"],
                  last_record=last[1] if last else None, last_event=last[0] if last else None,
                  goal=mem.get("goal"), paused=bool(mem.get("paused")), finished=mem.get("finished", []),
                  milestone=mem.get("milestone"), task=mem.get("active_job",{}).get("name"),
                  latest_action=step.get("reason"), deaths=len(mem.get("deaths",[])),
                  waiting=mem.get("waiting"),bus={k:mem.get("factory_bus",{}).get(k)
                            for k in ("assembled","count","current","installed")},
                  stall=mem.get("industrial",{}).get("alert"),
                  blocker=mem.get("blocker"), shortage=mem.get("shortage"), measured={
                      k:p["rates"] for k,p in mem.get("projects",{}).items() if p.get("rates")})
    if command == "stop":
        if not last or last[0] != "stop":
            (folder/"stop.request").touch()
            result["requested"] = command
    elif command in ("pause","resume"):
        atomic_json(folder/"player.request", {"command": command})
        result["requested"] = command
    elif command != "status":
        raise ValueError("未知本地控制命令")
    return result
