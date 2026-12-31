"""skills.py - high-level player skills for the hp daemon.

Every skill is built ONLY from real-client input actions (actions_core encoders, queued through
the daemon's network client) and confirms its effect from the visibility-filtered perception of
the live mirror (hp.perc: self / inv / view / research ...).  No RCON, no console commands.

Run from the CLI:  python hp.py do <skill> '<json args>'      e.g.
    python hp.py do mine '{"target": "iron-ore", "count": 10}'
    python hp.py do place '{"item": "stone-furnace", "x": 10, "y": 4}'
JSON object -> keyword args, list -> positional.  The daemon passes itself as `hp`.
Every skill returns a dict with "ok": true/false (+ "error" / details) and is logged with its
duration to run/<name>/skills.log.

Static game knowledge (recipes, items, technologies, entity sizes, character reach) comes from
client/gamedata.json, made once from the engine's public prototype dump (make_gamedata.py).
"""
import difflib
import functools
import inspect
import json
import math
import os
import re
import threading
import time
import traceback

import actions_core as A
import protoids

HERE = os.path.dirname(os.path.abspath(__file__))

# ============================================================================ static data
_GD = None


def gd():
    global _GD
    if _GD is None:
        with open(os.path.join(HERE, "gamedata.json"), encoding="utf-8") as stream:
            _GD = json.load(stream)
    return _GD


HAND_CATEGORIES = ("crafting", "hand-crafting")
DIRS = {"north": 0, "n": 0, "east": 4, "e": 4, "south": 8, "s": 8, "west": 12, "w": 12,
        "northeast": 2, "southeast": 6, "southwest": 10, "northwest": 14}
FUELS = ["coal", "solid-fuel", "wood", "carbon"]          # preference order for burner fuel


class SkillError(Exception):
    def __init__(self, msg, **info):
        super().__init__(msg)
        self.info = info


class Cancelled(SkillError):
    pass


# ============================================================================ plumbing
def P(hp):
    """prototype ids of the server we are on (from the downloaded map)."""
    path = hp.client.saved_map
    c = getattr(hp, "_skills_pids", None)
    if not c or c[0] != path:
        c = (path, protoids.ProtoIDs(path))
        hp._skills_pids = c
    return c[1]


def log(hp, msg):
    try:
        with open(os.path.join(hp.rundir, "skills.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')} t{hp.mirror_tick}] {msg}\n")
    except OSError:
        pass


class Died(SkillError):
    pass


def check_cancel(hp):
    if getattr(hp, "_skill_cancel", False):
        raise Cancelled("cancelled")
    if dead(hp):
        s = selfp(hp)
        raise Died("character is dead (respawning)", died_at=getattr(hp, "_last_alive_pos", None) or s.get("pos"))


_TLS = threading.local()        # skill nesting depth per thread (a skill stuck in another control-socket
                                # thread must not make every later top-level call look nested)


def _wait_respawn(hp, died_at, timeout=20.0):
    """after a death: wait for the respawn (freeplay ~10 s), report where we are and where the corpse is."""
    end = time.time() + timeout
    while time.time() < end and dead(hp):
        time.sleep(0.3)
    alive = not dead(hp)
    pos = None
    try:
        pos = me(hp) if alive else None
    except SkillError:
        pass
    msg = (f"you DIED at {died_at}" + (f" and respawned at {pos}" if alive else " and are still waiting to respawn") +
           f". Your inventory is in your character-corpse at {died_at}: walk there and mine the corpse "
           f"(do mine {{\"target\": {died_at}}}) to get the items back. Check what killed you (enemies/look) "
           f"before going back; bring a gun + ammo or turrets.")
    try:
        hp.event("skill_died", died_at=died_at, respawned_at=pos, alive=alive)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": False, "died": True, "error": msg, "died_at": died_at, "respawned_at": pos, "alive": alive}


def skill(fn):
    """decorator: timing, logging, uniform result / error dict, cleanup on failure.
    Unknown keyword args are dropped (reported in "warning") instead of failing with a TypeError."""
    sig = inspect.signature(fn)
    params = [p for p in sig.parameters if p != "hp"]
    has_varkw = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())

    @functools.wraps(fn)
    def w(*a, hp=None, **kw):
        if hp is None:
            raise TypeError("skills need the daemon (hp)")
        depth = getattr(_TLS, "depth", 0)
        if depth == 0:
            hp._skill_cancel = False
        _TLS.depth = depth + 1
        t0 = time.time()
        warn = None
        # common naming slips of the model: map synonyms onto the real parameter name
        for a_, b_ in (("entity", "target"), ("target", "entity"), ("recipe", "item"), ("item", "recipe"),
                       ("pos", "near"), ("position", "pos"), ("radius", "max_r"), ("max_radius", "max_r"),
                       ("name", "item"), ("qty", "count"), ("amount", "count"), ("n", "count")):
            if a_ in kw and a_ not in params and b_ in params and b_ not in kw:
                kw[b_] = kw.pop(a_)
        if not has_varkw:
            bad = [k for k in kw if k not in params]
            if bad:
                warn = (f"ignored unknown parameter(s) {bad} for {fn.__name__}; valid parameters: {params}")
                kw = {k: v for k, v in kw.items() if k in params}
            if len(a) > len(params):
                warn = (warn + "; " if warn else "") + f"ignored extra positional args {list(a[len(params):])}"
                a = a[:len(params)]
        # required parameters missing -> clear error for the caller (no TypeError trace)
        req = [p for p, v in sig.parameters.items() if p != "hp" and v.default is v.empty
               and v.kind in (v.POSITIONAL_OR_KEYWORD, v.KEYWORD_ONLY)]
        miss = [p for i, p in enumerate(req) if p not in kw and params.index(p) >= len(a)]
        if miss:
            _TLS.depth = depth
            msg = (f"{fn.__name__}: missing required parameter(s) {miss}; signature {fn.__name__}"
                   f"{str(sig).replace(', hp=None', '')}" + (f" ({warn})" if warn else ""))
            if depth > 0:
                raise SkillError(msg)
            return {"ok": False, "error": msg, "secs": 0.0}
        log(hp, f"{'  ' * depth}> {fn.__name__} {a} {kw}")
        if depth == 0:
            hp._keep_gui_on_error = False
            hp._keep_cursor_on_error = False
        try:
            if not dead(hp):
                try:
                    hp._last_alive_pos = me(hp)
                except SkillError:
                    pass
            r = fn(*a, hp=hp, **kw)
            if not isinstance(r, dict):
                r = {"result": r}
            r.setdefault("ok", True)
        except Died as e:
            if depth == 0:
                cleanup(hp, keep_gui=getattr(hp, "_keep_gui_on_error", False),
                        keep_cursor=getattr(hp, "_keep_cursor_on_error", False))
                r = _wait_respawn(hp, e.info.get("died_at"))
            else:
                r = {"ok": False, "error": str(e), **e.info, "died": True}
        except SkillError as e:
            r = {"ok": False, "error": str(e), **e.info}
            if depth == 0:
                cleanup(hp, keep_gui=getattr(hp, "_keep_gui_on_error", False),
                        keep_cursor=getattr(hp, "_keep_cursor_on_error", False))
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ in ("SkillError", "Died"):
                # same class from a module loaded before a hot reload of skills.py: treat it normally
                r = {"ok": False, "error": str(e), **getattr(e, "info", {})}
                if type(e).__name__ == "Died":
                    r["died"] = True
            else:
                r = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1200:]}
            if depth == 0:
                cleanup(hp, keep_gui=getattr(hp, "_keep_gui_on_error", False),
                        keep_cursor=getattr(hp, "_keep_cursor_on_error", False))
        finally:
            _TLS.depth = depth
        if warn:
            r["warning"] = warn
        r["secs"] = round(time.time() - t0, 1)
        log(hp, f"{'  ' * depth}< {fn.__name__} {json.dumps(r, default=str)[:400]}")
        if depth > 0 and not r.get("ok"):
            exc = Died if r.get("died") else SkillError
            raise exc(f"{fn.__name__}: {r.get('error')}", **{k: v for k, v in r.items() if k not in ("ok", "error", "secs")})
        return r
    w.is_skill = True
    return w


def cleanup(hp, keep_gui=False, keep_cursor=False):
    """release everything a failed skill might have left held (mining, shooting, walking, cursor, GUI).
    keep_gui: skills that edit the open GUI (requests, filters...) leave it open on failure, like a human
    who is told 'not possible' - closing it made the NEXT edit (still seeing the stale 'open' perception)
    land on the character's own requests."""
    try:
        s = hp.perc.get("self") or {}
        acts = [A.stop_mining(), A.change_shooting_state(A.SHOOT_NONE, 0, 0)]
        if s.get("opened_gui_type") not in (None, "none") and not keep_gui:
            acts.append(A.close_gui())
            hp._gui_close_tick = hp.exec_tick_now()     # perception older than this still shows it open
        if s.get("cursor") and not keep_cursor:
            acts.append(A.clear_cursor())
        hp.set_walk(None)
        for x in acts:
            hp.queue(*x)
    except Exception:  # noqa: BLE001
        pass


def send(hp, *acts):
    """queue actions (one closure, in order); returns the tick they execute at (approx.)."""
    t = hp.exec_tick_now()
    for a in acts:
        hp.queue(*a)
    return t


def wait_fresh(hp, tick, kinds=("self",), timeout=6.0):
    """wait until each perception kind was exported at or after `tick`."""
    end = time.time() + timeout
    while time.time() < end:
        if all((hp.perc.get(k) or {}).get("t", -1) >= tick for k in kinds):
            return True
        time.sleep(0.03)
    return False


def do(hp, *acts, kinds=("self",), timeout=6.0):
    """send actions and wait until perception reflects their execution tick."""
    t = send(hp, *acts)
    if not wait_fresh(hp, t + 2, kinds, timeout):
        raise SkillError("perception did not update (mirror stalled?)", exec_tick=t, mirror_tick=hp.mirror_tick)
    own(hp)
    return t


def me(hp):
    t_end = time.time() + 30        # right after a (re)join the mirror needs a few seconds
    while True:
        s = hp.perc.get("self") or {}
        mp = hp.my_pos()
        p = [mp[1], mp[2]] if mp else s.get("pos")
        if p:
            return p
        if time.time() > t_end:
            raise SkillError("no perception of own character yet (reconnecting?) - wait and retry")
        time.sleep(0.5)


def dead(hp):
    s = hp.perc.get("self") or {}
    return s.get("controller") not in (None, "character", "remote", "cutscene") or bool(s.get("ticks_to_respawn"))


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def selfp(hp):
    return hp.perc.get("self") or {}


def cursor(hp):
    return selfp(hp).get("cursor")


def inv_slots(hp, item=None):
    """[(slot0, name, count)] of the main inventory (0-based slot)."""
    main = ((hp.perc.get("inv") or {}).get("main") or {}).get("slots", [])
    return [(r[0] - 1, r[1], r[2]) for r in main if item is None or r[1] == item]


def inv_free(hp):
    return (((hp.perc.get("inv") or {}).get("main") or {}).get("free"))


def full_hint(hp):
    f = inv_free(hp)
    return (" - your inventory is FULL (0 free slots): store surplus in a chest first (place wooden-chest, "
            "insert into it)") if f == 0 else ""


def owned_count(hp, item):
    """main inventory + hand + equipped (armor/guns/ammo): crafted armor/guns go straight into the
    empty equipment slot, so crafting must count those too."""
    inv = hp.perc.get("inv") or {}
    return inv_count(hp, item) + sum(r[2] for k in ("armor", "guns", "ammo")
                                     for r in ((inv.get(k) or {}).get("slots") or []) if r[1] == item)


def inv_count(hp, item):
    n = sum(c for _s, _n, c in inv_slots(hp, item))
    cur = cursor(hp)
    if cur and cur.get("name") == item:
        n += cur.get("count", 0)
    return n


def inventory(hp):
    tot = {}
    for _s, n, c in inv_slots(hp):
        tot[n] = tot.get(n, 0) + c
    cur = cursor(hp)
    if cur:
        tot[cur["name"]] = tot.get(cur["name"], 0) + cur["count"]
    return tot


def carried_inventory(hp):
    """A shift-click can send equipment directly into a character slot."""
    total = inventory(hp)
    inv = hp.perc.get("inv") or {}
    for key in ("ammo", "guns", "armor"):
        for _, name, count, *_ in (inv.get(key) or {}).get("slots") or ():
            total[name] = total.get(name, 0) + count
    return total


def view(hp):
    v = hp.perc.get("view") or {}
    if v.get("entities_extra"):
        # Distant summary rows still occupy their tiles in large factories.
        return dict(v,entities=v.get("entities",[])+v["entities_extra"],entities_extra=[])
    return v


def entities(hp, name=None, etype=None):
    return [e for e in view(hp).get("entities", [])
            if (name is None or e["name"] == name) and (etype is None or e["type"] == etype)]


def own(hp):
    """registry of OUR buildings seen in the live view (unit -> last seen row, 'seen' = tick).
    Entities that are missing from a later view covering their position are dropped."""
    reg = getattr(hp, "_own", None)
    if reg is None:
        reg = hp._own = {}
    v = view(hp)
    if v.get("origin") and v.get("t") != getattr(hp, "_own_t", None):
        hp._own_t = v["t"]
        surf = v.get("surface") or selfp(hp).get("surface", "nauvis")
        x0, y0 = v["origin"]
        W, H = v["size"]
        vis = {tuple(c) for c in v.get("chunks", [])}
        seen = set()
        for e in v.get("entities", []):
            if e.get("force") or not e.get("unit") or e["type"] in ("character", "item-entity", "entity-ghost", "car"):
                continue
            row = dict(e)
            row["seen"] = v["t"]
            row["surface"] = surf
            reg[e["unit"]] = row
            seen.add(e["unit"])
        tby = getattr(hp, "_tree_chunks_by", None)
        if tby is None:
            tby = hp._tree_chunks_by = {}
        tm = hp._tree_chunks = tby.setdefault(surf, {})
        cnt = {}
        for tx, ty in v.get("trees", []):
            k = (math.floor(tx / 32), math.floor(ty / 32))
            cnt[k] = cnt.get(k, 0) + 1
        for k in vis:
            if cnt.get(k):
                tm[k] = cnt[k]
            else:
                tm.pop(k, None)
        for u, e in list(reg.items()):
            ex, ey = e["pos"]
            if u not in seen and e.get("surface", surf) == surf and x0 <= ex < x0 + W and y0 <= ey < y0 + H and                     (math.floor(ex / 32), math.floor(ey / 32)) in vis:
                del reg[u]
    # only buildings on the surface we are looking at (multi-surface: Nauvis, platforms, planets)
    surf = v.get("surface") or selfp(hp).get("surface", "nauvis")
    tby = getattr(hp, "_tree_chunks_by", None)
    if tby is not None:
        hp._tree_chunks = tby.setdefault(surf, {})
    return {u: e for u, e in reg.items() if e.get("surface") == surf}


def entity_size(name, direction=0):
    """(w, h) footprint in tiles of an entity prototype (rotated for E/W)."""
    e = gd()["entities"].get(name) or {}
    cb = e.get("collision_box") or [[-0.4, -0.4], [0.4, 0.4]]
    w = e.get("tile_width") or max(1, math.ceil(cb[1][0] - cb[0][0] - 0.01))
    h = e.get("tile_height") or max(1, math.ceil(cb[1][1] - cb[0][1] - 0.01))
    if direction in (4, 12):
        w, h = h, w
    return w, h


def snap(name, x, y, direction=0):
    """centre position the game uses for an entity of this size placed around (x, y)."""
    w, h = entity_size(name, direction)
    sx = round(x) if w % 2 == 0 else math.floor(x) + 0.5
    sy = round(y) if h % 2 == 0 else math.floor(y) + 0.5
    return sx, sy


def footprint(name, x, y, direction=0):
    """set of tiles covered by the entity centred at (x, y)."""
    w, h = entity_size(name, direction)
    x0, y0 = math.floor(x - w / 2 + 0.01), math.floor(y - h / 2 + 0.01)
    return {(x0 + i, y0 + j) for i in range(w) for j in range(h)}


def drill_has_resource(frame, ent, sx, sy, fp_tiles):
    """Use the mining area, not the smaller collision box. Tiles are indexed by corner."""
    radius = gd()["entities"][ent].get("resource_searching_radius")
    if radius is not None:
        cells = ((x, y) for y in range(math.ceil(sy-radius-.5), math.floor(sy+radius-.5)+1)
                 for x in range(math.ceil(sx-radius-.5), math.floor(sx+radius-.5)+1))
    else:
        cells = fp_tiles
    # Dense patches have a capped list of detailed tiles and an occupancy grid.
    grid = frame.get("resource_grid") or []
    ox, oy = frame.get("origin", (0, 0))
    listed = {(t[0], t[1]) for r in frame.get("resources", []) for t in r["tiles"]}
    return any((x, y) in listed or (0 <= y-oy < len(grid) and
               0 <= x-ox < len(grid[y-oy]) and grid[y-oy][x-ox] == "R") for x,y in cells)


def grid_at(hp, tx, ty):
    """occupancy char of a tile from the live view ('.', '#', 'w', '?') or memory."""
    v = view(hp)
    if v.get("origin"):
        x0, y0 = v["origin"]
        W, H = v["size"]
        i, j = tx - x0, ty - y0
        if 0 <= i < W and 0 <= j < H:
            return v["grid"][j][i]
    surf = selfp(hp).get("surface", "nauvis")
    return "#" if hp.memory.blocked(surf, tx, ty) else "?"


def fluid_at(hp, tx, ty):
    """fluid of the tile (lava / heavy-oil / ammonia / water ...) from the view `fluid_grid`, else None."""
    v = view(hp)
    fg = v.get("fluid_grid")
    if not fg:
        return None
    x0, y0 = v["origin"]
    j, i = ty - y0, tx - x0
    if 0 <= j < len(fg) and 0 <= i < len(fg[j]) and fg[j][i] != ".":
        return (v.get("fluid_legend") or {}).get(fg[j][i], "?")
    return None


def parse_dir(d):
    if d is None:
        return 0
    if isinstance(d, str):
        return DIRS[d.lower()]
    return int(d)


# ---------------------------------------------------------------------- target resolution
def find_entity(hp, spec, near=None, _walked=False):
    """spec: {"name":..,"pos":[x,y]} / [x,y] / "name" -> the entity row from the live view
    (nearest to `near` / me).  If it is not in view but we know where it is (given pos, or one of
    our own buildings remembered by name), walk over there first like a player would, then retry."""
    try:
        return _find_entity(hp, spec, near)
    except SkillError:
        if _walked or selfp(hp).get("controller") not in (None, "character"):
            raise
        name, pos = (spec.get("name"), spec.get("pos") or ([spec["x"], spec["y"]] if "x" in spec else None))            if isinstance(spec, dict) else ((None, list(spec)) if isinstance(spec, (list, tuple)) else (spec, None))
        if not pos and name:
            mine_ = [e for e in own(hp).values() if e["name"] == name]
            if mine_:
                pos = min(mine_, key=lambda e: dist(e["pos"], me(hp)))["pos"]
        if not pos or dist(pos, me(hp)) < 8:
            raise
        log(hp, f"   {spec} not in view: walking there")
        walk_to(pos[0], pos[1], tol=4, hp=hp)
        time.sleep(0.5)
        return _find_entity(hp, spec, near)


FLYING = ("logistic-robot", "construction-robot", "combat-robot", "capture-robot",
          # drawn on top of a silo, not what a click on the silo means
          "rocket-silo-rocket", "rocket-silo-rocket-shadow", "cargo-pod")


def _find_entity(hp, spec, near=None):
    near = near or me(hp)
    ents = view(hp).get("entities", [])
    if isinstance(spec, dict):
        name, pos = spec.get("name"), spec.get("pos") or ([spec["x"], spec["y"]] if "x" in spec else None)
    elif isinstance(spec, (list, tuple)):
        name, pos = None, list(spec)
    elif isinstance(spec, int) or (isinstance(spec, str) and spec.strip().isdigit()):
        u = int(spec)                       # unit_number (as shown by look / state view)
        hit = [e for e in ents if e.get("unit") == u]
        if hit:
            return hit[0]
        raise SkillError(f"entity with unit_number {u} not in view")
    else:
        name, pos = spec, None
    cand = [e for e in ents if (name is None or e["name"] == name) and e["type"] != "character"]
    if pos:
        cand = [e for e in cand if dist(e["pos"], pos) < 1.6]
        # robots flying over a building have the same position: when only a position is given, the
        # thing standing there is meant (name the robot / give its unit number to target a robot)
        if name is None and any(e["type"] not in FLYING and e["name"] not in FLYING for e in cand):
            cand = [e for e in cand if e["type"] not in FLYING and e["name"] not in FLYING]
        cand.sort(key=lambda e: dist(e["pos"], pos))
    else:
        cand.sort(key=lambda e: dist(e["pos"], near))
    if not cand:
        if not ents:
            raise SkillError(f"entity {spec}: perception not ready (just reconnected?) - wait a few seconds, retry")
        alt = sorted((e for e in ents if (name is None or e["name"] == name) and e["type"] != "character"),
                     key=lambda e: dist(e["pos"], pos or near))[:4]
        hint = ("; nearest " + (name or "entities") + ": " + ", ".join(str(e["pos"]) for e in alt)) if alt else             f"; no {name or 'entity'} in view at all"
        raise SkillError(f"entity {spec} not in view (nothing there)" + hint,
                         nearest=[{"name": e["name"], "pos": e["pos"]} for e in alt])
    return cand[0]


# ---------------------------------------------------------------------- name resolution
def _norm(name):
    return str(name).strip().lower().replace("_", "-").replace(" ", "-")


def suggest(name, pool, n=8):
    """closest valid names for a misspelt / invented one (substring matches first, then stem, then difflib)."""
    q = _norm(name)
    pool = list(pool)
    words = [w for w in q.split("-") if len(w) > 2]
    sub = sorted((p for p in pool if q in p or (words and all(w in p for w in words))), key=len)
    stem = sorted((p for p in pool if len(q) >= 6 and q[:max(6, len(q) - 4)] in p), key=len)
    close = difflib.get_close_matches(q, pool, n=n, cutoff=0.6)
    out, seen = [], set()
    for p in close[:2] + sub + stem + close:
        base = re.sub(r"-\d+$", "", p)          # electric-weapons-damage-1..4 -> one entry
        if p not in out and base not in seen:
            out.append(p)
            seen.add(base)
    return out[:n]


def resolve_name(name, pool, kind):
    """exact / normalised name ('Iron Gear Wheel', 'iron_gear_wheel') or a single very close match;
    else SkillError listing the closest valid names."""
    pool = pool if isinstance(pool, (dict, set)) else set(pool)
    if name in pool:
        return name
    q = _norm(name)
    if q in pool:
        return q
    for alt in (q + "s", q[:-1] if q.endswith("s") else None):
        if alt and alt in pool:
            return alt
    close = difflib.get_close_matches(q, list(pool), n=2, cutoff=0.9)
    if len(close) == 1:
        return close[0]
    sug = suggest(name, pool)
    extra = {}
    if kind == "technology":
        # techs that unlock a recipe with that name (the model often names the item it wants)
        T = gd()["technologies"]
        extra = sorted(t for t, v in T.items() if any(q in u or u in q for u in v.get("unlocks", [])))[:6]
    msg = f"unknown {kind} {name!r}"
    if sug:
        msg += f"; did you mean one of {sug}?"
    if extra:
        msg += f" Technologies unlocking matching recipes: {extra}."
    raise SkillError(msg + " Use the exact internal name (lowercase-with-hyphens).", suggestions=sug)


def _safe_fp(e):
    try:
        return footprint(e["name"], e["pos"][0], e["pos"][1], e.get("dir", 0) or 0)
    except Exception:
        return set()


def entity_now(hp, e):
    """fresh row of the same entity (by unit number / position), or None if gone."""
    for x in view(hp).get("entities", []):
        if (e.get("unit") and x.get("unit") == e.get("unit")) or (x["name"] == e["name"] and dist(x["pos"], e["pos"]) < 0.05):
            return x
    return None


# ============================================================================ movement
@skill
def walk_to(x, y, tol=0.6, timeout=180, hp=None, fire_at=None):
    check_cancel(hp)
    x, y = float(x), float(y)
    if fire_at is not None:
        # Space (enemies only), never the force-fire binding. Release even if
        # pathfinding fails or the controller interrupts this short stride.
        if (not isinstance(fire_at, list) or len(fire_at)!=2
                or not all(type(v) in (int,float) and math.isfinite(v) for v in fire_at)
                or dist(me(hp), fire_at)>22 or not 0<float(timeout)<=6):
            raise SkillError("invalid walking shot")
        try:
            send(hp, A.change_shooting_state(A.SHOOT_ENEMIES, *fire_at))
            result = hp.walk(x, y, float(tol), float(timeout))
        finally:
            send(hp, A.change_shooting_state(A.SHOOT_NONE, 0, 0))
        if result["result"] != "arrived" and dist(me(hp),(x,y))>float(tol)+1.5:
            raise SkillError("walk " + result["result"], **result)
        return result
    occ = None
    if grid_at(hp, math.floor(x), math.floor(y)) == "#":
        # target tile is inside a building: stand on the nearest free tile instead (a human can't
        # walk into a machine either)
        occ = next((e["name"] for e in view(hp).get("entities", []) if e.get("type") != "character"
                    and (math.floor(x), math.floor(y)) in _safe_fp(e)), "a building")
        for rad in (1, 2, 3):
            cands = [(math.floor(x) + dx + 0.5, math.floor(y) + dy + 0.5) for dx in range(-rad, rad + 1)
                     for dy in range(-rad, rad + 1)
                     if grid_at(hp, math.floor(x) + dx, math.floor(y) + dy) == "."]
            if cands:
                alt = min(cands, key=lambda c: dist(c, (x, y)))
                log(hp, f"   {x},{y} is inside {occ}: walking to free tile {alt}")
                x, y, tol = alt[0], alt[1], max(float(tol), 0.8)
                break
    r = hp.walk(float(x), float(y), float(tol), float(timeout))
    if occ:
        r["note"] = f"target was inside {occ}; stood on the nearest free tile {[x, y]}"
    if r["result"] in ("imprecise", "timeout"):
        unstick(hp)
        r = hp.walk(float(x), float(y), float(tol), float(timeout))
    if r["result"] == "no_path":
        # target tile solid (building / water) -> nearest free tile; else go halfway and replan
        # (the nearest free tile may be a pocket enclosed by machines: try several)
        cands = sorted({(math.floor(x) + dx + 0.5, math.floor(y) + dy + 0.5) for dx in range(-4, 5)
                        for dy in range(-4, 5) if grid_at(hp, math.floor(x) + dx, math.floor(y) + dy) == "."},
                       key=lambda c: dist(c, (x, y)))
        for alt in cands[:6]:
            log(hp, f"   no path to {x},{y}: trying free tile {alt}")
            r = hp.walk(float(alt[0]), float(alt[1]), max(float(tol), 1.0), float(timeout))
            if r["result"] != "no_path":
                r["note"] = f"no path to the exact spot; went to free tile {list(alt)}"
                break
        if r["result"] == "no_path":
            # dense base: the nearest tile we can really reach (BFS) within working distance of the target
            alt = reachable_spot(hp, lambda c: dist(c, (x, y)) <= max(float(tol), 4.0))
            if alt:
                log(hp, f"   no path to {x},{y}: reachable free tile {alt} is close enough")
                r = hp.walk(float(alt[0]), float(alt[1]), 0.6, float(timeout))
                if r["result"] != "no_path":
                    r["note"] = f"{x},{y} is walled in; stood on the nearest reachable tile {list(alt)}"
        if r["result"] == "no_path":
            p = me(hp)
            mid = ((p[0] + x) / 2, (p[1] + y) / 2)
            log(hp, f"   no path to {x},{y}: going halfway {mid} first")
            r1 = hp.walk(mid[0], mid[1], 3.0, float(timeout))
            if r1["result"] in ("arrived", "imprecise"):
                r = hp.walk(float(x), float(y), max(float(tol), 1.0), float(timeout))
    if r["result"] == "imprecise" and dist(me(hp), (x, y)) <= max(float(tol), 1.5):
        r["result"] = "arrived"
    elif r["result"] in ("imprecise", "timeout") and dist(me(hp), (x, y)) <= max(float(tol), 4.0):
        # close enough for anything done by hand (build/open reach is 10 tiles): don't fail the turn
        r["note"] = f"stopped {dist(me(hp), (x, y)):.1f} tiles from the target (crowded spot); close enough to work"
        r["result"] = "arrived"
    if r["result"] != "arrived":
        hint = {"no_path": "the target is enclosed or across water; pick another spot (see map) or walk "
                           "around in steps"}.get(r["result"], "")
        raise SkillError(f"walk {r['result']}" + (f": {hint}" if hint else ""), **r)
    return r


def unstick(hp):
    """wedged between buildings: step 1.5 tiles to the free side (tries 8 directions)."""
    p = me(hp)
    best = None
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
        tx, ty = p[0] + dx * 1.5, p[1] + dy * 1.5
        free = sum(grid_at(hp, math.floor(tx + ax), math.floor(ty + ay)) == "." for ax in (-0.3, 0.3) for ay in (-0.3, 0.3))
        if free == 4 and grid_at(hp, math.floor(p[0] + dx * 0.7), math.floor(p[1] + dy * 0.7)) == ".":
            best = (tx, ty)
            break
    if best:
        log(hp, f"   unstick -> {best}")
        hp.walk(best[0], best[1], 0.3, 5)


def entity_box(name, pos, direction=0):
    """collision box (x0, y0, x1, y1) of an entity at pos (rotated for E/W)."""
    e = gd()["entities"].get(name) or {}
    cb = e.get("collision_box") or [[-0.4, -0.4], [0.4, 0.4]]
    (ax, ay), (bx, by) = cb[:2]
    if direction in (4, 12):
        ax, ay, bx, by = -by, ax, -ay, bx
        ax, bx = min(ax, bx), max(ax, bx)
        ay, by = min(ay, by), max(ay, by)
    return pos[0] + ax, pos[1] + ay, pos[0] + bx, pos[1] + by


def nearest_on_box(box, p):
    return [min(max(p[0], box[0]), box[2]), min(max(p[1], box[1]), box[3])]


def reachable_spot(hp, ok, limit=12000):
    """BFS over the walk grid from the player: nearest tile centre that the player can really walk to and for
    which ok((x, y)) holds.  Belts are walkable ('.'), buildings are not.  None if there is none in view."""
    from collections import deque
    p = me(hp)
    s0 = (math.floor(p[0]), math.floor(p[1]))
    seen, q = {s0}, deque([s0])
    while q and len(seen) < limit:
        t = q.popleft()
        c = (t[0] + 0.5, t[1] + 0.5)
        if ok(c) and (t == s0 or grid_at(hp, *t) == "."):
            return c
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (t[0] + dx, t[1] + dy)
            if n not in seen and grid_at(hp, *n) == ".":
                seen.add(n)
                q.append(n)
    return None


@skill
def approach(target, reach=None, kind="entity", hp=None):
    """Walk until within `reach` of target ([x,y] or entity spec). kind: entity (reach 10),
    resource (2.7), build (10).  Distances are measured to the entity's box (like the engine),
    with a safety margin below the character's live reach values."""
    s = selfp(hp)
    if s.get("controller") == "remote":
        # remote view / platform hub: GUIs and ghost building work at any distance, there is no body
        # to move (see hpd.walk 'on_platform').
        return {"pos": me(hp), "d": None, "walked": False, "remote": True}
    if isinstance(target, (list, tuple)) and len(target) == 2 and all(isinstance(v, (int, float)) for v in target):
        tp = [float(target[0]), float(target[1])]
        box = (tp[0], tp[1], tp[0], tp[1])
    else:
        try:
            e = find_entity(hp, target)
        except SkillError:
            if not (isinstance(target, dict) and target.get("pos") and target.get("name")):
                raise
            e = target                  # remembered building out of view: walk to where it was
        tp = e["pos"]
        box = entity_box(e["name"], tp, e.get("dir") or 0)
    if reach is None:
        base = {"resource": s.get("resource_reach") or 2.7, "build": s.get("build_distance") or 10}.get(
            kind, s.get("reach") or 10)
        reach = max(1.2, base - 0.9) if kind == "resource" else min(base - 2.0, 6.0)
    p = me(hp)
    d = dist(p, nearest_on_box(box, p))
    if d <= reach:
        return {"pos": p, "d": round(d, 2), "walked": False}
    r = {"result": None}
    for attempt in range(3):
        check_cancel(hp)
        goal = nearest_on_box(box, p)
        r = hp.walk(goal[0], goal[1], float(reach) * 0.85, 120)
        p = me(hp)
        d = dist(p, nearest_on_box(box, p))
        if d <= reach:
            return {"pos": p, "d": round(d, 2), "walked": True, "walk": r["result"]}
        if r["result"] in ("cancelled",):
            break
        if r["result"] == "no_path":
            # the box side we aimed at is walled in: try other free tiles within reach of the box
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            R = int(reach) + 2
            cands = []
            for dx in range(-R, R + 1):
                for dy in range(-R, R + 1):
                    tx, ty = math.floor(cx) + dx, math.floor(cy) + dy
                    c = (tx + 0.5, ty + 0.5)
                    if grid_at(hp, tx, ty) == "." and dist(c, nearest_on_box(box, c)) <= reach * 0.9:
                        cands.append(c)
            cands.sort(key=lambda c: dist(c, p))
            # a dense base walls most of those tiles in: first the nearest one we can really walk to (BFS)
            via = reachable_spot(hp, lambda c: dist(c, nearest_on_box(box, c)) <= reach * 0.9)
            if via:
                cands = [via] + [c for c in cands if c != via]
            for c in cands[:6]:
                r = hp.walk(c[0], c[1], 0.5, 60)
                p = me(hp)
                d = dist(p, nearest_on_box(box, p))
                if d <= reach:
                    return {"pos": p, "d": round(d, 2), "walked": True, "walk": r["result"], "via": c}
            break
    raise SkillError(f"could not get within {reach:.1f} of {tp}: no reachable free tile next to it "
                     "(it is walled in by buildings/water; clear a gap or use a closer free spot)",
                     pos=p, d=round(d, 2), walk=r.get("result"))


def step_out_of(hp, tiles, toward=None):
    """if the character stands on any of `tiles` (or touches them), walk to a free spot next to them."""
    p = me(hp)
    near = any(abs(p[0] - (tx + 0.5)) < 0.5 + 0.35 and abs(p[1] - (ty + 0.5)) < 0.5 + 0.35 for tx, ty in tiles)
    if not near:
        return
    xs = [t[0] for t in tiles]; ys = [t[1] for t in tiles]
    cands = []
    for cx in range(min(xs) - 2, max(xs) + 3):
        for cy in range(min(ys) - 2, max(ys) + 3):
            if (cx, cy) in tiles or grid_at(hp, cx, cy) not in ".?":
                continue
            if min(xs) - 1 <= cx <= max(xs) + 1 and min(ys) - 1 <= cy <= max(ys) + 1:
                continue
            cands.append((dist(p, (cx + 0.5, cy + 0.5)), cx + 0.5, cy + 0.5))
    if cands:
        cands.sort()
        hp.walk(cands[0][1], cands[0][2], 0.3, 20)


# ============================================================================ cursor
# items with spoil_ticks (engine --dump-data, 2.1.26 + Space Age): their stacks carry an item_number
# (spoil state), so a plain id signature is refused exactly like for ammo/armor (raw-fish verified)
SPOILABLE = {'agricultural-science-pack', 'bioflux', 'biter-egg', 'captive-biter-spawner', 'copper-bacteria',
             'iron-bacteria', 'jelly', 'jellynut', 'nutrients', 'pentapod-egg', 'raw-fish', 'yumako', 'yumako-mash'}


def sigkw(hp, item):
    """item signature kwargs for cursor/stack actions.  Stacks with per-stack data (ammo: partly used
    magazine, armor, vehicles, spoilable items...) refuse a plain id signature: use the engine's
    'no signature' form."""
    if item in SPOILABLE or (gd()["items"].get(item) or {}).get("type") in ("ammo", "armor", "item-with-entity-data", "item-with-inventory",
                                                       "spidertron-remote", "repair-tool", "blueprint",
                                                       "blueprint-book", "deconstruction-item", "upgrade-item",
                                                       "item-with-tags", "selection-tool"):
        return {"item_id": 0, "item_number": A.NO_SIGNATURE}
    return {"item_id": P(hp).item[item]}


def pick_to_cursor(hp, item):
    """put a stack of `item` into the hand like a human: open inventory (E), click the slot,
    close.  Picks the largest stack."""
    cur = cursor(hp)
    if cur and cur.get("name") == item:
        return cur
    if cur:
        do(hp, A.clear_cursor(), kinds=("self", "inv"))
    sl = sorted(inv_slots(hp, item), key=lambda r: -r[2])
    if not sl:
        raise SkillError(f"no {item} in inventory", inventory=inventory(hp))
    slot = sl[0][0]
    do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(slot), **sigkw(hp, item)), A.close_gui(), kinds=("self", "inv"))
    cur = cursor(hp)
    t_end = time.time() + 1.5   # allow several fresh self frames before retrying
    while not (cur and cur.get("name") == item) and time.time() < t_end:
        wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self",), 2)
        cur = cursor(hp)
    if not (cur and cur.get("name") == item):
        log(hp, f"   pick {item}: cursor still {cur}; trying once more")
        sl = sorted(inv_slots(hp, item), key=lambda r: -r[2])
        # A recovered building can be damaged. The ordinary item-id
        # signature is then insufficient. Recheck the actual player slot,
        # click it as a stack with per-stack data and verify the hand again.
        if sl and not cur:
            do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(sl[0][0]), 0,
               item_number=A.NO_SIGNATURE), A.close_gui(), kinds=("self", "inv"))
        t_end = time.time() + 1.5
        cur = cursor(hp)
        while not (cur and cur.get("name") == item) and time.time() < t_end:
            wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self",), 2)
            cur = cursor(hp)
    if not cur or cur.get("name") != item:
        raise SkillError(f"could not pick {item} into the cursor" + full_hint(hp), cursor=cur)
    return cur


def clear_hand(hp):
    if cursor(hp):
        do(hp, A.clear_cursor(), kinds=("self", "inv"))


# ============================================================================ mining
def _resource_tiles(hp, name):
    for r in view(hp).get("resources", []):
        if r["name"] == name:
            return r["tiles"]
    return []


def _mine_candidates(hp, target):
    """[(kind, pos, label)] of visible things to mine for target, nearest first."""
    p = me(hp)
    out = []
    if isinstance(target, (list, tuple)):
        return _pos_candidates(hp, [float(target[0]), float(target[1])])
    t = target.lower()
    v = view(hp)
    if t in ("wood", "tree", "trees"):
        out = [("tree", tr, "tree") for tr in v.get("trees", [])]
    elif t in ("rock", "rocks"):
        out = [("rock", [r[1], r[2]], r[0]) for r in v.get("rocks", [])]
    else:
        tiles = _resource_tiles(hp, t)
        # skip tiles covered by our buildings (drills); avoid nearly mined-out edge tiles
        out = [("resource", [x + 0.5, y + 0.5], t, a) for x, y, a in tiles if grid_at(hp, x, y) != "#"]
        rich = [c for c in out if c[3] >= 40]
        out = [c[:3] for c in (rich or out)]
        if t == "stone":   # rocks give stone in bulk (20-50 per rock)
            out += [("rock", [r[1], r[2]], r[0]) for r in v.get("rocks", []) if dist(p, (r[1], r[2])) < 30]
        if t == "coal":
            out += [("rock", [r[1], r[2]], r[0]) for r in v.get("rocks", []) if r[0] == "huge-rock" and dist(p, (r[1], r[2])) < 30]
        if not out:   # an entity by name (Gleba plants: yumako-tree, jellystem; anything minable in view)
            out = [("tree", list(e["pos"]), t) for e in v.get("entities", []) if e["name"] == t]
    # walking cost dominates: rocks count as "closer" (bulk yield)
    out.sort(key=lambda c: dist(p, c[1]) - (25 if c[0] == "rock" else 0))
    return out


NOT_MINABLE_TYPES = ("character", "item-entity", "entity-ghost", "tile-ghost", "resource", "cliff", "fish")


def _pos_candidates(hp, tp, radius=2.0):
    """a position target is rarely exactly on something: snap to the nearest minable thing within
    `radius` tiles (tree, rock, building/corpse, resource tile), nearest first."""
    v = view(hp)
    c = []
    for tr in v.get("trees", []):
        c.append(("tree", list(tr), "tree"))
    for r in v.get("rocks", []):
        c.append(("rock", [r[1], r[2]], r[0]))
    for e in v.get("entities", []):
        if e["type"] not in NOT_MINABLE_TYPES and (not e.get("force") or e["type"] == "character-corpse"):
            c.append(("pos", list(e["pos"]), e["name"]))
    for r in v.get("resources", []):
        for x, y, _a in r["tiles"]:
            if abs(x + 0.5 - tp[0]) <= radius and abs(y + 0.5 - tp[1]) <= radius:
                c.append(("resource", [x + 0.5, y + 0.5], r["name"]))
    c = [x for x in c if dist(x[1], tp) <= radius]

    def rank(x):
        d = dist(x[1], tp)
        if x[0] == "resource":
            return 2 if d <= 0.75 else 4          # the ore tile the point is on / ore nearby
        if d <= 0.7:
            return 0                              # pointed right at it
        return 1 if x[0] in ("tree", "rock") else 3   # natural things before our own buildings
    c.sort(key=lambda x: (rank(x), dist(x[1], tp)))
    return c


def _product_of(target, kind):
    if kind == "tree":
        return "wood"
    if kind == "rock":
        return "stone"
    if isinstance(target, str) and (gd()["entities"].get(target.lower()) or {}).get("mines_to"):
        mt = gd()["entities"][target.lower()]["mines_to"]          # str (ore) or list (plant -> fruit)
        return mt if isinstance(mt, str) else mt[0]
    if isinstance(target, str):
        return {"tree": "wood", "trees": "wood", "rock": "stone", "rocks": "stone"}.get(target.lower(), target.lower())
    return None


@skill
def mine(target="iron-ore", count=1, timeout=600, hp=None, exact_natural=None, resource_pos=None):
    """Mine by hand until `count` more of the product are in the inventory.
    target: resource name (iron-ore, copper-ore, coal, stone, uranium-ore), "wood"/"tree", "rock",
    or [x, y] (whatever is there: resource tile, tree, rock, or our own building -> picked up).
    Uses the nearest target visible on screen (errors if none), walks within reach, selects
    it (mouse hover) + BeginMining, holds until enough / the target is gone, then StopMining."""
    if resource_pos is not None and (not isinstance(resource_pos,(list,tuple)) or len(resource_pos)!=2
            or target not in ("coal","stone","iron-ore","copper-ore") or exact_natural):
        raise SkillError("resource_pos requires a raw ore name and a tile centre")
    if exact_natural and (not isinstance(target,(list,tuple)) or count!=1):
        raise SkillError("exact_natural requires a position and a single target")
    t_end = time.time() + timeout
    clear_hand(hp)
    product = _product_of(target, None)
    start = inventory(hp)
    got = lambda: (sum(inventory(hp).values()) - sum(start.values())) if product is None else inv_count(hp, product) - start.get(product, 0)  # noqa: E731
    bad = set()
    unreachable = []
    mined_targets = 0
    drift_retry = False
    while got() < count:
        check_cancel(hp)
        if time.time() > t_end:
            raise SkillError("timeout", got=got())
        cands = [c for c in _mine_candidates(hp, target) if (round(c[1][0], 1), round(c[1][1], 1)) not in bad]
        if resource_pos is not None:
            cands = [("resource",[x+.5,y+.5],target) for x,y,n in _resource_tiles(hp,target)
                     if n>0 and [x+.5,y+.5]==list(resource_pos) and grid_at(hp,x,y)=="."
                     and (x+.5,y+.5) not in bad]
            if not cands:
                message = "cannot stay within reach of chosen ore" if bad else "chosen ore tile no longer available"
                raise SkillError(message, got=got())
        if exact_natural:
            cands = [c for c in cands if c[2]==exact_natural and dist(c[1],target)<0.05]
            if not cands:
                cands = [("tree",[x,y],n) for n,x,y in view(hp).get("named_trees",[])
                         if n==exact_natural and dist((x,y),target)<0.05
                         and (round(x,1),round(y,1)) not in bad]
            if not cands:
                cands = [("tree",e["pos"],exact_natural) for e in view(hp).get("entities",[])
                         if e.get("name")==exact_natural and e.get("force") in ("neutral",None)
                         and e.get("type") in ("tree","simple-entity","plant") and dist(e["pos"],target)<0.05
                         and not e.get("ghost") and not e.get("grown_in")
                         and (round(e["pos"][0],1),round(e["pos"][1],1)) not in bad]
        if not cands:
            if isinstance(target, (list, tuple)):
                raise SkillError(f"nothing minable within 2 tiles of {list(target)} (already mined, or a typo). "
                                 f"Use a name instead (mine {{\"target\": \"iron-ore\"|\"wood\"|\"stone\"|\"coal\"}}) "
                                 f"or take exact positions from look.", got=got())
            raise SkillError(f"nothing to mine for {target} in view"
                             + (f" ({len(unreachable)} targets were unreachable: {unreachable[:4]})" if unreachable else "")
                             + "; walk elsewhere and retry", got=got(), unreachable=unreachable)
        kind, tp, label = cands[0]
        reach_kind = "resource" if kind == "resource" else "entity"
        # Selection range exceeds the reliable mining range for large rocks.
        # Count the stone itself, even if a craft completes on this tick.
        if exact_natural and kind == "rock":
            product = "stone"
        try:
            reach = 2.5 if exact_natural and kind == "rock" else 6.0 if exact_natural else (
                None if reach_kind == "resource" else 3.0)
            if drift_retry and resource_pos is not None:
                # Stand on the clear tile after a conveyor carried the
                # character away from the edge of resource reach.
                reach = 0.55
            approach(tp, kind=reach_kind, reach=reach, hp=hp)
        except (Died, Cancelled):
            raise
        except SkillError as e:
            # unreachable (water / cliff / buildings in the way): skip it, try the next candidate
            bad.add((round(tp[0], 1), round(tp[1], 1)))
            unreachable.append(tp)
            log(hp, f"   unreachable {label} at {tp}: {e}")
            if len(unreachable) >= 6 and mined_targets == 0:
                raise SkillError(f"{len(unreachable)} {target} targets in a row were unreachable (water/cliffs?): "
                                 f"{unreachable[:6]}. Walk somewhere else and retry.",
                                 got=got(), unreachable=unreachable)
            continue
        before = got()
        if exact_natural or resource_pos is not None:
            do(hp,A.selected_entity_changed(*tp),kinds=("self",))
            selected = selfp(hp).get("selected")
            if not selected or selected[0]!=(exact_natural or target) or dist(selected[1],tp)>0.05:
                raise SkillError("natural target changed before mining")
        t_sel = do(hp, A.selected_entity_changed(tp[0], tp[1]), A.begin_mining(), kinds=("self",))
        sel = selfp(hp).get("selected")
        for _retry in range(2):         # the hover can trail the walk/export by a period: re-check, re-hover once
            if sel:
                break
            wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self",), 2)
            sel = selfp(hp).get("selected")
            if not sel and _retry == 0:
                do(hp, A.selected_entity_changed(tp[0], tp[1]), A.begin_mining(), kinds=("self",))
                sel = selfp(hp).get("selected")
        if not sel:
            bad.add((round(tp[0], 1), round(tp[1], 1)))
            send(hp, A.stop_mining())
            log(hp, f"   nothing selected at {tp} ({label})")
            continue
        # hold the button: watch the inventory; give up on this target when it stops paying
        mt = (gd()["entities"].get(sel[0]) or {}).get("mining_time") or 1
        speed = 0.5
        stall = max(4.0, mt / speed * 2.5 + 2)
        last_gain, last_n = time.time(), got()
        while True:
            check_cancel(hp)
            time.sleep(0.25)
            n = got()
            if n >= count:
                break
            if n > last_n:
                last_gain, last_n = time.time(), n
            if kind == "resource":
                if (resource_pos is not None and not drift_retry and
                        dist(me(hp),tp) > (selfp(hp).get("resource_reach") or 2.7) + .2):
                    drift_retry = True
                    break
                sl = selfp(hp).get("selected")
                if not sl or dist(sl[1], tp) > 0.6:
                    break                       # tile mined out
            if kind in ("tree", "rock", "pos") and n > before:
                s = selfp(hp)
                if not s.get("selected") or s["selected"][0] != sel[0] or dist(s["selected"][1], sel[1]) > 0.1:
                    break                       # entity gone (mined out)
            if time.time() - last_gain > stall:
                bad.add((round(tp[0], 1), round(tp[1], 1)))
                log(hp, f"   no progress on {sel} for {stall:.0f}s")
                break
            if time.time() > t_end:
                break
        kinds = ("self", "inv", "view") if exact_natural else ("self", "inv")
        do(hp, A.stop_mining(), kinds=kinds)
        mined_targets += 1
    send(hp, A.selected_entity_cleared())
    return {"product": product, "got": got(), "targets": mined_targets, "inventory": inventory(hp)}


@skill
def repair(entity, timeout=8, hp=None):
    """Use a repair pack on one damaged building. Confirm actual HP gain."""
    e = find_entity(hp, entity)
    if e.get("ghost") or e.get("force") or not e.get("health"):
        raise SkillError("need a damaged, friendly building in view")
    approach(e, hp=hp)
    pick_to_cursor(hp, "repair-pack")
    try:
        row = entity_now(hp, e)
        if not row or row.get("unit") != e.get("unit"):
            raise SkillError("repair target changed")
        before = row.get("health")
        if before is None:
            return {"full": True}
        point = click_point(hp, row)
        avoided = None
        end = time.monotonic() + min(12, timeout)
        while time.monotonic() < end:
            check_cancel(hp)
            do(hp, A.selected_entity_changed(*point), A.start_repair(*point), kinds=("view", "self"))
            selected = selfp(hp).get("selected")
            if (selected and len(selected)==2 and isinstance(selected[1], list)
                    and len(selected[1])==2 and dist(selected[1],e["pos"])>.1 and selected!=avoided):
                avoided = selected
                point = click_point(hp, e, avoid=selected)
            row = entity_now(hp, e)
            if not row or row.get("unit") != e.get("unit"):
                raise SkillError("repair target lost")
            if row.get("health") is None or row["health"] >= row.get("max_health", float("inf")):
                return {"full": True, "before": before}
            if (cursor(hp) or {}).get("name") != "repair-pack":
                break
        if row.get("health", 0) <= before:
            raise SkillError("repair made no progress")
        return {"before": before, "health": row["health"]}
    finally:
        do(hp, A.selected_entity_cleared(), A.clear_cursor(), kinds=("self", "inv"))


@skill
def catch_fish(pos, hp=None):
    """Catch a moving fish from the bank, checking the target on each frame."""
    clear_hand(hp)
    before = inv_count(hp, "raw-fish")
    end = time.monotonic()+4
    try:
        while time.monotonic() < end:
            check_cancel(hp)
            if inv_count(hp, "raw-fish") > before:
                return {"caught": inv_count(hp, "raw-fish")-before}
            fish = view(hp).get("fish") or []
            target = min(fish, key=lambda q: dist(pos,q), default=None)
            if not target or dist(pos,target)>3 or dist(me(hp),target)>9:
                break
            pos = target
            do(hp, A.selected_entity_changed(*pos), A.begin_mining(), kinds=("view", "inv"))
    finally:
        do(hp, A.stop_mining(), A.selected_entity_cleared(), kinds=("self", "inv"))
    if inv_count(hp, "raw-fish") <= before:
        raise SkillError("fish left fishing range")
    return {"caught": inv_count(hp, "raw-fish")-before}


@skill
def pickup(entity, hp=None):
    """Mine (pick up) a building / vehicle / item on the ground (hold right mouse button on it): entity spec {name,pos} / [x,y] / unit_number / name."""
    e = find_entity(hp, entity)
    proto = gd()["entities"].get(e["name"])
    if proto is not None and proto.get("mining_time") is None:
        raise SkillError(f"{e['name']} cannot be mined by hand (the game has no mining result for it); "
                         "it can only be destroyed")
    clear_hand(hp)
    approach(e, hp=hp)
    before = inv_count(hp, e["name"])
    do(hp, A.selected_entity_changed(*click_point(hp, e)), A.begin_mining())
    t_end = time.time() + 10
    while time.time() < t_end:
        time.sleep(0.25)
        wait_fresh(hp, hp.mirror_tick or 0, ("view", "inv"), 2)
        if entity_now(hp, e) is None:
            break
    do(hp, A.stop_mining(), A.selected_entity_cleared(), kinds=("self", "inv"))
    if entity_now(hp, e) is not None:
        raise SkillError(f"{e['name']} still there")
    return {"picked": e["name"], "pos": e["pos"], "count_before": before, "count_now": inv_count(hp, e["name"])}


# ============================================================================ crafting
def unlocked_recipes(hp):
    G = gd()
    rf = hp.perc.get("research_full") or {}
    done = set(rf.get("researched") or [])
    out = {n for n, r in G["recipes"].items() if r["enabled"]}
    for t in done:
        out.update((G["technologies"].get(t) or {}).get("unlocks", []))
    return out


def hand_craftable(name):
    r = gd()["recipes"].get(name)
    return bool(r) and (r["category"] in HAND_CATEGORIES or any(c in HAND_CATEGORIES for c in r.get("additional_categories", [])))


def recipe_for(item):
    G = gd()["recipes"]
    if item in G and any(p["name"] == item for p in G[item]["results"]):
        return item
    for n, r in G.items():
        if hand_craftable(n) and any(p["name"] == item for p in r["results"]) and len(r["results"]) == 1:
            return n
    return None


def plan_craft(hp, recipe, count, have=None, unlocked=None, depth=0):
    """what the game's hand crafting will do: use inventory, craft missing intermediates.
    Returns (raw_missing dict, seconds, steps list)."""
    G = gd()["recipes"]
    have = dict(inventory(hp)) if have is None else have
    unlocked = unlocked_recipes(hp) if unlocked is None else unlocked
    r = G[recipe]
    missing, secs, steps = {}, r["energy"] * count, []
    for ing in r["ingredients"]:
        if ing["type"] != "item":
            missing[ing["name"]] = missing.get(ing["name"], 0) + ing["amount"] * count
            continue
        need = ing["amount"] * count
        use = min(have.get(ing["name"], 0), need)
        have[ing["name"]] = have.get(ing["name"], 0) - use
        need -= use
        if need <= 0:
            continue
        sub = recipe_for(ing["name"])
        if sub and depth < 6 and hand_craftable(sub) and sub in unlocked:
            amt = next(p["amount"] for p in G[sub]["results"] if p["name"] == ing["name"])
            k = math.ceil(need / amt)
            m2, s2, st2 = plan_craft(hp, sub, k, have, unlocked, depth + 1)
            have[ing["name"]] = have.get(ing["name"], 0) + k * amt - need
            for kk, vv in m2.items():
                missing[kk] = missing.get(kk, 0) + vv
            secs += s2
            steps += st2
        else:
            missing[ing["name"]] = missing.get(ing["name"], 0) + need
    steps.append((recipe, count))
    return missing, secs, steps


def missing_text(missing):
    """'iron-plate 10 (smelt iron-ore in a furnace), stone 5 (mine it)' - what to gather, and how."""
    G = gd()["recipes"]
    out = []
    for k, v in missing.items():
        r = G.get(k)
        how = ""
        if r and r["category"] == "smelting":
            how = " (smelt " + "/".join(i["name"] for i in r["ingredients"]) + " in a furnace)"
        elif r is None or not any(p["name"] == k for p in r["results"]):
            src = next((n for n, rr in G.items() if not n.endswith("-recycling") and rr.get("enabled") is not None and
                        any(p["name"] == k for p in rr["results"]) and len(rr["results"]) == 1), None)
            how = " (mine it)" if src is None else f" (made by recipe {src}, category {G[src]['category']})"
        elif not hand_craftable(k):
            how = f" (needs a machine: {r['category']})"
        else:
            how = " (craft it / not unlocked?)"
        out.append(f"{k} {v:g}{how}")
    return ", ".join(out)




@skill
def craft(recipe, count=1, wait=True, timeout=None, hp=None):
    """Hand-craft `count` x recipe (intermediates are crafted automatically by the game, as for
    a human).  Checks recipe unlocked / hand-craftable / ingredients first; wait=True blocks until
    the products are in the inventory."""
    G = gd()["recipes"]
    if recipe not in G:
        rr = recipe_for(recipe) or recipe_for(_norm(recipe))
        if not rr:
            pool = {n for n in G if not n.endswith("-recycling")}
            rr = resolve_name(recipe, pool | set(gd()["items"]), "recipe/item")
            rr = rr if rr in G else recipe_for(rr)
            if not rr:
                raise SkillError(f"no hand recipe makes {recipe}")
        recipe = rr
    if not hand_craftable(recipe):
        raise SkillError(f"{recipe} cannot be crafted by hand (category {G[recipe]['category']})")
    if recipe not in unlocked_recipes(hp):
        techs = [t for t, v in gd()["technologies"].items() if recipe in v.get("unlocks", [])]
        raise SkillError(f"{recipe} is not unlocked yet: research {techs} first (do research)", unlocked_by=techs)
    missing, secs, steps = plan_craft(hp, recipe, int(count))
    if missing:
        raise SkillError(f"missing ingredients for {count} {recipe}: {missing_text(missing)}", missing=missing)
    # multi-product recipes (yumako-processing: seed is a 2 % chance): track the biggest item result
    prod = max((r for r in G[recipe]["results"] if r.get("type", "item") == "item"), key=lambda r: r["amount"],
               default=G[recipe]["results"][0])
    before = owned_count(hp, prod["name"])
    def queued():
        return sum(q[1] for q in (selfp(hp).get("crafting_queue") or []) if q[0] == recipe and not q[2])
    q0 = queued()
    do(hp, A.craft(P(hp).recipe[recipe], int(count)), kinds=("self", "inv"))
    t_acc = time.time() + 5     # the self/inv export can trail the craft by a couple of periods
    while queued() <= q0 and owned_count(hp, prod["name"]) <= before and time.time() < t_acc:
        wait_fresh(hp, (hp.mirror_tick or 0) + 10, ("self", "inv"), 2)
    if True:
        if queued() <= q0 and owned_count(hp, prod["name"]) <= before:
            raise SkillError("craft was not accepted (queue unchanged)" + full_hint(hp))
    res = {"recipe": recipe, "count": count, "est_secs": round(secs, 1), "steps": steps}
    if not wait:
        return res
    target = before + prod["amount"] * int(count)
    # don't block the player for ages on a long hand-craft queue: it keeps running in the background
    # (DS once blocked ~20 min on 200 logistic packs); an explicit timeout still wins
    t_end = time.time() + (float(timeout) if timeout else min(secs * 1.5 + 10, 90))
    while time.time() < t_end:
        check_cancel(hp)
        # done = all products arrived, or the whole queue ran empty (products may have spilled / been used)
        if owned_count(hp, prod["name"]) >= target or (not selfp(hp).get("crafting_queue_size") and queued() == 0
                                                     and owned_count(hp, prod["name"]) > before):
            res["have"] = owned_count(hp, prod["name"])
            return res
        time.sleep(0.25)
    if selfp(hp).get("crafting_queue_size"):   # still crafting: not an error, the queue keeps going
        res.update(done=False, have=owned_count(hp, prod["name"]), remaining_in_queue=queued(),
                   note="still crafting in the background (the queue keeps running while you do other things); "
                        "check later with status or craft_wait")
        return res
    raise SkillError("crafting stopped before all products arrived (inventory full?)", have=owned_count(hp, prod["name"]),
                     queue=selfp(hp).get("crafting_queue"))


@skill
def craft_wait(timeout=300, hp=None):
    """wait until the crafting queue is empty."""
    t_end = time.time() + timeout
    while time.time() < t_end:
        check_cancel(hp)
        if not selfp(hp).get("crafting_queue_size"):
            return {"done": True, "inventory": inventory(hp)}
        time.sleep(0.3)
    return {"done": False, "remaining_queue": selfp(hp).get("crafting_queue"),
            "queue_size": selfp(hp).get("crafting_queue_size"),
            "note": "queue still crafting in the background; do other things and check later"}


# ============================================================================ building
WALK_OVER = ("transport-belt", "underground-belt", "splitter", "loader", "loader-1x1", "linked-belt")


def flat_tiles(hp):
    """tiles taken by buildings a player walks over (belts...): '.' in the walk grid but NOT free to build on.
    (BrainS1 19:24-19:29: place() saw belt tiles as free, the build silently failed again and again)"""
    v = view(hp)
    key = (v.get("t"), len(v.get("entities") or []))
    c = getattr(hp, "_flat_cache", None)
    if c and c[0] == key:
        return c[1]
    out = {}
    for e in v.get("entities") or []:
        if e.get("type") in WALK_OVER and e.get("pos"):
            try:
                for t in footprint(e["name"], e["pos"][0], e["pos"][1], e.get("dir") or 0):
                    out[t] = e["name"]
            except Exception:  # noqa: BLE001
                out[(math.floor(e["pos"][0]), math.floor(e["pos"][1]))] = e["name"]
    try:
        hp._flat_cache = (key, out)
    except Exception:  # noqa: BLE001
        pass
    return out


def build_free(hp, tx, ty):
    """a building can go on this tile: walkable/empty in the grid and no belt-like building on it."""
    return grid_at(hp, tx, ty) == "." and (tx, ty) not in flat_tiles(hp)


@skill
def place_series(item, marks, hp=None):
    """Click 2..12 specified (x,y,direction) marks using the same held stack."""
    if (item not in ("inserter", "fast-inserter", "long-handed-inserter", "small-electric-pole", "medium-electric-pole",
                     "stone-furnace", "steel-furnace", "assembling-machine-1", "assembling-machine-2",
                     "transport-belt", "fast-transport-belt", "underground-belt", "pipe", "pipe-to-ground", "lab", "stone-wall",
                     "electric-mining-drill", "steam-engine", "boiler")
            or not isinstance(marks, list) or not 2 <= len(marks) <= 12):
        raise SkillError("unsupported placement series")

    def validate():
        frame = view(hp)
        if not frame.get("grid") or frame.get("entities_total", 0) > len(frame.get("entities", [])):
            raise SkillError("incomplete view")
        origin = me(hp)
        reach = min(9, (selfp(hp).get("build_distance") or 7) - .25)
        occupied = set()
        ghosts = {tuple(e["pos"]) for e in frame.get("entities", []) if e.get("ghost")
                  and (e["ghost"] != item or e.get("force"))}
        for x, y, d in marks:
            if (d not in (0,4,8,12) or snap(item,x,y,d) != (x,y)
                    or dist(origin,(x,y)) > reach or (x,y) in ghosts):
                raise SkillError("unavailable placement mark")
            for a, b in footprint(item,x,y,d):
                if ((a,b) in occupied or not build_free(hp,a,b) or fluid_at(hp,a,b)
                        or max(abs(origin[0]-a-.5), abs(origin[1]-b-.5)) <= .9):
                    raise SkillError("blocked placement mark", pos=[x,y])
                occupied.add((a,b))

    validate()
    if cursor(hp):
        raise SkillError("occupied cursor")
    try:
        if pick_to_cursor(hp,item).get("count",0) < len(marks):
            raise SkillError("placement exceeds current stack")
        validate()
        actions = []
        for x,y,d in marks:
            actions.extend((A.selected_entity_changed(x,y), A.build(x,y,d)))
        do(hp,*actions,A.clear_cursor(),kinds=("self","view","inv"))
    finally:
        clear_hand(hp)
    positions = {(x,y) for x,y,d in marks}
    return {"placed": [dict(pos=e["pos"],unit=e.get("unit"),dir=e.get("dir"))
                       for e in entities(hp,item) if tuple(e["pos"]) in positions]}


@skill
def place_belt_run(x, y, count, direction="north", hp=None):
    """One straight run of basic belts, wholly on empty tiles within reach."""
    d=parse_dir(direction)
    if d not in (0,4,8,12) or type(count) is not int or not 2<=count<=12:
        raise SkillError("expected 2..12 straight belts")
    if x%1!=.5 or y%1!=.5:
        raise SkillError("belt positions must be tile centres")
    u,v=((0,-1),(1,0),(0,1),(-1,0))[d//4]
    positions=[(x+u*i,y+v*i) for i in range(count)]
    def validate():
        origin=me(hp)
        reach=min(9,(selfp(hp).get("build_distance") or 7)-.25)
        seen=view(hp)
        if not seen.get("grid") or seen.get("entities_total",0)>len(seen.get("entities",[])):
            raise SkillError("incomplete view")
        for px,py in positions:
            t=math.floor(px),math.floor(py)
            if (dist(origin,(px,py))>reach or not build_free(hp,*t) or fluid_at(hp,*t)
                    or any(tuple(e.get("pos",()))==(px,py) and e.get("ghost")
                           for e in seen.get("entities",[]))):
                raise SkillError("belt run blocked or outside reach", pos=[px,py])
    validate()
    if inv_count(hp,"transport-belt")<count:
        raise SkillError("insufficient transport belts")
    try:
        cur=pick_to_cursor(hp,"transport-belt")
        if cur.get("count",0)<count:
            raise SkillError("belt run exceeds current stack")
        validate()
        actions=[]
        for px,py in positions:
            actions.extend((A.selected_entity_changed(px,py),A.build(px,py,d)))
        do(hp,*actions,A.clear_cursor(),kinds=("self","view","inv"))
    finally:
        clear_hand(hp)
    result=[dict(pos=e["pos"],unit=e.get("unit"),dir=e.get("dir")) for e in entities(hp,"transport-belt")
            if tuple(e["pos"]) in positions and e.get("dir")==d]
    return {"placed":result,"complete":len(result)==count}


@skill
def place(item, x, y, direction="north", keep_cursor=False, hp=None, from_here=False, replace_unit=None):
    """Build `item` with its centre at/around (x, y) (snapped to the grid like the game does).
    Picks the item into the hand (inventory click), walks within build distance (not onto the
    footprint), Build, confirms the entity appeared, clears the hand."""
    G = gd()
    if item not in G["items"]:
        item = resolve_name(item, G["items"], "item")
    it = G["items"].get(item)
    if not it or not it.get("place_result"):
        raise SkillError(f"{item} is not placeable")
    ent = it["place_result"]
    d = parse_dir(direction)
    sx, sy = snap(ent, float(x), float(y), d)
    fp_tiles = footprint(ent, sx, sy, d)
    flat = flat_tiles(hp)
    belt_like = ent in WALK_OVER          # a belt may replace a belt (fast-replace)
    blocked = [t for t in fp_tiles if grid_at(hp, *t) in "#w" or (t in flat and not belt_like)]
    def replaceable():
        prior = {"steel-furnace": "stone-furnace", "assembling-machine-2": "assembling-machine-1"}.get(item)
        return (prior and type(replace_unit) is int and from_here and not keep_cursor
                and dist(me(hp), (sx,sy)) <= (selfp(hp).get("build_distance") or 7)-.25
                and any(e.get("unit")==replace_unit and list(e["pos"])==[sx,sy] and not e.get("force")
                        and not e.get("ghost") and not e.get("deconstruct") and not e.get("upgrade_to")
                        and e.get("quality") in (None,"normal")
                        and set(footprint(prior,sx,sy,e.get("dir") or 0))==set(fp_tiles)
                        for e in entities(hp,prior)))
    if replace_unit is not None:
        if not replaceable():
            raise SkillError("fast replacement requires the specified live unit at the exact same footprint")
        blocked = []
    if blocked:
        bset = set(blocked)

        def _covers(e):
            if e.get("name") not in ("tree", "character"):
                try:        # real footprint: big entities (steam engine 3x5...) have far-away centres
                    return bool(footprint(e["name"], e["pos"][0], e["pos"][1], e.get("dir", 0) or 0) & bset)
                except Exception:
                    pass        # unknown prototype: fall back to distance
            return any(abs(e["pos"][0] - (tx + 0.5)) < 1.1 and abs(e["pos"][1] - (ty + 0.5)) < 1.1
                       for tx, ty in blocked)
        what = sorted({f"{e['name']}@{e['pos'][0]:g},{e['pos'][1]:g}" for e in view(hp).get("entities", [])
                       + [{"name": "tree", "pos": t} for t in view(hp).get("trees", [])]
                       if e.get("type") != "character" and e.get("name") != "character" and _covers(e)})[:6]
        water = any(grid_at(hp, *t) == "w" for t in blocked)
        free_alt = None     # nearest spot where the same footprint fits (what a human would pick)
        for r_ in range(1, 6):
            for dx_ in range(-r_, r_ + 1):
                for dy_ in range(-r_, r_ + 1):
                    if max(abs(dx_), abs(dy_)) != r_:
                        continue
                    ft = footprint(ent, sx + dx_, sy + dy_, d)
                    if all(build_free(hp, *t) for t in ft):
                        c_ = [sx + dx_, sy + dy_]
                        if free_alt is None or dist(c_, (sx, sy)) < dist(free_alt, (sx, sy)):
                            free_alt = c_
            if free_alt:
                break
        if not what and not water:
            what = "something remembered there (it is out of your view now: walk closer and look, or pick "                    "another spot)"
        raise SkillError(f"site blocked at {blocked}" + (f" by {what}" if what else "") + (" (water)" if water else "")
                         + (f"; nearest free spot for this {ent}: x={free_alt[0]:g} y={free_alt[1]:g}" if free_alt else "")
                         + "; or mine/pickup the obstacle. Don't retry the same coordinates.",
                         pos=[sx, sy], blockers=what, free_spot=free_alt)
    if ent != "offshore-pump":      # walkable fluid tiles (Fulgora oil ocean) are not buildable either
        wet = [t for t in fp_tiles if fluid_at(hp, *t)]
        if wet:
            raise SkillError(f"site on fluid tiles {wet[:4]} ({fluid_at(hp, *wet[0])})", pos=[sx, sy])
    if (G["entities"].get(ent) or {}).get("type") == "mining-drill" and ent != "pumpjack":
        if dist(me(hp), (sx, sy)) < 20 and not drill_has_resource(view(hp), ent, sx, sy, fp_tiles):
            raise SkillError(f"no resource in the {ent} mining area at [{sx:g}, {sy:g}]: the game only lets you "
                             f"build a mining drill over ore", pos=[sx, sy])
    if inv_count(hp, item) <= 0:
        raise SkillError(f"no {item} in inventory", inventory=inventory(hp))
    # stand near, outside the footprint
    p = me(hp)
    if from_here and dist(p, (sx, sy)) > (hp.perc.get("self") or {}).get("build_distance", 7):
        raise SkillError("outside the character's observed build distance")
    if not from_here and dist(p, (sx, sy)) > 7:
        vx, vy = p[0] - sx, p[1] - sy
        n = math.hypot(vx, vy) or 1
        w, h = entity_size(ent, d)
        off = max(w, h) / 2 + 1.5
        try:
            walk_to(sx + vx / n * off, sy + vy / n * off, tol=1.0, hp=hp)
        except SkillError:
            if dist(me(hp), (sx, sy)) > 8:      # only the build reach matters (~10 tiles), not the exact spot
                raise
    step_out_of(hp, fp_tiles)
    pick_to_cursor(hp, item)
    if replace_unit is not None and not replaceable():
        clear_hand(hp)
        raise SkillError("unit changed before fast replacement")
    clicks = [A.selected_entity_changed(sx, sy), A.build(sx, sy, d)]
    if not keep_cursor:
        clicks.append(A.clear_cursor())
    t = do(hp, *clicks, kinds=("self", "view", "inv"))
    e = None
    for _ in range(3):
        e = next((v for v in entities(hp, ent) if dist(v["pos"], (sx, sy)) < 0.05), None)
        if e:
            break
        wait_fresh(hp, (hp.mirror_tick or t) + 30, ("view",), 3)
    if not keep_cursor:
        clear_hand(hp)
    if not e:
        # say what a player would see there and where it would fit instead (the repair step needs this)
        near = sorted({f"{v.get('name')}@{v['pos'][0]:g},{v['pos'][1]:g}" for v in view(hp).get("entities", [])
                       if v.get("pos") and abs(v["pos"][0] - sx) < 1.6 and abs(v["pos"][1] - sy) < 1.6
                       and v.get("name") != "character"})[:6]
        alt = None
        for r_ in range(1, 5):
            for dx_ in range(-r_, r_ + 1):
                for dy_ in range(-r_, r_ + 1):
                    if max(abs(dx_), abs(dy_)) == r_ and alt is None and all(
                            build_free(hp, *t_) for t_ in footprint(ent, sx + dx_, sy + dy_, d)):
                        alt = [sx + dx_, sy + dy_]
            if alt:
                break
        far = dist(me(hp), (sx, sy))
        raise SkillError(f"{ent} did not appear at {[sx, sy]}" + (f"; next to it: {near}" if near else "")
                         + (f"; you were {far:.1f} tiles away (too far)" if far > 9 else "")
                         + (f"; nearest free spot for this {ent}: x={alt[0]:g} y={alt[1]:g}" if alt else "")
                         + ". Don't retry the same coordinates.", me=me(hp), free_spot=alt, near=near)
    return {"entity": e}


@skill
def rotate(entity, times=1, reverse=False, hp=None):
    e = find_entity(hp, entity)
    # A dense factory often has no walkable tile immediately beside the arm.
    # Use the character's observed interaction radius if already in range.
    reach = selfp(hp).get("reach") or 0
    if dist(me(hp),e["pos"]) > reach-0.3:
        approach(e, hp=hp)
    d0 = e.get("dir")
    acts = [A.selected_entity_changed(*e["pos"])] + [A.rotate_entity(bool(reverse))] * int(times)
    do(hp, *acts, kinds=("view",))
    e2 = entity_now(hp, e) or e
    t_end = time.time() + 3          # view export lags a few ticks
    while d0 is not None and e2.get("dir") == d0 and int(times) % 4 and time.time() < t_end:
        time.sleep(0.3)
        e2 = entity_now(hp, e) or e2
    if d0 is not None and e2.get("dir") == d0 and int(times) % 4:
        raise SkillError("direction did not change", dir=d0)
    return {"entity": e2, "dir_before": d0}


# ============================================================================ entity inventories
def _opened(hp):
    return (hp.perc.get("inv") or {}).get("opened")


NOT_SELECTABLE = ("spider-leg", "corpse", "explosion", "particle-source", "smoke-with-trigger", "highlight-box")


def sel_box(name, x, y, direction=None):
    """selection box (what the mouse hovers) of an entity in world coordinates."""
    ent = gd()["entities"].get(name) or {}
    b = ent.get("selection_box") or ent.get("collision_box") or [[-0.5, -0.5], [0.5, 0.5]]
    (l, t), (r, bt) = b[:2]
    if direction in (4, 12):
        l, t, r, bt = t, l, bt, r
    return x + l, y + t, x + r, y + bt


def click_point(hp, e, *, avoid=None):
    """where to put the mouse to select `e`: its centre unless another entity's selection box covers that
    spot (e.g. a spidertron standing over pipes), then the nearest uncovered point inside its own box."""
    others = []
    for o in view(hp).get("entities", []):
        if o is e or o.get("unit") == e.get("unit") and o["pos"] == e["pos"]:
            continue
        if o["type"] in NOT_SELECTABLE or o["type"] == "character":
            continue
        others.append(o["sel"] if o.get("sel") else sel_box(o["name"], o["pos"][0], o["pos"][1], o.get("dir")))
    # Trees are sent as coordinates, not entity rows. If the first click
    # selected one, use its actual prototype box on the second attempt.
    if avoid:
        name, pos = avoid
        left, top, right, bottom = sel_box(name, *pos)
        others.append((left-.04, top-.04, right+.04, bottom+.04))
    if e.get("sel"):                       # runtime box (spidertron / car bodies are drawn above the ground)
        l, t, r, b = e["sel"]
    else:
        l, t, r, b = sel_box(e["name"], e["pos"][0], e["pos"][1], e.get("dir"))
    cx, cy = (l + r) / 2, (t + b) / 2
    pts = [(cx, cy)]
    n = 8
    for i in range(n + 1):
        for j in range(n + 1):
            pts.append((l + 0.05 + (r - l - 0.1) * i / n, t + 0.05 + (b - t - 0.1) * j / n))
    pts.sort(key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
    for px, py in pts:
        if not any(ol < px < or_ and ot < py < ob for ol, ot, or_, ob in others):
            return [round(px, 3), round(py, 3)]
    return [cx, cy]


def open_entity(hp, e):
    """approach + hover + click (OpenGui); returns the opened GUI detail."""
    # A belt can carry the character away from an otherwise reachable chest.
    # Use the live interaction range before trying to cross a production lane.
    reach = max(1.0, min(8.75, (selfp(hp).get("reach") or 7.25) - 1.25))
    approach(e, reach=reach, hp=hp)
    o = None
    for attempt in range(2):
        if attempt:         # second try: close whatever is open (like pressing E/Esc), hover again
            log(hp, f"   open {e['name']}@{e['pos']} failed (opened={o and o.get('name')}, me={me(hp)}); "
                    "closing GUI, re-approaching, retrying")
            do(hp, A.close_gui(), kinds=("self",))
            if (selfp(hp).get("p_walking") or (hp.perc.get("p") or {}).get("walking")):
                hp.set_walk(None)
                time.sleep(0.3)
            approach(e, hp=hp)      # we may have drifted out of reach (character kept running once)
        # empty the hand first, unconditionally: a click with an item in the hand builds/inserts instead
        # of opening, and the cursor export can lag (DS: "could not open" with science packs still in hand)
        selected = selfp(hp).get("selected") if attempt else None
        avoid = selected if (selected and len(selected) == 2 and isinstance(selected[1], list)
                             and len(selected[1]) == 2 and dist(selected[1], e["pos"]) > .1) else None
        point = click_point(hp, e, avoid=avoid)
        do(hp, A.clear_cursor(), A.selected_entity_changed(*point), A.open_gui(), kinds=("self", "inv"))
        o = _opened(hp)
        for _ in range(3):  # the first inv export after the action is sometimes still the pre-open one
            if o and dist(o.get("pos", [1e9, 1e9]), e["pos"]) <= 0.1:
                break
            wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("inv",), 3)
            o = _opened(hp)
        if o and dist(o.get("pos", [1e9, 1e9]), e["pos"]) <= 0.1:
            break
    if not o or dist(o.get("pos", [1e9, 1e9]), e["pos"]) > 0.1:
        sf = selfp(hp)
        diag = {"selected": sf.get("selected"), "gui": sf.get("opened_gui_type"), "cursor": sf.get("cursor"),
                "in_combat": sf.get("in_combat"), "me": [round(v, 2) for v in me(hp)],
                "d": round(dist(me(hp), e["pos"]), 2), "reach": sf.get("reach")}
        log(hp, f"   open {e['name']}@{e['pos']} FAILED twice: {diag}")
        raise SkillError(f"could not open {e['name']} at {e['pos']}", opened=o, diag=diag)
    return o


def close_entity(hp):
    if selfp(hp).get("opened_gui_type") not in (None, "none"):
        do(hp, A.close_gui(), kinds=("self",))


def _count_in(o, item, inv_index=None):
    n = 0
    for inv in (o or {}).get("inventories", []):
        if inv_index is not None and inv["index"] != inv_index:
            continue
        n += sum(r[2] for r in inv["slots"] if r[1] == item)
    return n


def _target_inv(o, item):
    """which inventory of the opened entity a human would put `item` into."""
    G = gd()["items"]
    names = {inv["index"]: inv.get("name") for inv in o.get("inventories", [])}
    if o.get("type") == "rocket-silo":
        # rocket part ingredients go into the crafter input, everything else is cargo for the rocket
        rec = (gd()["recipes"].get(o.get("recipe") or "rocket-part") or {})
        if item not in [i["name"] for i in rec.get("ingredients", [])]:
            ri = next((i for i, n in names.items() if n == "rocket_silo_rocket"), None)
            if ri is not None:
                return ri
    if o.get("type") == "assembling-machine" and o.get("recipe"):
        rec = gd()["recipes"].get(o["recipe"]) or {}
        if any(i["name"] == item for i in rec.get("ingredients", [])):
            # An item with a fuel value can be a required ingredient.
            # Use the machine's named recipe inventory for individual clicks.
            target = next((i for i, n in names.items()
                           if n in ("crafter_input", "assembling_machine_input")), None)
            if target is not None:
                return target
    is_fuel = bool((G.get(item) or {}).get("fuel_value"))
    if is_fuel and "burner" in o and 1 in names:
        return 1
    for idx in (2, 1):
        if idx in names:
            return idx
    return next(iter(names), 1)


def _split_destination(inv, item, limit):
    """Pick a non-full matching slot or a free slot (UI indices are zero-based)."""
    used = set()
    for index, name, n, *_ in inv["slots"]:
        if name == item and n < limit:
            return index - 1, True
        used.add(index - 1)
    return next((i for i in range(inv["size"]) if i not in used), None), False


@skill
def insert(entity, item, count=None, hp=None):
    """Put `count` (default: all) of `item` from the inventory into an entity (fuel / furnace
    input / assembler ingredients / chest / lab / turret ammo).  Human way: open the entity
    GUI, then ctrl-click the item (all), or take a stack in hand and ctrl-click / ctrl-right-click
    (half) the entity, single right-clicks on the slot for the last few items."""
    if item not in gd()["items"]:
        item = resolve_name(item, gd()["items"], "item")
    if _is_self(hp, entity):
        # our own character: ammo / gun / armor go into the character's own slots
        return equip(item, count, hp=hp)
    if count is not None and int(count) <= 0:
        return {"entity": entity, "item": item, "inserted": 0, "note": "count 0: nothing to do"}
    e = find_entity(hp, entity)
    have = inv_count(hp, item)
    if have <= 0:
        raise SkillError(f"no {item} in inventory")
    n = have if count is None else min(int(count), have)
    full = False
    clear_hand(hp)
    o = open_entity(hp, e)
    # measured on OUR side (the entity may burn / smelt the items at once)
    base = inv_count(hp, item)
    iid = P(hp).item[item]
    try:
        if count is None or n >= have:
            sl = inv_slots(hp, item)
            do(hp, A.inventory_transfer(A.player_slot(sl[0][0]), **sigkw(hp, item)), kinds=("inv", "self"))
        else:
            stuck = 0
            while True:
                check_cancel(hp)
                o2 = _opened(hp)
                if not o2 or dist(o2.get("pos", [1e9, 1e9]), e["pos"]) > 0.1:
                    # the entity GUI got closed / replaced (picking into the hand can do that): reopen it,
                    # the slot clicks below only work with the entity's GUI open
                    log(hp, f"   insert: {e['name']} GUI not open (opened={o2 and o2.get('name')}); reopening")
                    o2 = open_entity(hp, e)
                o = o2
                done = base - inv_count(hp, item)
                rem = n - done
                if rem <= 0:
                    break
                cur = cursor(hp)
                if not cur or cur["name"] != item:
                    if not inv_slots(hp, item):
                        break
                    cur = pick_to_cursor_open(hp, item)
                h = cur["count"]
                if rem >= h:
                    acts = [A.fast_entity_transfer(True)]
                elif rem >= (h + 1) // 2 and h > 1:
                    acts = [A.fast_entity_split(True)]
                else:
                    ti = _target_inv(o, item)
                    inv = next(i for i in o["inventories"] if i["index"] == ti)
                    slot, occupied = _split_destination(inv, item, gd()["items"][item]["stack_size"])
                    if slot is None:
                        full = True
                        break
                    sig = sigkw(hp, item) if occupied else {"item_id": 0}
                    # right click with a stack in hand: puts ONE item into the slot
                    acts = [A.cursor_split(A.entity_slot(slot, ti), **sig)]
                    acts += [A.cursor_split(A.entity_slot(slot, ti), **sigkw(hp, item))] * (min(rem, 10) - 1)
                do(hp, A.selected_entity_changed(*e["pos"]), *acts, kinds=("inv", "self"))
                wait_fresh(hp, (hp.mirror_tick or 0) + 1, ("inv",), 2)
                if base - inv_count(hp, item) == done:
                    stuck += 1
                    if stuck >= 3:
                        full = True             # slot full: stop, report what went in
                        break
                else:
                    stuck = 0
    finally:
        clear_hand(hp)
        o = _opened(hp)
        close_entity(hp)
    wait_fresh(hp, (hp.mirror_tick or 0) + 1, ("inv", "self"), 2)
    got = base - inv_count(hp, item)
    t_end = time.time() + 3            # the inventory export is periodic: give it a few refreshes
    while got <= 0 and time.time() < t_end:
        time.sleep(0.3)
        got = base - inv_count(hp, item)
    if got <= 0:
        held = sum(x[1] for v in _contents(o).values() for x in v if x[0] == item)
        if held and e.get("type") in ("assembling-machine", "furnace", "lab", "rocket-silo"):
            return {"entity": e["name"], "pos": e["pos"], "item": item, "inserted": 0, "already_holds": held,
                    "note": f"input buffer already full ({held} {item}) - nothing to do; it will take more as it "
                            "works. Don't insert this again now."}
        raise SkillError(f"nothing inserted: {e['name']} at {e['pos']} has no room for {item} "
                         + (("(the container is COMPLETELY FULL" + (f", {held} {item} already in it" if held else "")
                             + " - use another chest or place a new one)")
                            if e.get("type") in ("container", "logistic-container") else
                            f"(it already holds {held} - machines only accept a limited input buffer; "
                            "that's enough, move on)" if held else "(slot full) or does not take it"),
                         full=True, contents=_contents(o),
                         burner=(o or {}).get("burner"))
    r = {"entity": e["name"], "pos": e["pos"], "item": item, "inserted": got}
    if full or got < n:
        r["note"] = f"only {got} of {n} fit (slot full)"
    return r


def _contents(o):
    return {inv.get("name") or inv["index"]: [[x[1], x[2]] for x in inv["slots"]] for inv in (o or {}).get("inventories", [])}


def _is_self(hp, spec):
    """does an entity spec mean our own character ('character', 'player', 'me', our name / position)?"""
    name = spec.get("name") if isinstance(spec, dict) else (spec if isinstance(spec, str) else None)
    if name in ("character", "player", "me", "self") or (name and name == selfp(hp).get("name")):
        return True
    return False


def pick_to_cursor_open(hp, item):
    """cursor pick while an entity GUI is open (the character inventory is shown next to it)."""
    sl = sorted(inv_slots(hp, item), key=lambda r: -r[2])
    if not sl:
        raise SkillError(f"no {item} left")
    for attempt in range(2):
        do(hp, A.cursor_transfer(A.player_slot(sl[0][0]), **sigkw(hp, item)), kinds=("self", "inv"))
        t_end = time.time() + 2          # cursor export can lag a refresh
        cur = cursor(hp)
        while (not cur or cur["name"] != item) and time.time() < t_end:
            time.sleep(0.25)
            cur = cursor(hp)
        if cur and cur["name"] == item:
            return cur
        if cur:                          # something else in hand: put it back and retry
            clear_hand(hp)
        sl = sorted(inv_slots(hp, item), key=lambda r: -r[2]) or sl
    raise SkillError(f"could not pick {item} into the hand (GUI not open or slot changed); retry" + full_hint(hp), cursor=cur)


@skill
def limit_chest(entity, slots, hp=None):
    """Limit a visible material pickup chest through its inventory GUI."""
    e = find_entity(hp,entity)
    if e["type"] not in ("container","logistic-container") or type(slots) is not int or not 1<=slots<=16:
        raise SkillError("invalid construction inventory")
    clear_hand(hp)
    open_entity(hp,e)
    try:
        do(hp,A.set_inventory_bar(A.entity_slot(slots,A.INV_CHEST)),kinds=("view",))
    finally:
        close_entity(hp)
    return {"entity":e["name"],"slots":slots}


def _take_order(inv, item, count):
    """Choose whole stacks for an exact click count in a single ordinary chest."""
    slots = inv["slots"]
    if not item or not count or count < 1 or count > 5000 or inv.get("spoil"):
        return slots
    stacks = [r for r in slots if r[1] == item]
    if (len(stacks) < 2 or len(stacks) > 80 or sum(r[2] for r in stacks) <= count
            or any(len(r) > 3 and r[3] not in (None, "normal") for r in stacks)
            or (gd()["items"].get(item) or {}).get("type") in ("ammo", "tool")):
        return slots
    # Taking a partly filled first slot and then splitting the next can
    # require nearly a hundred return clicks even for a one-stack request.
    ways = {0: ()}
    for i, row in sorted(enumerate(stacks), key=lambda pair: -pair[1][2]):
        for n, path in list(ways.items()):
            total = n + row[2]
            if total <= count and (total not in ways or len(ways[total]) > len(path) + 1):
                ways[total] = path + (i,)
        if count in ways:
            break
    chosen = ways[max(ways)]
    rest = [row for i, row in enumerate(stacks) if i not in chosen]
    return [stacks[i] for i in chosen] + sorted(rest, key=lambda r: r[2]) + [r for r in slots if r[1] != item]


@skill
def take(entity, item=None, count=None, inventory_index=None, hp=None):
    """Take items out of an entity (default: everything from its output/chest inventory; item:
    only that item; inventory_index: a specific inventory; count: exactly that many).  Open GUI + shift-click
    slots; a stack of which only part is wanted: pick it up, right-click the rest back, keep the hand."""
    e = find_entity(hp, entity)
    clear_hand(hp)
    o = open_entity(hp, e)
    before = carried_inventory(hp)
    moved = 0
    try:
        invs = o.get("inventories", [])
        if inventory_index is not None:
            invs = [i for i in invs if i["index"] == int(inventory_index)]
        elif item is None:
            pref = [i for i in invs if i["index"] == 3 and e["type"] in ("furnace", "assembling-machine")]
            invs = pref or [i for i in invs if i["index"] == 1 and e["type"] in ("container", "logistic-container")] or invs
        acts, partial = [], None
        for inv in invs:
            slots = inv["slots"]
            if len(invs) == 1 and e["type"] in ("container", "logistic-container") and count is not None:
                slots = _take_order(inv, item, int(count))
            for r in slots:
                if item and r[1] != item:
                    continue
                if count is not None and moved >= int(count):
                    break
                if count is not None and r[2] > int(count) - moved:
                    # only part of this stack: done by hand below (pick up, right-click the rest back)
                    partial = (inv, r, int(count) - moved)
                    moved = int(count)
                    break
                if any(sp[0] == r[0] for sp in inv.get("spoil") or []) or (
                        (gd()["items"].get(r[1]) or {}).get("type") in ("ammo", "tool") or
                        not sigkw(hp,r[1])["item_id"]):
                    # ammo/tool stacks carry durability/ammo count: plain item-id signature fails (2026-12-08)
                    # spoilable stack (nutrients, bioflux, mash...): the item signature check fails with a
                    # plain item id -> "whatever is in that slot" signature (found on Gleba)
                    acts.append(A.stack_transfer(A.entity_slot(r[0] - 1, inv["index"]), 0, item_number=A.NO_SIGNATURE))
                else:
                    acts.append(A.stack_transfer(A.entity_slot(r[0] - 1, inv["index"]), P(hp).item[r[1]]))
                moved += r[2]
        if not acts and not partial:
            return {"taken": {}, "note": "nothing to take"}
        if acts:
            do(hp, *acts, kinds=("inv", "self"))
        if partial:
            inv, r, need = partial
            loc = A.entity_slot(r[0] - 1, inv["index"])
            q = P(hp).quality.get(r[3], A.QUALITY_NORMAL) if len(r) > 3 else A.QUALITY_NORMAL
            plain = not (any(sp[0] == r[0] for sp in inv.get("spoil") or []) or
                         (gd()["items"].get(r[1]) or {}).get("type") in ("ammo", "tool"))
            sig = dict(item_id=P(hp).item[r[1]], quality=q) if plain else dict(item_id=0, item_number=A.NO_SIGNATURE)
            back = r[2] - need
            # left click: whole stack into the hand; right click the slot `back` times (1 item each);
            # then the hand (= need items) goes into our inventory
            do(hp, A.cursor_transfer(loc, **sig), kinds=("self", "inv"))
            cur = cursor(hp)
            if not cur or cur.get("name") != r[1]:
                raise SkillError(f"could not pick up the {r[1]} stack", cursor=cur)
            rc = [A.cursor_split(loc, item_id=0)] + [A.cursor_split(loc, **sig)] * (back - 1)
            for i in range(0, len(rc), 10):
                do(hp, *rc[i:i + 10], kinds=("self", "inv"))
            clear_hand(hp)
    finally:
        close_entity(hp)
    t_end = time.time() + 6   # the inv export can trail the transfer by a period or two (seen on Gleba, hp-ds)
    while True:
        after = carried_inventory(hp)
        diff = {k: after.get(k, 0) - before.get(k, 0) for k in set(after) | set(before) if after.get(k, 0) != before.get(k, 0)}
        if (diff.get(item, 0) > 0 if item else any(v > 0 for v in diff.values())):
            return {"taken": diff}
        if time.time() > t_end:
            break
        wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("inv",), 2)
    # diagnose: re-look at the entity (an inserter may have emptied it meanwhile, or our inventory is full)
    left = []
    try:
        o2 = open_entity(hp, e)
        left = [(i["index"], r[1], r[2]) for i in o2.get("inventories", []) for r in i["slots"]
                if (inventory_index is None or i["index"] == int(inventory_index)) and (not item or r[1] == item)]
    except Exception:
        pass
    finally:
        try:
            close_entity(hp)
        except Exception:
            pass
    used = len(inv_slots(hp))
    if not left:
        return {"taken": {}, "note": "entity had nothing left to take (emptied meanwhile, e.g. by an inserter)"}
    raise SkillError(f"nothing arrived in the inventory: {used} main slots in use (character has 80; "
                     f"full inventory -> put things into a chest first)", still_in_entity=left[:10], used_slots=used)


def _stationary_fuel(hp, unit, item, count, train):
    """Use the player's hand on the live locomotive. Opening its schedule can hide the backpack."""
    def stopped():
        row = next((r for r in view(hp).get("entities", ()) if r.get("unit") == unit), None)
        tr = next((r for r in view(hp).get("trains", ()) if r.get("id") == train), None)
        if (not row or row.get("name") != "locomotive" or row.get("train_id") != train
                or row.get("force") or row.get("driver") or row.get("passenger") or row.get("deconstruct")
                or row.get("speed") != 0 or row.get("fuel") or "fuel" not in row
                or not tr or not tr.get("manual") or tr.get("speed") != 0 or tr.get("front_stock") != unit
                or tr.get("driver") or selfp(hp).get("driving") or selfp(hp).get("remote_view")):
            raise SkillError("expected the empty, stationary manual locomotive at the front of the train")
        return row
    if (type(unit) is not int or type(train) is not int or type(count) is not int
            or item != "coal" or not 1 <= count <= 25):
        raise SkillError("invalid starter fuel request")
    clear_hand(hp)
    close_entity(hp)
    original = stopped()
    approach(original, reach=8, hp=hp)
    e = stopped()
    if dist(e["pos"], original["pos"]) > .1:
        raise SkillError("locomotive moved")
    before = inv_count(hp, item)
    if before < count:
        raise SkillError("not enough coal for the starter charge")
    try:
        hand = pick_to_cursor(hp, item)
        if hand["count"] == count:
            action = A.fast_entity_transfer(True)
        elif (hand["count"] + 1) // 2 == count:
            action = A.fast_entity_split(True)
        else:
            raise SkillError("need exactly one full or half hand of starter coal", hand=hand["count"])
        for selector in (A.selected_entity_changed_unit(unit), A.selected_entity_changed(*e["pos"])):
            do(hp, A.selected_entity_cleared(), selector, kinds=("self","view"))
            live = stopped()
            selected = selfp(hp).get("selected")
            if (selected and selected[0] == "locomotive" and dist(selected[1], live["pos"]) < .1
                    and dist(live["pos"], e["pos"]) < .1):
                break
        else:
            raise SkillError("could not select the specified locomotive")
        check_cancel(hp)
        if cursor(hp) != hand:
            raise SkillError("starter coal changed in hand")
        do(hp, action, kinds=("self","inv","view"))
    finally:
        clear_hand(hp)
    wait_fresh(hp, (hp.mirror_tick or 0) + 2, ("self","inv","view"), 3)
    got = before - inv_count(hp, item)
    engine = entity_now(hp, e)
    if (not engine or engine.get("unit") != unit or engine.get("train_id") != train or got != count
            or sum(n for key,n,*_ in engine.get("fuel", ()) if key == item) < count-1):
        raise SkillError("locomotive starter fuel readback failed", removed=got, fuel=(engine or {}).get("fuel"))
    return {"entity": unit, "train": train, "item": item, "inserted": got}


@skill
def fuel(entity, item, count=5, hp=None, stationary_train=None):
    """Put fuel in a burner. A stationary_train request uses one checked direct click on a locomotive."""
    if stationary_train is not None:
        return _stationary_fuel(hp, entity, item, count, stationary_train)
    try:
        return insert(entity, item, count, hp=hp)
    except SkillError as e:
        b = e.info.get("burner") or {}
        if e.info.get("full") and b.get("fuel"):     # fuel slot already full: nothing to do, not a failure
            return {"entity": entity, "item": item, "inserted": 0, "note": "fuel slot already full - nothing to do",
                    "contents": e.info.get("contents")}
        raise






@skill
def set_recipe(entity, recipe, hp=None):
    if recipe not in gd()["recipes"]:
        recipe = resolve_name(recipe, {n for n in gd()["recipes"] if not n.endswith("-recycling")}, "recipe")
    e = find_entity(hp, entity)
    if recipe not in unlocked_recipes(hp):
        raise SkillError(f"{recipe} not unlocked")
    open_entity(hp, e)
    try:
        do(hp, A.setup_assembling_machine(P(hp).recipe[recipe]), kinds=("inv",))
        o = _opened(hp)
        t_end = time.time() + 3     # the inv export can trail the setup by a period or two
        while (o or {}).get("recipe") != recipe and time.time() < t_end:
            wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("inv",), 2)
            o = _opened(hp)
    finally:
        close_entity(hp)
    if (o or {}).get("recipe") != recipe:
        t_end = time.time() + 3     # last check: the machine's row in the live view
        while time.time() < t_end:
            row = entity_now(hp, e) or {}
            if row.get("recipe") == recipe:
                return {"entity": e["name"], "pos": e["pos"], "recipe": recipe}
            wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("view",), 2)
        raise SkillError("recipe not set", opened_recipe=(o or {}).get("recipe"))
    return {"entity": e["name"], "pos": e["pos"], "recipe": recipe}


@skill
def research(tech, hp=None):
    """Start (queue) research of a technology; confirms it is current / queued."""
    G = gd()["technologies"]
    if tech not in G:
        tech = resolve_name(tech, G, "technology")
    rf = hp.perc.get("research_full") or {}
    done = set(rf.get("researched") or [])
    if tech in done:
        return {"tech": tech, "note": "already researched"}
    miss = [p for p in G[tech]["prerequisites"] if p not in done]
    if miss:
        raise SkillError(f"prerequisites missing: {miss}")
    if G[tech]["unit"] is None:
        raise SkillError(f"{tech} is a trigger technology: {G[tech]['trigger']} (do that instead)")
    t = send(hp, A.start_research(P(hp).technology[tech]))
    wait_fresh(hp, t + 2, ("research",), 6)
    t_end = time.time() + 8          # the research export is periodic: poll until it shows up
    while True:
        r = hp.perc.get("research") or {}
        if r.get("current") == tech or tech in (r.get("queue") or []) or time.time() > t_end:
            break
        time.sleep(0.3)
    if r.get("current") != tech and tech not in (r.get("queue") or []):
        raise SkillError("research not started", research=r)
    return {"tech": tech, "current": r.get("current"), "queue": r.get("queue")}


@skill
def prioritize_research(tech, hp=None):
    """Move an already queued technology to the first position without cancelling any research."""
    state = hp.perc.get("research") or {}
    if tech == state.get("current") and tech:
        return {"tech": tech, "current": tech}
    if not tech or tech not in (state.get("queue") or []):
        raise SkillError("technology is not queued")
    do(hp, A.move_research(P(hp).technology[tech], 0), kinds=("research",))
    state = hp.perc.get("research") or {}
    if state.get("current") != tech and tech not in ((hp.perc.get("research_full") or {}).get("researched") or []):
        raise SkillError("research order did not change")
    return {"tech": tech, "current": state.get("current"), "queue": state.get("queue")}


@skill
def equip(item, count=None, hp=None):
    """Put ammo / a gun / armor from the main inventory into your OWN character slots (inventory GUI:
    pick the stack, click the gun/ammo slot).  Use this to load your gun - insert() is for buildings."""
    G = gd()["items"]
    if item not in G:
        item = resolve_name(item, G, "item")
    typ = (G.get(item) or {}).get("type")
    if typ == "armor":
        import skills_ext
        return skills_ext.equip_armor(item, hp=hp)
    if typ not in ("ammo", "gun"):
        raise SkillError(f"{item} ({typ}) cannot be equipped: only guns, ammo and armor go into your own slots. "
                         f"To put it into a building use insert with that building's name/pos.")
    if not inv_slots(hp, item):
        if cursor(hp) and cursor(hp).get("name") == item:
            clear_hand(hp)
        else:
            raise SkillError(f"no {item} in the main inventory", inventory=inventory(hp))
    inv = hp.perc.get("inv") or {}
    guns = {r[0]: r[1] for r in ((inv.get("guns") or {}).get("slots") or [])}
    ammo = {r[0]: r[1] for r in ((inv.get("ammo") or {}).get("slots") or [])}
    if typ == "ammo":
        k = (next((k for k, n in ammo.items() if n == item), None) or
             next((k for k in sorted(guns) if k not in ammo), None) or
             next((k for k in (1, 2, 3) if k not in ammo), None) or 1)
        held, where = ammo.get(k), A.INV_CHARACTER_AMMO
    else:
        if item in guns.values():
            return {"equipped": item, "note": "already equipped", "guns": guns, "ammo": ammo}
        k = next((k for k in (1, 2, 3) if k not in guns), 1)
        held, where = guns.get(k), A.INV_CHARACTER_GUNS
    clear_hand(hp)
    sl = sorted(inv_slots(hp, item), key=lambda r: -r[2])[0][0]
    tsig = sigkw(hp, held) if held else {"item_id": 0}
    do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(sl), **sigkw(hp, item)),
       A.cursor_transfer(A.player_slot(k - 1, where), **tsig), A.close_gui(), kinds=("self", "inv"))
    wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("inv", "self"), 3)
    if cursor(hp):                      # swapped out the old stack (or the merge overflowed): back to inventory
        do(hp, A.clear_cursor(), kinds=("self", "inv"))
    inv = hp.perc.get("inv") or {}
    key = "ammo" if typ == "ammo" else "guns"
    now = (inv.get(key) or {}).get("slots") or []
    if not any(r[1] == item for r in now):
        raise SkillError(f"{item} not in the {key} slots after equipping", slots=now)
    return {"equipped": item, "slot": k, "guns": (inv.get("guns") or {}).get("slots"), "ammo": (inv.get("ammo") or {}).get("slots")}


def _shoot_entity(hp, target, timeout):
    """hover a named (non-enemy) entity and hold C (shoot selected) until it is destroyed: e.g. a captive
    spawner, which cannot be mined.  Target: unit_number or {"name":..,"pos":[x,y]}."""
    e = find_entity(hp, target)
    gi = selfp(hp).get("gun_index")
    t_end = time.time() + timeout
    try:
        while time.time() < t_end:
            check_cancel(hp)
            if dist(me(hp), e["pos"]) > 14:
                hp.walk(e["pos"][0], e["pos"][1], 12, 15)
            pt = click_point(hp, e)
            send(hp, A.selected_entity_changed(*pt), A.change_shooting_state(A.SHOOT_SELECTED, *pt))
            time.sleep(0.3)
            if entity_now(hp, e) is None:
                # gone - or replaced by something else on the same spot (a damaged captive spawner turns
                # into a wild, hostile biter-spawner)
                wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("view",), 3)
                v = view(hp)
                there = [{"name": o["name"], "type": o["type"], "pos": o["pos"]} for o in v.get("entities", [])
                         if o["type"] not in ("character", "item-entity", "corpse") and dist(o["pos"], e["pos"]) < 1]
                there += [{"name": x[0], "type": x[1], "pos": [x[2], x[3]], "health": x[4] if len(x) > 4 else None,
                           "enemy": True} for x in v.get("enemies", []) if dist((x[2], x[3]), e["pos"]) < 1]
                if there:
                    raise SkillError(f"{e['name']} is gone but turned into {there[0]['name']}"
                                     f"{' (ENEMY)' if there[0].get('enemy') else ''} at {there[0]['pos']}",
                                     replaced_by=there)
                return {"destroyed": e["name"], "pos": e["pos"], "gun_index": gi}
            why = ensure_armed(hp)
            if why:
                raise SkillError(f"ran out while shooting {e['name']}: {why}", target=entity_now(hp, e))
    finally:
        send(hp, A.change_shooting_state(A.SHOOT_NONE, 0, 0), A.selected_entity_cleared())
    raise SkillError(f"{e['name']} still there after {timeout}s", target=entity_now(hp, e))


def ensure_armed(hp):
    """Check only: returns None when a gun and ammo are in the character slots, else a reason.
    Does not equip anything (use the equip action)."""
    inv = hp.perc.get("inv") or {}
    if not (inv.get("guns") or {}).get("slots"):
        return "no gun equipped (equip a pistol / submachine-gun first)"
    if not (inv.get("ammo") or {}).get("slots"):
        return "no ammo equipped (equip firearm-magazine first)"
    return None


@skill
def shoot(target, timeout=30, hp=None, hold_position=False, spawner_only=False, worm_only=False, strafe=None):
    """Shoot with the selected gun until the target is gone. target: [x,y] or an enemy name -> the nearest
    visible enemy. With hold_position=True never walk closer to shoot. unit_number or {"name","pos"} -> that exact entity, also our own (e.g. a captive spawner,
    which cannot be mined). Holding a bullet weapon against a mobile hostile uses Space so a
    moving unit cannot make the player fire at the factory under the cursor.
    strafe=[dx,dy] holds a movement direction during a short directed burst.
    The caller supplies both direction and duration. No pathfinding or pursuit."""
    if strafe is not None:
        if not (hold_position and (worm_only or spawner_only)
                and isinstance(strafe,list) and len(strafe)==2 and any(strafe)
                and all(type(n) is int and abs(n)<=1 for n in strafe)
                and isinstance(target,list) and len(target)==2 and 0<timeout<=1.2):
            raise SkillError("invalid aimed strafe")
    if worm_only and (not hold_position or spawner_only or not isinstance(target, (list, tuple)) or len(target)!=2):
        raise SkillError("A worm shot requires fixed coordinates and a stationary firing position")
    why = ensure_armed(hp)
    if why:
        raise SkillError(why)
    if isinstance(target, (int, dict)) or (isinstance(target, str) and target.strip().isdigit()):
        return _shoot_entity(hp, target, timeout)
    def enemies():
        return [e for e in view(hp).get("enemies", []) if e[1] not in ("fire", "corpse")]
    p = me(hp)
    es = enemies()
    if spawner_only:
        es = [e for e in es if e[1]=="unit-spawner" and dist(e[2:4],target)<1]
    if worm_only:
        es = [e for e in es if e[0]=="small-worm-turret" and e[1]=="turret" and dist(e[2:4],target)<1]
    if isinstance(target, (list, tuple)):
        es.sort(key=lambda e: dist((e[2], e[3]), target))
    else:
        es = [e for e in es if e[0] == target]
        es.sort(key=lambda e: dist((e[2], e[3]), p))
    if not es:
        raise SkillError("no enemy in view")
    tgt = es[0]
    selected = hp.perc.get("self", {}).get("gun_index")
    enemy_only = (hold_position and tgt[1] == "unit" and any(
        i == selected and name in ("pistol", "submachine-gun") for i, name, *_
        in hp.perc.get("inv", {}).get("guns", {}).get("slots", [])))
    t_end = time.time() + timeout
    killed = False
    moving = False
    try:
        while time.time() < t_end:
            check_cancel(hp)
            tp = (tgt[2], tgt[3])
            if not hold_position and dist(me(hp), tp) > 15:
                hp.walk(tp[0], tp[1], 12, 10)
            if enemy_only:
                send(hp, A.change_shooting_state(A.SHOOT_ENEMIES, *tp))
            else:
                send(hp, A.selected_entity_changed(*tp), A.change_shooting_state(A.SHOOT_SELECTED, *tp))
            if strafe is not None:
                if not moving:
                    moving = True
                    hp.set_walk(tuple(n/math.hypot(*strafe) for n in strafe))
                time.sleep(max(0,min(0.12,t_end-time.time())))
            else:
                time.sleep(0.3)
            cur = [e for e in enemies() if e[0] == tgt[0] and dist((e[2], e[3]), tp) < 3
                   and (not (worm_only or spawner_only) or (e[1] == tgt[1] and dist(e[2:4],target)<1))]
            if not cur:
                killed = True
                break
            tgt = min(cur, key=lambda e: dist((e[2], e[3]), tp))
    finally:
        if moving:
            hp.set_walk(None)
        send(hp, A.change_shooting_state(A.SHOOT_NONE, 0, 0))
    if not killed:
        raise SkillError("target still alive", target=tgt)
    return {"killed": tgt[0], "pos": [tgt[2], tgt[3]]}


# ============================================================================ searching








# ============================================================================ higher level




















@skill
def status(hp=None):
    """compact state: position, inventory, crafting, research, burner entities in view."""
    s = selfp(hp)
    r = hp.perc.get("research") or {}
    ents = []
    now = hp.mirror_tick or 0
    for e in own(hp).values():
        if e["type"] in ("mining-drill", "furnace", "assembling-machine", "lab", "boiler", "generator", "container"):
            row = {k: e.get(k) for k in ("name", "pos", "status", "fuel", "input", "output", "items", "recipe") if e.get(k) is not None}
            row["seen_s_ago"] = round((now - e["seen"]) / 60)
            ents.append(row)
    return {"pos": me(hp), "health": s.get("health"), "cursor": s.get("cursor"), "crafting": s.get("crafting_queue"),
            "inventory": inventory(hp), "research": {k: r.get(k) for k in ("current", "progress", "queue")},
            "machines": ents}


@skill
def place_tile(item, x, y, size=1, hp=None):
    """Lay floor tiles like a human: tile item in hand (stone-brick, concrete, landfill on water,
    space-platform-foundation...), hover + click (BuildTerrain 181; size 1..n = brush size)."""
    if not (gd()["items"].get(item) or {}).get("place_as_tile"):
        raise SkillError(f"{item} is not a tile item")
    have = inv_count(hp, item)
    if have <= 0:
        raise SkillError(f"no {item} in inventory")
    approach([x, y], reach=8, kind="build", hp=hp)
    clear_hand(hp)
    pick_to_cursor(hp, item)
    try:
        do(hp, A.selected_entity_changed(x, y), A.build_terrain(x, y, int(size)), kinds=("self", "inv"))
        wait_fresh(hp, (hp.mirror_tick or 0) + 2, ("inv", "self"), 2)
    finally:
        clear_hand(hp)
    wait_fresh(hp, (hp.mirror_tick or 0) + 1, ("inv", "self"), 2)
    used = have - inv_count(hp, item)
    if used <= 0:
        raise SkillError(f"no {item} was placed (out of reach / tile not allowed there?)")
    return {"item": item, "used": used, "at": [x, y], "size": size}


@skill
def use_capsule(item, target=None, hp=None):
    """Use a capsule like a human: take it in hand and left-click the target position (UseItem 125).
    Grenades / poison / slowdown / cliff-explosives / combat robots: target [x,y] within throw range
    (we approach to ~10 tiles first); raw-fish: target omitted = own position (heals; needs missing health)."""
    have = inv_count(hp, item)
    if have <= 0:
        raise SkillError(f"no {item} in inventory")
    if target is not None:
        approach(list(target), reach=10, hp=hp)
    tx, ty = list(target) if target is not None else me(hp)
    clear_hand(hp)
    pick_to_cursor(hp, item)
    try:
        do(hp, A.selected_entity_changed(tx, ty), A.use_item(tx, ty), kinds=("self", "inv"))
        wait_fresh(hp, (hp.mirror_tick or 0) + 2, ("inv", "self"), 2)
    finally:
        clear_hand(hp)
    wait_fresh(hp, (hp.mirror_tick or 0) + 1, ("inv", "self"), 2)
    used = have - inv_count(hp, item)
    if used <= 0:
        raise SkillError(f"{item} was not used (out of range / not usable now?)")
    return {"item": item, "used": used, "at": [tx, ty]}


@skill
def display_text(entity, text, hp=None):
    """Write the text of a display panel (open its GUI, type, close): EditDisplayPanel 324."""
    e = find_entity(hp, entity)
    clear_hand(hp)
    open_entity(hp, e)
    try:
        do(hp, A.edit_display_panel(text), kinds=("self",))
    finally:
        close_entity(hp)
    return {"entity": e["name"], "pos": e["pos"], "text": text}


@skill
def cancel(hp=None):
    """(called from another connection) cancel the running skill."""
    hp._skill_cancel = True
    hp.walk_cancel = True
    return {"cancelled": True}



@skill
def skip_cutscene(hp=None):
    """Skip the opening crash-site cutscene (the TAB key a human presses). Needed once on a fresh
    freeplay map: while it plays the controller is 'cutscene' and the character can't act."""
    if selfp(hp).get("controller") != "cutscene":
        return {"skipped": False, "controller": selfp(hp).get("controller")}
    cid = P(hp).by_type.get("custom-input", {}).get("crash-site-skip-cutscene")
    if cid is None:
        raise SkillError("this game has no crash-site-skip-cutscene input")
    send(hp, A.custom_input(cid))
    t_end = time.time() + 10
    while time.time() < t_end and selfp(hp).get("controller") == "cutscene":
        time.sleep(0.3)
    return {"skipped": True, "controller": selfp(hp).get("controller")}

SKILLS = ["repair", "catch_fish", "limit_chest", "skip_cutscene", "walk_to", "approach", "mine", "pickup", "craft", "craft_wait", "place", "place_belt_run", "place_series", "rotate",
          "insert", "take", "fuel", "set_recipe", "research", "equip", "shoot", "place_tile", "use_capsule",
          "display_text", "status", "cancel"]
