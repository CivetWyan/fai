import unittest
from collections import Counter
from unittest.mock import Mock

from faiThink.core.registry import contents, position
from faiThink.plan.energy import budget, planned
from faiThink.plan.industry_phase import science_line
from faiThink.plan.milestones import PLAYBOOK
from faiThink.plan.tactician import Tactician
from faiThink.planners.mall import template
from faiThink.skills.base import footprint, part
from faiThink.skills.electric import electric_site
from faiThink.skills.mall import design
from faiThink.skills.mall import limit_outputs
from faiThink.skills.power import extend_row, plant
from faiThink.tests.offline.helpers import world


def factory():
    w = world("red")
    extra = ["logistics", "electric-mining-drill", "fast-inserter", "gun-turret",
             "logistic-science-pack", "steel-processing"]
    research = w.frames["research_full"]["researched"]
    research.extend(n for n in extra if n not in research)
    w.frames["research"]["researched_count"] = len(research)
    for e in w.view["entities"]:
        if (e.get("unit") and e["name"] != "character" and not e.get("force")
                and not e["name"].startswith("crash-site-")):
            w.registry.installed(w.surface, e, "existing", w.tick)
    w.registry.refresh(w)
    w.local["base"] = [0,0]
    w.registry.register("lab-1", w.surface, w.tick, "lab", [part("lab", 41.5, 36.5)], pole=[43.5,37.5])
    return w


class Industry(unittest.IsolatedAsyncioTestCase):
    def test_plate_loader_can_reach_inserter_machine(self):
        from faiThink.skills.mall import inserter_inlet
        w = factory()
        design(w)
        p = w.registry.projects["mall-1"]
        inlets = [f["pos"] for f in p["inputs"] if inserter_inlet(p,f)]
        self.assertEqual(len(inlets),1)
        self.assertEqual(inlets[0][0],p["bins"]["inserter"]["pos"][0]-3)

    def test_extend_owned_boiler_only(self):
        w = world("green")
        parts = plant(60,5,2,2)
        p = w.registry.register("steam-2",w.surface,w.tick,"steam",parts,
                                burners=[position(parts[2])],pole=position(parts[4]),capacity_kw=1800)
        p.update(status="running",started=w.tick)
        self.assertEqual(extend_row(w),([],None))
        for e in w.view["entities"]:
            if e.get("unit") and not e.get("force") and e["name"]!="character":
                w.registry.installed(w.surface,e,p["id"],w.tick)
        w.registry.refresh(w)
        rows,parent = extend_row(w)
        self.assertEqual(parent,p["id"])
        self.assertEqual([position(r) for r in rows[:3]], [[55.5,5.5],[54.5,5.5],[52.5,6]])
        self.assertTrue(all(d["fluid"]=="water" for d in rows[:2]))
        self.assertEqual(sum(d["item"]=="steam-engine" for d in rows),2)
        self.assertFalse(any(d["item"]=="offshore-pump" for d in rows))
        w.at([57.5,6],"boiler")["status"] = "no_input_fluid"
        self.assertEqual(extend_row(w),([],None))

    def test_reopen_output_with_item_still_in_hand(self):
        w = world("held_belt")
        arm = w.at([-27.5,20.5])
        box = w.at([-27.5,21.5])
        self.assertEqual(arm["hand"],["transport-belt",1])
        p = w.registry.register("mall-1",w.surface,w.tick,"mall",
                 [part("fast-inserter",*arm["pos"],"north")],
                 bins={"transport-belt":dict(pos=box["pos"],arm=0,paused=True,limit=600)})
        for e in (arm,box):
            w.registry.installed(w.surface,e,p["id"],w.tick)
        step = limit_outputs(w,p)
        self.assertEqual(step.name,"rotate")
        self.assertTrue(step.args["reverse"])
        self.assertEqual(step.expect["value"],0)
        arm["hand"]=["iron-plate",1]
        self.assertIsNone(limit_outputs(w,p))

    def test_mall_footprints_and_energy(self):
        parts, feeds, bins = template()
        self.assertTrue(set(PLAYBOOK["M2.2"]["products"]) <= set(bins))
        used = Counter(tile for p in parts for tile in footprint(p))
        self.assertEqual(max(used.values()), 1)
        w = factory()
        self.assertEqual(budget(w)["capacity_kw"], 900)
        self.assertIsNone(design(w))
        self.assertGreater(planned(w), 1000)
        p = w.registry.projects["mall-1"]
        self.assertEqual(len(p["parts"]), len({(r["x"], r["y"]) for r in p["parts"]}))
        for f in p["inputs"]:
            self.assertEqual(p["parts"][f["index"]]["item"], "wooden-chest")

    def test_buffered_electric(self):
        w = factory()
        for item in ("iron-ore", "copper-ore", "coal"):
            parts = electric_site(w, item)
            self.assertEqual(parts[0]["item"], "electric-mining-drill")
            self.assertEqual(parts[-1]["item"], "wooden-chest")
            self.assertEqual(len(parts), 2 if item=="coal" else 4)
            used = Counter(t for p in parts for t in footprint(p))
            self.assertEqual(max(used.values()),1)

    async def test_room_for_two_lines(self):
        w = factory()
        design(w)
        w.me["pos"] = [16,29]
        t = Tactician(w, Mock())
        for pid in ("green", "red-main"):
            await science_line(w, t, pid)
            p = w.registry.projects[pid]
            self.assertEqual(len(p["inputs"]), 2)
            self.assertGreater(len(p["parts"]), 50)
        used = Counter(t for p in w.registry.projects.values() for d in p["parts"] for t in footprint(d))
        self.assertEqual(max(used.values()), 1)
