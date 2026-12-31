import math
import unittest

from faiThink.core.registry import position
from faiThink.exec.classify import classify
from faiThink.exec.executor import observed
from faiThink.plan.milestones import met
from faiThink.plan.research_planner import order_for
from faiThink.planners.chemistry import PLANTS, locate
from faiThink.planners.railway import design
from faiThink.planners.site_select import Site
from faiThink.reflex.escape import passage, reachable
from faiThink.skills.automation import BATTERY, PANEL, PORT, SUIT, devices, grid_plan, outfit, solar
from faiThink.skills.base import Step, footprint, part
from faiThink.skills.railway import dispatch, train
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


def unlock(w, *goals):
    known = w.frames["research_full"]["researched"]
    known.extend(order_for(goals, w.done))
    w.frames["research"]["researched_count"] = len(known)


class Automation(unittest.TestCase):
    def test_cannot_touch_a_busy_or_unverified_exit(self):
        w = world("enclosed")
        self.assertLess(len(reachable(w, tuple(map(math.floor, w.pos)))), 20)
        error = "approach: no reachable free tile next to it"
        self.assertEqual(classify(error), "unreachable")
        w.mem["failures"]["red"] = dict(tick=w.tick, count=3, failure="unknown", error=error)
        d = part("inserter", -29.5, 24.5, "south")
        row = w.at(position(d))
        self.assertEqual(row["unit"], 1873)
        p = w.registry.register("mine", w.surface, w.tick, "electric", [d])
        p["status"] = "running"
        self.assertIsNone(passage(w))
        w.registry.installed(w.surface, row, p["id"], w.tick)
        row["hand"] = ["iron-plate", 1]
        self.assertIsNone(passage(w))
        row.pop("hand")
        step = passage(w)
        self.assertEqual(step.args, {"entity": 1873})
        self.assertIsNone(check(w, step))
        self.assertEqual(step.effects["egress"]["part"], d)
        w.mem["shared"] = True
        self.assertIsNone(passage(w))

    def test_cells_outlets_and_pipes(self):
        w = world("blue")
        w.cfg["social"]["keep_distance"] = 0
        unlock(w, "advanced-oil-processing", "electric-engine", "processing-unit",
               "rocket-fuel", "concrete", "battery")
        for key, fn in PLANTS.items():
            with self.subTest(key):
                b, _, crude = fn()
                tap = [48.5,-22.5] if crude else None
                rows, feeds, bins = locate(w, key, tap or [27,-4], [27,-4], tap)
                self.assertTrue(Site(w).fits(rows))
                self.assertEqual(len(b.machines), sum(bool(r.get("recipe")) for r in rows))
                self.assertEqual(sum(r["item"]=="offshore-pump" for r in rows), 1)
                self.assertEqual(len({tuple(v["pos"]) for v in bins.values()}), len(bins))
                self.assertTrue(all(position(rows[v["index"]]) == v["pos"] for v in feeds))
                self.assertFalse({tuple(v["pos"]) for v in bins.values()} &
                                 {tuple(v["pos"]) for v in feeds})

    def test_armor_is_read_back_and_no_foreign_grid(self):
        w = world("blue")
        unlock(w, "power-armor", "personal-roboport-equipment", "battery-equipment")
        inv = w.frames["inv"]
        inv["armor"]["slots"] = [[1, SUIT, 1]]
        inv["armor_grid"] = dict(w=7,h=7,equipment=[])
        with self.assertRaises(ValueError):
            outfit(w)
        step = Step("put_equipment",dict(item=PORT,x=0,y=0),dict(kind="grid", pos=[0,0]),"personal")
        self.assertIsNotNone(check(w, step))
        w.mem["equipped_by_ai"] = SUIT
        self.assertIsNone(check(w, step))
        inv["armor_grid"]["equipment"] = [[PORT,0,0,0,"ghost"]]
        self.assertFalse(observed(w, step))
        self.assertIsNotNone(check(w, step))
        inv["armor_grid"]["equipment"] = [[PORT,0,0,50],[BATTERY,2,0,0],[PANEL,3,0]]
        self.assertTrue(observed(w, step))
        self.assertTrue(met(w, {"facility":"personal"}))
        self.assertEqual(len(devices(w)), 3)

    def test_solar_needs_positive_evidence(self):
        w = world("blue")
        w.cfg["social"]["keep_distance"] = 0
        unlock(w, "solar-energy", "electric-energy-accumulators")
        solar(w, [27,-4])
        rows = w.registry.projects["solar-1"]["parts"]
        self.assertEqual(sum(r["item"] == "solar-panel" for r in rows), 10)
        self.assertEqual(sum(map(lambda d:len(footprint(d)), rows)), len(set().union(*map(footprint,rows))))
        self.assertFalse(met(w, {"facility": "solar"}))

    def test_grid_matches_observed_dimensions(self):
        w = world("mobility")
        grid = w.frames["inv"]["armor_grid"]
        self.assertEqual((grid["w"], grid["h"]), (6,8))
        plan = grid_plan(w)
        self.assertEqual(len([name for name,x,y in plan if name==PANEL]), 8)
        self.assertTrue(all(x < grid["w"] and y < grid["h"] for name,x,y in plan))
        self.assertTrue(all((name,x,y) in plan for (x,y),name in devices(w).items()))


class Rail(unittest.TestCase):
    def test_private_mine_delivery_site(self):
        w = world("first_platform")
        w.cfg["social"]["keep_distance"] = 0
        unlock(w,"electric-mining-drill")
        route=design(w,[27,-4])
        self.assertTrue(Site(w).fits(route["rows"]))
        self.assertTrue(all(Site(w).free(tuple(q)) for q in route["reserved_cells"][:3]))
        self.assertEqual(route["traffic"],"right")
        self.assertEqual([d["item"] for d in route["rolling"]],["locomotive","cargo-wagon"])
        self.assertEqual(route["rails"][-1]["end"],route["origin"])
        self.assertEqual({q["role"] for q in route["stops"]},{"load","drop","fuel"})
        self.assertGreater(route["materials"]["electric-mining-drill"],1)
        self.assertEqual(len(route["service"]["schedule"]["interrupts"]),1)

    def test_train_is_matched_by_all_carriages(self):
        w = world("first_platform")
        p = w.registry.register("rail",w.surface,w.tick,"rail",[part("train-stop",1,3)],
                                cars=[21,14,16],names=["A","B"])
        row = dict(id=101, manual=True, front_movers=1, back_movers=1, carriage_units=[16,14,21])
        w.view["trains"] = [row]
        step = dispatch(w, p, row)
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        row["schedule"] = dict(records=[dict(station="A",wait=[])])
        self.assertTrue(observed(w,step))
        self.assertEqual(dispatch(w,p,row).name, "change_train_wait_condition")
        row["carriage_units"] = [16,14,40]
        self.assertIsNone(train(w,p))
        self.assertIsNotNone(check(w,step))
