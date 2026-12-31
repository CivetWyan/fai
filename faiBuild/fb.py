"""faibuild: production-line know-how for the AI, learned from ~900 player blueprints.

  python fb.py rules                         what the corpus teaches, recipe-independent
  python fb.py reference <item>              Wiki sources and independent 2.x player design counts
  python fb.py knowhow <item>                how players make this item (+ generic advice if never seen)
  python fb.py blueprints <item>             proven player blueprints that make it, and where they are in the AI's book
  python fb.py plan <item> <per_min> [opts]  machines / belts / arms for any recipe tree
  python fb.py design <item> <per_min> [opts] [--origin x,y]   a buildable line: blueprint string + placement list
  per_min '-' = as much as one machine of the last step makes (the smallest line that works)
opts: --base a,b,-c (outside inputs: add a,b / make c)  --tier 1|2|3 (cap)  --planet nauvis|vulcanus|...  --belt transport-belt
      --researched min|a,b,c|@file.json  (completed technologies, from faiDo `state research`; min = just unlocked; min,logistics = that + logistics)
      --reserve-pct 15  (extra supply as a percentage of net input. Default: 15% for Gleba fruit with a small science line adjustment, 0% elsewhere)
      --supply iron-plate:60,copper-plate:40  (what the factory can spare per minute; try substitutions, then cut the rate to fit)
      --bus @bus.json  the factory's main bus (world tiles), any direction:
                       {"lanes": [{"item", "flow": north|east|south|west, "x" (north/south) or "y" (east/west), "from", "to",
                                   "fluid": true + "pipes": [[x,y]..] for a pipe lane}], "blocked": [[x,y]]}
                       the machines go on the side of --origin; splitters with 'replaces' go onto its belts
      --flow / --side  a new bus: which way it flows, which side the machines go (default south / east)
      --layout rows|compact|bus  (compact: rows of machines, cable/iron stick machine-to-machine; bus: those rows on a main bus)
Every plan / design has 'why': the reasons for the rate, each machine count, each direct insertion, each row.
Python: import fb; fb.call("design", item="electronic-circuit", per_min=60, origin=[10, 20])
Everything returned is advice / data; building it is done with faiDo's atomic actions (place, set_recipe,
import_blueprint + place_blueprint, ...). The design itself was verified in-game (ingame_test.py)."""
import json, sys, os, math
import plan as P, layout as L, geo, integrity

HERE = os.path.dirname(os.path.abspath(__file__))
K = P.K
with open(os.path.join(HERE, "data", "index.json"), encoding="utf-8") as _index_file:
    INDEX = json.load(_index_file)
CONTAINER = {"whale": "鲸鱼的蓝图分享", "gitee": "BP 太空时代 12 色科技瓶 14400/分", "yx": "yxgclt.com 蓝图库",
             "xingwei": "星维的分享蓝图", "s7": None, "bob": None}
DIRNAME = {0: "north", 4: "east", 8: "south", 12: "west"}


def _share(c):
    tot = sum(v for _, v in c) or 1
    return [[k, round(v / tot, 2)] for k, v in c]


def rules():
    r = K["rules"]
    pitch, beac = {}, {}
    for rec in K["recipes"].values():
        for k, v in rec["row_pitch"]: pitch[k] = pitch.get(k, 0) + v
        for k, v in rec["beacons_per_machine"]: beac[k] = beac.get(k, 0) + v
    top = lambda d, n: sorted(d.items(), key=lambda kv: -kv[1])[:n]
    return {
        "items_per_belt": {"share": _share(r["items_per_belt_network"]),
                           "lesson": "most belts carry 1 item; a mixed belt carries the 2-3 ingredients ONE consumer row needs (one per lane)"},
        "common_mixed_belts": r["mixed_belts_common"][:15],
        "how_machines_are_fed_by_solid_ingredient_count": {k: _share(v) for k, v in r["feed_by_solid_ingredients"].items()},
        "input_belts_per_machine": {k: _share(v) for k, v in r["input_belt_count_by_solid_ingredients"].items()},
        "lesson_feeding": "1-2 ingredients: one belt, a lane each; 3-4: a second belt reached by long-handed arms; intermediates with a fixed ratio are often fed machine-to-machine",
        "direct_insertion_pairs": r["direct_insertion_pairs"][:20],
        "row_pitch": _share(top(pitch, 5)), "lesson_rows": "same-recipe machines in a straight row, touching (pitch = machine width); arms, poles on the belt side",
        "beacons_per_machine": _share(top(beac, 6)),
        "arms": r["arms"][:12],
        "blueprint_tags": r["blueprint_tags"]}


def blueprints(item, limit=8):
    item = P.ref.resolve(item)
    recs = set(P.recipes_for(item)) | ({"smelting:stone-furnace", "smelting:steel-furnace", "smelting:electric-furnace"}
                                      if any((P.R.get(n) or {}).get("category") == "smelting" for n in P.recipes_for(item)) else set())
    hits = [b for b in INDEX if recs & set(b["makes"])]
    prod = lambda r: {x["name"] for x in (P.R.get(r) or {}).get("results", [])}
    ingr = lambda r: {x["name"] for x in (P.R.get(r) or {}).get("ingredients", [])}
    def final(b):     # recipes whose product nothing else in the blueprint uses = what the blueprint is FOR
        return {r for r in b["makes"] if not any(prod(r) & ingr(o) for o in b["makes"] if o != r)}
    # blueprints whose end product is the item first, then the smallest
    hits.sort(key=lambda b: (not (recs & final(b)), b["entities"]))
    out = []
    for b in hits[:limit]:
        c = CONTAINER.get(b["src"])
        where = ([c] if c and b["label"] != "星结462" else []) + b["path"] + [b["label"]]
        out.append({"label": b["label"], "size": b["size"], "entities": b["entities"], "makes": b["makes"],
                    "game_version": "2.x" if b["major"] >= 2 else "1.1 (migrated on import: old belts/inserters renamed)",
                    "in_ai_blueprint_book": where})
    return {"item": item, "found": len(hits), "blueprints": out,
            "how_to_use": "book_take the pages along in_ai_blueprint_book (outer book first), then place_blueprint; ghosts need construction robots or building by hand"}


def knowhow(item):
    item = P.ref.resolve(item)
    rs = P.recipes_for(item)
    out = {"item": item, "recipes": [], "wiki": P.ref.WIKI.get(item)}
    for rn in rs[:3]:
        r = P.R[rn]
        k = K["recipes"].get(rn)
        solid = [x["name"] for x in r.get("ingredients", []) if x.get("type") != "fluid"]
        fluid = [x["name"] for x in r.get("ingredients", []) if x.get("type") == "fluid"]
        e = {"recipe": rn, "ingredients": solid, "fluids": fluid, "machine": P.machine_for(rn),
             "surface_problem": P.surface_ok(P.SURF["recipes"].get(rn), "nauvis") or None}
        if k:
            e["players"] = {"machines_seen": k["machines"], "in_blueprints": k["blueprints"], "machine": k["machine"],
                            "fed_by": {kk: v["count"] for kk, v in k["feed"].items()}, "arms": {kk: v["arms"] for kk, v in k["feed"].items()},
                            "output_to": k["output"], "fed_directly_from": k["direct_from"], "row_pitch": k["row_pitch"],
                            "beacons_per_machine": k["beacons_per_machine"], "modules": k["modules"],
                            "machine_ratio_when_fed_directly": k["di_ratio"][:6]}
        else:
            n = str(len(solid))
            e["players"] = None
            e["generic"] = {"seen_never": True,
                            "how_machines_with_this_many_ingredients_are_fed": _share(K["rules"]["feed_by_solid_ingredients"].get(n, [])),
                            "input_belts": _share(K["rules"]["input_belt_count_by_solid_ingredients"].get(n, [])),
                            "advice": "use design() for solid rows of up to six ingredients"}
        out["recipes"].append(e)
    out["player_blueprints"] = blueprints(item, 3)["blueprints"]
    if not rs: out["note"] = "no recipe makes it (mine / gather / bring it)"
    return out


def researched_arg(r, item, planet="nauvis"):
    """None / list / 'a,b,c' / 'min' (the research the factory has when the item first becomes makeable)"""
    import tech as TE
    if r is None or isinstance(r, list): return r
    if r == "min" or r.startswith("min,"):         # min,logistics = just unlocked + logistics
        return sorted(set(TE.for_item(item, planet)) | TE.closure([x for x in r.split(",")[1:] if x]))
    if r.startswith("@"): return json.load(open(r[1:], encoding="utf-8"))
    return [x for x in r.split(",") if x]


def supply_arg(s):
    if s is None or isinstance(s, dict): return s
    out = {}
    for part in s.replace("，", ",").replace("：", ":").split(","):
        if not part.strip():
            continue
        name, _, value = part.partition(":")
        try:
            value = float(value)
        except ValueError:
            raise ValueError(f"请按 原料:每分钟数量 填写上限，无法解析 {part}") from None
        name = name.strip()
        if name in out:
            raise ValueError(f"{name} 重复设置了上限")
        out[name] = value
    return out


def make(item, per_min=None, base=None, tier=None, planet="nauvis", belt=None, researched=None, supply=None, layout="rows",
         existing=None, mirror=False, reserve_pct=None, add_heat=True,recipe_override=None,machine_override=None,ore_window_s=None,outlet_tanks=False,orbit=None):
    """plan + layout in the canonical frame (bus flows south, units east; no origin). existing: the factory bus in that
    frame (orient.frame_for_bus). mirror: the result will be mirrored onto the world (fluid machines need to know)."""
    import compact as C
    L.MIRROR = mirror
    p = P.plan(item, per_min, base=base, tier=tier, belt=belt, planet=planet, researched=researched_arg(researched, item, planet),
               supply=supply_arg(supply), reserve_pct=reserve_pct, layout=layout,recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s)
    if outlet_tanks:
        if planet=="space-platform" or existing is not None:raise ValueError("独立储罐暂不适用于平台和已建总线。")
        p["outlet_tanks"]=True
    import bus as BU
    if not p["stages"] or p["extra_inputs"] or p["upstream_inputs"]:
        return p, {"blueprint": "", "size": [0, 0], "groups": [], "ports": [], "notes": list(p["notes"]),
                   "materials": {}, "place": [], "coords": "", "why": p.get("why", [])}
    from expansion import oversized
    if oversized(p):
        raise ValueError("整线规模过大，请使用工程规划器中的 expand 获取分组蓝图和总预算。")
    if planet == "space-platform" and p["stages"]:     # platforms: a loop round the hub, never a main bus
        import space as SP
        return p, SP.design(p,orbit=orbit)
    if planet == "gleba" and p["stages"]:              # Gleba: freshness steps on sushi loops, never the bus;
        import gleba as GL                             # iron / copper ore there come from bacteria (own line)
        if GL.wanted(p):
            return p, GL.design(p, belt=p["belt"])
    import parallel_lines
    part = parallel_lines.partition(p) if existing is None else p
    locked = L.recycler_logistics(part)
    if locked:
        names = {"splitter": "分流器", "underground-belt": "地下传送带"}
        parts = "、".join(names.get(k, k) for k in locked)
        tip = f"回收机组的分拣和余料出口需要{parts}。请选择“刚解锁该物品 + 物流学”或补齐相应传送带科技。"
        return p, {"blueprint": "", "size": [0, 0], "groups": [], "ports": [], "notes": [tip],
                   "materials": {}, "place": [], "coords": "", "why": p.get("why", []),
                   "missing_logistics": locked}
    if planet == "aquilo":
        part["route_heat"] = add_heat and existing is None
    if layout == "compact":
        d = C.design(part)
    elif layout == "bus":
        d = BU.design(part, existing=existing, mirror=mirror)
    else:
        d = L.design(part, belt=part["belt"])
        if (d.get("heat_status") == "blocked" and len(d["place"]) <= 450
                and any((s["fluids_in"] and s["inputs"]) or (s["fluids_out"] and s["products"]) for s in part["stages"])):
            for gap in (1, 3):
                try:
                    alt = L.design(part, belt=part["belt"], gap=gap, heat_aisle=True)
                except ValueError:
                    continue
                if alt.get("heat_status") == "routed" and integrity.check(alt, p)["ok"]:
                    d = alt
                    d["notes"].append("已调整流体总管与进料带间距，留出供热通道。")
                    break
        if d.get("heat_status")=="blocked" and len(d["place"])<=560:
            # Reuse the existing layout when possible. Only add underground
            # transitions after both wider header attempts failed.
            for dist,aisle in ((3,False),(3,True),(1,True)):
                try:
                    alt=L.design(dict(part,heat_crossings=True),belt=part["belt"],gap=dist,heat_aisle=aisle)
                except ValueError:
                    continue
                if alt.get("heat_status")=="routed":
                    checks=integrity.check(alt,p)
                    if checks["ok"]and not checks["heating"]["uncovered"]:
                        d=alt
                        break
        if (d.get("heat_status") == "blocked" and len(d["place"]) <= 720
                and L.TECH.entity("medium-electric-pole")):
            spaced = dict(part, heat_crossings=True, heat_spacing=True)
            for dist, aisle in ((3, True), (2, True), (4, False)):
                try:
                    alt = L.design(spaced, belt=part["belt"], gap=dist, heat_aisle=aisle)
                except ValueError:
                    continue
                if alt.get("heat_status") != "routed":
                    continue
                checks = integrity.check(alt, p)
                if checks["ok"] and not checks["heating"]["uncovered"]:
                    d = alt
                    d["notes"].append("在机器之间预留两格，分别布置中型电杆和防冻热管。")
                    if "section_pitch" in spaced:
                        part["section_pitch"] = spaced["section_pitch"]
                    break
    if "section_pitch" in part:
        p["section_pitch"] = part["section_pitch"]
        if "bus" in d:
            d["bus"]["lanes"] = [dict(lane, x=lane["x"] + section * part["section_pitch"], section=section+1)
                                 for section in range(p["parallel_sections"]) for lane in d["bus"]["lanes"]]
    if layout in ("compact", "bus"):
        C.reconcile(p, d)
    d.setdefault("why", p.get("why", []))
    return p, d


def design(item, per_min=None, base=None, tier=None, planet="nauvis", belt=None, origin=(0, 0), researched=None,
           supply=None, layout="rows", bus=None, flow=None, side=None, area=None, reserve_pct=None,recipe_override=None,machine_override=None,ore_window_s=None,outlet_tanks=False,orbit=None):
    """bus: the factory's main bus in world tiles (dict or @file.json), any direction - the design hooks onto it.
    flow / side: for a new design, which way its bus flows and on which side of it the machines go (default south / east)."""
    import orient as O
    existing = None
    if orbit is not None and planet!="space-platform":
        raise ValueError("只有驻留平台产线可指定供电轨道。")
    if not isinstance(outlet_tanks,bool):raise ValueError("outlet_tanks 应为布尔值。")
    if outlet_tanks and (planet=="space-platform" or bus is not None):
        raise ValueError("独立储罐暂不适用于平台和已建总线。")
    if area is not None:
        import survey
        if isinstance(area, str):
            with open(area.removeprefix("@"),encoding="utf-8") as stream:
                area=json.load(stream)
        area=survey.normalize(area)
        if outlet_tanks and (area.get("inputs") or area.get("outputs") or area.get("auto_ports")):
            raise ValueError("独立出口储罐需要工区留出自由接口。")
        if area.get("truncated"):
            raise ValueError("地形快照中实体未列全，请缩小视野后重新观测。")
        if area.get("surface") in P.resources.LOCAL and area["surface"]!=planet:
            raise ValueError("地表与规划星球不一致")
        if base is None and area.get("inputs"):
            base=",".join(sorted({q["item"] for q in area["inputs"]}-P.base_for(planet))) or None
    if area is not None and bus is None:     # the ground decides: every layout / orientation / position, the rate if needed
        import terrain as TR
        # A locked target yields no stages for any orientation. Preserve the same
        # diagnostic as an unconstrained design instead of blaming the terrain.
        if researched is not None:
            initial = P.plan(item, per_min, base=base, tier=tier, belt=belt, planet=planet,
                             researched=researched_arg(researched, item, planet), supply=supply_arg(supply),
                             reserve_pct=reserve_pct, layout=layout, recipe_override=recipe_override,
                             machine_override=machine_override, ore_window_s=ore_window_s)
            if not initial["stages"] and initial["extra_inputs"]:
                return _finish(dict(blueprint="", size=[0, 0], groups=[], ports=[], notes=list(initial["notes"]),
                                    materials={}, place=[], coords="", why=initial.get("why", [])), initial)
        mask = TR.parse(area)
        variants = ["rows", "compact", "bus"] if planet not in ("gleba", "space-platform") else ["loop"]
        if area.get("inputs") or area.get("outputs") or area.get("auto_ports"):
            # the caller fixed where things come in / go out: only the packed layout routes to given points
            variants = []
        def mk(r, v, mir):
            if v == "packed":                 # the groups one by one around the obstacles
                L.MIRROR = False
                p = P.plan(item, r, base=base, tier=tier, belt=belt, planet=planet,
                           researched=researched_arg(researched, item, planet), supply=supply_arg(supply), reserve_pct=reserve_pct, layout="packed",recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s)
                if not p["stages"] or p["extra_inputs"] or p["upstream_inputs"]:
                    raise ValueError("须先落实所需原料和科技")
                pre=None
                if planet=="gleba":
                    import gleba
                    if gleba.wanted(p):
                        bb,gg,_=gleba.design(p,belt=p["belt"],build_only=True)
                        pre=(bb,gg)
                for attempt in range(3 if area.get("auto_ports") else 1):
                    site=survey.ports_for(area,p,mask,attempt) if area.get("auto_ports") else area
                    try:
                        d=TR.packed(p,mask,p["belt"],site,prebuilt=pre)
                    except ValueError:
                        if not area.get("auto_ports") or attempt==2: raise
                        continue
                    errors=survey.check_ports(d,site)
                    if not errors and not d.get("failed") and integrity.check(d,p)["ok"]:
                        if area.get("auto_ports"):
                            d["chosen_ports"]={k:site[k] for k in ("inputs","outputs")}
                        break
                    if not area.get("auto_ports") or attempt==2:
                        raise ValueError(errors[0]["message"] if errors else str(d.get("failed") or "连通性检查失败"))
                return p,d
            return make(item, r, base, tier, planet, belt, researched, supply, "rows" if v == "loop" else v, mirror=mir,
                        reserve_pct=reserve_pct, add_heat=False,recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s,outlet_tanks=outlet_tanks,orbit=orbit)
        if planet!="space-platform" and not outlet_tanks: variants.append("packed")
        p, d, rep = TR.fit(mk, mask, per_min, variants)
        if d is None:
            return {"blueprint": None, "place": [], "ports": [], "notes": [rep["note"]], "area": rep, "plan": None,
                    "validation": {"ok": False, "issues": [{"level": "error", "code": "area", "message": rep["note"]}]}}
        d["area"] = rep
        d["clear"] = TR.to_clear(area, d)          # 'C' tiles the design covers: demolish there first
        if rep.get("note"): d.setdefault("notes", []).insert(0, rep["note"])
        return _finish(d, p)
    if bus is not None:
        layout = "bus"
        if isinstance(bus, str): bus = json.load(open(bus[1:] if bus.startswith("@") else bus, encoding="utf-8"))
        fr, existing = O.frame_for_bus(bus, origin)
    else:
        # Infer the missing axis without changing explicit orientation choices.
        flow = flow or ("east" if side in ("north","south") else "south")
        side = side or {"east":"north","west":"south"}.get(flow,"east")
        fr = O.Frame(flow, side, origin)
    p, d = make(item, per_min, base, tier, planet, belt, researched, supply, layout, existing=existing, mirror=fr.mirrored, reserve_pct=reserve_pct,recipe_override=recipe_override,machine_override=machine_override,ore_window_s=ore_window_s,outlet_tanks=outlet_tanks,orbit=orbit)
    O.apply(fr, d)
    if area is not None:
        import terrain as TR
        errors=survey.check_design(d,area)
        if errors:
            return dict(blueprint=None,place=[],ports=[],notes=[q["message"] for q in errors],
                        area={"fits":False},plan=p,validation=dict(ok=False,issues=errors))
        d["area"]=dict(fits=True,variant="bus",origin=list(origin))
        d["clear"]=TR.to_clear(area,d)
    return _finish(d, p)


def _finish(d, p):
    import port_budget
    port_budget.assign(d.get('ports',[]),p)
    for e in d.get("place", []):
        e["direction"] = DIRNAME.get(e["direction"], e["direction"])
    for x in d.get("ports", []):
        if isinstance(x.get("flow"), int): x["flow"] = DIRNAME.get(x["flow"], x["flow"])
    d["plan"] = p
    if p.get("outlet_tanks") and d.get("place"):
        import fluid_terminals
        d["outlet_tanks"]=fluid_terminals.manifest(d)
        if not d["outlet_tanks"]:raise ValueError("未找到独立外排储罐。")
    d["validation"] = integrity.check(d, p)
    if "heating" in d["validation"]:
        import heating
        d["heating"] = d["validation"].pop("heating")
        d.setdefault("notes", []).append(heating.message(d["heating"]))
    if not d["validation"]["ok"]:
        d["how_to_build"] = "请先解决 validation.issues 中的错误。"
        return d
    d["how_to_build"] = ("by hand: craft/collect 'materials', then for each row of 'place' (machines first, then poles, belts, arms): "
                         "place item at x,y with direction, set_recipe on machines that have one. Or import_blueprint(blueprint) "
                         "and place_blueprint (robots build the ghosts). The modules are already connected to each other by belts / pipes "
                         "(automatic bus); feed every 'input' port (one per raw item; fluid ports: pipe into 'feed_from'), "
                         "route any left 'connect' port from the matching 'output' port, take products at 'output' ports.")
    return d


def call(cmd, **a):
    if cmd == "next":
        import foreman
        return foreman.call(**a)
    if cmd in ("project","power","scrap","rail","rocket","science","flight","chemistry","survey","cargo",
               "line","extend","ring","patch","bus","landing","shuttle","district","reclaim","powered","dispatch","compare","cold","cold_launch","expand","steady","measure","chain","reconcile","diagnose","upgrade_check","salvage","island","commission","freight","dock"):
        import projects
        if cmd == "project":
            return projects.call(a["request"] if set(a)=={"request"} else a)
        return projects.call(dict(a,kind=cmd))
    if cmd == "rules": return rules()
    if cmd == "reference":
        key = P.ref.resolve(a["item"])
        return {"item": key, "wiki": P.ref.WIKI.get(key), "player_designs": P.ref.PLAYERS.get(key, {}),
                "counts": P.ref.DATA["counts"], "credit": P.ref.DATA["credit"]}
    if cmd == "knowhow": return knowhow(a["item"])
    if cmd == "blueprints": return blueprints(a["item"], a.get("limit", 8))
    if cmd in ("plan", "design"):
        base = a.get("base")
        kw = dict(base=base, tier=int(a["tier"]) if a.get("tier") else None, planet=a.get("planet", "nauvis"),
                  belt=a.get("belt"), reserve_pct=a.get("reserve_pct", a.get("reserve-pct")),recipe_override=a.get("recipe_override"),machine_override=a.get("machine_override"),ore_window_s=a.get("ore_window_s"))
        rate = float(a["per_min"]) if a.get("per_min") not in (None, "-", "") else None
        if cmd == "plan": return P.plan(a["item"], rate, researched=researched_arg(a.get("researched"), a["item"], a.get("planet", "nauvis")),
                                        supply=supply_arg(a.get("supply")), layout=a.get("layout", "rows"), **kw)
        return design(a["item"], rate, origin=tuple(a.get("origin", (0, 0))), researched=a.get("researched"),
                      supply=a.get("supply"), layout=a.get("layout", "rows"), bus=a.get("bus"), flow=a.get("flow"),
                      side=a.get("side"), area=a.get("area"), **kw)
    return {"error": f"unknown command {cmd}"}


def main():
    a = sys.argv[1:]
    if not a: print(__doc__); return
    if a[0]=="project":
        if len(a)!=2:raise SystemExit("用法  python fb.py project @请求.json  或  python fb.py project -")
        arg=a[1]
        if arg=="-":
            req=json.load(sys.stdin)
        elif arg.startswith("@"):
            with open(arg[1:],encoding="utf-8-sig") as stream:req=json.load(stream)
        else:req=json.loads(arg)
        print(json.dumps(call("project",request=req),ensure_ascii=False,indent=1,allow_nan=False))
        return
    cmd, pos, kw = a[0], [], {}
    i = 1
    while i < len(a):
        if a[i].startswith("--"):
            k = a[i][2:]; v = a[i + 1]; i += 2
            kw[k] = [float(x) for x in v.split(",")] if k == "origin" else v
        else:
            pos.append(a[i]); i += 1
    if pos: kw["item"] = pos[0]
    if len(pos) > 1: kw["per_min"] = pos[1]
    print(json.dumps(call(cmd, **kw), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
