"""Check a design really produces: build it on the LOCAL TEST server (RCON, test server only - never the
user's server), power it, keep its input ports fed, run, count what every machine finished.
usage: python ingame_test.py <item> <per_min> [seconds]"""
import sys, os, json, time, math
sys.path.insert(0, os.path.join(os.environ.get("FAIDO") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "faiDo"), "client"))   # FAIDO = path of faiDo (default: the sibling directory)
import rcon_admin
import plan as P, layout as L
from supply_test import Deliveries, stability

LAB = None                       # optional isolated lab in the standalone planet trial process
SURFACE = "game.surfaces[1]"     # the surface every snippet works on (another planet: a test surface with its properties)


def sc(lua):
    if LAB is not None:
        return LAB.send(lua, SURFACE)
    r = rcon_admin.cmd("/sc " + lua.replace("game.surfaces[1]", SURFACE))
    if r and ("error" in r.lower() or "Cannot execute" in r): raise RuntimeError(r)
    return r

def options(opts=None):
    """test options: env vars (CLI / selftest.sh), overridden by opts (the web page)"""
    o = dict(tier=os.environ.get("TIER"), researched=os.environ.get("RESEARCHED"), layout=os.environ.get("LAYOUT", "rows"),
             orient=os.environ.get("ORIENT"), existing=bool(os.environ.get("EXISTING")), build=os.environ.get("BUILD"),
             supply=os.environ.get("SUPPLY"), reserve_pct=os.environ.get("RESERVE_PCT"), belt=None, planet=os.environ.get("PLANET", "nauvis"), area=os.environ.get("AREA"),
             extend=os.environ.get("EXTEND"))
    if LAB is not None:
        # Matrix cases are fully specified. A shell's saved single-case flags
        # (AREA, EXTEND, RESEARCHED...) must not change the test being measured.
        o = dict.fromkeys(o)
        o.update(planet="nauvis", layout="rows")
    if opts: o.update({k: v for k, v in opts.items() if v is not None})
    return o


def existing_bus(d, fr, flow):
    """a bus already there with every raw lane of the design but the last one (fluids: plain pipes), world tiles"""
    import bus
    H = max(d["size"])
    vertical = flow in ("north", "south")
    exist = {"lanes": []}
    # Only the mock bus is movable. Leave room for the missing input, shared
    # intermediates and output, even with many first-pass scrap products.
    lanes = {l["item"]: l for l in d["bus"]["lanes"]}
    start = min(-30, bus.EAST - bus.PITCH * (len(lanes) - 1))
    for k, l in enumerate([l for l in lanes.values() if l["source"] == "outside"][:-1]):
        x = start + bus.PITCH * k
        a_, c_ = fr.tile([x, -30]), fr.tile([x, H + 30])
        ln = {"item": l["item"], "flow": flow, ("x" if vertical else "y"): a_[0] if vertical else a_[1],
              "from": min(a_[1], c_[1]) if vertical else min(a_[0], c_[0]), "to": max(a_[1], c_[1]) if vertical else max(a_[0], c_[0])}
        ln["tiles"] = [[ln["x"], t] if vertical else [t, ln["y"]] for t in range(ln["from"], ln["to"] + 1)]
        if l["fluid"]: ln.update(fluid=True, pipes=ln["tiles"])
        exist["lanes"].append(ln)
    return exist


def prepare(item, per_min, ox=400, oy=400, base=None, opts=None):
    """the design to build (no game access). Returns the context build() / measure() use."""
    import fb
    item = P.ref.resolve(item)
    o = options(opts)
    opt = dict(base=base, tier=int(o["tier"]) if o["tier"] else None, researched=o["researched"] or None, layout=o["layout"],
               planet=o["planet"] or "nauvis")
    if o["supply"]: opt["supply"] = o["supply"]
    if o["reserve_pct"] is not None: opt["reserve_pct"] = o["reserve_pct"]
    if o["belt"]: opt["belt"] = o["belt"]
    for key in ("recipe_override", "machine_override"):
        if o.get(key): opt[key] = o[key]
    exist, fd, flow = None, None, None
    if opt["planet"] == "space-platform":
        fd = fb.design(item, per_min, origin=(0, 0), **opt)
        d = {"place": fd["place"], "blueprint": fd["blueprint"], "notes": fd["notes"], "materials": fd["materials"],
             "size": fd["size"], "ports": [], "tiles": fd.get("tiles", [])}
        return dict(item=item, per_min=fd["plan"]["per_min"], pl=fd["plan"], d=d, fd=fd, exist=None, world="space", flow=None,
                    opt=opt, o=o, ox=0, oy=0, base=base)
    if o.get("extend"):    # EXTEND=@file.json {"existing": {place, ports, taken}, "area": ...}: existing line + the new part
        import math, extend as XT
        with open(o["extend"].lstrip("@"), encoding="utf-8") as f:
            T_ = json.load(f)
        x0, y0 = T_["area"].get("origin", [0, 0])
        mvp = lambda q: [q[0] - x0 + ox, q[1] - y0 + oy]
        DN = {"north": 0, "east": 4, "south": 8, "west": 12}
        mvc = lambda c: dict(c, read_at=[[q[0] - x0 + ox, q[1] - y0 + oy] for q in c["read_at"]]) if c else c
        ex = {"place": [dict(e, x=e["x"] - x0 + ox, y=e["y"] - y0 + oy, direction=DN.get(e["direction"], e["direction"]),
                             **({"circuit": mvc(e["circuit"])} if e.get("circuit") else {}),
                             **({"copper_to": [mvp(t) for t in e["copper_to"]]} if e.get("copper_to") else {}))
                        for e in T_["existing"]["place"]], "taken": T_["existing"].get("taken"),
              "supply": T_["existing"].get("supply")}
        ar = dict(T_["area"], origin=[ox, oy], inputs=[dict(q, tile=mvp(q["tile"])) for q in T_["area"].get("inputs", [])],
                  outputs=[dict(q, item=item, tile=mvp(q["tile"])) for q in T_["area"].get("outputs", [])])
        xd = XT.design_extension(item, per_min, ex, ar, planet=o.get("planet") or "nauvis")
        print("extend:", xd["extend"], "failed:", xd["failed"], "wires to the old line:", xd.get("wire_to_existing"))
        storage_wires = xd.get("wire_to_existing") or []
        pl = xd["plan"]
        NM = {0: "north", 4: "east", 8: "south", 12: "west"}
        rep = {(e["x"], e["y"]) for e in xd["place"] if e.get("replaces")}     # old belts the new blueprint re-pastes
        place = [dict(e, direction=NM[e["direction"]]) for e in ex["place"] if (e["x"], e["y"]) not in rep] + \
                [dict(e, direction=NM.get(e["direction"], e["direction"])) for e in xd["place"]]
        tile = lambda c_: [math.floor(c_[0]), math.floor(c_[1])]
        ports = []
        for x in T_["existing"].get("ports", []):        # the old line's raw inputs keep being fed; its product backs up
            if x["kind"] != "input": continue
            bt = tile(x.get("belt") or x.get("pipe")); ff = tile(x["feed_from"])
            ports.append(dict(x, belt_tile=mvp(bt), feed_from=mvp(ff)))
        for x in xd["ports"]:
            if x["kind"] in ("input", "output"): ports.append(dict(x, belt_tile=list(x["belt_tile"])))
        d = {"place": place, "blueprint": xd["blueprint"], "notes": xd["notes"], "materials": xd["materials"],
             "size": [len(ar["rows"][0]) + 10, len(ar["rows"]) + 10], "ports": ports}
        added = [(e["x"], e["y"]) for e in xd["place"] if geo_is_machine(e["item"])]
        return dict(item=item, per_min=pl["per_min"], pl=pl, d=d, fd={"place": place}, exist=None, world="extend", flow=None, added=added,
                    opt=opt, o=o, ox=ox, oy=oy, base=base, wire_existing=storage_wires)
    if o.get("area"):      # AREA=@file.json: the ground decides; the area is moved to the test spot (ox, oy)
        import math
        ar = o["area"]
        if isinstance(ar, str): ar = json.load(open(ar.lstrip("@"), encoding="utf-8"))
        x0, y0 = ar.get("origin", [0, 0])
        mv = lambda t: [t[0] - x0 + ox, t[1] - y0 + oy]
        ar = dict(ar, origin=[ox, oy], inputs=[dict(q, tile=mv(q["tile"])) for q in ar.get("inputs", [])],
                  outputs=[dict(q, tile=mv(q["tile"])) for q in ar.get("outputs", [])])
        fd = fb.design(item, per_min, area=ar, **opt)
        if not fd.get("place"): raise RuntimeError("does not fit: %s" % fd["notes"])
        print("area:", {k: v for k, v in fd["area"].items() if k != "tried"}, "clear:", len(fd.get("clear", [])))
        pl = fd["plan"]
        tile = lambda c_: [math.floor(c_[0]), math.floor(c_[1])]
        d = {"place": fd["place"], "blueprint": fd["blueprint"], "notes": fd["notes"], "materials": fd["materials"],
             "size": [len(ar["rows"][0]) + 10, len(ar["rows"]) + 10],
             "ports": [dict(x, belt_tile=tile(x.get("belt") or x.get("pipe")), **({"feed_from": tile(x["feed_from"])} if "feed_from" in x else {}))
                       for x in fd["ports"]]}
        return dict(item=item, per_min=pl["per_min"], pl=pl, d=d, fd=fd, exist=None, world="area", flow=None, opt=opt, o=o,
                    ox=ox, oy=oy, base=base, terrain=ar)
    world = o["orient"] or ("south-east" if o["existing"] else None)
    if not world or o["existing"]:
        pl, d = fb.make(item, per_min, **opt)
    if world:   # orient=flow-side: the bus flows that way, machines on that side; existing: hook onto a pre-built bus
        import orient as O, math
        flow, side = world.split("-")
        fr = O.Frame(flow, side, (ox, oy))
        if o["existing"] and d.get("place"):
            if not d.get("bus"): raise RuntimeError("'existing bus' needs the bus layout")
            exist = existing_bus(d, fr, flow)
            print("existing bus:", [l["item"] for l in exist["lanes"]], flow, "machines", side)
        fd = fb.design(item, per_min, origin=(ox, oy), bus=exist, flow=flow, side=side, **opt)
        pl = fd["plan"]
        H = max(fd["size"])
        tile = lambda c: [math.floor(c[0]), math.floor(c[1])]
        d = {"place": fd["place"], "blueprint": fd["blueprint"], "notes": fd["notes"], "materials": fd["materials"], "size": [H + 30, H + 30],
             "ports": [dict(x, belt_tile=tile(x.get("belt") or x.get("pipe")), **({"feed_from": tile(x["feed_from"])} if "feed_from" in x else {}))
                       for x in fd["ports"]]}
    return dict(item=item, per_min=pl["per_min"], pl=pl, d=d, fd=fd, exist=exist, world=world, flow=flow, opt=opt, o=o,
                ox=ox, oy=oy, base=base)


def use_surface(planet):
    """nauvis: the test map. Another planet: test surface 'fb-<planet>' with that planet's surface properties
    (pressure, gravity, magnetic field ...: what decides which recipes / machines work), lab tiles, no enemies,
    no freezing / spoiling rules of the real planet. Test server only."""
    global SURFACE
    if LAB is not None:
        SURFACE = LAB.surface(planet)
        return
    if not planet or planet == "nauvis":
        SURFACE = "game.surfaces[1]"; return
    if planet not in P.PLANET_BASE:
        raise ValueError(f"不支持的测试星球 {planet}")
    if planet == "space-platform":     # a real platform (parked in Nauvis orbit), test server only
        r = rcon_admin.cmd("/sc local f=game.forces.player local p for _,q in pairs(f.platforms) do if q.name=='fb-space' then p=q end end "
                           "if not p then p=f.create_space_platform{name='fb-space',planet='nauvis',starter_pack='space-platform-starter-pack'} "
                           "p.apply_starter_pack() end rcon.print(p.surface.name)")
        SURFACE = "game.surfaces['%s']" % r.strip(); return
    props = dict(P.SURF["defaults"]); props.update(P.SURF["planets"].get(planet, {}))
    name = "fb-" + planet
    rcon_admin.cmd("/sc local s=game.surfaces['%s'] if not s then s=game.create_surface('%s',{width=4000,height=4000,no_enemies_mode=true}) end "
                   "s.always_day=true for k,v in pairs({%s}) do pcall(function() s.set_property(k,v) end) end rcon.print(s.index)"
                   % (name, name, ",".join("['%s']=%s" % kv for kv in props.items())))
    SURFACE = "game.surfaces['%s']" % name


def _apply_meter(place):
    import meter
    parts = {e["meter"]: [e["x"], e["y"], e.get("arithmetic")] for e in place if e.get("meter")}
    if not parts:
        return
    data = json.dumps([parts, meter.WIRES, meter.CREDIT])
    sc("""local s=game.surfaces[1] local data=helpers.json_to_table([==[%s]==]) local by={}
for k,r in pairs(data[1]) do
  local e=s.find_entities_filtered{position={r[1],r[2]},type={'arithmetic-combinator','inserter'}}[1]
  by[k]=e local b=e.get_or_create_control_behavior()
  if k=='arm' then
    b.circuit_enable_disable=true b.circuit_read_hand_contents=true b.circuit_hand_read_mode=defines.control_behavior.inserter.hand_read_mode.pulse
    b.circuit_condition={first_signal=data[3],comparator='>',constant=0}
  else b.parameters=r[3] end
end
for _,w in pairs(data[2]) do
  local a=by[w[1]].get_wire_connector(w[2],true)
  assert(a.connect_to(by[w[3]].get_wire_connector(w[4],true)))
end""" % data)


def apply_circuits(place):
    """filters and circuit conditions of the place list, as the blueprint would set them (the AI uses the blueprint
    for these: faiDo has no manual filter / wire action)"""
    rows = []
    for e in place:
        if e.get("output_priority"):
            sc("local s=game.surfaces[1] local q=s.find_entity('%s',{%s,%s}) "
               "q.splitter_output_priority='%s'" % (e["item"], e["x"], e["y"], e["output_priority"]))
        if not (e.get("filters") or e.get("circuit")): continue
        c = e.get("circuit") or {}
        cond = ("{'%s','%s',%d,{%s},'%s','%s'}" % (c["enable_if"][0], {">=": "≥", "<=": "≤"}.get(c["enable_if"][1], c["enable_if"][1]),
                                                c["enable_if"][2], ",".join("{%s,%s}" % tuple(q) for q in c["read_at"]),
                                                c.get("mode", "hold"), c.get("wire", "red"))) if c else "nil"
        params = "nil"
        if e["item"] == "decider-combinator":
            params = "helpers.json_to_table([[" + json.dumps(L.decider_conditions(c), ensure_ascii=False) + "]])"
        rows.append("{%s,%s,{%s},%s,%s}" % (e["x"], e["y"], ",".join("'%s'" % f for f in e.get("filters") or []), cond, params))
    for k in range(0, len(rows), 25):
        sc("local s=game.surfaces[1] for _,r in pairs({" + ",".join(rows[k:k + 25]) + "}) do "
           "local e=s.find_entities_filtered{position={r[1],r[2]},type={'inserter','decider-combinator','transport-belt','assembling-machine','pump'}}[1] "
           "if not e then error('no circuit entity at '..r[1]..','..r[2]) end "
           "if #r[3]>0 then e.use_filters=true e.inserter_filter_mode='whitelist' for i,f in pairs(r[3]) do e.set_filter(i,f) end end "
           "local c=r[4] if c then local prev=e local wid=defines.wire_connector_id['circuit_'..c[6]] "
           "  for _,q in pairs(c[4]) do "
           "  local rd=s.find_entities_filtered{position=q,type={'transport-belt','assembling-machine','furnace','container','decider-combinator','electric-pole','storage-tank'}}[1] "
           "  if not rd then error('nothing to read at '..q[1]..','..q[2]) end "
           "  local rc=rd.get_or_create_control_behavior() "
           "  if rd.type=='transport-belt' then rc.read_contents=true "
           "    rc.read_contents_mode=defines.control_behavior.transport_belt.content_read_mode[c[5]=='entire_belt_hold' and 'entire_belt_hold' or (c[5]=='pulse' and 'pulse' or 'hold')] "
           "  elseif rd.type=='assembling-machine' or rd.type=='furnace' then rc.circuit_read_contents=true end "
           "  local out=rd.type=='decider-combinator' and defines.wire_connector_id['combinator_output_'..c[6]] or wid "
           "  prev.get_wire_connector(wid,true).connect_to(rd.get_wire_connector(out,true)) prev=rd end "
           "  local ic=e.get_or_create_control_behavior() if r[5] then ic.parameters=r[5] else ic.circuit_enable_disable=true "
           "  ic.circuit_condition={first_signal={type=c[1]:sub(1,7)=='signal-' and 'virtual' or (prototypes.fluid[c[1]] and 'fluid' or 'item'),name=c[1]},comparator=c[2],constant=c[3]} end end end")


def apply_pole_links(entities):
    """Rejoin disconnected rows using only planned copper links on this line."""
    links = [[e["x"], e["y"], x, y] for e in entities for x, y in e.get("copper_to", [])]
    for start in range(0, len(links), 60):
        sc("""local s=game.surfaces[1] local id=defines.wire_connector_id.pole_copper
        local function pole(x,y)
          return assert(s.find_entities_filtered{position={x,y},type='electric-pole',force='player'}[1],
                        'missing planned pole')
        end
        for _,p in pairs(helpers.json_to_table([==[%s]==])) do
          local left,right=pole(p[1],p[2]),pole(p[3],p[4])
          if left.electric_network_id~=right.electric_network_id then
            left.get_wire_connector(id,true).connect_to(right.get_wire_connector(id,true))
          end
        end""" % json.dumps(links[start:start+60]))


def _apply_research(pl):
    """Use finite unlocks once. Repeated research_all_technologies adds a productivity level per build."""
    names = pl.get("researched")
    setup = "local f=game.forces.player f.reset() "
    if names is not None:
        import tech
        names = sorted(tech.closure(names))
        setup += ("for _,n in pairs({" + ",".join("'%s'" % t for t in names) + "}) do "
                  "if f.technologies[n] then f.technologies[n].researched=true end end ")
    else:
        setup += ("for _,t in pairs(f.technologies) do "
                  "if t.prototype.max_level==t.prototype.level then t.researched=true end end ")
    sc(setup + "storage.bp=''")


def build(c):
    """build the design on the test server: clear the ground, set research, place, power, feed / sink stations.
    Leaves the game running at normal speed."""
    import fb, math, integrity
    if c["world"] != "extend":
        report = integrity.check(c.get("fd") or c["d"], c["pl"])
        if not report["ok"]:
            raise ValueError("建造前检查未通过。" + "、".join(q["message"] for q in report["issues"] if q["level"] == "error"))
    use_surface(c["o"].get("planet"))
    if c["world"] == "space": return build_space(c)
    pl, d, exist, world, flow, ox, oy = c["pl"], c["d"], c["exist"], c["world"], c["flow"], c["ox"], c["oy"]
    item, per_min, opt = c["item"], c["per_min"], c["opt"]
    print("stages:", [(s["recipe"], s["machine"], s["machines"]) for s in pl["stages"]], "notes:", pl["notes"] + d["notes"])
    print("entities:", len(d["place"]), d["materials"])
    if not d["blueprint"]: raise RuntimeError("nothing to build: %s" % d["notes"])
    _apply_research(pl)
    s = d["blueprint"]
    for k in range(0, len(s), 3000):
        sc(f"storage.bp=storage.bp..'{s[k:k + 3000]}'")
    w, h = d["size"]
    R = max(w, h, 60) + 60     # the same big square every time: nothing from an earlier test is left in it
    ax0, ay0, ax1, ay1 = ox - R, oy - R, ox + R, oy + R
    c["area"] = (ax0, ay0, ax1, ay1)
    sc(f"""local s=game.surfaces[1]; local a={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}
s.request_to_generate_chunks({{{ox},{oy}}}, 8); s.force_generate_chunk_requests()
for _,e in pairs(s.find_entities_filtered{{area=a}}) do if e.valid and e.type~='character' then e.destroy() end end
local t={{}} for x={ax0},{ax1} do for y={ay0},{ay1} do t[#t+1]={{name='lab-dark-1',position={{x,y}}}} end end
s.set_tiles(t)""")
    if c.get("terrain"):        # the area's ground for real: water on '~', walls on everything else unbuildable
        ar = c["terrain"]; x0, y0 = ar["origin"]
        bad = [(x0 + i, y0 + j, ch) for j, row in enumerate(ar["rows"]) for i, ch in enumerate(row) if ch not in ".CI"]
        if bad:
            sc("local s=game.surfaces[1] local t={} for _,r in pairs({" + ",".join("{%d,%d,%d}" % (x, y, 1 if ch == "~" else 0) for x, y, ch in bad) + "}) do "
               "if r[3]==1 then t[#t+1]={name='water',position={r[1],r[2]}} end end s.set_tiles(t) "
               "for _,r in pairs({" + ",".join("{%d,%d,%d}" % (x, y, 1 if ch == "~" else 0) for x, y, ch in bad) + "}) do "
               "if r[3]==0 then s.create_entity{name='stone-wall',position={r[1]+0.5,r[2]+0.5},force='neutral'} end end")
    manual = c["o"]["build"] == "place" or bool(world)
    if exist:
        for l in exist["lanes"]:
            nm = "pipe" if l.get("fluid") else "transport-belt"
            for k in range(0, len(l["tiles"]), 60):
                sc("local s=game.surfaces[1] for _,t in pairs({" + ",".join("{%s,%s}" % tuple(t) for t in l["tiles"][k:k + 60]) + "}) do "
                   f"s.create_entity{{name='{nm}',position={{t[1]+0.5,t[2]+0.5}},direction=defines.direction.{flow},force='player'}} end")
    if manual:     # Build from the checked place list, including the planned pole connections.
        if world:
            fd = c["fd"]
        else:
            # Use exactly the checked layout, including its chosen routing order.
            import copy, orient
            fd = copy.deepcopy(d)
            orient.apply(orient.Frame("south", "east", (ox, oy)), fd)
            fb._finish(fd, pl)
        for k in range(0, len(fd["place"]), 40):
            rows = ",".join("{'%s',%s,%s,'%s',%s,%s,%s,%s,%s}" % (e["item"], e["x"], e["y"], e["direction"], ("'%s'" % e["recipe"]) if e.get("recipe") else "nil",
                                                          ("'%s'" % e["type"]) if e.get("type") else "nil", "true" if e.get("replaces") else "false",
                                                          e.get("bar", "nil"), e.get("override_stack_size", "nil"))
                            for e in fd["place"][k:k + 40])
            sc("local s=game.surfaces[1] for _,r in pairs({" + rows + "}) do "
               "if r[7] then local hw=(r[1]:find('splitter') and 1 or 0.4) for _,o in pairs(s.find_entities_filtered{area={{r[2]-hw,r[3]-0.4},{r[2]+hw,r[3]+0.4}},type='transport-belt'}) do o.destroy() end end "
               "local e=s.create_entity{name=r[1],position={r[2],r[3]},direction=defines.direction[r[4]],force='player',type=r[6],raise_built=true} "
               "if not e then error('could not place '..r[1]..' at '..r[2]..','..r[3]) end if r[5] then e.set_recipe(r[5]) e.direction=defines.direction[r[4]] end "
               "if r[8] then e.get_inventory(defines.inventory.chest).set_bar(r[8]+1) end "
               "if r[9] then e.inserter_stack_size_override=r[9] end end")
        apply_pole_links(fd["place"])
        apply_circuits(fd["place"])
        _apply_meter(fd["place"])
        pr = [e for e in fd["place"] if e.get("output_priority")]
        if pr:
            sc("local s=game.surfaces[1] for _,r in pairs({" + ",".join("{%s,%s,'%s'}" % (e["x"], e["y"], e["output_priority"]) for e in pr) + "}) do "
               "local e=s.find_entities_filtered{position={r[1],r[2]},type='splitter'}[1] if e then e.splitter_output_priority=r[3] end end")
    r = sc(f"""local s=game.surfaces[1]; local n=0
if not {str(manual).lower()} then local inv=game.create_inventory(1); inv[1].import_stack(storage.bp)
local g=inv[1].build_blueprint{{surface=s, force='player', position={{{ox},{oy}}}, build_mode=defines.build_mode.forced}}
for _,e in pairs(g) do if e.valid then e.silent_revive() n=n+1 end end inv.destroy() end
local m=s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, type={{'assembling-machine','furnace'}}}}
local mx,my=1e9,1e9 for _,e in pairs(m) do if e.position.x<mx then mx=e.position.x end if e.position.y<my then my=e.position.y end end
rcon.print(n..' '..mx..' '..my)""")
    n, mx, my = r.split()
    for q in d.get("seed") or (c.get("fd") or {}).get("seed") or []:     # by hand: what the design says starts the line
        if q.get("after"):          # later, like a player: once that recipe has finished its first craft (measure)
            c.setdefault("late_seed", []).append(q); continue
        sc("local s=game.surfaces[1] for _,e in pairs(s.find_entities_filtered{area={{%d,%d},{%d,%d}},type={'assembling-machine','furnace'}}) do "
           "if e.get_recipe() and e.get_recipe().name=='%s' then e.insert{name='%s',count=%d} end end" % (ax0, ay0, ax1, ay1, q["recipe"], q["item"], q["count"]))
    import layout as LY
    for st in pl["stages"]:                     # a catalyst recipe starts with one craft of it in each machine (by hand)
        cat = LY.catalyst(st)
        if cat:
            sc("local s=game.surfaces[1] for _,e in pairs(s.find_entities_filtered{area={{%d,%d},{%d,%d}},type={'assembling-machine','furnace'}}) do "
               "if e.get_recipe() and e.get_recipe().name=='%s' then e.insert{name='%s',count=%d} end end"
               % (ax0, ay0, ax1, ay1, st["recipe"], cat[0], cat[1]))
    if manual: n = str(len(fd["place"]))
    mach = [e for e in d["place"] if geo_is_machine(e["item"])]
    dx, dy = float(mx) - min(e["x"] for e in mach), float(my) - min(e["y"] for e in mach)
    print("built", n, "entities, offset", dx, dy)
    att = [e for e in d["place"] if e["item"] in ("lightning-collector", "lightning-rod")]
    if att:   # the fb-<planet> test surface is no real planet: the game refuses attractors there (the real Fulgora
              # takes them) - stand them in directly, at the design's positions
        sc("local s=game.surfaces[1] for _,r in pairs({" + ",".join("{'%s',%s,%s}" % (e["item"], e["x"] + dx, e["y"] + dy) for e in att) + "}) do "
           "if s.count_entities_filtered{position={r[2],r[3]},name=r[1]}==0 then "
           "if not s.create_entity{name=r[1],position={r[2],r[3]},force='player'} then error('no room for '..r[1]) end end end")
    limits = pl.get("supply_limits", {})
    c["metered"] = {}
    def record_station(name,fluid,points,branch):
        group=c["metered"].setdefault(name,{"fluid":fluid,"positions":[],"stations":[]})
        group["positions"].extend(points)
        group["stations"].append(dict(positions=points,share=branch.get("feed_share"),consumer=branch.get("consumer")))
    def fluid_port(name, x, y, output=False,branch=None):
        if output and name == item:
            sc(f"local e=game.surfaces[1].create_entity{{name='pipe',position={{{x},{y}}},force='player'}} assert(e)")
            c.setdefault("fluid_output", []).append(("pipe", x, y))
        elif name in limits and not output:
            sc(f"local e=game.surfaces[1].create_entity{{name='pipe',position={{{x},{y}}},force='player'}} "
                     "assert(e)")
            record_station(name,True,[[x,y]],branch or {})
        else:
            mode, fill = ("at-most", 0.3) if output else ("at-least", 1)
            sc(f"local e=game.surfaces[1].create_entity{{name='infinity-pipe',position={{{x},{y}}},force='player'}} "
               f"e.set_infinity_pipe_filter{{name='{name}',percentage={fill},mode='{mode}'}}")
    for q in d["ports"]:
        if q.get("fluid"):
            fluid_port(q["item"], q["feed_from"][0] + 0.5 + dx, q["feed_from"][1] + 0.5 + dy, q["kind"] == "output",q)
    # inputs / outputs: infinity chests + fast inserters, nothing scripted (no event handler: clients can join the test server)
    T = lambda c_: [math.floor(c_[0] + 0.5 + dx), math.floor(c_[1] + 0.5 + dy)]
    VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0), "north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
    feeds = [{"item": x["item"], "b": T(x["belt_tile"]), "f": T(x["feed_from"]), "branch":x}
             for x in d["ports"] if x["kind"] in ("input", "connect") and not x.get("fluid")]
    if exist:       # the upstream end of each pre-built lane (fluids: an infinity pipe just before it)
        up = {"south": 0, "east": 0, "north": -1, "west": -1}[flow]
        fv = VEC[flow]
        for l in exist["lanes"]:
            t = l["tiles"][up]
            if l.get("fluid"):
                fluid_port(l["item"], t[0] - fv[0] + 0.5, t[1] - fv[1] + 0.5)
            else:
                feeds.append({"item": l["item"], "b": list(t), "f": [t[0] - fv[0], t[1] - fv[1]]})
    sinks, blocked = [], []
    for x in d["ports"]:
        if x["kind"] != "output" or x.get("fluid"): continue
        e = T(x["belt_tile"]); v = VEC[x["flow"]]
        dest = blocked if LAB is None and x["item"] in (os.environ.get("BLOCK_OUT") or "").split(",") else sinks
        dest.append({"item": x["item"], "b": [e[0] - v[0], e[1] - v[1]], "f": e})     # "f" = the belt end, "b" = the tile before it
    res = set()    # the belt tiles of every station: no pole / chest / arm of another station may take them
    for f in feeds:
        v = (f["b"][0] - f["f"][0], f["b"][1] - f["f"][1])
        res |= {(f["f"][0] - k * v[0], f["f"][1] - k * v[1]) for k in range(3)}
    # Leave the end of each product belt free for collection.
    st = _STATION.replace("local RES={}", "local RES={" + ",".join("['%d,%d']=true" % t for t in sorted(res)) + "}")
    poles = [e for e in d["place"] if e["item"] == "small-electric-pole"]
    if poles:
        # Prefer an outside pole. Never create entities on top of the design.
        x, y = min((e["x"] + dx, e["y"] + dy) for e in poles)
        sc(st + ("local q=s.find_entity('small-electric-pole',{%s,%s}) "
                 "assert(q and supply_power(q),'no room to connect line power')" % (x, y)))
    for f in feeds:
        name = f["item"]
        result = sc(st + "limited=%s station('%s',%d,%d,%d,%d,true) rcon.print(helpers.table_to_json(chests))"
                    % ("true" if name in limits else "false", name, *f["b"], *f["f"]))
        if name in limits:
            ids = json.loads(result)
            if not ids:
                raise RuntimeError(f"{name} 缺少限量补料箱")
            record_station(name,False,ids,f.get("branch",{}))
    missing = (set(limits) & set(pl["base_inputs"])) - set(c["metered"])
    if missing:
        raise RuntimeError(f"无法对以下入口限流 {sorted(missing)}")
    c["blocked"] = blocked
    c["sink_chests"] = {}
    for f in sinks:
        c["sink_chests"].setdefault(f["item"], []).extend(_add_sink(f, st))
    sc("game.speed=1 game.forces.player.chart(game.surfaces[1],{{%d,%d},{%d,%d}})" % (ax0, ay0, ax1, ay1))
    for w_ in c.get("wire_existing") or []:     # extension: its poles onto the old line's network (the design says which)
        sc("local s=game.surfaces[1] local a=s.find_entities_filtered{position={%s,%s},type='electric-pole'}[1] "
           "local b=s.find_entities_filtered{position={%s,%s},type='electric-pole'}[1] "
           "if a and b then a.get_wire_connector(defines.wire_connector_id.pole_copper,true).connect_to(b.get_wire_connector(defines.wire_connector_id.pole_copper,true)) end"
           % (w_["new_pole"][0], w_["new_pole"][1], w_["existing_pole"][0], w_["existing_pole"][1]))
    print("ports fed:", [(f["item"]) for f in feeds])
    c.update(dx=dx, dy=dy, built=int(n) if n.isdigit() else n, feeds=[f["item"] for f in feeds], sinks=[f["item"] for f in sinks])
    return c


def build_space(c):
    """platform test: empty the platform but the hub, lay the design's foundation, place every entity from 'place'
    with its filters / circuit settings (as the blueprint would), power from the design's own solar panels.
    Collectors are replaced by infinity chests holding their chunk (asteroid supply in orbit varies too much to test)."""
    pl, d = c["pl"], c["d"]
    print("stages:", [(s["recipe"], s["machine"], s["machines"]) for s in pl["stages"]], "notes:", pl["notes"] + d["notes"])
    print("entities:", len(d["place"]), d["materials"])
    if not d["place"]: raise RuntimeError("nothing to build: %s" % d["notes"])
    c["metered"] = {}
    limits = pl.get("supply_limits", {})
    for e in d["place"]:
        if e["item"] == "asteroid-collector":
            name = e["chunk_filter"][0]
            if name in limits:
                port = c["metered"].setdefault(name, {"fluid": False, "positions": []})
                port["positions"].append([e["x"] - 1, e["y"]])
    missing = (set(limits) & set(pl["base_inputs"])) - set(c["metered"])
    if missing:
        raise ValueError(f"平台缺少限量采集点 {sorted(missing)}")
    limited = "{" + ",".join("['%s']=true" % name for name in c["metered"]) + "}"
    _apply_research(pl)
    xs = [t["position"]["x"] for t in d["tiles"]]; ys = [t["position"]["y"] for t in d["tiles"]]
    R = max(max(map(abs, xs)), max(map(abs, ys))) + 30
    c["area"] = (-R, -R, R, R)
    sc(f"""local s=game.surfaces[1]
for _,e in pairs(s.find_entities_filtered{{area={{{{-{R},-{R}}},{{{R},{R}}}}}}}) do if e.valid and e.type~='character' and e.name~='space-platform-hub' then e.destroy() end end
local t={{}} for x=-{R},{R} do for y=-{R},{R} do if x<-4 or x>3 or y<-4 or y>3 then t[#t+1]={{name='empty-space',position={{x,y}}}} end end end s.set_tiles(t)""")
    for k in range(0, len(d["tiles"]), 400):
        sc("local t={} for _,p in pairs({" + ",".join("{%d,%d}" % (q["position"]["x"], q["position"]["y"]) for q in d["tiles"][k:k + 400]) + "}) do "
           "t[#t+1]={name='space-platform-foundation',position=p} end game.surfaces[1].set_tiles(t)")
    order = sorted(d["place"], key=lambda e: bool(e.get("circuit")))     # the belts an arm reads must stand first
    for k in range(0, len(order), 30):
        rows = []
        for e in order[k:k + 30]:
            ci = e.get("circuit") or {}
            rows.append("{'%s',%s,%s,'%s',%s,%s,%s,%s}" % (
                e["item"], e["x"], e["y"], e["direction"], ("'%s'" % e["recipe"]) if e.get("recipe") else "nil",
                "{" + ",".join("'%s'" % f for f in (e.get("filters") or e.get("chunk_filter") or [])) + "}",
                ("{%d,%d}" % tuple(ci["read_belt"])) if ci else "nil", ("{'%s',%d,'%s'}" % (ci["enable_if"][0], ci["enable_if"][2], {">=": "≥", "<": "<"}[ci["enable_if"][1]])) if ci else "nil"))
        sc("local limited=" + limited + " local s=game.surfaces[1] for _,r in pairs({" + ",".join(rows) + "}) do "
           "if r[1]=='asteroid-collector' then "          # test stand-in: an infinity chest where the collector's arm picks
           "  local c=s.create_entity{name='infinity-chest',position={r[2]-1,r[3]},force='player'} "
           "  if not limited[r[6][1]] then c.set_infinity_container_filter(1,{name=r[6][1],count=50,mode='at-least'}) end "
           "else local e=s.create_entity{name=r[1],position={r[2],r[3]},direction=defines.direction[r[4]],force='player'} "
           "  if not e then error('could not place '..r[1]..' at '..r[2]..','..r[3]) end "
           "  if r[5] and e.type=='assembling-machine' then e.set_recipe(r[5]) e.direction=defines.direction[r[4]] end "
           "  if #r[6]>0 and e.type=='inserter' then e.use_filters=true e.inserter_filter_mode='whitelist' for i,f in pairs(r[6]) do e.set_filter(i,f) end end "
           "  if r[7] then local b=s.find_entities_filtered{position={r[7][1]+0.5,r[7][2]+0.5},type='transport-belt'}[1] "
           "    local bc=b.get_or_create_control_behavior() bc.read_contents=true "
           "    bc.read_contents_mode=defines.control_behavior.transport_belt.content_read_mode.entire_belt_hold "
           "    b.get_wire_connector(defines.wire_connector_id.circuit_red,true).connect_to(e.get_wire_connector(defines.wire_connector_id.circuit_red,true)) "
           "    local ic=e.get_or_create_control_behavior() ic.circuit_enable_disable=true "
           "    ic.circuit_condition={first_signal={type='item',name=r[8][1]},comparator=r[8][3],constant=r[8][2]} end "
           "end end")
    sc(f"game.speed=1 game.forces.player.chart(game.surfaces[1],{{{{-{R},-{R}}},{{{R},{R}}}}})")
    if P.is_fluid(c["item"]):
        tank = next(e for e in d["place"] if e["item"] == "storage-tank")
        c["fluid_output"] = [("storage-tank", tank["x"], tank["y"])]
    c.update(dx=0, dy=0, built=len(d["place"]), feeds=[x for x in pl["base_inputs"]],
             sinks=[c["item"]] if "fluid_output" in c else ["hub"])
    return c


def _add_sink(port, station):
    return json.loads(sc(station + "station('%s',%d,%d,%d,%d,false) rcon.print(helpers.table_to_json(chests))"
                         % (port["item"], *port["b"], *port["f"])))


def planned_rates(pl):
    """The game counts crafts by recipe, even when different machines run it."""
    rates = {}
    for st in pl["stages"]:
        name = st["recipe"]
        rates[name] = rates.get(name, 0) + st["crafts_per_s"]
    return rates


def read_fluid_output(c):
    """Lua for a consumer attached to the external outlet on the test stand.

    remove_fluid in 2.1 returns the amount taken at one connector. The
    segment equalizes between draws. Count only the actual withdrawals.
    """
    ports = ",".join("{'%s',%s,%s}" % tuple(q) for q in c["fluid_output"])
    target = c["item"]
    return f"""for _,q in pairs({{{ports}}}) do
local meter=game.surfaces[1].find_entity(q[1],{{q[2],q[3]}})
assert(meter and meter.valid,'missing fluid outlet')
for i=1,128 do
 local flow=meter.remove_fluid(1,1e8)
 if not flow or not flow.amount or flow.amount<0.00001 then break end
 assert(flow.name=='{target}','unexpected fluid at outlet')
 count=count+flow.amount
end end"""


def read_item_output(c):
    """Consume only at designated sinks. Stored items can spoil or fill the chest."""
    target = c["item"]
    if c.get("world") == "space":
        return f"""local hub=game.surfaces[1].find_entities_filtered{{name='space-platform-hub'}}[1]
count=count+hub.get_inventory(defines.inventory.hub_main).remove{{name='{target}',count=1000000}}"""
    positions = ",".join("{%s,%s}" % tuple(xy) for xy in c.get("sink_chests", {}).get(target, []))
    return f"""for _,pos in pairs({{{positions}}}) do
  local e=game.surfaces[1].find_entity('steel-chest',pos)
  assert(e and e.valid,'missing output chest')
  count=count+e.remove_item{{name='{target}',count=1000000}}
end"""


def drain_byproducts(c):
    """Simulate continuous off-take at the test stand's secondary exits.

    For example, a single chest of stone blocks the Vulcanus foundry after
    a few minutes. Never draw from factory buffers, inputs or target sinks.
    """
    rows = ["{'%s',%s,%s}" % (name, x, y)
            for name, positions in c.get("sink_chests", {}).items() if name != c["item"]
            for x, y in positions]
    if not rows or c.get("world") == "space":
        return ""
    return """for _,q in pairs({%s}) do
      local chest=game.surfaces[1].find_entity('steel-chest',{q[2],q[3]})
      assert(chest and chest.valid,'missing byproduct chest')
      chest.remove_item{name=q[1],count=1000000}
    end
    """ % ",".join(rows)


def measure(c, secs=60, speed=4):
    """run the built line secs game seconds (at speed), count what every machine finished"""
    if not math.isfinite(secs) or secs <= 0 or not 0 < speed <= 64:
        raise ValueError("测量时间和速度须为正数，最高速度为 64 倍")
    pl = c["pl"]; ax0, ay0, ax1, ay1 = c["area"]
    use_surface(c["o"].get("planet"))
    print("running", secs, "game seconds...")
    # Old and new lines can run the same recipe. Only new machines contribute to an extension's target.
    selected = "nil"
    if "added" in c:
        selected = "{" + ",".join("['%d,%d']=true" % (x * 2, y * 2) for x, y in c["added"]) + "}"
    # products_finished includes bonus batches. Convert per machine before merging
    # recipes that can run with different productivity on different buildings.
    target = pl["target"]
    fluid = "fluid_output" in c
    measured = fluid or target in c.get("sinks", []) or c.get("world") == "space" or any(q["item"] == target for q in c.get("blocked", []))
    read_output = ""
    if fluid:
        read_output = read_fluid_output(c)
    elif measured:
        read_output = read_item_output(c)
    if drain := drain_byproducts(c):
        read_output = drain + read_output
        print("测产时模拟持续运走副产物，只统计目标物品的出口。")
    snap_lua = f"""local selected={selected} local o={{}} local batches={{}}
for _,e in pairs(game.surfaces[1].find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, type={{'assembling-machine','furnace'}}}}) do
  if not selected or selected[string.format('%d,%d',e.position.x*2,e.position.y*2)] then
    local r=e.get_recipe() or (e.type=='furnace' and e.previous_recipe and e.previous_recipe.name)
    local k=r and r.name or e.name local n=e.products_finished
    batches[k]=(batches[k] or 0)+n
    local bonus=e.productivity_bonus
    if bonus>0 then
      n=math.floor((n+e.bonus_progress-bonus*e.crafting_progress)/(1+bonus)+0.5)
    end
    o[k]=(o[k] or 0)+n
  end
end local count=0 {read_output} rcon.print(helpers.table_to_json({{game.tick,o,batches,count}}))"""

    total_received = 0.0

    def snapshot():
        nonlocal total_received
        tick, crafts, batches, received = json.loads(sc(snap_lua))
        total_received += received
        return tick, crafts or {}, batches or {}, total_received

    start = snapshot()
    t0 = start[0]
    half = None
    deliveries = Deliveries(c, t0)
    samples = []
    try:
        sc(f"game.speed={speed}")
        while True:
            now = int(sc("rcon.print(game.tick)")) - t0
            if measured and now < secs * 60:
                # Keep drawing during warmup too. A blocked header stalls the producer.
                total_received += float(sc("local count=0 " + read_output + " rcon.print(count)"))
            if now >= secs * 30 and (not samples or t0 + now - samples[-1][0] >= 10 * 60):
                sample = snapshot()
                if half is None:
                    half = sample
                samples.append((sample[0], sample[3]))
            if now >= secs * 60: break
            deliveries.step(t0 + now, sc)
            for q in list(c.get("late_seed") or []):
                if snapshot()[1].get(q["after"], 0) >= 1:
                    sc("local s=game.surfaces[1] for _,e in pairs(s.find_entities_filtered{area={{%d,%d},{%d,%d}},type={'assembling-machine','furnace'}}) do "
                       "if e.get_recipe() and e.get_recipe().name=='%s' then e.insert{name='%s',count=%d} end end"
                       % (ax0, ay0, ax1, ay1, q["recipe"], q["item"], q["count"]))
                    print(f"seeded {q['count']} {q['item']} at {now / 60:.0f} s (after the first {q['after']})")
                    c["late_seed"].remove(q)
            time.sleep(0.25 if deliveries.ports or fluid else 1)
        end = snapshot()
    finally:
        sc("game.speed=1")
    r = sc(f"""local s=game.surfaces[1]
local lanes={{0,0}} local belt={{}} for _,b in pairs(s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, type='transport-belt'}}) do
  for i=1,2 do for n,c in pairs(b.get_transport_line(i).get_contents()) do local nm=c.name or n belt[nm]=(belt[nm] or 0)+(c.count or c)
    lanes[i]=lanes[i]+(c.count or c) end end end
local st={{}} for _,e in pairs(s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, type={{'assembling-machine','furnace'}}}}) do local r=e.get_recipe() or (e.type=='furnace' and e.previous_recipe and e.previous_recipe.name) local k=(r and r.name or e.name)..':'..e.status st[k]=(st[k] or 0)+1 end
local unpowered=0 for _,e in pairs(s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, type={{'inserter','assembling-machine','furnace','decider-combinator','arithmetic-combinator'}}}}) do if e.status==defines.entity_status.no_power then unpowered=unpowered+1 end end
local got={{}} for _,c in pairs(s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, name='steel-chest'}}) do
  for _,it in pairs(c.get_inventory(defines.inventory.chest).get_contents()) do got[it.name]=(got[it.name] or 0)+it.count end end
for _,h in pairs(s.find_entities_filtered{{area={{{{{ax0},{ay0}}},{{{ax1},{ay1}}}}}, name='space-platform-hub'}}) do
  for _,it in pairs(h.get_inventory(defines.inventory.hub_main).get_contents()) do got['hub:'..it.name]=(got['hub:'..it.name] or 0)+it.count end end
rcon.print(helpers.table_to_json({{collected_at_outputs=got, on_belts=belt, belt_lanes_left_right=lanes, unpowered=unpowered, machine_status=st}}))""")
    res = json.loads(r); el = (end[0] - start[0]) / 60; res["game_seconds"] = round(el, 1)
    res["deliveries"] = deliveries.report(el)
    if measured:
        samples.append((end[0], end[3]))
        res["stability"] = stability(samples, pl["per_min"], unit="fluid" if fluid else "items")
        res["received_this_run"] = end[3] - start[3]
        res["collected_at_outputs"][("hub:" if c.get("world") == "space" and not fluid else "") + target] = res["received_this_run"]
    res["finished"] = {k: v - start[1].get(k, 0) for k, v in end[1].items()}      # this run only (the line may have run before)
    res["output_batches"] = {k: v - start[2].get(k, 0) for k, v in end[2].items()}
    rates = planned_rates(pl)
    exp = {k: v * el for k, v in rates.items()}
    print(json.dumps(res, ensure_ascii=False))
    print("expected crafts (full speed):", {k: round(v) for k, v in exp.items()})
    if half is None or half[0] == end[0]:
        half = start
    dt = (end[0] - half[0]) / 60
    res["second_half_batches_per_min"] = {k: round((v - half[2].get(k, 0)) / dt * 60, 1) for k, v in end[2].items()}
    if end[1] != end[2]:
        print("second half output batches/min (including productivity):", res["second_half_batches_per_min"])
    res["second_half_per_min_vs_needed"] = {k: [round((end[1].get(k, 0) - half[1].get(k, 0)) / dt * 60, 1), round(v * 60, 1)]
                                           for k, v in rates.items()}
    print("second half crafts/min [made, needed]:", res["second_half_per_min_vs_needed"])
    print("second half crafts/min, every recipe:", {k: round((v - half[1].get(k, 0)) / dt * 60, 1) for k, v in end[1].items()})
    return res, exp


def run(item, per_min, secs=60, ox=400, oy=400, base=None, opts=None):
    c = build(prepare(item, per_min, ox, oy, base, opts))
    result = measure(c, secs)
    reopen = float(os.environ.get("REOPEN_SECONDS") or 0)
    if reopen > 0 and c.get("blocked"):
        print("reopening outlets on the same line:", [p["item"] for p in c["blocked"]])
        for port in c["blocked"]:
            c.setdefault("sink_chests", {}).setdefault(port["item"], []).extend(_add_sink(port, _STATION))
        result = measure(c, reopen)
    return result


# A feed / sink station, all plain entities (test scaffolding, test server only):
#  feed: belt tiles F, F-v, F-2v, F-3v flowing into B (v = B - F); on both sides a fast inserter taking from an infinity
#        chest that always holds the item;  sink: the product belt goes on past its end F for 3 tiles, fast inserters on
#        both sides take everything into steel chests (counted at the end). Power: a pole + an energy interface.
_STATION = """local s=game.surfaces[1]
local D={['0,-1']=defines.direction.north,['1,0']=defines.direction.east,['0,1']=defines.direction.south,['-1,0']=defines.direction.west}
local RES={}
local function at(x,y) return {x+0.5,y+0.5} end
local function free(n,x,y) return not RES[(x+0)..','..(y+0)] and s.can_place_entity{name=n,position=at(x,y),force='player'} end
local function put(n,x,y,dx_,dy_) local p=at(x,y) local d=dx_ and D[(dx_+0)..','..(dy_+0)] or nil   -- +0: no '-0' (Lua numbers are floats)
  if dx_ and not d then error('bad direction '..dx_..','..dy_) end
  if not s.can_place_entity{name=n,position=p,direction=d,force='player'} then return nil end
  return s.create_entity{name=n,position=p,direction=d,force='player'} end
-- Feed a test network without replacing a belt, a port or a pole.
local function supply_power(pole)
  local function attach(p)
    local px,py=math.floor(p.position.x),math.floor(p.position.y)
    local r=p.name=='small-electric-pole' and 2 or 3
    for dx_=-r,r-1 do for dy_=-r,r-1 do
      local x,y=px+dx_,py+dy_
      if not (RES[x..','..y] or RES[(x+1)..','..y] or RES[x..','..(y+1)] or RES[(x+1)..','..(y+1)]) and
          s.can_place_entity{name='electric-energy-interface',position={x+1,y+1},force=p.force} then
        local e=s.create_entity{name='electric-energy-interface',position={x+1,y+1},force=p.force}
        if e and e.electric_network_id and e.electric_network_id==p.electric_network_id then
          e.power_production=1e9 e.electric_buffer_size=1e9 return true
        end
        if e then e.destroy() end
      end
    end end
  end
  if attach(pole) then return true end
  -- A crowded substation may still reach a relay in the aisle.
  local x,y=math.floor(pole.position.x),math.floor(pole.position.y)
  for _,dist in pairs({5,7,4,3,2,1,6}) do
    for _,v in pairs({{-1,0},{0,-1},{1,0},{0,1},{-1,-1},{1,1},{1,-1},{-1,1}}) do
      local nx,ny=x+v[1]*dist,y+v[2]*dist
      if free('medium-electric-pole',nx,ny) then
        local relay=put('medium-electric-pole',nx,ny)
        if relay and relay.electric_network_id==pole.electric_network_id and attach(relay) then return true end
        if relay then relay.destroy() end
      end
    end
  end
end
local function power(arms)
  -- every arm gets a pole within reach (a pole serves the arms near it); poles join the line's own network when they
  -- can reach it, otherwise an energy interface next to the pole powers them
  local poles={}
  local function covered(a) for _,p in pairs(poles) do if math.abs(a.position.x-p.position.x)<=3 and math.abs(a.position.y-p.position.y)<=3 then return true end end end
  for _,a in pairs(arms) do if not covered(a) then
    local ax,ay=math.floor(a.position.x),math.floor(a.position.y) local cand={}
    for dx_=-3,3 do for dy_=-3,3 do cand[#cand+1]={ax+dx_,ay+dy_,dx_*dx_+dy_*dy_} end end
    table.sort(cand,function(p,q) return p[3]<q[3] end)
    local got
    for _,c in pairs(cand) do if free('medium-electric-pole',c[1],c[2]) then got=put('medium-electric-pole',c[1],c[2]) if got then break end end end
    if not got then error('no room for a pole next to a station arm at '..ax..','..ay) end
    poles[#poles+1]=got
  end end
  for _,pole in pairs(poles) do
    local net=pole.electric_network_id local has=false
    for _,e in pairs(s.find_entities_filtered{type='electric-energy-interface',force=pole.force}) do
      if net and e.electric_network_id==net then has=true break end end
    if not has and not supply_power(pole) then
      error('no room for station power at '..pole.position.x..','..pole.position.y)
    end
  end
end
local limited=false local chests={}
local function supply(c,item)
  if limited then chests[#chests+1]={c.position.x,c.position.y}
  else c.set_infinity_container_filter(1,{name=item,count=100,mode='at-least'}) end
end
local function arm_at(item,tx,ty,ux,uy,feed)   -- an arm + chest on the side u of belt tile t
  local ix,iy,cx,cy=tx+ux,ty+uy,tx+2*ux,ty+2*uy
  if not (free('fast-inserter',ix,iy) and free('infinity-chest',cx,cy)) then
    local lx,ly,kx,ky=tx+2*ux,ty+2*uy,tx+4*ux,ty+4*uy
    if free('long-handed-inserter',lx,ly) and free('infinity-chest',kx,ky) then
      if feed then local c=put('infinity-chest',kx,ky) supply(c,item)
        return put('long-handed-inserter',lx,ly,ux,uy) end
      local c=put('steel-chest',kx,ky) chests[#chests+1]={c.position.x,c.position.y} return put('long-handed-inserter',lx,ly,-ux,-uy)
    end
    return nil
  end
  if feed then local c=put('infinity-chest',cx,cy) supply(c,item)
    return put('fast-inserter',ix,iy,ux,uy) end                    -- direction = pickup side (the chest)
  local c=put('steel-chest',cx,cy) chests[#chests+1]={c.position.x,c.position.y} return put('fast-inserter',ix,iy,-ux,-uy) -- picks from the belt
end
local V={[defines.direction.north]={0,-1},[defines.direction.east]={1,0},[defines.direction.south]={0,1},[defines.direction.west]={-1,0}}
local function belt_dir(x,y) local b=s.find_entities_filtered{area={{x+0.1,y+0.1},{x+0.9,y+0.9}},type='transport-belt'}[1] return b and V[b.direction] end
local function station(item,bx,by,fx,fy,feed)
  -- feed: belts F, F-v, F-2v flowing into the port stub B; arms from infinity chests on either side of the stub
  -- (it side-loads, so both its lanes end on the port's lane). Boxed-in stub: arms on the belt it side-loads onto,
  -- from the far side only, so they drop on the same lane the stub feeds.
  -- sink (F = end of the product belt, v = its flow): the belt goes on past F where it can, and arms on the free sides
  -- of those tiles and of the last product-belt tiles take everything into steel chests (counted at the end).
  local vx,vy if feed then vx,vy=bx-fx,by-fy else vx,vy=fx-bx,fy-by end
  local ux,uy=-vy,vx
  -- Match the actual port, including a supplied pre-built bus.
  local entry=s.find_entities_filtered{position=at(fx,fy),type='transport-belt'}[1]
  if feed then entry=s.find_entities_filtered{position=at(bx,by),type='transport-belt'}[1] end
  local belt=entry and entry.name or 'transport-belt'
  local tiles={}
  if feed then
    tiles[1]={bx,by}
    for k=0,2 do if put(belt,fx-k*vx,fy-k*vy,vx,vy) then tiles[#tiles+1]={fx-k*vx,fy-k*vy} else break end end
  else
    for k=1,3 do      -- go on past the end only while the tile after the new belt is free (never feed into another belt)
      if not s.can_place_entity{name=belt,position=at(fx+(k+1)*vx,fy+(k+1)*vy),force='player'} then break end
      if put(belt,fx+k*vx,fy+k*vy,vx,vy) then tiles[#tiles+1]={fx+k*vx,fy+k*vy} else break end end
    -- Upstream of the last drop point a collector may never see the product.
    local w=belt_dir(fx,fy)
    if w and w[1]==vx and w[2]==vy then tiles[#tiles+1]={fx,fy} end
  end
  local arms={}
  for _,t in pairs(tiles) do for _,sd in pairs({1,-1}) do
    if #arms<6 then local a=arm_at(item,t[1],t[2],sd*ux,sd*uy,feed) if a then arms[#arms+1]=a end end
  end end
  if feed and #arms==0 and #tiles>1 then    -- in line behind the feeder belts: chest -> arm -> last feeder belt
    local t=tiles[#tiles] local a=arm_at(item,t[1],t[2],-vx,-vy,true) if a then arms[1]=a end
  end
  if feed and #arms==0 then
    local tx,ty=bx+vx,by+vy local w=belt_dir(tx,ty)
    if w and w[1]*vx+w[2]*vy==0 then
      for k=0,5 do
        local q=belt_dir(tx+k*w[1],ty+k*w[2]) if not (q and q[1]==w[1] and q[2]==w[2]) then break end
        if #arms<4 then local a=arm_at(item,tx+k*w[1],ty+k*w[2],vx,vy,true) if a then arms[#arms+1]=a end end
      end
    end
  end
  if feed and #arms==0 and #tiles>=2 then    -- still nothing: a short belt path from F out to where a chest + arm fit (breadth-first)
    -- Only undo extensions that this call created. A neighbouring line can be one tile behind F.
    for k=3,#tiles do local x,y=tiles[k][1],tiles[k][2]
      local b=s.find_entity(belt,at(x,y)) if b then b.destroy() end
    end
    local key=function(x,y) return (x+0)..','..(y+0) end
    local par={[key(fx,fy)]=false} local q={{fx,fy}} local h=1 local found
    local dirs={{0,-1},{1,0},{0,1},{-1,0}}
    while h<=#q and h<200 and not found do
      local t=q[h] h=h+1
      for _,u in pairs(dirs) do
        if not found and free('fast-inserter',t[1]+u[1],t[2]+u[2]) and free('infinity-chest',t[1]+2*u[1],t[2]+2*u[2])
           and par[key(t[1]+u[1],t[2]+u[2])]==nil and par[key(t[1]+2*u[1],t[2]+2*u[2])]==nil
           and not (t[1]+u[1]==bx and t[2]+u[2]==by) then found={t,u} end
      end
      if not found and math.abs(t[1]-fx)+math.abs(t[2]-fy)<10 then
        for _,u in pairs(dirs) do local nx,ny=t[1]+u[1],t[2]+u[2]
          if par[key(nx,ny)]==nil and not (nx==bx and ny==by) and free(belt,nx,ny) then par[key(nx,ny)]={t[1],t[2]} q[#q+1]={nx,ny} end end
      end
    end
    if found then
      local t=found[1]
      while true do local p=par[key(t[1],t[2])]
        if p==false then put(belt,t[1],t[2],vx,vy) break end
        put(belt,t[1],t[2],p[1]-t[1],p[2]-t[2]) t=p end
      local t,u=found[1],found[2]
      local c=put('infinity-chest',t[1]+2*u[1],t[2]+2*u[2]) supply(c,item)
      arms[1]=put('fast-inserter',t[1]+u[1],t[2]+u[2],u[1],u[2])
    end
  end
  if not feed and #arms==0 then
    local a=arm_at(item,fx,fy,vx,vy,false) if a then arms[1]=a end
  end
  if #arms==0 then error('no room for a '..(feed and 'feed' or 'sink')..' station for '..item..' at '..fx..','..fy) end
  power(arms)
end
"""


def geo_is_machine(n):
    import geo; return geo.etype(n) in geo.MACHINE_TYPES

def lua_tbl(rows):
    return "{" + ",".join("{item='%s',x=%s,y=%s}" % (r["item"], r["x"], r["y"]) for r in rows) + "}"

if __name__ == "__main__":
    base = sys.argv[4] if len(sys.argv) > 4 else None
    run(sys.argv[1], None if sys.argv[2] == "-" else float(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 60, base=base)
