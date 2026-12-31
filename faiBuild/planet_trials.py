"""Reproduce planner trials on faiDo's local test server, using a private force.

By default only print the case list. --run changes the test server speed
temporarily and builds on disposable lab surfaces, never on a player's map.
The catalog is deterministic. Game time, not wall time, drives every sample.
"""
import argparse
from collections import defaultdict
import contextlib
import io
import json
from pathlib import Path
import time

import ingame_test as game
from planet_checks import CASES, fingerprint, plan
from supply_test import Deliveries, stability


def groups():
    """One platform per run, distribute slow products across longer runs."""
    space = CASES["space-platform"]
    batches = [[] for _ in space]
    slow = [("aquilo", "fusion-reactor"), ("aquilo", "fusion-generator"), ("nauvis", "rocket-silo"),
            ("vulcanus", "big-mining-drill"), ("fulgora", "electromagnetic-plant"),
            ("aquilo", "cryogenic-plant"), ("vulcanus", "foundry"), ("fulgora", "lightning-collector")]
    ground = slow + [(pl, name) for pl, entries in CASES.items() if pl != "space-platform"
                     for name in entries if (pl, name) not in slow]
    for j, pair in enumerate(ground):
        batches[j % len(batches)].append(pair)
    early = {"space-science-pack", "electronic-circuit", "space-platform-foundation", "steel-plate", "copper-plate"}
    for batch, product in zip(batches, sorted(space, key=lambda k: k not in early)):
        batch.append(("space-platform", product))
    return batches


def _cmd(lua):
    result = game.rcon_admin.cmd("/sc " + lua, host="127.0.0.1", port=27110)
    if result and ("error" in result.lower() or "Cannot execute" in result):
        raise RuntimeError(result)
    return result


def _state():
    return json.loads(_cmd("rcon.print(helpers.table_to_json({game.tick,game.speed,#game.connected_players}))"))


class Lab:
    """Only touch surfaces this script created and recorded in the server's storage."""
    def __init__(self):
        self.surfaces = {}
        self.previous = game.SURFACE

    def __enter__(self):
        if game.LAB is not None or _state()[1:] != [1, 0]:
            raise RuntimeError("批测只在本地测试服无人且速度为 1 时启动。")
        _cmd("""assert(#game.connected_players==0 and game.speed==1)
local f=game.forces['faibuild-bench']
if not f then
  f=game.create_force('faibuild-bench')
  storage.faibuild_bench={force=f.index,surfaces={}}
end
assert(storage.faibuild_bench and storage.faibuild_bench.force==f.index and #f.players==0,'bench force conflict')""")
        game.LAB = self
        return self

    def __exit__(self, *_):
        game.LAB = None
        game.SURFACE = self.previous

    def surface(self, planet):
        if planet not in CASES:
            raise ValueError(planet)
        if planet in self.surfaces:
            return self.surfaces[planet]
        setup = """assert(#game.connected_players==0)
local f=game.forces['faibuild-bench']
local record=storage.faibuild_bench
assert(f and f.index==record.force and #f.players==0)
local key='%s'
local s=record.surfaces[key] and game.surfaces[record.surfaces[key]]
""" % planet
        if planet == "space-platform":
            setup += """if not s then
  local p=f.create_space_platform{name='faibuild-bench',planet='nauvis',starter_pack='space-platform-starter-pack'}
  p.apply_starter_pack()
  s=p.surface
end
assert(s.platform and s.platform.force==f and s.platform.name=='faibuild-bench')
"""
        else:
            props = dict(plan.SURF["defaults"])
            props.update(plan.SURF["planets"][planet])
            setup += """local name='faibuild-bench-'..key
if not s then
  assert(not game.surfaces[name],'bench surface conflict')
  s=game.create_surface(name,{width=6000,height=6000,default_enable_all_autoplace_controls=false})
  s.generate_with_lab_tiles=true
end
assert(s.name==name and not s.platform)
s.always_day=true
for k,v in pairs(%s) do s.set_property(k,v) end
""" % ("{" + ",".join("['%s']=%s" % pair for pair in props.items()) + "}")
        idx = int(_cmd(setup + "record.surfaces[key]=s.index rcon.print(s.index)"))
        if idx <= 1:
            raise RuntimeError("试验区地表编号无效")
        value = f"game.surfaces[{idx}]"
        self.surfaces[planet] = value
        return value

    def send(self, lua, surface):
        if "game.surfaces[1]" in lua and surface not in self.surfaces.values():
            raise RuntimeError("未选择独立试验区")
        # Scope the shared stand's Lua to the private force, storage and map.
        lua = lua.replace("game.surfaces[1]", surface)
        lua = lua.replace("game.forces.player", "game.forces['faibuild-bench']")
        lua = lua.replace("force='player'", "force='faibuild-bench'")
        lua = lua.replace("storage.bp", "storage.faibuild_bench.bp")
        return _cmd("assert(#game.connected_players==0,'bench in use') " + lua)

    def clear(self):
        """Remove only test fixtures on the recorded private surfaces."""
        _cmd("""assert(#game.connected_players==0 and game.speed==1)
local store=storage.faibuild_bench local f=game.forces['faibuild-bench']
assert(f and f.index==store.force and #f.players==0)
for key,id in pairs(store.surfaces) do
  local s=game.surfaces[id]
  if s and id>1 and (s.name=='faibuild-bench-'..key or
    (s.platform and s.platform.force==f and s.platform.name=='faibuild-bench')) then
    for _,e in pairs(s.find_entities_filtered{force=f}) do
      if e.valid and e.type~='character' and e.name~='space-platform-hub' then e.destroy() end
    end
  end
end
store.bp=nil""")

    def place(self, planet, item, rate, index, options):
        x, y = -1800 + 600 * (index % 7), -1800 + 600 * (index // 7)
        ctx = game.prepare(item, rate, x, y, opts=dict(planet=planet, build="place", **options))
        if ctx["pl"].get("source_only"):
            return ctx
        if index >= 49 or max(ctx["d"]["size"]) > 232:
            raise ValueError("方案超过独立测试格大小")
        with contextlib.redirect_stdout(io.StringIO()):
            game.build(ctx)
        ctx["surface"] = game.SURFACE
        return ctx

def _probe(ctx):
    read = game.read_fluid_output(ctx) if "fluid_output" in ctx else game.read_item_output(ctx)
    read = game.drain_byproducts(ctx) + read
    # Use products_finished for diagnostics, never as a substitute for receipts.
    return """local s=game.surfaces[1] local area={{%d,%d},{%d,%d}}
local produced={} local unpowered=0 local count=0
for _,e in pairs(s.find_entities_filtered{area=area,
 type={'assembling-machine','furnace','inserter','decider-combinator','arithmetic-combinator'}}) do
  if e.type=='assembling-machine' or e.type=='furnace' then
    local r=e.get_recipe() or (e.type=='furnace' and e.previous_recipe and e.previous_recipe.name)
    local k=r and r.name or e.name
    produced[k]=(produced[k] or 0)+e.products_finished
  end
  if e.status==defines.entity_status.no_power then unpowered=unpowered+1 end
end
%s
rcon.print(helpers.table_to_json({game.tick,count,produced,unpowered}))""" % (*ctx["area"], read)


def _seed(ctx, batches):
    for q in list(ctx.get("late_seed") or []):
        if batches.get(q["after"], 0) < 1:
            continue
        count = int(game.sc("""local n=0
for _,e in pairs(game.surfaces[1].find_entities_filtered{area={{%d,%d},{%d,%d}},type={'assembling-machine','furnace'}}) do
  if e.get_recipe() and e.get_recipe().name=='%s' then n=n+e.insert{name='%s',count=%d} end
end rcon.print(n)""" % (*ctx["area"], q["recipe"], q["item"], q["count"])))
        if count == 0:
            raise RuntimeError(f"{ctx['item']} 未能投入启动材料 {q['item']}")
        ctx["late_seed"].remove(q)


def result(ctx, samples, start, duration, deliveries):
    later = [v for v in samples if v[0] - start >= duration * 30]
    if len(later) < 2:
        raise ValueError("后半程采样不足")
    a, b = later[0], later[-1]
    seconds = (b[0] - start) / 60
    units = "fluid" if "fluid_output" in ctx else "items"
    assessment = stability([(m[0], m[1]) for m in later], ctx["per_min"], units)
    batches = {k: round((b[2].get(k, 0) - a[2].get(k, 0)) * 3600 / (b[0] - a[0]), 3)
               for k in sorted(set(b[2]) | set(a[2]))}
    expected = defaultdict(float)
    for st in ctx["pl"]["stages"]:
        expected[st["recipe"]] += st["crafts_per_s"] * 60 * (1 + plan.BASE_PROD.get(st["machine"], 0))
    return dict(planet=ctx["o"]["planet"], item=ctx["item"], target=ctx["per_min"],
                requested=ctx["pl"]["requested_per_min"], sha256=fingerprint(ctx["d"]),
                entities=len(ctx["d"]["place"]), belt=ctx["pl"]["belt"], elapsed=round(seconds, 1),
                received=round(b[1] - a[1], 3), unpowered=max(m[3] for m in later),
                stability=assessment, deliveries=deliveries.report(seconds), batches=batches,
                expected={k: round(v, 4) for k, v in expected.items()})


def run_lines(lines, duration, speed, trace=None):
    start, old_speed, people = _state()
    if people or old_speed != 1:
        raise RuntimeError("当前不宜开始批测")
    meters = [Deliveries(c, start) for c in lines]
    queries = [_probe(c) for c in lines]
    readings = [[] for _ in lines]
    receipts = [0.0] * len(lines)
    last = start - 1000
    try:
        game.sc(f"game.speed={speed}")
        while True:
            tick, current, people = _state()
            if people or current != speed:
                raise RuntimeError("有玩家加入或速度改变，结束批测。")
            done = tick >= start + duration * 60
            sample = done or tick - last >= 900
            for i, ctx in enumerate(lines):
                game.SURFACE = ctx["surface"]
                if not done:
                    meters[i].step(tick, game.sc)
                if sample:
                    now, read, batches, offline = json.loads(game.sc(queries[i]))
                    receipts[i] += read
                    measurement = (now, receipts[i], batches or {}, offline)
                    readings[i].append(measurement)
                    _seed(ctx, batches or {})
                    if trace:
                        print(json.dumps([ctx["o"]["planet"], ctx["item"], start, measurement]), file=trace)
                elif "fluid_output" in ctx:
                    # Prevent sampling frequency from becoming a bottleneck.
                    receipts[i] += float(game.sc("local count=0 " + game.read_fluid_output(ctx) + " rcon.print(count)"))
            if sample:
                last = tick
                if trace:
                    trace.flush()
            if done:
                break
            time.sleep(.2)
    finally:
        _cmd(f"if game.speed=={speed} then game.speed={old_speed} end")
    return [result(c, readings[i], start, duration, meters[i]) for i, c in enumerate(lines)]


def run_batch(lab, cases, duration, speed, trace=None):
    """Each case is (planet, item, rate, options). All must use the same research."""
    if sum(p == "space-platform" for p, *_ in cases) > 1:
        raise ValueError("每批只能有一座固定平台。")
    if any(o.get("researched") is not None for *_, o in cases) and len(cases) > 1:
        raise ValueError("限科技用例需要单独运行。")
    lab.clear()
    lines = []
    skipped = []
    for i, (world, item, rate, options) in enumerate(cases):
        try:
            ctx = lab.place(world, item, rate, i, options)
            if ctx["pl"].get("source_only"):
                p = ctx["pl"]
                source = p["input_sources"][p["target"]]
                print(f"上游直接获取 {world}/{item} · {source['label']}，不测产", flush=True)
                skipped.append(dict(planet=world, item=item, target=p["per_min"], source_only=True, source=source))
                continue
            lines.append(ctx)
            print(f"建成 {world}/{item}，目标 {ctx['per_min']}/分", flush=True)
        except Exception as exc:
            print(f"建造失败 {world}/{item} {exc}", flush=True)
            skipped.append(dict(planet=world, item=item, error=str(exc)))
    return (run_lines(lines, duration, speed, trace) if lines else []) + skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="明确启用本地测试服实测，默认只列清单")
    parser.add_argument("--batch", type=int, choices=range(1, len(groups()) + 1))
    parser.add_argument("--planet", choices=CASES)
    parser.add_argument("--item", help="筛选单个物品")
    parser.add_argument("--seconds", type=int, help="每批总游戏秒数，后半程统计")
    parser.add_argument("--speed", type=int, default=12, choices=range(1, 33))
    parser.add_argument("--jsonl", type=Path, help="将实测数据写入新文件，每项一行")
    parser.add_argument("--trace", type=Path, help="可选，保留各次采样")
    args = parser.parse_args()
    if args.seconds is not None and args.seconds < 60:
        parser.error("至少需 60 游戏秒以取得两次以上采样。")
    product = plan.ref.resolve(args.item) if args.item else None
    jobs = []
    for i, batch in enumerate(groups(), 1):
        if args.batch and args.batch != i:
            continue
        selected = [(p, k, CASES[p][k], {}) for p, k in batch
                    if (not args.planet or p == args.planet) and (not product or product == k)]
        if selected:
            duration = args.seconds or (3000 if i <= 3 else 2100 if i <= 8 else 1650)
            jobs.append((selected, duration))
            print(f"第 {i} 批，{duration} 游戏秒", " ".join(p + "/" + k for p, k, *_ in selected))
    if not jobs:
        parser.error("没有符合条件的用例。")
    if not args.run:
        return 0
    if not args.jsonl:
        parser.error("实测时需要指定新的 --jsonl 结果文件。")
    error = False
    with contextlib.ExitStack() as stack:
        output = stack.enter_context(args.jsonl.open("x", encoding="utf8"))
        trace = stack.enter_context(args.trace.open("x", encoding="utf8")) if args.trace else None
        lab = stack.enter_context(Lab())
        try:
            for batch, duration in jobs:
                rows = run_batch(lab, batch, duration, args.speed, trace)
                for row in rows:
                    print(json.dumps(row, ensure_ascii=False), file=output, flush=True)
                    if "error" in row:
                        error = True
                        continue
                    if row.get("source_only"):
                        continue
                    s = row["stability"]
                    print(f"{row['planet']}/{row['item']} 实收 {s['average']}/{row['target']}，{s['status']}")
                    error |= row["unpowered"] > 0 or s["status"] in ("low", "inventory_decreased")
        finally:
            if _state()[1:] == [1, 0]:
                lab.clear()
    return int(error)


if __name__ == "__main__":
    raise SystemExit(main())
