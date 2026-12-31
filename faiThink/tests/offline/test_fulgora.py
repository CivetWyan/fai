import unittest
from collections import Counter

from faiThink.core.registry import position
from faiThink.planners.electromagnetics import maker, oil_cell, orientations, plates, science, conductors
from faiThink.planners.fluids import near, tile
from faiThink.planners.fulgora import link_power, salvage_site
from faiThink.skills.base import footprint, part
from faiThink.skills.electromagnetics import requirements, take_inputs
from faiThink.skills.fulgora import collect, make_room, slots, supplement
from faiThink.skills.vulcanus import quota
from faiThink.tests.offline.helpers import world


class Fulgora(unittest.TestCase):
    def test_slow_order_spare_drill_and_overflow(self):
        w = world("sorted_scrap")
        for e in w.view["entities"]:
            if e.get("unit") and e.get("force") is None and e["name"]!="character":
                w.registry.installed(w.surface,e,"colony",w.tick)
        box = next(e for e in w.view["entities"] if e.get("unit")==108)
        machines = [e for e in w.view["entities"] if e["name"]=="recycler"]
        self.assertEqual(len(machines),4)
        for i,r in enumerate(machines):
            p = w.registry.register("fulgora-recovery-"+str(i+1),w.surface,w.tick,"salvage",
                  [part("recycler",*r["pos"])],machine=r["pos"],outlets=[box["pos"]] if not i else [])
            p["status"]="running"
        w.registry.refresh(w)
        self.assertLess(slots(box),36)
        self.assertIsNone(make_room(w))
        ready,step = supplement(w)
        self.assertFalse(ready)
        self.assertEqual(step.project,"fulgora-recovery-5")
        box["items"] = [["iron-gear-wheel",3500],["holmium-ore",1]]
        self.assertIsNone(collect(w,"holmium-ore",20,"shop",3))
        self.assertEqual(collect(w,"holmium-ore",1,"shop",3).args["count"],1)
        step = make_room(w)
        self.assertEqual(step.name,"place")
        self.assertEqual(step.args["item"],"steel-chest")
        self.assertIsNone(w.local.get("salvage_move"))

    def test_hand_placed_drills_overlap_scrap(self):
        w = world("scrap")
        ore = {(x,y) for r in w.view["resources"] if r["name"]=="scrap" for x,y,_ in r["tiles"]}
        group = [salvage_site(w,n) for n in range(1,5)]
        self.assertTrue(all(group))
        self.assertGreaterEqual(sum(len(p["drills"]) for p in group),5)
        rows = [d for p in group for d in p["parts"]]
        for d in rows:
            if d["item"]=="electric-mining-drill":
                self.assertTrue(ore.intersection(footprint(d)))
        extra = link_power(w,group)
        self.assertTrue(any(d["item"]=="lightning-rod" for d in extra))
        self.assert_disjoint(rows+extra)

    def assert_disjoint(self,rows):
        used = set()
        for r in rows:
            cells = footprint(r)
            self.assertFalse(used.intersection(cells),r)
            used.update(cells)
        fluids = {tile(position(d)):d["fluid"] for d in rows if d["item"]=="pipe"}
        for t,k in fluids.items():
            self.assertTrue(all(fluids.get(n,k)==k for n in near(t)),(t,k))

    def test_island_works_and_separate_stone_receipts(self):
        w = world("storm")
        for template in (science,conductors):
            rows,_,tap = template()
            for plan,inlet in orientations(rows,tap):
                self.assert_disjoint(plan)
                self.assertFalse(any(tile(inlet) in footprint(r) for r in plan))
        a = plates(w,[-1,-1])
        b = maker(w,a["machine"])
        line = oil_cell(w,[-15,-8],final=True)
        wire = oil_cell(w,line["machine"],final=False)
        group = [a,b,line,wire]
        extra = link_power(w,group,7,38)
        rows = [d for p in group for d in p["parts"]]+extra
        self.assert_disjoint(rows)
        total = Counter(d["item"] for d in rows)
        self.assertEqual(total["offshore-pump"],2)
        self.assertLessEqual(total["chemical-plant"],8)
        self.assertLessEqual(total["accumulator"],48)
        self.assertNotIn("recipe",line["parts"][0])
        buried=[d for d in line["parts"] if d.get("fluid")=="electrolyte" and d["item"]=="pipe-to-ground"]
        self.assertEqual(len(buried),2)
        from faiThink.skills.base import DELTAS
        a,b=buried
        for end,other in ((a,b),(b,a)):
            dx,dy=DELTAS[end["direction"]]
            self.assertEqual([end["x"]-other["x"],end["y"]-other["y"]],[2*dx,2*dy])
        first,second = requirements(120)
        self.assertLessEqual(600+first["holmium-plate"]+second["holmium-plate"],815)
        self.assertEqual(second["solution-stone"],56)
        self.assertEqual(second["electrolyte-stone"],254)
        quota(line,{"solution-stone":56,"electrolyte-stone":254})
        w.frames["inv"]["main"]["slots"] = [[i+1,"stone",n] for i,n in enumerate([50]*5+[4])]
        self.assertFalse(take_inputs(w,line)[0])
        self.assertEqual(w.mem["shortage"],{"stone":56})
        line["delivered"] = {"solution-stone":56}
        self.assertTrue(take_inputs(w,line)[0])
        self.assertEqual([f["batch"] for f in line["inputs"] if f["item"]=="stone"],[56,254])

    def test_running_recycler_has_real_output_and_connected_equipment(self):
        w = world("salvage")
        self.assertIn("holmium-processing",w.done)
        machines = [e for e in w.view["entities"] if e["name"] in ("electric-mining-drill","recycler")]
        self.assertEqual(len(machines),3)
        self.assertEqual(len({r["electric_net"] for r in machines}),1)
        self.assertTrue(any(k=="holmium-ore" and n>0 for e in w.view["entities"]
                            for k,n,*_ in e.get("items",[]) if e["name"]=="steel-chest"))
