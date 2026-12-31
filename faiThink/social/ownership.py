"""Check authority at the final action boundary, independently of who proposed a step."""
import hashlib
import math

from faiThink.skills.base import footprint

LOCAL_ACTIONS = {"skip_cutscene", "walk_to", "craft", "mine", "research", "place",
                 "take", "insert", "fuel", "pickup", "rotate", "set_recipe", "use_capsule",
                 "equip", "equip_armor", "put_equipment", "move_items", "shoot", "select_gun", "repair", "catch_fish",
                 "import_blueprint", "place_blueprint", "stow_hand", "open_gui", "close_gui",
                 "set_silo_auto_send"}
SPACE_ACTIONS = {"create_named_platform", "send_rocket_to_platform", "send_cargo_to_orbit"}


def local_fire_effect(wm,e):
    return ((e.get("type"),e.get("name")) in (("stream","flamethrower-fire-stream"),("fire","fire-flame"))
            and not e.get("force") and wm.surface=="nauvis" and not wm.players
            and not wm.mem.get("shared") and wm.complete and wm.fresh("world","view"))


def foreign(wm):
    # Construction robotics leaves a group of ghosts at a breach. A ghost
    # with our own installation receipt is not a foreign *neighbour*.
    # Actual placement still requires a receipt for that exact project.
    from faiThink.core.registry import slot_key
    receipts = None
    for e in wm.view.get("entities", []):
        # A solo flamethrower's moving stream and ground fires have no construction
        # ownership. Actual burning cells remain blocked separately below.
        if local_fire_effect(wm,e):
            continue
        if (e.get("force") not in ("neutral", "enemy") and e.get("pos")
                and e.get("type") not in ("character", "item-entity", "character-corpse", "resource",
                                           "fish", "tree", "cliff", "simple-entity", "unit",
                                           "construction-robot", "logistic-robot")
                and not e["name"].startswith("crash-site-") and not wm.registry.owns(wm.surface, e)):
            if e["name"] in ("locomotive","cargo-wagon","fluid-wagon"):
                from faiThink.skills.freight import own_carriage
                if own_carriage(wm,e):
                    continue
            if (e.get("ghost") and not e.get("force") and wm.complete and wm.fresh("world")
                    and not wm.players and not wm.mem.get("shared")):
                if receipts is None:
                    receipts = {(key, name) for p in wm.registry.projects.values()
                                if p.get("surface")==wm.surface and p.get("owner")=="self"
                                for key, name in p.get("confirmed", {}).items()}
                if (slot_key(wm.surface, e["pos"]), e["ghost"]) in receipts:
                    continue
            yield e


def can_research(wm):
    policy = wm.cfg["social"]["may_research"]
    return policy is True or (policy == "auto" and not wm.players and wm.fresh("world"))


def may_salvage(wm, entity):
    return entity["name"].startswith("crash-site-") and not wm.mem.get("shared")


def own_corpse(wm):
    """The death event can precede the final position by a few tiles. Require a unique match."""
    corpse = wm.mem.get("corpse")
    if (not corpse or wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("world")
            or corpse["surface"] != wm.surface or not wm.visible(corpse["pos"])
            or not 0 <= wm.tick - corpse["tick"] <= wm.cfg["reflex"]["corpse_timeout_ticks"]):
        return None
    nearby = [e for e in wm.view["entities"] if e.get("type") == "character-corpse" and
              math.dist(corpse["pos"], e["pos"]) <= wm.cfg["reflex"]["corpse_match_tiles"]]
    return nearby[0] if len(nearby) == 1 else None


def own_rebuild(wm, pid, row, name):
    from faiThink.core.registry import slot_key
    p = wm.registry.projects.get(pid, {})
    return bool(row and row.get("ghost") == name and not row.get("force") and p.get("owner")=="self"
                and p.get("surface") == wm.surface and
                p.get("confirmed", {}).get(slot_key(wm.surface, row["pos"])) == name and
                wm.complete and wm.fresh("world") and not wm.players and not wm.mem.get("shared"))


def protected_chunks(wm):
    """Use live, charted territory flags only. None means no reliable boundary."""
    if wm.surface != "vulcanus":
        return set()
    view = wm.view
    if not view.get("territory_checked") or "territory" not in view:
        return None
    return set(map(tuple, view["territory"]))


def may_build(wm, tiles, rebuild=None):
    if not wm.complete or not all(wm.visible(t) for t in tiles):
        return False
    if wm.surface == "vulcanus":
        red = protected_chunks(wm)
        if (red is None or not wm.fresh("view") or
                not {(x//32,y//32) for x,y in tiles} <= set(map(tuple,wm.view["chunks"]))-red):
            return False
    radius = wm.cfg["social"]["keep_distance"]
    for fire in wm.view.get("entities",()):
        if (fire.get("type") in ("fire","stream") and fire.get("pos")
                and any(math.dist(fire["pos"],(x+.5,y+.5))<=2 for x,y in tiles)):
            return False
    for e in foreign(wm):
        if e is rebuild:
            continue
        if any(math.dist(e["pos"], (x+0.5, y+0.5)) < radius for x, y in tiles):
            return False
    for zone in wm.mem.get("forbidden", []):
        if zone["surface"] == wm.surface and any(
                math.dist(zone["pos"], t) <= zone["radius"] for t in tiles):
            return False
    return True


def check(wm, step):
    args, name = step.args, step.name
    if not step.expect or not wm.surface:
        return "missing expectation or surface"
    if step.expect.get("repair_stock"):
        from faiThink.plan.repair_network import permission
        return permission(wm,step)
    if step.expect.get("wall_relay") and name in ("pickup","link_poles"):
        from faiThink.plan.wall_relay import valid
        return None if valid(wm,step) else "wall bypass copper links have not been verified"
    if name=="link_poles" or step.expect.get("kind")=="copper_link":
        from faiThink.skills.wiring import permission
        return permission(wm,step)
    if name=="walk_to" and "fire_at" in args:
        from faiThink.reflex.reflex import running_fire
        if (step.project != "reflex" or step.channel != "do" or step.expect.get("kind") != "near"
                or not 0 < args.get("timeout",0) <= 6 or not running_fire(wm,args["fire_at"])):
            return "retreat fire requires a loaded SMG and a nearby hostile unit"
    if step.expect.get("pack_gate") or step.expect["kind"]=="pack_gate":
        from faiThink.skills.pack_loop import permission
        return permission(wm,step)
    if step.expect.get("steel_gate") or step.expect["kind"]=="steel_gate":
        from faiThink.skills.steel_gate import permission
        return permission(wm, step)
    if name=="prioritize_research":
        from faiThink.plan.siege import rush_research
        allowed=rush_research(wm)
        if (not allowed or allowed.name!=name or step.channel!="do" or step.project!="research"
                or step.args!=allowed.args or step.expect!=allowed.expect):
            return "requires a private queued defence unlock and observed military science in a lab"
        return None
    if name=="put_into_slot":
        from faiThink.skills.productivity import permission
        return permission(wm,step)
    if name=="limit_chest":
        from faiThink.core.registry import slot_key
        p=wm.registry.projects.get(step.project,{})
        e=wm.find(args.get("entity"))
        slots=args.get("slots")
        from faiThink.plan.silo_stock import permitted
        if (step.channel!="do" or not wm.complete or not wm.fresh("view","world")
                or type(slots) is not int or not 1<=slots<=16 or not wm.registry.owns(wm.surface,e)
                or slots>4 and not permitted(wm,p,e,slots)
                or p.get("transport")!="belt" or p.get("surface")!=wm.surface or
                wm.registry.owned[slot_key(wm.surface,e["pos"])]["project"]!=step.project or
                not (e["name"]=="wooden-chest" or (e["name"]=="iron-chest" and p.get("kind")=="pickup")) or
                not any(d.get("limit")==slots and d["item"]==e["name"] and
                        [d["x"],d["y"]]==e["pos"] for d in p.get("parts",[]))):
            return "limit only a verified construction pickup chest"
        return None
    if name=="place" and ("replace_unit" in args or "replaces" in step.expect):
        from faiThink.skills.upgrades import permission
        return permission(wm,step)
    if name == "place_series":
        from faiThink.skills.placement import permission
        return permission(wm, step)
    if name=="place_belt_run":
        from faiThink.skills.belt_runs import permission
        return permission(wm,step)
    if name=="fuel" and ("starter_train" in step.expect or "stationary_train" in args):
        from faiThink.skills.train_order import charge
        order=wm.registry.projects.get(step.project)
        if not order or charge(wm,order)!=step:
            return "unverified locomotive commissioning charge"
        return None
    if name in ("insert","fuel"):
        from faiThink.core.registry import slot_key
        e=wm.find(args["entity"]) if args.get("entity") else None
        owner=wm.registry.owned.get(slot_key(wm.surface,e["pos"]),{}).get("project") if e else None
        if any(wm.registry.projects.get(pid,{}).get("transport")=="belt" for pid in (step.project,owner)):
            contract=wm.registry.projects.get(step.project,{})
            # A loaded rocket has its own cargo inventory. Never put materials
            # into the manufacturing inventory, even via a second contract.
            network=wm.registry.projects.get(contract.get("use_robots"),{})
            construction=(name=="insert" and step.expect.get("construction_material") and
                          network.get("kind")=="logistics" and network.get("id")==owner and e and
                          e.get("pos")==network.get("provider") and e.get("name")=="passive-provider-chest"
                          and contract.get("pasted") and not wm.players and not wm.mem.get("shared"))
            if not construction and not (name=="insert" and step.expect.get("manifest_load") and
                    contract.get("kind")=="silo" and owner==contract.get("site",step.project) and
                    e and e.get("name")=="rocket-silo" and e.get("pos")==contract.get("silo") and
                    e.get("silo_status")=="rocket_ready" and not wm.players and not wm.mem.get("shared")):
                return "production is supplied exclusively by belt"
    if name=="place_tile" and step.channel=="do":
        from faiThink.skills.paving import permitted
        return None if permitted(wm,step) else "outside the verified paving site"
    if step.expect.get("parcel"):
        from faiThink.skills.parcel import permission
        return permission(wm,step)
    if step.expect.get("kind")=="unload":
        from faiThink.skills.unload import permission
        return permission(wm,step)
    if name in ("ride_rocket_to_platform","land_on_planet"):
        from faiThink.skills.passenger import permission
        return permission(wm,step)
    if (wm.registry.projects.get(step.project, {}).get("kind") == "orbital" and
            name in ("add_train_station","remove_train_station","set_schedule_stopped")):
        from faiThink.skills.flight import permission
        return permission(wm,step)
    if (wm.registry.projects.get(step.project, {}).get("kind") == "landing" and
            name in ("set_request", "set_schedule_stopped")):
        from faiThink.skills.landing import permission
        return permission(wm,step)
    if (wm.registry.projects.get(step.project, {}).get("kind") == "orbital" and step.channel == "do" and
            name in ("import_blueprint", "place_blueprint", "stow_hand", "remote_view", "close_remote_view")):
        from faiThink.skills.orbit import permission
        return permission(wm, step)
    p=wm.registry.projects.get(step.project,{})
    if step.expect.get("kind")=="junction":
        from faiThink.skills.rail_connection import permission as permission_junction
        return permission_junction(wm,p,step)
    if step.expect.get("kind")=="retire":
        from faiThink.skills.retire_train import permission as permission_retire
        return permission_retire(wm,p,step)
    if name=="change_train_stop_station":
        from faiThink.skills.rail_recovery import authorized
        return None if authorized(wm,p,step) else "not the verified replacement of a lost stop"
    if p.get("kind")=="rail-network" and (
            step.channel=="do" and name in ("hold","stow_hand") or
            step.channel=="act" and name in ("lay_ground_track","build","add_train_station",
                "set_schedule_stopped","change_train_wait_condition","train_set_wait_condition",
                "set_schedule_record_allow_unloading","add_train_interrupt","set_refuel_interrupt")):
        from faiThink.skills.rail_network import permission
        return permission(wm,p,step)
    from faiThink.skills.freight import project as freight_project
    if ((wm.registry.projects.get(step.project, {}).get("kind") == "rail"
            or freight_project(wm.registry.projects.get(step.project))) and
            ((step.channel == "do" and name in ("hold", "stow_hand")) or
             (step.channel == "act" and name in ("lay_straight_track", "build", "add_train_station",
                                                 "set_schedule_stopped", "change_train_wait_condition")))):
        from faiThink.skills.railway import permission
        return permission(wm, step)
    if not ((step.channel == "do" and name in LOCAL_ACTIONS) or
            (step.channel == "act" and name in SPACE_ACTIONS) or
            (step.channel == "chat" and name == "chat")):
        return "unrecognized game capability"
    if name in SPACE_ACTIONS:
        from faiThink.skills.launch import permission
        return permission(wm, step)
    if name == "research" and not can_research(wm):
        return "permission required for shared research"
    if name == "catch_fish":
        q = args.get("pos")
        if (wm.surface != "nauvis" or not q or not wm.fresh("view") or math.dist(wm.pos, q)>9
                or not any(math.dist(q, point)<3 for point in wm.view.get("fish", []))):
            return "fish out of reach"
    if name == "repair":
        entity = wm.find(args["entity"])
        if (not wm.registry.owns(wm.surface, entity) or
                not entity.get("health") or not wm.stock["repair-pack"] or
                entity.get("type") in ("character", "unit") or entity.get("force")):
            return "repair requires a damaged owned building and repair pack"
    if name == "put_equipment":
        from faiThink.skills.automation import allowed_cell
        if not wm.mem.get("equipped_by_ai") or not allowed_cell(wm, args):
            return "do not modify unverified equipment"
    if name == "equip_armor":
        from faiThink.skills.automation import armor
        from faiThink.skills.military import recovered_armor,recovered_item
        if (step.project=="personal-defense" and args.get("item")==recovered_item(wm)
                and recovered_armor(wm)):
            return None
        if armor(wm) and armor(wm) != wm.mem.get("equipped_by_ai"):
            return "preserve existing armor"
    if name in ("import_blueprint", "place_blueprint", "stow_hand"):
        p = wm.registry.projects.get(step.project)
        if (not p or not p.get("use_robots") or p.get("surface") != wm.surface
                or wm.players or wm.mem.get("shared")):
            return "blueprint must belong to the current solo project"
        if name == "import_blueprint":
            if (wm.me.get("cursor") or wm.me.get("cursor_ghost") or wm.me.get("cursor_record")
                    or wm.frames.get("inv", {}).get("cursor_bp") or p.get("pasted")
                    or hashlib.sha256(args["string"].encode()).hexdigest() != p.get("import_digest")):
                return "blueprint not reviewed or cursor occupied"
        else:
            held = wm.frames.get("inv", {}).get("cursor_bp") or {}
            if not (held.get("label") or "").startswith("faiBuild · "+p["blueprint_sha256"][:16]):
                return "held blueprint does not belong to this project"
        if name == "place_blueprint":
            from faiThink.skills.robots import approved_rows, in_radius, targets
            parts = approved_rows(p)
            if not parts:
                return "no verified project rows"
            hub = wm.at(wm.registry.projects[p["use_robots"]]["hub"])
            if (p.get("pasted") or args != p.get("click") or args.get("mode") != "normal"
                    or args.get("direction") != "north" or step.expect.get("targets") != targets(parts)
                    or not wm.registry.owns(wm.surface, hub) or not in_radius(hub, parts)):
                return "unauthorized duplicate or changed blueprint placement"
            cells = {c for d in parts for c in footprint(d)}
            if not may_build(wm, cells) or any(wm.at([d["x"], d["y"]], ghosts=True) for d in parts):
                return "site no longer empty"
    if name == "place":
        row = wm.at([args["x"], args["y"]], ghosts=True)
        if (row and not own_rebuild(wm, step.project, row, step.expect["name"])) or not may_build(wm, footprint(args), row):
            return "blocked or protected site"
    if name == "pickup" and step.project == "brain" and step.expect.get("kind") == "stock":
        for row in wm.view.get("entities", ()):
            if (row.get("type") == "item-entity" and row.get("item", {}).get("name") == step.expect["item"]
                    and row["pos"] == step.expect["pos"]
                    and args.get("entity") == {"name": row["name"], "pos": row["pos"]}):
                return None
        return "ground item changed or no longer visible"
    if name in ("fuel", "insert", "take", "set_recipe", "pickup", "rotate",
                "set_silo_auto_send", "set_request", "open_gui"):
        e = wm.find(args["entity"])
        if not e:
            return "entity not in view"
        if name=="pickup" and step.expect.get("trunk"):
            from faiThink.skills import rail_transfer
            from faiThink.core.registry import slot_key
            line=wm.registry.projects.get(step.project,{})
            r=line.get("salvage",{}).get(slot_key(wm.surface,e["pos"]))
            if (step.expect["trunk"]!=step.project or step.expect.get("pos")!=e["pos"]
                    or not rail_transfer.valid(wm,line,r,e) or not rail_transfer.delivered(wm,line)):
                return "unverified rail delivery or changed belt"
        if name=="pickup" and step.expect.get("spent_drill"):
            from faiThink.skills.reuse_drills import valid
            from faiThink.core.registry import slot_key
            if (not valid(wm,e,step.project) or e["pos"]!=step.expect.get("pos")
                    or wm.registry.owned[slot_key(wm.surface,e["pos"])]["project"]!=step.expect["spent_drill"]):
                return "drill depletion no longer verified"
        if name=="pickup" and step.expect.get("obstructed_by"):
            from faiThink.skills.blocked_arms import incompatible
            match=incompatible(wm,e)
            if (wm.players or wm.mem.get("shared") or not wm.complete or not wm.fresh("view","world")
                    or not match or match[0]["id"]!=step.project or match[1]["unit"]!=step.expect["destination"]
                    or e["hand"][0]!=step.expect["obstructed_by"]):
                return "inserter or destination has changed"
        if name == "pickup" and e.get("type") == "character-corpse":
            match = own_corpse(wm)
            if match and e["pos"] == match["pos"] and e["name"] == match["name"]:
                return None
            return "unconfirmed corpse"
        if name in ("take", "pickup") and may_salvage(wm, e):
            return None
        if not wm.registry.owns(wm.surface, e):
            return "permission denied for foreign or replaced entity"
    if name == "mine":
        target = args["target"]
        if (q:=args.get("resource_pos")) is not None:
            from faiThink.skills.gather import safe_route
            if (target not in ("stone","coal","iron-ore","copper-ore") or args.get("exact_natural")
                    or q!=step.expect.get("pos") or step.expect.get("item")!=target
                    or not wm.complete or not wm.fresh("view") or not isinstance(q,list) or len(q)!=2
                    or not any([x+.5,y+.5]==q and n>=args.get("count",1) for r in wm.view.get("resources",())
                               if r["name"]==target for x,y,n in r["tiles"])
                    or wm.tile(q)!="." or wm.at(q,ghosts=True) or not safe_route(wm,target)(q)):
                return "ore tile no longer available for safe mining"
            return None
        if step.expect.get("natural"):
            from faiThink.skills.frontier import samples
            name = step.expect["natural"]
            if (wm.surface not in ("vulcanus","fulgora","gleba","aquilo") or not wm.complete
                    or wm.players or wm.mem.get("shared") or args.get("count") != 1
                    or args.get("exact_natural")!=name or target != step.expect["pos"]
                    or (name,target) not in samples(wm,[name])):
                return "not a visible natural sample"
            return None
        if isinstance(target, list):
            natural = wm.view.get("trees", []) + [r[1:3] for r in wm.view.get("rocks", [])]
            if not any(math.dist(t, target) < 0.1 for t in natural) or wm.at(target):
                return "not a visible natural obstacle"
        elif target not in {"wood", "rock", "stone", "iron-ore", "copper-ore", "coal"} and not any(
                r["name"] == target for r in wm.view.get("resources", [])):
            return "unknown mining target"
    if name == "chat":
        text = args["text"].strip()
        if (not wm.cfg["social"]["chat"] or not text or text.startswith("/") or len(text) > 120
                or any(ord(c) < 32 for c in args["text"])):
            return "chat disabled or invalid text"
    if name == "shoot":
        if not isinstance(args.get("target"), list) or not any(
                e[1] in ("unit", "turret", "unit-spawner") and e[2:4] == args["target"]
                for e in wm.view.get("enemies", [])):
            return "target is not a visible hostile game entity"
        if "strafe" in args:
            from faiThink.planners.counter_siege import permits_strafe
            if not args["strafe"] or not permits_strafe(wm,step):
                return "aimed movement no longer clear or covered"
    return None
