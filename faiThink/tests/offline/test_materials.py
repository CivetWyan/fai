import tempfile
import unittest

from faiThink.core.registry import position, slot_key
from faiThink.core.store import Store
from faiThink.planners.fluids import link, tile
from faiThink.planners.site_select import Site
from faiThink.skills.base import footprint, part, place
from faiThink.skills.batch import cell_parts, design, observe
from faiThink.skills.build import build_list
from faiThink.skills.oil import refinery, well
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


class Materials(unittest.TestCase):
    def setUp(self):
        self.w = world("oil")
        self.w.cfg["social"]["keep_distance"] = 0

    def test_cell_shapes(self):
        for product, machine, qty, ingredients in (
            ("steel-plate", "stone-furnace", 40, {"iron-plate": 200}),
            ("stone-brick", "stone-furnace", 20, {"stone": 40}),
            ("engine-unit", "assembling-machine-2", 5, {"steel-plate": 5, "pipe": 10, "iron-gear-wheel": 5})):
            parts, powered, feeds = cell_parts(product, machine, qty)
            self.assertEqual({f["item"]: f["batch"] for f in feeds}, ingredients)
            self.assertEqual(sum(len(footprint(d)) for d in parts), len(set().union(*map(footprint, parts))))
            self.assertEqual(parts[-1]["item"], "wooden-chest")
            self.assertIn(len(parts)-2, powered)
        with self.assertRaises(ValueError):
            cell_parts("sulfur", "chemical-plant", 1)

    def test_cell_needs_output(self):
        p = design(self.w, "kiln", "steel-plate", 36, [27,-16], [27,-4])
        p["status"] = "commissioning"
        self.assertFalse(observe(self.w, p))
        row = dict(name="wooden-chest", type="container", unit=87654,
                   items=[["steel-plate",1]], pos=p["outlet"])
        self.w.by_pos[tuple(row["pos"])] = [row]
        self.assertFalse(observe(self.w, p))
        self.w.registry.installed("nauvis", row, "kiln", self.w.tick)
        self.assertTrue(observe(self.w, p))

    def test_well_and_intake(self):
        w = self.w
        _, step = well(w, [27,-4])
        self.assertEqual(step.args["item"], "pumpjack")
        well_project = w.registry.projects["well-1"]
        self.assertEqual(well_project["tap"], [48.5,-22.5])
        rows = refinery(w, well_project["tap"], [27,-4])
        self.assertTrue(Site(w).fits(rows))
        self.assertEqual([e.get("recipe") for e in rows[:3]], ["basic-oil-processing","plastic-bar","sulfur"])
        self.assertEqual(sum(d["item"] == "offshore-pump" for d in rows), 1)
        tunnels = [d for d in rows if d["item"] == "pipe-to-ground"]
        self.assertTrue(tunnels)
        self.assertEqual(len(tunnels) % 2, 0)
        for i in range(0, len(tunnels), 2):
            from faiThink.skills.base import direction
            self.assertEqual((direction(tunnels[i]["direction"])+8)%16,
                             direction(tunnels[i+1]["direction"]))
        gas = [position(d) for d in rows if d.get("fluid") == "petroleum-gas"]
        water = [position(d) for d in rows if d.get("fluid") == "water"]
        self.assertTrue(all(abs(a-c)+abs(b-d)>1 for a,b in gas for c,d in water))

    def test_no_unknown_or_mixed_routes(self):
        s = Site(self.w)
        self.assertFalse(link(s, (10,12), (450,1), "water"))
        self.assertFalse(link(s, (15,-30), (16,-32), "water", {(16,-32)}))
        run = link(s, (29,-33), (39,-33), "water", buried=False)
        self.assertTrue(run)
        self.assertEqual(tile(position(run[-1])), (39,-33))
        self.assertTrue(all(d["item"] == "pipe" for d in run))

    def test_destroyed_ghost_requires_evidence(self):
        w = self.w
        pos = [49.5,-28.5]
        row = dict(name="entity-ghost", pos=pos, type="entity-ghost", unit=10000, ghost="pipe")
        w.by_pos[tuple(pos)] = [row]
        w.view["entities"].append(row)
        w.view["entities_total"] += 1
        p = w.registry.register("oil", w.surface, w.tick, "refinery", [part("pipe", *pos)])
        proposal = place(p["parts"][0], "oil", "recover")
        self.assertIsNotNone(check(w, proposal))
        self.assertIsNone(build_list(w, p)[1])
        with tempfile.TemporaryDirectory() as root, Store(root) as store:
            store.commit(w.tick, "result", dict(key=proposal.key, verified=True, sent_tick=w.tick,
                         receipt=dict(ok=True,data=dict(entity=dict(pos=pos,name="pipe",unit=9876)))))
            w.registry.import_confirmations(store)
        self.assertEqual(p["confirmed"][slot_key(w.surface, pos)], "pipe")
        self.assertIsNone(check(w, proposal))
        self.assertEqual(build_list(w, p)[1].name, "place")
        row["ghost"] = "inserter"
        self.assertIsNotNone(check(w, proposal))
        row["ghost"] = "pipe"
        w.mem["shared"] = True
        self.assertIsNotNone(check(w, proposal))
        self.assertIsNone(build_list(w, p)[1])
