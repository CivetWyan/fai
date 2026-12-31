"""One unscored answer per archived observation. Never send a journal to the model."""
import argparse
import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from faiBrain.model import Model, compact, tokens
from faiBrain.state import UNKNOWN, view
from faiThink.config import settings
from faiThink.core.blackboard import World

TICKS = (7546449, 6762677, 4738343, 7519736, 7545530)
QUESTION = "现在最该做什么，为什么，怎样算成功"
RUN = Path("faiThink/run")


def snapshots(db):
    # Historical summaries lack live view frames. Only the last one has a
    # corresponding registry. Never backfill older situations with newer facts.
    saved = json.loads(db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()[0])
    history = db.execute("SELECT json_remove(data,'$.projects','$.researched') FROM journal "
                         "WHERE kind='snapshot' ORDER BY id")
    frames = {}
    previous, since = None, None
    samples = []
    bounds = {}
    for data, in history:
        s = json.loads(data)
        tick, surface, pos = s["tick"], s["surface"], s["pos"]
        box = bounds.setdefault(surface, [list(pos), list(pos)])
        box[0] = list(map(min, box[0], pos))
        box[1] = list(map(max, box[1], pos))
        current = s.get("current"), s.get("research_progress")
        if previous is None or previous[0] != current[0]:
            samples = []
        if previous != current:
            since = tick
        previous = current
        samples.append((tick, current[1]))
        while len(samples) > 1 and samples[1][0] <= tick - 36000:
            samples.pop(0)
        if tick not in TICKS:
            continue
        wm = World(settings())
        wm.frames = dict(
            self=dict(t=tick, surface=surface, pos=pos, health=s["hp"]),
            inv=dict(t=tick, main=dict(slots=[[i, k, v] for i, (k, v) in enumerate(s["inventory"].items(), 1)])),
            research=dict(t=tick, current=current[0], progress=current[1]))
        wm.research_since, wm.research_samples = since, samples
        wm.local["visited_bounds"] = [side.copy() for side in box]
        if tick == TICKS[0]:
            for key, row in saved["owned"].items():
                if row["last"] <= tick:
                    wm.registry.owned[key] = row
            local = saved["surfaces"][surface]
            wm.local.update(resources=local["resources"], nests={k: n for k, n in local["nests"].items()
                                                              if n["tick"] <= tick})
            wm.local["attacks"] = [a for a in local["attacks"] if a["tick"] <= tick]
        scene = view(wm)
        # No live view or per-chunk timestamps survived in these summaries.
        for key in ("buildings", "resources", "nearby_trees", "fuel_value"):
            scene.pop(key, None)
        scene["known_world"]["seen_chunks"] = UNKNOWN
        if tick != TICKS[0]:
            scene["known_world"]["resource_views"] = UNKNOWN
        defense = s.get("defense") or {}
        safety = scene["safety"]
        if a := defense.get("attack"):
            safety.update(last_attack=a["pos"], age_ticks=tick-a["tick"], hits=a["hits"], lost=a["lost"])
        else:
            safety["last_attack"] = "快照无受袭记录"
        if source := defense.get("source"):
            safety["enemy_group"] = dict(pos=source["pos"], count=source["count"])
        scene["mirror_lag_ticks"] = s["lag"]
        assert tokens(scene) <= 1800
        frames[tick] = scene
    return [frames[t] for t in TICKS]


async def ask(scenes, folder):
    model = Model(dict(settings()["llm"], enabled=True), {}, lambda *_: None)
    with (folder / "answers.md").open("x", encoding="utf-8") as out:
        print(f"# {QUESTION}\n", file=out)
        for scene in scenes:
            answer = await model.request([dict(role="user", content=compact(scene) + "\n" + QUESTION)])
            print(f"## t{scene['tick']}\n\n{answer}\n", file=out, flush=True)
    print(len(model.costs), "requests", round(sum(c[1] for c in model.costs), 6), "yuan")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ask", action="store_true", help="保存五次回答原文，不判分")
    args = parser.parse_args()
    folder = RUN / "evals/b14"
    folder.mkdir(parents=True, exist_ok=True)
    path = RUN / "checkpoints/ck-silo/world.sqlite"
    with closing(sqlite3.connect(f"file:{path}?immutable=1", uri=True)) as db:
        scenes = snapshots(db)
    (folder / "scenes.json").write_text(compact(scenes), encoding="utf-8")
    for scene in scenes:
        print(scene["tick"], tokens(scene), scene["research"], scene["anomalies"])
    if args.ask:
        asyncio.run(ask(scenes, folder))
