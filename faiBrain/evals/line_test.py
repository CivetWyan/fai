"""B1-6a scripted acceptance, for a disposable test server only.

Call exercise(runner, rcon, output) instead of Brain.next_step. The launcher
must use a new unshared save and check the client log after shutdown. Only
the test fixture and the independent final count use the server console.
"""
import asyncio
import json

from faiBrain.agent import actions, baseline, check_spec, progress, transfers


SETUP="""
local s=game.surfaces[1] local a=game.players[1] local f=a.force
for _,n in pairs({'steam-power','electronics','automation-science-pack','automation','logistics'}) do f.technologies[n].researched=true end
for _,e in pairs(s.find_entities_filtered{area={{-26,-26},{26,26}}}) do if e.valid and e.type~='character' then e.destroy() end end
local tiles={} for x=-26,26 do for y=-26,26 do table.insert(tiles,{name='grass-1',position={x,y}}) end end s.set_tiles(tiles)
a.teleport({0,0})
local function entity(n,x,y,dir) local e=s.create_entity{name=n,position={x,y},force=f,direction=dir or 0} assert(e,n) return e end
local gen=entity('electric-energy-interface',-12,-3) gen.electric_buffer_size=100000000 gen.power_production=10000000
for _,p in pairs({{-8,-6},{7,-6},{-7,9},{11,10}}) do entity('substation',p[1],p[2]) end
local function drill(ore,x,y,dir)
 for i=-1,1 do for j=-1,1 do s.create_entity{name=ore,position={x+i,y+j},amount=10000} end end
 entity('electric-mining-drill',x,y,dir) end
for x=-11.5,.5,3 do drill('iron-ore',x,-13.5,8) entity('electric-furnace',x,-10.5) entity('fast-inserter',x,-8.5) end
for x=-11.5,2.5 do entity('transport-belt',x,-7.5,x==2.5 and 8 or 4) end
drill('copper-ore',13.5,5.5,12) entity('electric-furnace',10.5,5.5)
entity('inserter',4.5,3.5) entity('steel-chest',4.5,4.5)
entity('inserter',3.5,14.5) entity('steel-chest',3.5,15.5)
entity('wooden-chest',-2.5,1.5)
entity('wooden-chest',-4.5,3.5)
entity('fast-inserter',-5.5,3.5,4)
entity('assembling-machine-1',-7.5,3.5).set_recipe('iron-gear-wheel')
entity('fast-inserter',-9.5,3.5,4)
entity('steel-chest',-10.5,3.5)
rcon.print('ready')
"""
KIT="""local a=game.players[1]
for n,c in pairs({['transport-belt']=150,['assembling-machine-1']=6,inserter=24,['small-electric-pole']=16,['iron-plate']=1650,coal=10}) do a.insert{name=n,count=c} end rcon.print('kit')"""


async def exercise(runner, rcon, output):
    wm = runner.wm
    refresh = runner.executor.perception.refresh
    results = []

    def save(file, data):
        (output / file).write_text(json.dumps(data, ensure_ascii=False, indent=1))

    async def call(tool, params, *, error=None, interrupt=False):
        attempts = 0
        owner = asyncio.current_task()

        async def once(*args, **kwargs):
            nonlocal attempts
            if asyncio.current_task() is owner:
                attempts += 1
                if attempts == 2:
                    raise ConnectionError()
            return await refresh(*args, **kwargs)

        if interrupt:
            runner.executor.perception.refresh = once
        try:
            result = await runner.call(tool, **params)
        finally:
            runner.executor.perception.refresh = refresh
        results.append([params, result, attempts])
        save("results.json", results)
        print(tool, result["status"], result.get("cause"), result.get("metric"), attempts, flush=True)
        assert not interrupt or attempts >= 3
        if error:
            assert result["status"] == "failed" and error in result["cause"], result
        else:
            assert result["status"] == "done", result
        return result

    assert rcon(SETUP) == "ready"
    await asyncio.sleep(3)
    await refresh()
    save("fixture.json", wm.view["entities"])
    for row in wm.view["entities"]:
        if not row.get("force") and row.get("unit") and row.get("type") != "character":
            wm.registry.installed(wm.surface, row, "fixture", wm.tick)

    gear, red = "iron-gear-wheel", "automation-science-pack"
    g = dict(item=gear, per_min=60, near=[3, -4], inputs=["iron-plate"])
    r = dict(item=red, per_min=5, near=[3, 7], inputs=["copper-plate", gear])
    await call("build_line", g, error="缺建材")
    assert rcon(KIT) == "kit"
    await asyncio.sleep(2)
    await call("build_line", dict(g, near=[-8, -6]), error="地形")
    a = await call("build_line", g, interrupt=True)
    b = await call("build_line", r)

    async def connect(source, dest, item, interrupt=False):
        inlet = next(e for e in dest["changed"]["inputs"] if e["item"] == item)
        assert inlet["source"] == "未接通，只能手投"
        result = await call("connect", {"from": source, "to": inlet["unit"]}, interrupt=interrupt)
        assert result["changed"]["arrived"] and result["changed"]["item"] == item

    await connect(wm.at([2.5, -7.5])["unit"], a, "iron-plate", True)
    await connect(wm.at([10.5, 5.5])["unit"], b, "copper-plate")
    await connect(a["site"], b, gear)

    async def act(**spec):
        return await call("actions", dict(steps=actions(wm, [spec])))

    await act(name="walk_to", x=0, y=0)
    for site in [a["site"], b["site"]]:
        report = await call("look", dict(what="site", target=site))
        assert all(isinstance(p["source"], list) and p["source"] for p in report["changed"]["inputs"])
    checks = [dict(kind="hands_off", name="assembling-machine-1", item=item, minutes=10, per_min=n)
              for item, n in [(gear, 48), (red, 4)]]
    check_spec(checks)

    def start(conditions):
        state = dict(checks=conditions)
        baseline(wm, state)
        facts = progress(wm, state, details=True)
        assert all("计时" in c.get("cause", "") for c in facts), facts
        return state, facts

    # A separate machine has a manually filled, unconnected chest.
    box = wm.at([-4.5, 3.5])["unit"]
    control = wm.at([-7.5, 3.5])["unit"]
    fill = await act(name="insert", entity=box, item="iron-plate", count=1600)
    assert fill["transfers"][0]["count"] == 1600
    before, _ = start(checks)
    before_tick = wm.view["t"]
    await asyncio.sleep(35)
    feed = await act(name="insert", entity=wm.at([-2.5, 1.5])["unit"], item="iron-plate", count=1)
    craft = await act(name="craft", item=gear, count=1)
    transfers(before, feed)
    transfers(before, craft)
    resets = progress(wm, before, details=True)
    save("resets.json", resets)
    # Begin fresh, simultaneous ten-minute windows after the last player action.
    state, initial = start(checks)
    prefilled, control_initial = start([dict(checks[0], unit=control)])
    save("start.json", dict(lines=initial, prefilled=control_initial))
    save("first_view.json", wm.view["entities"])
    first = wm.view["t"]
    await asyncio.sleep(580)
    await refresh()
    assert wm.view["t"] - before_tick >= 36000 and wm.view["t"] - first < 36000
    violations = progress(wm, before, details=True)
    await asyncio.sleep(26)
    await refresh()
    # A slow server must still supply 36,000 game ticks.
    remaining = first + 36000 - wm.view["t"]
    if remaining > 0:
        await asyncio.sleep(remaining / 60 + 5)
        await refresh()
    assert wm.fresh("view", "self") and wm.view["t"] >= first + 36000
    save("last_view.json", wm.view["entities"])
    positive = progress(wm, state, details=True)
    depleted = progress(wm, prefilled, details=True)[0]
    save("score.json", dict(lines=positive, prefilled=depleted, violations=violations))
    counts = json.loads(rcon("""
        local out={tick=game.tick, machines={}}
        for _,e in pairs(game.surfaces[1].find_entities_filtered{type='assembling-machine',force='player'}) do
          table.insert(out.machines,{unit=e.unit_number,recipe=e.get_recipe().name,count=e.products_finished})
        end rcon.print(helpers.table_to_json(out))"""))
    save("verify.json", counts)
    assert all(c["met"] and control not in c["evidence"]["units"] for c in positive)
    assert not depleted["met"] and depleted["actual"] >= 48 and depleted["evidence"]["decrease"]
    assert not any(c["met"] for c in violations)
    assert [c["evidence"]["last_reset"]["name"] for c in violations] == ["craft", "insert"]
    for fact in positive + [depleted]:
        for key, value in fact["evidence"]["end"]["counts"].items():
            server = next(m for m in counts["machines"] if m["unit"] == int(key))
            assert server["recipe"] == fact["item"] and server["count"] >= value

