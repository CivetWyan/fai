"""Read the action journal without connecting to a daemon or writing to the save."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from faiThink.config import ROOT
from faiThink.core.continuity import Continuity


def summarize(db, start_tick=0, end_tick=None):
    row = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
    mem = json.loads(row[0]) if row else {}
    end_tick = mem.get("tick", 0) if end_tick is None else end_tick
    failures, actions = Counter(), Counter()
    continuity = Continuity()
    milestones, lag, lengths, used_advice = [], [], [], []
    interruptions = {}
    decisions = starts = tokens_in = tokens_out = busy = controls = deaths = total = 0
    verified = recovered = elapsed = 0
    started = None
    last = None
    for t, wall, kind, raw in db.execute(
            "SELECT tick,wall,kind,data FROM journal WHERE tick BETWEEN ? AND ? ORDER BY id",
            (start_tick, end_tick)):
        obj = json.loads(raw)
        continuity.add(t,kind,obj)
        if started is None:
            started = wall
        last = wall
        if kind == "start":
            starts += 1
        if kind == "stop":
            elapsed += max(0, wall-started)
            started = None
        if kind == "intent" and obj.get("step"):
            actions[obj["step"]["name"]] += 1
        if kind == "result":
            if obj.get("control"):
                controls += 1
                continue
            total += 1
            if obj.get("verified"):
                verified += 1
            else:
                failures[obj.get("failure") or "unknown"] += 1
            recovered += bool(obj.get("recovered"))
            secs = obj.get("receipt", {}).get("secs", 0)
            busy += secs
        if kind in ("start", "snapshot", "stop"):
            lag.append(obj["lag"])
        if kind == "event" and obj.get("event", {}).get("kind") == "died":
            deaths += 1
        if kind == "milestone":
            milestones.append([t, obj["milestone"]])
        if kind in ("industry_stalled", "industry_resumed") and "since" in obj:
            # Repeated warnings refer to the same gap. A pause, a lost
            # connection or the end of a log is not proof of recovery.
            since = obj["since"]
            gap = interruptions.setdefault(since, dict(since=since, jobs=[], status="last_seen"))
            gap["through_tick"] = t
            if obj.get("job") and obj["job"] not in gap["jobs"]:
                gap["jobs"].append(obj["job"])
            if kind == "industry_stalled":
                gap.setdefault("stage", obj.get("stage"))
                gap["reason"] = obj["reason"]
            else:
                gap["status"] = "resumed"
        if kind == "llm":
            decisions += 1
            if "prompt_chars" in obj:
                lengths.append(obj["prompt_chars"])
            used = obj.get("tokens") or (0,0)
            tokens_in += used[0]
            tokens_out += used[1]
        if kind == "advice_used":
            used_advice.append(dict(tick=t, **obj))
    if started is not None and last:
        elapsed += max(0, last-started)
    state = mem.get("industrial") or {}
    if state.get("alert") and end_tick == mem.get("tick") and state.get("since") in interruptions:
        interruptions[state["since"]].update(through_tick=end_tick, status="ongoing")
    for gap in interruptions.values():
        gap["observed_s"] = round(max(0, gap["through_tick"]-max(start_tick, gap["since"]))/60, 1)
    rates = {k: dict(product=p.get("product"), windows=p["windows"]) for k,p in mem.get("projects", {}).items()
             if p.get("windows") and all(start_tick <= x["start"] <= x["end"] <= end_tick for x in p["windows"])}
    return dict(from_tick=start_tick, through_tick=end_tick, starts=starts,
                measured_wall_s=round(elapsed, 2), actions=total, verified=verified,
                failure_fraction=round((total-verified)/total, 5) if total else None,
                failures=dict(failures), recovered=recovered, controls=controls, deaths=deaths,
                deaths_per_hour=round(3600*deaths/elapsed, 3) if elapsed else None,
                mean_action_s=round(busy/total, 3) if total else None,
                outside_action_fraction=round(max(0, 1-busy/elapsed), 4) if elapsed else None,
                mean_lag_ticks=round(sum(lag)/len(lag), 3) if lag else None, max_lag_ticks=max(lag, default=None),
                intents=dict(actions), milestones=milestones, windows=rates,
                industrial_gaps=list(interruptions.values()), continuity=continuity.result(),
                field_designs=(mem.get("factory_bus") or {}).get("fields",[]) if end_tick==mem.get("tick") else [],
                llm_calls=decisions, tokens_in=tokens_in, tokens_out=tokens_out,
                max_prompt_chars=max(lengths, default=0), advice_used=used_advice)


def report(folder, start_tick=0, end_tick=None):
    folder = Path(folder)
    if (folder / "latest.json").exists():
        child = (folder / json.loads((folder / "latest.json").read_text(encoding="utf-8"))["dir"]).resolve()
        if child.parent != folder.resolve():
            raise ValueError("存档指针异常")
        folder = child
    name = (folder / "world.sqlite").resolve().as_uri()
    with closing(sqlite3.connect(name+"?mode=ro", uri=True)) as db:
        return summarize(db, start_tick, end_tick)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=ROOT/"run/127.0.0.1_34222/ThinkAI/default")
    parser.add_argument("--from-tick", type=int, default=0)
    parser.add_argument("--through-tick", type=int)
    args = parser.parse_args()
    print(json.dumps(report(args.folder, args.from_tick, args.through_tick), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
