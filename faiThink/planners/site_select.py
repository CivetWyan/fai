"""Siting on known, free tiles. Coordinates always refer to entity centres."""
import math

from faiThink.skills.base import cliff_tiles, footprint
from faiThink.social.ownership import foreign, local_fire_effect, protected_chunks


class Site:
    def __init__(self, wm, project=None, *, plan_after_fire=False):
        self.wm = wm
        self.permitted = None
        if wm.surface == "vulcanus":
            red = protected_chunks(wm)
            self.permitted = set(map(tuple,wm.view.get("chunks",[])))-red if red is not None else set()
        self.busy = set(cliff_tiles(wm.view))
        self.avoid = [e["pos"] for e in foreign(wm)] if wm.cfg["social"]["keep_distance"] else []
        for row in wm.view.get("entities", []):
            if plan_after_fire and local_fire_effect(wm,row):
                continue
            if row.get("pos") and row.get("type") not in ("character", "item-entity", "construction-robot", "logistic-robot"):
                self.busy.update(footprint(dict(item=row["name"], x=row["pos"][0], y=row["pos"][1],
                                                direction=row.get("dir"))))
        for p in wm.registry.projects.values():
            if p["surface"] == wm.surface and p["id"] != project and p["status"] != "abandoned":
                self.busy.update(map(tuple,p.get("reserved_cells",())))
                for row in p["parts"] + p.get("rails", []):
                    self.busy.update(footprint(row))
        if wm.surface=="nauvis" and "landing-nauvis" in wm.registry.projects:
            from faiThink.planners.pack_loop import reserved
            self.busy.update(reserved(wm))
        for zone in wm.mem.get("forbidden", []):
            if zone["surface"] == wm.surface:
                x, y = zone["pos"]
                r = zone["radius"]
                self.busy.update((i, j) for i in range(math.floor(x-r), math.ceil(x+r+1))
                                 for j in range(math.floor(y-r), math.ceil(y+r+1)))
        self.radius = wm.cfg["social"]["keep_distance"]
        self.risks = [r["pos"] for r in wm.local.get("nests", {}).values()] + [
            t["pos"] for t in wm.local["dangers"]
            if wm.tick - t["tick"] < wm.cfg["reflex"]["danger_ticks"]]

    def free(self, p):
        return ((self.permitted is None or (p[0]//32,p[1]//32) in self.permitted)
                and p not in self.busy and self.wm.tile(p) == "."
                and self.wm.tile(p, "fluid_grid") in (".", "?")
                and all(math.dist(p, q) >= self.radius + 1 for q in self.avoid)
                and all(math.dist(p, q) > self.wm.cfg["reflex"]["avoid_radius"] for q in self.risks))

    def fits(self, parts):
        used = set()
        for row in parts:
            cells = footprint(row)
            if cells & used or not all(self.free(p) for p in cells):
                return False
            used |= cells
        return True

    def locate(self, template, near, radius=50, margin=0, land_only=True, alignment=1):
        x, y = map(math.floor, near)
        cells = {cell for row in template for cell in footprint(row)}
        if margin:
            cells = {(i+dx, j+dy) for i, j in cells for dx in range(-margin, margin+1)
                     for dy in range(-margin, margin+1)}
        for dx, dy in spiral(radius):
            if (x+dx)%alignment or (y+dy)%alignment:
                continue
            if all(self.free((x+dx+i, y+dy+j)) and
                   (not land_only or self.wm.tile((x+dx+i, y+dy+j), "resource_grid") in (".", "?"))
                   for i, j in cells):
                return [dict(row, x=row["x"]+x+dx, y=row["y"]+y+dy) for row in template]
        return []


def spiral(radius):
    yield 0, 0
    for d in range(1, radius+1):
        for offset in range(-d, d):
            yield offset, -d
            yield d, offset
            yield -offset, d
            yield -d, -offset
