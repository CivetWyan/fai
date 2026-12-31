"""Automatic bus: connect the modules of one design with belts and pipes.

- an intermediate item: its product belt end (output port) -> every module that needs it ('connect' ports).
  The first consumer gets a belt path (A*, belts + underground belts); each further consumer gets a splitter
  put into an existing straight piece of that path and its own path from the splitter's 2nd output.
- a raw item needed by several modules: one entry on the west edge, then the same splitter tree,
  so the design has ONE input port per item (what a main bus delivers).
- a fluid: every header of that fluid (producer outputs, consumer inputs, raw inputs) becomes one pipe
  network (pipes + pipe-to-ground); then one tap port is left where it must be fed (raw) or drained
  (target product / more made than used).
Rules a path keeps (all checked in-game on the test server):
- a belt never goes onto a tile another belt points into, nor onto an arm's pickup / drop tile;
- a pipe never touches another fluid entity except the networks it joins;
- underground pieces never sit in line with another underground of the same kind;
- port tiles (where the AI feeds) stay free."""
import heapq, itertools, math
import geo
import route_accel
from functools import lru_cache

N, E_, S_, W_ = 0, 4, 8, 12
VEC = geo.VEC
UG = {"transport-belt": ("underground-belt", "splitter", 5), "fast-transport-belt": ("fast-underground-belt", "fast-splitter", 7),
      "express-transport-belt": ("express-underground-belt", "express-splitter", 9),
      "turbo-transport-belt": ("turbo-underground-belt", "turbo-splitter", 11)}
PTG_MAX = 10
FLUID_TYPES = ("pipe", "pipe-to-ground", "infinity-pipe", "pump", "storage-tank")


def add(t, v, k=1): return (t[0] + k * VEC[v][0], t[1] + k * VEC[v][1])
def opp(v): return (v + 8) % 16


class _Trail:
    """Share the visited prefix between successors. A bit can only rule out a
    tile. Check matches against the exact coordinates, including underground ends.
    """
    __slots__ = ("parent", "tiles", "mask")

    def __init__(self, parent, state, prev):
        tile, direction, forced = state
        self.parent = parent
        self.tiles = (tile,)
        if forced:
            # Preserve the router's clearance tile just behind the exit.
            self.tiles += (add(tile, opp(direction)), add(prev[0], direction))
        mask = parent.mask if parent else 0
        for pos in self.tiles:
            mask |= 1 << (hash(pos) & 2047)
        self.mask = mask

    def __contains__(self, tile):
        bit = 1 << (hash(tile) & 2047)
        cur = self
        while cur and cur.mask & bit:
            if tile in cur.tiles:
                return True
            cur = cur.parent
        return False


def _heuristic(goals):
    @lru_cache(maxsize=8192)
    def distance(t):
        return min(abs(t[0] - x) + abs(t[1] - y) for x, y in goals)
    return distance


class Router:
    def __init__(s, b, belt, tech=None):
        s.b, s.belt = b, belt
        s.ug, s.splitter, s.ug_max = UG.get(belt, UG["transport-belt"])
        s.allow_ug = tech is None or tech.entity(s.ug)            # not researched yet (logistics) -> plain belts only
        s.allow_split = tech is None or tech.entity(s.splitter)
        xs = [e["tx"] for e in b.ents]; ys = [e["ty"] for e in b.ents]
        s.routes = {}
        s.spurs = []
        s.control = tech is None or tech.entity("decider-combinator")
        s.box = (min(xs) - 8, min(ys) - 5, max(xs) + 9, max(ys) + 6)
        # terrain (terrain.packed): tiles that are never buildable (water, cliffs, cracks, other lines), the area's box,
        # and where belts may come in from outside [(tile, inward direction)]
        s.forbid = getattr(b, "forbid", set())
        if getattr(b, "box", None): s.box = b.box
        s.entries = getattr(b, "entries", None)
        s.notes, s.block = [], set()
        # Only _connect owns an append-only copy of the design. A general
        # caller may move or replace any building between refreshes.
        s._fixed = None
        s._occupied_grids = None

    # ---- what a new piece may not touch
    def refresh(s, keep_ports=()):
        b = s.b
        s.reserved=set(getattr(b,"pinned",{}))
        s.block.clear()
        offset=0
        if s._fixed:
            offset,fed,arm,fluid=s._fixed
            s.fed,s.arm,s.fluid=fed.copy(),arm.copy(),fluid.copy()
            s.fed.difference_update(b.occ)
        else:
            s.fed,s.arm,s.fluid=set(),set(),{}
        for i in range(offset,len(b.ents)):
            e=b.ents[i]
            t = geo.etype(e["name"])
            if t in ("transport-belt", "splitter") or (t == "underground-belt" and e.get("type") == "output"):
                w, h = geo.size(e["name"], e["d"])
                for dx in range(w):
                    for dy in range(h):
                        f = add((e["tx"] + dx, e["ty"] + dy), e["d"])
                        if f not in b.occ: s.fed.add(f)
            elif t == "inserter":
                pk, dr = geo.inserter_ends({"n": e["name"], "x": e["x"], "y": e["y"], "d": e["d"]})
                s.arm |= {pk, dr}
            if t in FLUID_TYPES or e["name"] in geo.FB:
                w, h = geo.size(e["name"], e["d"])
                for dx in range(w):
                    for dy in range(h): s.fluid[(e["tx"] + dx, e["ty"] + dy)] = i
        if s._occupied_grids is not None and s._fixed is None:
            s._fixed=(len(b.ents),s.fed.copy(),s.arm.copy(),s.fluid.copy())
        s.fluid_feed = {tuple(p["feed_from"]) for p in b.ports if p.get("fluid") and id(p) not in keep_ports}
        for p in b.ports:
            if id(p) in keep_ports: continue
            s.reserved.add(tuple(p["belt_tile"]))
            if "feed_from" in p:
                f = tuple(p["feed_from"]); s.reserved.add(f)
            if p["kind"] == "output" and not p.get("fluid"):     # keep a short exit corridor for its own belt
                s.reserved |= {add(tuple(p["belt_tile"]), p["flow"], k) for k in (1, 2)}

    def inside(s, t):
        return s.box[0] <= t[0] <= s.box[2] and s.box[1] <= t[1] <= s.box[3]

    def free(s, t):
        return s.inside(t) and t not in s.b.occ and t not in s.reserved and t not in s.forbid

    def ug_line_clear(s, a, v, k, kind):
        """no underground of the same kind on the line between (they would pair with ours)"""
        for j in range(1, k + 1):
            i = s.b.occ.get(add(a, v, j))
            if i is not None and geo.etype(s.b.ents[i]["name"]) == geo.etype(kind) and s.b.ents[i]["d"] in (v, opp(v)):
                return False
        return True

    # ---- belts
    def belt_ok(s, t, start=False):
        return s.free(t) and (start or t not in s.fed) and t not in s.arm and t not in s.block

    def path_tiles(s, path):
        out = set()
        for j, (t, a, forced) in enumerate(path):
            out.add(t)
            if forced: out.add(add(path[j - 1][0], a))
        return out

    def self_cross(s, path):
        """tiles a path would use twice (A* does not remember its own path); an underground's entrance counts"""
        used, dup = set(), set()
        for j, (t, a, forced) in enumerate(path):
            ts = [add(path[j - 1][0], a), t] if forced else [t]
            for x in ts:
                if x in used: dup.add(x)
                used.add(x)
        return dup

    def astar_belt(s, starts, goals):
        """starts: [(tile, arrive_dir, cost, tag)]; goals: {tile: belt_direction}. Returns (tag, steps) where
        steps = [(tile, 'belt'|'ug_in'|'ug_out', dir)] (belt dirs filled in afterwards)."""
        if type(s) is Router and route_accel.available() and isinstance(starts,(list,tuple)):
            result=route_accel.solve(s,starts,goals,s.ug_max-1 if s.allow_ug else 0)
            if result is not None:return result
        cnt = itertools.count()
        h = _heuristic(goals)
        pq, seen, queued = [], {}, {}
        # Arrival direction and history split this search into many states
        # on one tile. Static occupancy is identical for all of them until
        # this call returns. Never cache trail exclusions or across placements.
        legal=lru_cache(maxsize=None)(s.belt_ok)
        @lru_cache(maxsize=None)
        def first_exit(entrance,d,begin):
            for k in range(begin,s.ug_max):
                tile=add(entrance,d,k+1)
                if not legal(tile):continue
                if not s.ug_line_clear(entrance,d,k,s.ug):break
                return tile,k
            return None

        def push(t, v, forced, c, prev, tag):
            key = (t, v, forced)
            if key not in seen and c < queued.get(key, math.inf):
                queued[key] = c
                heapq.heappush(pq, (c + h(t), next(cnt), c, t, v, forced, prev, tag))

        for t, a, c, tag in starts:
            push(t, a, False, c, None, tag)
        while pq:
            f, _, c, t, a, forced, prev, tag = heapq.heappop(pq)
            key = (t, a, forced)
            if key in seen: continue
            mine = _Trail(seen[prev][1] if prev else None, key, prev)
            seen[key] = prev, mine
            if t in goals and not forced and a != opp(goals[t]):
                path, k = [], key
                while k is not None:
                    path.append(k); k = seen[k][0]
                return tag, path[::-1]
            reverse=opp(a)
            for v in ((a,) if forced else (N, E_, S_, W_)):
                if v == reverse: continue
                n = add(t, v)
                # An underground entrance can accept an unrelated side-loading
                # belt too. Apply the same rule as for ordinary belt tiles.
                if not legal(n) or n in mine: continue
                push(n, v, False, c + 1 + (v != a) * 0.2, key, tag)
                if not s.allow_ug: continue
                dest=first_exit(n,v,1)
                while dest:
                    x,k=dest
                    if x in mine:
                        dest=first_exit(n,v,k+1)
                        continue
                    push(x, v, True, c + 6 + k, key, tag)
                    if not getattr(s,"alternate_exits",False):
                        break
                    # The first free landing may face another obstruction.
                    # Dense districts can need a later exit with turning room.
                    dest=first_exit(n,v,k+1)
        return None, None

    def lay_belt(s, path, goal_dir):
        """path: A* states [(tile, arrive_dir, forced)]; forced = an underground exit whose entrance is the tile
        after the previous state. Returns [(tile, dir, kind)] and places the entities."""
        b, out = s.b, []
        for j, (t, a, forced) in enumerate(path):
            if forced:
                e_in = add(path[j - 1][0], a)
                out.append((e_in, a, "in")); out.append((t, a, "out")); continue
            if j + 1 == len(path): d = goal_dir
            elif path[j + 1][2]: d = path[j + 1][1]
            else: d = [v for v in (N, E_, S_, W_) if add(t, v) == path[j + 1][0]][0]
            out.append((t, d, "belt"))
        for t, d, kind in out:
            if kind == "belt": b.add(s.belt, t[0], t[1], d)
            else: b.add(s.ug, t[0], t[1], d, type="input" if kind == "in" else "output")
        return out

    def belt_tree(s, item, source, sinks):
        """source: ('port', port) = a product belt end, or ('edge', None) = a new entry on the west edge.
        sinks: connect/input ports (side-load stubs) of this item."""
        b = s.b
        routes = []      # laid paths of this item: [(tile, dir, kind)]
        # farthest consumer first: its long path passes the nearer ones, which then branch off it by splitters
        o = tuple(source[1]["belt_tile"]) if source[0] == "port" else (s.box[0], sum(p["belt_tile"][1] for p in sinks) / len(sinks))
        sinks = sorted(sinks, key=lambda p: -(abs(p["belt_tile"][0] - o[0]) + abs(p["belt_tile"][1] - o[1])))
        new_port = None
        for p in sinks:
            s.refresh(keep_ports={id(p)} | ({id(source[1])} if source[0] == "port" else set()))
            if source[0]=="edge":
                s.reserved.difference_update(t for t,k in getattr(b,"pinned",{}).items() if k==item)
            stub = tuple(p["belt_tile"]); gd = b.ents[b.occ[stub]]["d"]
            goals = {}
            for v in (opp(gd), (gd + 4) % 16, (gd + 12) % 16):   # from behind, or side-load into the stub
                g = add(stub, v)
                same = source[0] == "port" and g == add(tuple(source[1]["belt_tile"]), source[1]["flow"])
                if s.belt_ok(g, start=same):
                    goals[g] = opp(v)
            starts = []
            if routes and not s.allow_split:
                s.notes.append(f"bus: {item}: no splitter researched, so only one consumer gets a belt; feed the port at {stub} yourself")
                continue
            if not routes:
                if source[0] == "port":
                    sp = source[1]
                    st = add(tuple(sp["belt_tile"]), sp["flow"])
                    if st in b.occ or st in s.forbid:
                        s.notes.append(f"bus: {item}: no room after its product belt (taken / not buildable)"); return False
                    starts.append((st, sp["flow"], 0, None))
                elif s.entries is not None:     # the area's edge / the caller's belt for this item
                    ent = s.entries.get(item, []) if isinstance(s.entries, dict) else s.entries
                    for t0, v0 in ent:
                        if s.belt_ok(t0, start=True): starts.append((t0, v0, 0, None))
                    if isinstance(s.entries, dict) and not ent:
                        s.notes.append(f"bus: {item}: no input given for it - feed the port at {stub} yourself"); continue
                else:
                    # Leave exactly one reserved approach inside the routing
                    # area. A second free column lets other routes run across
                    # the approach, boxing a high-volume entry into a corner.
                    x0 = s.box[0] + 1
                    for y in range(s.box[1] + 1, s.box[3]):
                        if s.belt_ok((x0, y)) and s.belt_ok((x0 - 1, y)):
                            starts.append(((x0, y), E_, 0, None))
            else:
                for path in routes:                    # a splitter on a straight piece, 2nd output starts the branch
                    for j in range(1, len(path) - 1):
                        t, d, kind = path[j]
                        if kind != "belt" or path[j - 1][1] != d or path[j - 1][2] == "in" or path[j + 1][2] == "out": continue
                        if add(path[j - 1][0], d) != t: continue
                        if b.ents[b.occ[t]]["name"] != s.belt: continue  # splitter already used by another branch
                        for side in ((d + 4) % 16, (d + 12) % 16):
                            q = add(t, side); qn = add(q, d); qb = add(q, opp(d))
                            if not (s.belt_ok(q) and s.belt_ok(qn)): continue
                            if qb in b.occ and geo.etype(b.ents[b.occ[qb]]["name"]) in geo.BELT_TYPES: continue
                            starts.append((qn, d, 3, (t, q, d)))
            if not starts or not goals:
                s.notes.append(f"bus: {item}: no free start / end for a belt to the port at {stub} - feed it there yourself"); continue
            # the start tile of a splitter branch also needs room for the splitter itself
            s.block = set()
            for _ in range(6):
                tag, path = s.astar_belt(starts, goals)
                if path is None: break
                dup = s.self_cross(path)
                if not routes and source[0] == "edge":
                    # A route can double back under its own entry. The caller
                    # needs that tile to attach the upstream conveyor.
                    approach = add(path[0][0], opp(path[0][1]))
                    if approach in s.path_tiles(path):
                        dup.add(approach)
                if tag is not None and tag[1] in s.path_tiles(path):
                    dup.add(tag[1])            # the path ran over the tile its own splitter needs
                if not dup: break
                s.block |= dup; path = None
            if path is None:
                s.notes.append(f"bus: {item}: no belt path to the port at {stub} - feed it there yourself"); continue
            if tag is not None:          # the belt at t becomes a splitter covering t and q
                t, q, d = tag
                i = b.occ[t]; e = b.ents[i]
                w, hh = geo.size(s.splitter, d)
                e.update({"name": s.splitter, "tx": min(t[0], q[0]), "ty": min(t[1], q[1]), "d": d})
                e["x"], e["y"] = e["tx"] + w / 2, e["ty"] + hh / 2
                b.occ[q] = i
            laid = s.lay_belt(path, goals[path[-1][0]])
            routes.append(laid)
            s.spurs.append((p, laid))
            if not new_port and source[0] == "edge":
                t0 = laid[0][0]
                v0 = path[0][1]
                ff = add(t0, opp(v0))
                new_port = {"kind": "input", "item": item, "belt_tile": list(t0), "feed_from": list(ff),
                            "note": f"entry: {item} for every module of this design that needs it (belt comes in from {list(ff)})"}
                # Reserve the feed approach while subsequent branches are routed.
                b.ports.append(new_port)
            b.ports.remove(p)
        if source[0] == "port" and routes:
            b.ports.remove(source[1])
        s.routes[item] = routes
        return True

    def limit_branches(s):
        """Keep slow consumer spurs from filling with minutes of material.

        Entire-belt mode also sees *upstream* of the reader, through the
        gate. Only a splitter provides a reliable boundary. The two outputs,
        gate and turn can keep items in the signal even with an empty spur.
        """
        if not s.control:
            return
        import plan as P
        speed = P.BELTS[s.belt] / 8
        limited = []
        for port, path in s.spurs:
            rate = port.get("rate_per_s", 0)
            if not 0 < rate <= 1 or len(path) < 12:
                continue
            start = 0
            for j, (tile, _, _) in enumerate(path):
                if s.b.ents[s.b.occ[tile]]["name"] == s.splitter:
                    start = j + 1
            tail = path[start:]
            if len(tail) < 12:
                continue
            tile, direction, kind = tail[0]
            read, _, typ = tail[1]
            if kind != "belt" or typ != "belt" or add(tile, direction) != read:
                continue
            upstream = [s.b.ents[s.b.occ[q]] for d in (N, E_, S_, W_)
                        if (q := add(tile, opp(d))) in s.b.occ
                        and s.b.ents[s.b.occ[q]]["name"] == s.splitter
                        and s.b.ents[s.b.occ[q]]["d"] == d]
            if len(upstream) != 1:
                continue
            travel = sum(abs(a[0][0] - b[0][0]) + abs(a[0][1] - b[0][1])
                         for a, b in zip(tail, tail[1:])) / speed
            limit = 32 + math.ceil(rate * (travel + 8))
            if limit >= len(tail) * 3:
                continue
            gate = s.b.ents[s.b.occ[tile]]
            gate["circuit"] = {"read_belt": list(read), "mode": "entire_belt_hold",
                               "enable_if": [port["item"], "<", limit]}
            limited.append(f"{port['item']} < {limit}")
        if limited:
            s.notes.append("长支线按在途库存控制进料，避免低用量工序囤料。" + "、".join(limited))

    def limit_long_transfers(s, plan):
        """Throttle producers of slow, unbranched intermediates.

        A dedicated belt can otherwise absorb hundreds of expensive products
        before its consumer gets enough of the shared ingredients. Stop the
        unloading arm, leaving the whole belt moving so it can always drain.
        """
        ore_feed = plan.get("planet") == "gleba" and plan.get("limit_ore_buffers")
        if not s.control or (plan.get("planet") in ("gleba", "space-platform") and not ore_feed):
            return
        import plan as P
        signals = {}
        for port, path in s.spurs:
            item, rate = port["item"], port.get("rate_per_s", 0)
            if ore_feed and not rate:
                rate = sum(st["belt_load"].get(item, 0) for st in plan["stages"])
            minimum = 12 if ore_feed and rate <= .2 else 30
            if not (0 < rate <= .5 and len(path) >= minimum and len(s.routes.get(item, [])) == 1):
                continue
            producers = [st for st in plan["stages"] if item in st["products"]]
            if len(producers) != 1:
                continue
            st = producers[0]
            if (len(st["products"]) != 1 or st["fluids_out"] or not st["machine"].startswith("assembling-machine-")
                    or st.get("load", 1) >= .95):
                continue
            distance = sum(abs(a[0][0]-b[0][0]) + abs(a[0][1]-b[0][1]) for a, b in zip(path, path[1:]))
            transit = distance * 8 / P.BELTS[s.belt]
            signals[st["recipe"]] = (item, 4 + math.ceil(rate * (transit + 10)))
        if not signals:
            return
        limited = set()
        for arm in s.b.ents:
            if arm.get("circuit") or geo.etype(arm["name"]) != "inserter":
                continue
            pick, drop = geo.inserter_ends(dict(arm, n=arm["name"]))
            if pick not in s.b.occ or drop not in s.b.occ:
                continue
            src, out = s.b.ents[s.b.occ[pick]], s.b.ents[s.b.occ[drop]]
            if src.get("recipe") not in signals or out["name"] != s.belt or out.get("circuit"):
                continue
            item, limit = signals[src["recipe"]]
            arm["circuit"] = {"read_belt": list(drop), "mode": "entire_belt_hold",
                              "enable_if": [item, "<", limit]}
            limited.add(f"{item} < {limit}")
        if limited:
            s.notes.append("低用量长带在途库存充足时暂停出料臂，保留其他工序的原料。" + "、".join(sorted(limited)))

    def overflow(s, item, surplus):
        """the line makes more of item than it uses (a by-product: separation makes more ice than the science eats):
        a splitter on its belt, output priority to the consumers' side, the other output to an overflow port at the
        design's edge. Without it the belt backs up and stops the machine - and with it its other products."""
        if not s.allow_split:
            s.notes.append(f"bus: {item}: no splitter researched for the overflow belt")
            return False
        b = s.b
        routes = s.routes.get(item) or []
        starts = []
        for path in routes:
            for j in range(1, len(path) - 1):
                t, d, kind = path[j]
                if kind != "belt" or path[j - 1][1] != d or path[j - 1][2] == "in" or path[j + 1][2] == "out": continue
                if add(path[j - 1][0], d) != t: continue
                if b.ents[b.occ[t]]["name"] != s.belt: continue
                for side in ((d + 4) % 16, (d + 12) % 16):
                    q = add(t, side); qn = add(q, d); qb = add(q, opp(d))
                    if not (s.belt_ok(q) and s.belt_ok(qn)): continue
                    if qb in b.occ and geo.etype(b.ents[b.occ[qb]]["name"]) in geo.BELT_TYPES: continue
                    starts.append((qn, d, 3, (t, q, d, side)))
        goals = {}
        for y in range(s.box[1] + 1, s.box[3]):
            for x, v in ((s.box[2] - 1, E_), (s.box[0] + 1, W_)):
                if s.belt_ok((x, y)): goals[(x, y)] = v
        if not starts or not goals:
            s.notes.append(f"bus: {item}: {surplus:.1f}/min more is made than used and there is no room for an overflow "
                           f"belt - take it off the belt by hand or the line stops"); return False
        s.block = set()
        tag, path = s.astar_belt(starts, goals)
        if path is None or (tag and tag[1] in s.path_tiles(path)):
            s.notes.append(f"bus: {item}: no path for an overflow belt ({surplus:.1f}/min surplus) - take it off by hand"); return False
        t, q, d, side = tag
        i = b.occ[t]; e = b.ents[i]
        w, hh = geo.size(s.splitter, d)
        e.update({"name": s.splitter, "tx": min(t[0], q[0]), "ty": min(t[1], q[1]), "d": d,
                  "output_priority": "left" if side == (d + 4) % 16 else "right"})   # the consumers' side first
        e["x"], e["y"] = e["tx"] + w / 2, e["ty"] + hh / 2
        b.occ[q] = i
        laid = s.lay_belt(path, goals[path[-1][0]])
        end, fd, _ = laid[-1]
        b.ports.append({"kind": "output", "item": item, "belt_tile": list(end), "flow": fd, "overflow": True,
                        "note": f"overflow: {item} the line does not use (~{surplus:.1f}/min) - into a chest / recycler / "
                                f"furnace here. A splitter with output priority sends it here only when the consumers are full"})
        s.notes.append(f"bus: {item}: {surplus:.1f}/min surplus -> overflow port at {list(end)} (priority splitter)")
        return True

    # ---- pipes
    def pipe_ok(s, t, nets):
        if not s.free(t) or t in s.block: return False
        for v in (N, E_, S_, W_):
            n = add(t, v)
            if n in s.fluid and s.fluid[n] not in nets: return False
            if n in s.fluid_feed: return False
        return True

    def astar_pipe(s, net, target, end_tile=None, *, start_tile=None, underground=True):
        """Join two networks, or finish on an exact free tile for a requested outlet."""
        allowed = net | target
        tiles = lambda ids: [t for t, i in s.fluid.items() if i in ids and s.b.ents[i]["name"] == "pipe"]
        goals = [end_tile] if end_tile is not None else [add(x, v) for x in tiles(target) for v in VEC]
        tgt = {t for t in goals if s.pipe_ok(t, allowed)}
        if not tgt: return None
        starts=[]
        for x in tiles(net):
            for v in (N, E_, S_, W_):
                t = add(x, v)
                if start_tile is not None and t!=start_tile: continue
                if s.pipe_ok(t, allowed):starts.append((t,v,0,None))
        if type(s) is Router and route_accel.available():
            jump=PTG_MAX-(1 if start_tile is not None else 2) if underground else 0
            result=route_accel.solve(s,starts,dict.fromkeys(tgt,0),jump,allowed=allowed,exact=start_tile is not None)
            if result is not None:return result[1]
        h = _heuristic(tgt)
        cnt = itertools.count(); pq, seen = [], {}
        for t,v,_,_ in starts:heapq.heappush(pq, (h(t), next(cnt), 0, t, v, False, None))
        while pq:
            f, _, c, t, a, forced, prev = heapq.heappop(pq)
            key = (t, a, forced)
            if key in seen: continue
            mine = _Trail(seen[prev][1] if prev else None, key, prev)
            seen[key] = prev, mine
            if t in tgt and not forced:
                path, k = [], key
                while k is not None: path.append(k); k = seen[k][0]
                return path[::-1]
            for v in (N, E_, S_, W_):
                if forced and v != a: continue
                n = add(t, v)
                if n in mine: continue
                if (n, v, False) not in seen and s.pipe_ok(n, allowed):
                    heapq.heappush(pq, (c + 1 + h(n), next(cnt), c + 1, n, v, False, key))
                if forced or not underground or not s.free(n): continue
                # Exact tap-to-tap routes can require skipping otherwise
                # unoccupied exit cells to reach the far side of a crossing.
                for k in range(1, PTG_MAX if start_tile is not None else PTG_MAX-1):
                    x = add(n, v, k + 1)
                    if not s.free(x) or x in mine: continue
                    if not s.ug_line_clear(n, v, k, "pipe-to-ground"): break
                    cc = c + 4 + k
                    if (x, v, True) not in seen:
                        heapq.heappush(pq, (cc + h(x), next(cnt), cc, x, v, True, key))
                    if start_tile is None:break
        return None

    def lay_pipe(s, path):
        b, ids = s.b, []
        for j, (t, a, forced) in enumerate(path):
            if forced:
                e_in = add(path[j - 1][0], a)
                ids.append(b.add("pipe-to-ground", e_in[0], e_in[1], opp(a)))   # open side faces back
                ids.append(b.add("pipe-to-ground", t[0], t[1], a))              # open side faces forward
            else:
                ids.append(b.add("pipe", t[0], t[1]))
        return set(ids)

    def fluid_net(s, fluid, ports, want_in, want_out,prime=0):
        b = s.b
        nets = [set(p["net"]) for p in ports]
        net = nets[0]
        for p, other in sorted(zip(ports[1:], nets[1:]), key=lambda pn: abs(pn[0]["belt_tile"][1] - ports[0]["belt_tile"][1])):
            s.refresh(keep_ports={id(x) for x in ports})
            s.block = set()
            for _ in range(6):
                path = s.astar_pipe(net, other)
                if path is None: break
                dup = s.self_cross(path)
                if not dup: break
                s.block |= dup; path = None
            if path is None:
                s.notes.append(f"bus: {fluid}: no pipe path to the header at {p['belt_tile']}"); return False
            net |= other | s.lay_pipe(path)
        for p in ports: b.ports.remove(p)
        s.refresh()
        if want_in or want_out or prime:
            cands = []
            for t, i in s.fluid.items():
                if i not in net or b.ents[i]["name"] != "pipe": continue
                for v in (E_, N, S_, W_):
                    n = add(t, v)
                    if s.pipe_ok(n, net) and n not in s.arm and n not in s.fed:
                        cands.append((-n[0], abs(v - E_), n, t))
            if not cands:
                s.notes.append(f"bus: {fluid}: no free tile to tap the network"); return False
            _, _, n, t = min(cands)
            b.ports.append({"kind": "input" if want_in else "output", "item": fluid, "fluid": True, "belt_tile": list(t), "feed_from": list(n),
                            "net": sorted(net),
                            "note": f"{'pipe {} in here'.format(fluid) if want_in else '{} comes out here'.format(fluid)} - one pipe network joins every module that uses / makes it"})
            if prime:
                b.ports[-1].update(initial=prime,note="冷启动注入重油，启动后断开补液并保留底油。")
                if not want_in and not want_out:
                    b.ports[-1]["kind"]="prime"
        return True


def wide(b):
    """Avoid a layout-wide reroute around rows more than 120 tiles across."""
    return bool(b.ents) and max(e["tx"]for e in b.ents)-min(e["tx"]for e in b.ents)>120


def connect(b, p, belt, tries=6, tech=None):
    """run the automatic bus over a finished layout (layout.Build) for plan p; changes b in place.
    Items whose connection fails are routed first in the next try (rip-up and reroute); the try with the
    fewest failures is kept."""
    import copy
    items = sorted({x["item"] for x in b.ports if not x.get("fluid")})
    fluids = sorted({x["item"] for x in b.ports if x.get("fluid")})
    if len(p.get("stages",()))>=18 and len(fluids)>=6 and not wide(b):
        # Reserve independent corridors for the busiest intermediate and
        # the most heavily branched one. Start pipe routing with the most
        # connections, while the many short headers still have free space.
        from collections import Counter
        outputs={p["item"] for p in b.ports if p["kind"]=="output" and not p.get("fluid")}
        loads=Counter()
        branches=Counter()
        taps=Counter()
        for port in b.ports:
            if port["kind"] not in ("input","connect"):continue
            item=port["item"]
            if port.get("fluid"):taps[item]+=1
            elif item in outputs:
                branches[item]+=1
                loads[item]+=port.get("rate_per_s",0)
        if branches:
            priority=list(dict.fromkeys((max(loads,key=loads.get),max(branches,key=branches.get))))
            items=priority+[k for k in items if k not in priority]
        if taps:
            first=max(taps,key=taps.get)
            fluids=[first]+[k for k in fluids if k!=first]
    def promote(order, failed, distance):
        moved = list(order)
        floor = 0
        for item in order:
            if item not in failed:
                continue
            pos = moved.index(item)
            target = max(floor, pos - distance)
            moved.insert(target, moved.pop(pos))
            floor = target + 1
        return moved

    best, tried = None, set()
    reuse={}
    for _ in range(tries):
        tried.add((tuple(items), tuple(fluids)))
        bb = copy.deepcopy(b)
        failed, notes = _connect(bb, p, belt, items, fluids, tech, reuse)
        if best is None or len(failed) < len(best[1]):
            best = bb, failed, notes, items, fluids
        if not failed:
            break
        # Moving a failed connection to the front can block several unrelated
        # routes. Try small changes to the best order as well, skipping repeats.
        _, unresolved, _, belts, pipes = best
        full = (items, fluids, failed, len(items) + len(fluids))
        attempts = [(belts, pipes, unresolved, step) for step in (1, 3, 6)]
        attempts.insert(0 if len(tried) < 4 else len(attempts), full)
        for left, right, priority, step in attempts:
            items = promote(left, priority, step)
            fluids = promote(right, priority, step)
            if (tuple(items), tuple(fluids)) not in tried:
                break
        else:
            break
    bb, failed, notes, _, _ = best
    b.__dict__.update(bb.__dict__)
    return notes


def _connect(b, p, belt, items, fluids, tech=None, reuse=None):
    import copy
    r = Router(b, belt, tech)
    # Original module tiles stay put. Splitters only replace belts laid
    # after the first refresh. Reuse occupancy within this one trial.
    r._occupied_grids={}
    target = p["target"]
    import plan as P
    made = {}
    for st in p["stages"]:
        for x in geo_results(st["recipe"]):
            made.setdefault(x, []).append(st)
    failed = set()
    # On a fluid-only failure the next attempt often changes only the
    # pipe order. Reuse the belt geometry within this one solve. Deepcopy
    # preserves the shared port objects and keeps attempts independent.
    order=tuple(items)
    cached=reuse is not None and order in reuse
    if cached:
        r,failed=copy.deepcopy(reuse[order])
        b.__dict__.update(r.b.__dict__)
        r.b=b
    # belts: an intermediate's product belt to its consumers; a raw item fed in more than one place from one entry
    for item in (() if cached else items):
        ins = [x for x in b.ports if x["item"] == item and not x.get("fluid") and x["kind"] in ("input", "connect")]
        outs = [x for x in b.ports if x["item"] == item and not x.get("fluid")
                and x["kind"] == "output" and not x.get("byproduct")]
        if not ins: continue
        if p.get("ore_lines") and item in ("yumako", "jellynut") and not outs:
            # Separate fruit inlets keep each loop fresh and independently gated.
            continue
        n0 = len([x for x in r.notes if " no " in x])
        if item in p["base_inputs"]:
            # A co-product (e.g. steel from recycling low density structures)
            # has its own outlet. Do not silently replace a budgeted inlet.
            outs = []
        if outs and item != target:
            r.belt_tree(item, ("port", outs[0]), ins)
        elif not outs and ((len(ins) > 1 and r.allow_split) or (r.entries is not None and item != target)
                           or (len(ins) == 1 and ins[0].get("rate_per_s", 0) > 6)):
            # Heavily used inputs need an accessible full belt. A boxed-in
            # side stub may have room for only one feed arm.
            r.belt_tree(item, ("edge", None), ins)
            need = sum(st["belt_load"].get(item, 0) for st in p["stages"])
            cap = P.BELTS.get(belt, 15)
            if need > 0.8 * cap:
                r.notes.append(f"bus: {item}: the modules need {need:.1f}/s from one {belt} entry ({cap}/s) - feed a full belt "
                               f"there, or use a faster belt / a second entry")
        if len([x for x in r.notes if " no " in x]) > n0: failed.add(item)
        elif outs and item != target and r.routes.get(item):
            surplus = P.line_surplus(p["stages"], item)
            if surplus > 0 and not r.overflow(item, surplus * 60):
                failed.add(item)
    if not cached and reuse is not None and len(fluids)>1 and len(items)>=6 and not failed:
        reuse.clear()
        reuse[order]=copy.deepcopy((r,failed))
    for fl in fluids:
        ps = [x for x in b.ports if x.get("fluid") and x["item"] == fl]
        if len(ps) < 2: continue
        want_in = any(x["kind"] == "input" and not made.get(fl) for x in ps)
        # Keep recycled fluids in the circuit. Export genuine surplus only.
        want_out = bool(made.get(fl)) and (fl == target or P.line_surplus(p["stages"], fl) > 0)
        primer=p.get("startup_fluids",{}).get(fl,0) if fl=="heavy-oil" else 0
        if not r.fluid_net(fl, ps, want_in, want_out,primer): failed.add(fl)
    r.limit_branches()
    r.limit_long_transfers(p)
    return failed, r.notes


def P_amount(rn, item, machine=None):
    import plan as P
    return sum(P.gross_out(x, P.BASE_PROD.get(machine, 0)) for x in P.R[rn]["results"] if x["name"] == item)


def geo_results(rn):
    import plan as P
    return [x["name"] for x in P.R[rn]["results"]]
