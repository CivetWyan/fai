"""The current frame is authoritative. Older observations are navigation hints only."""
import asyncio
import math
import time
from collections import Counter

from faiThink.core.registry import Registry, slot_key


class World:
    def __init__(self, cfg, memory=None):
        self.cfg = cfg
        self.mem = memory or {}
        self.registry = Registry(self.mem)
        self.frames = {}
        self.status = {}
        self.by_pos = {}
        self.changed = {}
        self.research_since = None
        self.research_samples = []
        self.last_damage = 0
        self.sighted = []
        self.counters = Counter()
        self.events = []
        self.death_event = asyncio.Event()
        self._production = {}
        self.mem.setdefault("plan_version", 0)
        self.mem.setdefault("finished", [])
        self.mem.setdefault("failures", {})
        self.mem.setdefault("deaths", [])
        self.mem.setdefault("surfaces", {})

    @property
    def tick(self):
        return int(self.status.get("server_tick") or self.me.get("t", 0))

    @property
    def lag(self):
        return max(0, self.tick - (self.status.get("mirror_tick") or 0))

    @property
    def mode(self):
        rules = self.cfg["reflex"]
        if self.lag > rules["lag_blind_ticks"]:
            return "blind"
        return "caution" if self.lag >= rules["lag_caution_ticks"] else "normal"

    @property
    def me(self):
        return self.frames.get("self", {})

    @property
    def surface(self):
        return self.me.get("surface")

    @property
    def pos(self):
        return self.me.get("pos", [0, 0])

    @property
    def view(self):
        v = self.frames.get("view", {})
        return v if v.get("surface") == self.surface else {}

    @property
    def complete(self):
        v = self.view
        return bool(v.get("grid")) and v.get("entities_total", 0) <= len(v.get("entities", []))

    @property
    def local(self):
        return self.mem["surfaces"].setdefault(self.surface, {
            "base": self.pos, "resources": {}, "dangers": [], "explored": [], "water": []})

    @property
    def stock(self):
        rows = self.frames.get("inv", {}).get("main", {}).get("slots", [])
        result = Counter()
        for _, item, count, *quality in rows:
            if not quality or quality[0] in ("normal", None):
                result[item] += count
        return result

    @property
    def queued(self):
        result = Counter()
        for recipe, count, *sub in self.me.get("crafting_queue") or ():
            if not sub or not sub[0]:
                result[recipe] += count
        return result

    @property
    def research(self):
        r = self.frames.get("research", {})
        full = self.frames.get("research_full", {})
        result = {**r}
        if "researched" not in r and len(full.get("researched", [])) == r.get("researched_count"):
            result.update(researched=full.get("researched", []), available=full.get("available", []))
        return result

    @property
    def done(self):
        return set(self.research.get("researched", []))

    @property
    def players(self):
        return [p for p in self.frames.get("world", {}).get("players", ())
                if p.get("connected") and p["name"] != self.me.get("name")
                and not (p.get("spectator") and self.cfg.get("studio_camera"))]

    @property
    def alive(self):
        me = self.me
        remote = me.get("controller") == "remote" and (me.get("remote_view") or me.get("in_hub"))
        return bool(me.get("connected", True) and not me.get("ticks_to_respawn") and
                    me.get("health", 1 if remote else 0) > 0)

    def fresh(self, *kinds):
        max_age = self.cfg["executor"]["fresh_ticks"]
        return all(0 <= self.tick - self.frames.get(k, {}).get("t", -max_age - 1) <= max_age
                   and time.monotonic() - self.changed.get(k, 0) <= max_age / 60 for k in kinds)

    def tile(self, pos, field="grid"):
        if not self.view:
            return "?"
        x0, y0 = self.view.get("origin", [0, 0])
        i, j = math.floor(pos[0]) - x0, math.floor(pos[1]) - y0
        rows = self.view.get(field) or []
        return rows[j][i] if 0 <= j < len(rows) and 0 <= i < len(rows[j]) else "?"

    def visible(self, pos):
        return self.tile(pos) not in ("?", " ")

    def at(self, pos, name=None, ghosts=False):
        if not self.visible(pos):
            return None
        for row in self.by_pos.get(tuple(pos), []):
            if ((not name or row["name"] == name) and (ghosts or not row.get("ghost"))
                    and not (row.get("type")=="rail-remnants" and row.get("force")=="neutral" and not name)
                    and row.get("type") not in ("character", "item-entity", "construction-robot", "logistic-robot",
                                                "rocket-silo-rocket", "rocket-silo-rocket-shadow", "cargo-pod")):
                return row
        return None

    def find(self, unit):
        if isinstance(unit, (list, tuple)):
            return self.at(unit)
        if isinstance(unit, dict):
            return self.at(unit["pos"], unit.get("name"))
        return next((e for e in self.view.get("entities", []) if e.get("unit") == unit), None)

    def observe(self, status, frames):
        if status:
            self.status = status
        previous = self.view.get("t"), self.surface
        for k, data in frames.items():
            if not data or data.get("t", 0) < self.frames.get(k, {}).get("t", -1):
                continue
            if data.get("t") == self.frames.get(k, {}).get("t") and k in self.frames:
                continue
            if k == "view":
                data = data.copy()
                # Lua's empty associative tables serialize as arrays on dry land.
                for legend in ("fluid_legend","ground_legend"):
                    if data.get(legend) == []:
                        data[legend] = {}
                if data.get("entities_extra"):
                    # Additional visible rows describe footprints only.
                    data["entities"] = data.get("entities", []) + data.pop("entities_extra")
            if k == "research":
                old = self.frames.get(k, {})
                if old.get("current") != data.get("current"):
                    self.research_samples.clear()
                if data.get("current") and data.get("progress") is not None:
                    samples = self.research_samples
                    if not samples or data["t"] - samples[-1][0] >= 600:
                        samples.append((data["t"], data["progress"]))
                        while len(samples) > 1 and samples[1][0] <= data["t"] - 36000:
                            samples.pop(0)
                # The current technology can stay selected indefinitely with empty labs.
                # Use game ticks and observed progress, independent of errands or movement.
                if (not data.get("current") or self.mem.get("paused") or self.mode=="blind"):
                    self.research_since = None
                elif (self.research_since is None or old.get("current")!=data["current"]
                      or old.get("progress")!=data.get("progress")):
                    self.research_since = data["t"]
            self.changed[k] = time.monotonic()
            self.frames[k] = data
        self.mem["tick"] = self.tick
        if self.view and previous != (self.view.get("t"), self.surface):
            self.by_pos = {}
            for row in self.view.get("entities", []):
                if "pos" in row:
                    self.by_pos.setdefault(tuple(row["pos"]), []).append(row)
            self._map()
            self.registry.refresh(self)
            # A walk or a long craft can span the entire useful observation
            # window. Count fresh readings while these actions are in flight.
            if self.mem.get("factory_bus") and not self.mem.get("paused") and self.alive:
                from faiThink.planners.green_support import observe
                observe(self,self.mem["factory_bus"])
                # Emergency jobs can run for minutes without a factory
                # planning pass. Retire lost generation while repairs run.
                if (self.surface=="nauvis" and self.complete and self.mem.get("power")
                        and not 0<=self.tick-self.mem.get("power_sample",-120)<120):
                    from faiThink.plan.energy import budget
                    budget(self,self.mem["power"].get("reserve_kw",0))
                    self.mem["power_sample"]=self.tick
        if "radar" in frames and self.surface == "nauvis":
            from faiThink.planners.threats import radar_nests
            radar_nests(self)
        if "research" in frames and "researched" in self.research:
            self.mem["research"] = sorted(self.done)

    @property
    def research_stalled(self):
        return (self.research_since is not None and self.fresh("research")
                and self.frames["research"]["t"] - self.research_since >= 30*60)

    def _map(self):
        local, view = self.local, self.view
        if self.me.get("pos") and self.me.get("controller", "character") == "character":
            bounds = local.setdefault("visited_bounds", [list(self.pos), list(self.pos)])
            for i, coord in enumerate(self.pos):
                bounds[0][i] = min(bounds[0][i], coord)
                bounds[1][i] = max(bounds[1][i], coord)
        explored = set(map(tuple, local["explored"]))
        explored.update(map(tuple, view.get("chunks", [])))
        local["explored"] = [list(c) for c in sorted(explored)]
        if self.surface=="nauvis":
            from faiThink.planners.field_path import observe_shore
            observe_shore(local,view)
        for r in view.get("resources", []):
            if not r.get("tiles"):
                continue
            tiles = sorted(r["tiles"], key=lambda p: -p[2])
            richest = tiles[0]
            key = f"{richest[0] // 32},{richest[1] // 32}"
            local["resources"].setdefault(r["name"], {})[key] = dict(
                pos=[richest[0] + 0.5, richest[1] + 0.5], tick=view["t"], amount=r["amount"],
                count=r["count"], source="view")
        if self.complete and "trees" in view:
            patches = local["resources"].get("wood", {})
            for key, record in list(patches.items()):
                if (key == "natural" or key.startswith("trees:")) and self.visible(record["pos"]):
                    del patches[key]
        for kind, points in (("wood", view.get("trees")), ("stone", [r[1:3] for r in view.get("rocks", [])])):
            if points:
                nearest = min(points, key=lambda p: math.dist(p, self.pos))
                if kind == "wood":
                    patches = local["resources"].setdefault(kind, {})
                    # Retain a route back to a nearer forest even after it
                    # leaves the view on a mining or construction trip.
                    for pos in points:
                        key = f"trees:{math.floor(pos[0]/32)},{math.floor(pos[1]/32)}"
                        if key not in patches or math.dist(pos,local["base"]) < math.dist(patches[key]["pos"],local["base"]):
                            patches[key] = dict(pos=pos,tick=view["t"],source="view")
                local["resources"].setdefault(kind, {})["natural"] = dict(
                    pos=nearest, tick=view["t"], source="view")
        if view.get("fluid_grid"):
            x0, y0 = view["origin"]
            for j, row in enumerate(view["fluid_grid"]):
                i = row.find("W")
                if i >= 0:
                    local["water"] = [x0 + i, y0 + j]
                    break
        for enemy in view.get("enemies", []):
            if enemy[1] in ("unit-spawner", "turret"):
                local.setdefault("nests", {})[slot_key(self.surface, enemy[2:4])] = {
                    "pos": enemy[2:4], "tick": view["t"], "name": enemy[0]}
        for key, nest in list(local.get("nests", {}).items()):
            if self.visible(nest["pos"]) and nest["tick"] < view["t"]:
                del local["nests"][key]

    def production(self, surface=None, *, max_age_ticks=1200):
        """Return the last sample, fresh by default for two 600-tick periods."""
        sample = self._production.get(self.surface if surface is None else surface)
        if sample is None:
            return {}
        frame, received = sample
        age = self.tick - frame["t"]
        fresh = (0 <= age <= max_age_ticks and
                 time.monotonic() - received <= max_age_ticks / 60)
        return dict(frame, age_ticks=age, fresh=fresh)

    def event(self, event):
        kind = event["kind"]
        if kind == "production":
            surface = event.get("surface")
            tick = event.get("t", event.get("tick"))
            if not surface or not isinstance(tick, int):
                return
            previous = self._production.get(surface)
            if previous is None or tick > previous[0]["t"]:
                # Lua serializes an empty item dictionary as an empty array.
                frame = dict(surface=surface, t=tick,
                             items_per_minute=event.get("items_per_minute") or {},
                             networks=event.get("networks") or [])
                for key in ("visible", "paired", "coverage", "observed_ticks"):
                    if key in event:
                        frame[key] = event[key]
                self._production[surface] = frame, time.monotonic()
            return
        self.events = (self.events + [event])[-40:]
        if kind in ("died", "chat", "research_finished", "alert", "reconnecting"):
            self.mem["plan_version"] += 1
        if kind == "died" and self.surface:
            spot = event.get("pos") or self.me.get("physical_pos") or self.pos
            when = event.get("tick") or event.get("t") or self.tick
            self.mem["deaths"] = (self.mem["deaths"] + [when])[-100:]
            surface = event.get("surface") or self.me.get("physical_surface") or self.surface
            self.mem["last_death"] = dict(tick=when, surface=surface, pos=spot, cause=event.get("cause"),
                                          corpse_pos=event.get("corpse_pos"), lost=event.get("lost"))
            self.death_event.set()
            self.mem["corpse"] = dict(surface=surface, pos=event.get("corpse_pos") or spot, tick=when)
            self.local["dangers"] = (self.local["dangers"] + [self.mem["corpse"]])[-30:]
        if kind == "self_damaged":
            self.last_damage = time.monotonic()
        if kind == "alert" and self.surface and event.get("pos") and event.get("surface", self.surface) == self.surface:
            from faiThink.planners.threats import alert
            alert(self, event)
        if kind == "enemy_sighted" and event.get("surface") == self.surface:
            self.sighted = [(time.monotonic(), e["pos"]) for e in event.get("enemies", [])]
        if kind == "enemy_out_of_sight" and not event.get("in_sight"):
            self.sighted = []

    def summary(self):
        return dict(tick=self.tick, surface=self.surface, pos=self.pos, hp=self.me.get("health"),
                    production=self.production(),
                    lag=self.lag, mode=self.mode, inventory=dict(self.stock), queue=dict(self.queued),
                    current=self.research.get("current"), researched=sorted(self.done),
                    milestone=self.mem.get("milestone"), paused=self.mem.get("paused", False),
                    waiting=self.mem.get("waiting"),blocker=self.mem.get("blocker"),
                    stall=self.mem.get("industrial",{}).get("alert"),
                    research_progress=self.research.get("progress"),
                    shortage=self.mem.get("shortage"),job=self.mem.get("active_job",{}).get("name"),
                    defense=self.local.get("defense_report") if self.surface else None,
                    deaths=len(self.mem["deaths"]), projects={
                        key: {k: p[k] for k in ("kind", "surface", "status", "bbox", "rates") if k in p}
                        for key, p in self.registry.projects.items()})
