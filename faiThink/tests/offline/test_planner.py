import unittest
from collections import Counter

from faiThink.config import prototypes
from faiThink.plan.economy import demand, hand_bill
from faiThink.plan.milestones import PLAYBOOK, met
from faiThink.plan.research_planner import choices, order_for
from faiThink.planners.site_select import Site
from faiThink.skills.base import footprint, part
from faiThink.skills.build import build_list
from faiThink.skills.mining import mine_pair
from faiThink.skills.power import plant, steam_site
from faiThink.tests.ingame.furnaces import propose
from faiThink.tests.offline.helpers import own, world


class Planning(unittest.TestCase):
    def test_furnaces(self):
        w = world()
        self.assertEqual(w.stock["stone-furnace"], 1)
        self.assertEqual(propose(w).args["target"], "stone")
        w.frames["inv"]["main"]["slots"].append([5, "stone", 50])
        step = propose(w)
        self.assertEqual((step.name, step.args["recipe"], step.args["count"]), ("craft", "stone-furnace", 5))
        w.me["crafting_queue"] = [["stone-furnace", 4, False]]
        self.assertIsNone(propose(w))

    def test_no_overcommit(self):
        bill = hand_bill({"stone-furnace": 1, "burner-mining-drill": 1},
                         {"stone-furnace": 1, "iron-plate": 5}, set())
        self.assertEqual(bill.missing, {"stone": 5, "iron-plate": 4})
        self.assertFalse(bill.locked)
        self.assertIn("lab", hand_bill({"lab": 1}, {}, set()).locked)

    def test_yield_and_deficits(self):
        self.assertEqual(hand_bill({"transport-belt": 3}, {}, set()).missing, {"iron-plate": 6})
        self.assertEqual(hand_bill({"lab": 1}, {}, {"electronics"}).missing,
                         {"iron-plate": 36, "copper-plate": 15})
        d = demand({"iron-gear-wheel": 60}, set(), {"iron-plate": 20})
        self.assertEqual(d["iron-ore"], 100)

    def test_playbook_dependencies(self):
        tree = prototypes()["technologies"]
        w = world()
        for m in PLAYBOOK.values():
            for tech in m.get("research", []):
                self.assertIn(tech, tree)
            for product in m.get("targets", {}):
                self.assertIn(product, prototypes()["items"])
            self.assertFalse(met(w, m["done_when"]), m)
        plan = order_for(["automation"], set())
        self.assertLess(plan.index("electronics"), plan.index("automation-science-pack"))
        self.assertEqual({q["tech"] for q in choices(w, ["automation"], [])}, {"steam-power", "electronics"})
        self.assertEqual(choices(w, ["automation"], [])[0]["trigger"]["type"], "craft-item")

    def test_mine_placement(self):
        w = world()
        for ore in ("iron-ore", "coal", "stone", "copper-ore"):
            p = mine_pair(w, ore, ore)
            self.assertEqual(len(p["parts"]), 2)
            d, dst = p["parts"]
            tiles = next(r["tiles"] for r in w.view["resources"] if r["name"] == ore)
            self.assertGreaterEqual(sum(q for x,y,q in tiles if (x,y) in footprint(d)),
                                    w.cfg["factory"]["mine_reserve"])
            self.assertFalse(footprint(d) & footprint(dst))
            self.assertTrue(Site(w, ore).fits(p["parts"]))

    def test_steam_siting(self):
        w = world()
        layout = steam_site(w)
        self.assertTrue(layout)
        self.assertTrue(Site(w).fits(layout))
        for n in range(4):
            parts = plant(0, 0, n)
            self.assertEqual(sum(len(footprint(p)) for p in parts), 24)
            self.assertEqual(len(set.union(*(footprint(p) for p in parts))), 24)

    def test_resume_build(self):
        w = world("furnaces")
        parts = [part("stone-furnace", 1+i*3, 1) for i in range(5)]
        p = w.registry.register("T", w.surface, w.tick, "trial", parts)
        for row in w.view["entities"]:
            if row["name"] == "stone-furnace":
                w.registry.installed(w.surface, row, "T", w.tick)
        self.assertEqual(build_list(w, p), (True, None))
        w.by_pos.pop((7, 1))
        w.registry.refresh(w)
        ready, step = build_list(w, p)
        self.assertFalse(ready)
        self.assertEqual((step.name, step.args["x"]), ("place", 7))

    def test_outlet_meter(self):
        w = world("gear")
        row = next(e for e in w.view["entities"] if e.get("items") and e["items"][0][0] == "iron-gear-wheel")
        w.registry.installed(w.surface, row, "gear", w.tick)
        p = w.registry.register("gear", w.surface, w.tick, "line", [part("wooden-chest", *row["pos"])],
                                started=w.tick-9000, outlet=row["pos"], product="iron-gear-wheel", target=60)
        cfg = w.cfg["factory"]
        w.registry.measure(w, p, cfg)
        for _ in range(2):
            w.view["t"] += 18000
            w.status["server_tick"] += 18000
            row["items"][0][1] += 290
            w.registry.withdraw(w.surface, row, "iron-gear-wheel", 10)
            w.registry.measure(w, p, cfg)
        self.assertEqual(p["rates"]["measured"], 60)
        self.assertTrue(met(w, {"produced_rate":{"item":"iron-gear-wheel", "per_min":60,"window_s":600}}))
        self.assertFalse(met(w, {"produced_rate":{"item":"iron-gear-wheel", "per_min":61,"window_s":600}}))
        row["unit"] += 1
        w.registry.refresh(w)
        self.assertFalse(w.registry.owns(w.surface, row))
        self.assertEqual(p["status"], "degraded")
