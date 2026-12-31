"""Facilities, construction evidence and outlet accounting, separated by surface."""
import math
from collections import Counter


def contents(entity, field="items"):
    stock = Counter()
    for row in entity.get(field) or ():
        if len(row) >= 2:
            stock[row[0]] += row[1]
    return stock


def position(part):
    return [part["x"], part["y"]]


def slot_key(surface, pos):
    return f"{surface}:{pos[0]:g},{pos[1]:g}"


def retire_drill(wm, project, pos):
    """A mined-out drill destroyed during a raid cannot be placed again."""
    key = slot_key(project["surface"], pos)
    if (project.get("kind") != "belt-mine" or key in wm.registry.owned
            or project.get("confirmed", {}).get(key) != "electric-mining-drill"
            or key in project.get("dry_slots", {})):
        return
    # Keep the original footprint and receipt for layout/ore history only.
    project.setdefault("dry_slots", {})[key] = wm.tick
    project.pop("shopping", None)
    project.pop("shopping_left", None)
    bus = wm.mem.get("factory_bus")
    if bus and project["id"] in bus["jobs"]:
        bus["count"] -= 1


class Registry:
    def __init__(self, memory):
        self.projects = memory.setdefault("projects", {})
        self.owned = memory.setdefault("owned", {})

    def register(self, project_id, surface, tick, kind, parts, **spec):
        if project_id in self.projects:
            return self.projects[project_id]
        if not parts:
            raise ValueError("empty facility")
        coords = [position(d) for d in parts]
        project = dict(id=project_id, surface=surface, created_tick=tick, kind=kind,
                       owner="self", status="building", parts=parts, **spec)
        project["bbox"] = [[fn(x for x, _ in coords), fn(y for _, y in coords)] for fn in (min, max)]
        self.projects[project_id] = project
        return project

    def owns(self, surface, entity):
        if not entity or not entity.get("pos"):
            return False
        seen = self.owned.get(slot_key(surface, entity["pos"]))
        return bool(seen and seen["name"] == entity["name"] and
                    seen.get("unit") == entity.get("unit") and not entity.get("ghost"))

    def installed(self, surface, entity, project_id, tick):
        if entity.get("ghost"):
            raise ValueError("ghost is not an installed entity")
        pos = entity["pos"]
        self.owned[slot_key(surface, pos)] = dict(
            surface=surface, pos=pos, name=entity["name"], unit=entity.get("unit"),
            project=project_id, first=tick, last=tick, status=entity.get("status"))
        if p := self.projects.get(project_id):
            p.setdefault("confirmed", {})[slot_key(surface, pos)] = entity["name"]
            p.get("missing_units",{}).pop(slot_key(surface,pos),None)

    def import_confirmations(self, store):
        """Migrate older snapshots using successful placement receipts, never the plan alone."""
        older = {pid: p for pid, p in self.projects.items() if "confirmed" not in p}
        if not older:
            return
        for p in older.values():
            p["confirmed"] = {}
        for result in store.recent("result", 2500):
            if not result.get("verified") or ":place:" not in result.get("key", ""):
                continue
            pid = result["key"].split(":place:", 1)[0]
            p = older.get(pid)
            receipt = result.get("receipt", {})
            row = receipt.get("data", {}).get("entity")
            if (p and result.get("sent_tick", -1) >= p["created_tick"] and receipt.get("ok")
                    and row and row.get("name") and row.get("pos")):
                p["confirmed"].setdefault(slot_key(p["surface"], row["pos"]), row["name"])

    def recover_units(self,store,tick):
        """Backfill missing unit IDs on saves from before occlusion tracking."""
        needed={}
        for pid,p in self.projects.items():
            if (p.get("owner")!="self" or p.get("surface")!="nauvis" or p.get("status")=="abandoned"
                    or not p.get("confirmed")):
                continue
            confirmed=p.get("confirmed",{})
            for r in p["parts"]:
                key=slot_key(p["surface"],position(r))
                if (key not in self.owned and key not in p.get("missing_units",{})
                        and key not in p.get("dry_slots",{}) and confirmed.get(key)==r["item"]):
                    needed[pid,key]=p
        if not needed:
            return
        for action in store.placements(min(p["created_tick"] for p in needed.values()),tick):
            fields=action.get("key","").split(":",3)
            if len(fields)<3 or fields[1] not in ("place","place_series","place_belt_run"):
                continue
            pid,op,item=fields[:3]
            data=action["receipt"].get("data") or {}
            rows=[data.get("entity") or {}] if op=="place" else data.get("placed") or []
            for row in rows:
                if not row.get("unit") or not row.get("pos") or row.get("ghost") or row.get("force"):
                    continue
                name=row.get("name") or ("transport-belt" if op=="place_belt_run" else item)
                key=slot_key("nauvis",row["pos"])
                p=needed.get((pid,key))
                if p and p["created_tick"]<=action.get("sent_tick",-1)<=tick and name==p["confirmed"][key]:
                    p.setdefault("missing_units",{})[key]=row["unit"]
                    del needed[pid,key]
                    if not needed:
                        return

    def reappeared(self,wm):
        # A boundary crop or temporarily obscured tile is not proof of
        # destruction. Reclaim only the very same witnessed unit number.
        if wm.players or wm.mem.get("shared") or not wm.fresh("world","view"):
            return
        for pid,p in self.projects.items():
            lost=p.get("missing_units")
            if (not lost or p["surface"]!=wm.surface or p.get("owner")!="self"
                    or p.get("status")=="abandoned"):
                continue
            for r in p["parts"]:
                pt=position(r)
                key=slot_key(wm.surface,pt)
                if key not in lost or key in self.owned or p.get("confirmed",{}).get(key)!=r["item"]:
                    continue
                e=wm.at(pt,r["item"])
                if e and not e.get("force") and e.get("unit") and lost[key]==e["unit"]:
                    self.installed(wm.surface,e,pid,wm.view["t"])
                    if not lost:
                        break

    def refresh(self, wm):
        """Forget destroyed/replaced buildings only with positive coverage."""
        if not wm.complete:
            return
        self.reappeared(wm)
        for key, old in list(self.owned.items()):
            if old["surface"] != wm.surface or not wm.visible(old["pos"]):
                continue
            row = wm.at(old["pos"], old["name"])
            if not self.owns(wm.surface, row):
                del self.owned[key]
                project = self.projects.get(old["project"])
                if project:
                    if old.get("unit") and project.get("retired_units",{}).get(key)==old["unit"]:
                        continue
                    if old["name"] == "electric-mining-drill" and old.get("status") == "no_minable_resources":
                        retire_drill(wm, project, old["pos"])
                        if key in project.get("dry_slots",{}):
                            continue
                    elif old.get("unit") and project.get("owner")=="self" and wm.surface=="nauvis":
                        project.setdefault("missing_units",{})[key]=old["unit"]
                    project["status"] = "degraded"
                continue
            old.update(last=wm.view["t"], status=row.get("status"))
            if row["name"]=="rocket-silo" and "parts" in row and row.get("silo_status"):
                old["rocket_observation"]=dict(tick=wm.view["t"],parts=row["parts"],
                                               state=row["silo_status"])
            for field in ("items", "output", "fuel", "recipe", "input", "dir", "electric_net", "ammo", "fluid",
                          "robots_in", "repair_in", "logistic_net", "health", "max_health", "construction_radius",
                          "products_finished", "io", "pair","usable_slots","modules"):
                if field in row:
                    old[field] = row[field]
                elif not row.get("summary") or field in ("health", "max_health"):
                    old.pop(field, None)

    def local(self, surface, name=None):
        return [e for e in self.owned.values() if e["surface"] == surface and
                (not name or e["name"] == name)]

    def sources(self, surface, item, pos):
        found = []
        for e in self.local(surface):
            project = self.projects.get(e["project"], {})
            if project.get("kind") == "storage":
                rank = 0
            elif (e["pos"] == project.get("outlet") or
                  e["pos"] == project.get("bins", {}).get(item, {}).get("pos")):
                rank = 1
            elif "output" in e and (project.get("kind") in ("burner", "smelt", "batch","belt-smelt") or
                    (project.get("kind")=="electric" and project.get("status")=="degraded")):
                rank = 2
            else:
                continue
            if contents(e, "output" if rank == 2 else "items")[item] > 0:
                found.append((rank, math.dist(pos, e["pos"]), e))
            elif (project.get("transport")=="belt" and
                  project.get("bins",{}).get(item,{}).get("pos")==e["pos"] and
                  project.get("status") in ("installed","running")):
                # A pickup last seen empty may have refilled while we were away.
                found.append((rank+3,math.dist(pos,e["pos"]),e))
            elif (e["pos"] == project.get("outlet") and project.get("product") == item and
                  project.get("status") in ("running", "commissioning")):
                found.append((rank + 3, math.dist(pos, e["pos"]), e))
        return [r[2] for r in sorted(found, key=lambda r: r[:2])]

    def withdraw(self, surface, entity, item, amount, tick=None):
        seen = self.owned.get(slot_key(surface, entity["pos"]))
        p = self.projects.get((seen or {}).get("project"))
        if p and item == p.get("product") and entity["pos"] == p.get("outlet"):
            p["withdrawn"] = p.get("withdrawn", 0) + amount
            if tick is not None:
                p["withdraw_tick"] = tick

    def measure_visible(self, wm):
        """Sample commissioned lines while the player is busy with other jobs."""
        if not wm.complete or not wm.fresh("view"):
            return
        for p in self.projects.values():
            if p.get("transport")=="belt" and p.get("bins") and p["status"] in ("installed","running"):
                for item,spec in p["bins"].items():
                    row=wm.at(spec["pos"])
                    if (self.owns(wm.surface,row) and row.get("usable_slots")==spec.get("limit")
                            and contents(row)[item]):
                        p.setdefault("produced",{}).setdefault(item,wm.tick)
                if p["bins"].keys()<=p.get("produced",{}).keys():
                    p["status"]="running"
                    p.setdefault("started",wm.tick)
            if p.get("meters") and p.get("transport")=="belt":
                from faiThink.skills.bus_meter import sample
                sample(wm,p)
                continue
            if (p.get("target") and p.get("product") and p.get("started") is not None
                    and p.get("owner") == "self"
                    and p["status"] in ("installed", "commissioning", "running")):
                self.measure(wm, p, wm.cfg["factory"])

    def measure(self, wm, project, cfg):
        """Sample only a dedicated owned chest, never upstream stock or global statistics."""
        p = project
        if p["surface"] != wm.surface or not p.get("outlet") or "started" not in p:
            return
        row = wm.at(p["outlet"])
        if not self.owns(wm.surface, row) or row.get("summary"):
            return
        t = wm.view["t"]
        if t < p["started"] + cfg["warmup_s"] * 60 or t < p.get("withdraw_tick", 0):
            return
        value = contents(row)[p["product"]] + p.get("withdrawn", 0)
        self.sample(p, cfg, t, value, row.get("unit"))

    @staticmethod
    def sample(p, cfg, t, value, unit):
        if not unit or t < p["started"] + cfg["warmup_s"]*60 or t < p.get("withdraw_tick", 0):
            return
        if p.get("meter_unit") != unit:
            for key in ("baseline", "rates", "windows"):
                p.pop(key, None)
            if p.get("status") == "running":
                p["status"] = "commissioning"
        p["meter_unit"] = unit
        start, initial = p.setdefault("baseline", [t, value])
        if value < initial or t < start:
            p["baseline"] = [t, value]
            p.pop("rates", None)
            p.pop("windows", None)
            p["status"] = "commissioning"
        elif t - start >= cfg["measure_s"] * 60:
            rate = round((value - initial) * 3600 / (t - start), 3)
            window = dict(start=start, end=t, count=value - initial, per_min=rate)
            p["windows"] = (p.get("windows", []) + [window])[-cfg["measure_windows"]:]
            p["baseline"] = [t, value]
            p["rates"] = dict(measured=min(w["per_min"] for w in p["windows"]),
                              window_s=(t - p["windows"][0]["start"]) / 60, at_tick=t)
            p["status"] = ("running" if len(p["windows"]) >= cfg["measure_windows"]
                           and p["rates"]["measured"] >= p["target"] * cfg["min_rate_fraction"]
                           else "commissioning")
