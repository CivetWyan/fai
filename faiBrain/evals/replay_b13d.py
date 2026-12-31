"""Read B1-3c journals without starting Factorio or sending logs to a model."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from faiBrain.agent import load_task, progress, transfers
from faiBrain.model import compact
from faiThink.config import settings
from faiThink.core.blackboard import World


def world(tick, rows, inventory):
    wm = World(settings())
    wm.frames = dict(inv=dict(t=tick, main=dict(slots=[[i, k, v] for i, (k, v) in enumerate(inventory.items(), 1)])),
                     self=dict(t=tick, surface="nauvis"), view=dict(t=tick, surface="nauvis", entities=rows))
    for row in rows:
        wm.registry.installed(wm.surface, row, "brain", tick)
    by_unit = {e["unit"]: e for e in rows}
    for entry in wm.registry.local(wm.surface):
        entry.update(by_unit[entry["unit"]])
    return wm


def replay(folder, *, fixed=False):
    meta = json.loads((folder / "score.json").read_text())
    assert meta["valid"] and meta["desyncs"] == meta["reconnects"] == 0
    path = Path(meta["mem"]) / "world.sqlite"
    with closing(sqlite3.connect(f"file:{path}?immutable=1", uri=True)) as db:
        saved = json.loads(db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()[0])
        events = db.execute("SELECT tick,kind,data FROM journal WHERE kind IN "
                            "('brain_result','brain_decision','stop') ORDER BY id").fetchall()
    task = saved["brain_task"]
    spec = load_task(Path(__file__).with_name("tasks") / f"T{meta['t']}.json") if fixed else task
    state = dict(checks=spec["checks"], initial=task["initial"], inputs=task.get("inputs", {}))
    observed = []
    step = 0
    for tick, kind, data in events:
        row = json.loads(data)
        if kind == "stop":
            terminal = row
        elif kind == "brain_decision":
            step = row.get("step", step)
            transfers(state, row["result"])
        elif "buildings" in row.get("changed", {}):
            scene = row["changed"]
            machines = [e for e in scene["buildings"] if e["registered"]]
            wm = world(tick, machines, scene["inventory"])
            progress(wm, state)
            for key, pair in state.get("links", {}).items():
                if "proof" in pair:
                    observed.append(dict(step=step+1, tick=tick, pair=key, proof=pair["proof"]))
    assert step == meta["steps"]
    wm = world(terminal["tick"], list(saved["owned"].values()), terminal["inventory"])
    progress(wm, state)
    # Old journals retain look frames, but not every intermediate tick. Restore only
    # recorded positive input deltas for the same still-aligned working pair.
    restored = {}
    for key, pair in state.get("links", {}).items():
        amount = task.get("delivered", {}).get(key, 0)
        if amount > 0 and pair["worked"] and "proof" not in pair:
            restored[key] = amount
            pair["proof"] = dict(recorded_input_increase=amount)
    facts = progress(wm, state, details=True)
    return dict(case=folder.name, task=spec["task"], checks=spec["checks"], steps=step,
                observed=observed, restored=restored, progress=facts, met=all(c["met"] for c in facts))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    folders = [f.parent for f in sorted(args.folder.glob("s*t*/score.json"))]
    assert len(folders) == 9
    for folder in folders:
        original = replay(folder)
        fixed = replay(folder, fixed=True)
        # Old proposals may express less than the task. Compare their facts as
        # recorded, then report the independent result under the new conditions.
        print(compact(dict(original=original, fixed=fixed)))
        assert original["met"], original
        if folder.name.endswith("t2"):
            assert not fixed["met"], fixed
        if folder.name == "s2t5":
            first = next(r for r in fixed["observed"] if r["pair"] == "114/115/iron-ore")
            assert first["step"] <= 25


if __name__ == "__main__":
    main()
