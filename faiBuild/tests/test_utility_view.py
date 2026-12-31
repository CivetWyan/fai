import copy
import gzip
import json
from pathlib import Path
import unittest

import grid_observation
import projects


class UtilityView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p=Path(__file__).parents[1]/"data/utility-observations.json.gz"
        cls.frames=json.loads(gzip.decompress(p.read_bytes()))

    def test_split_boxes_and_neighbour(self):
        sample=self.frames["jet"]
        v=sample["observed"]
        self.assertEqual(len({e["electric_net"]for e in v["entities"]if e.get("electric_net")}),2)
        self.assertEqual(len(v["fluid_networks"]),10)
        self.assertTrue(all(len(n["fluids"])==1 for n in v["fluid_networks"]))
        plant=next(u for u in v["entities"]if u.get("recipe")=="coal-liquefaction")
        self.assertNotIn("fluid_net",plant)
        ids=plant["fluid_nets"]
        self.assertEqual(len(ids),5)
        self.assertEqual(ids[0],ids[2])
        self.assertEqual(len(set(ids)),4)
        q=projects.plan(kind="diagnose",**sample)
        self.assertEqual(q["grid"]["state"],"connected")
        self.assertEqual(q["present"],719)
        self.assertEqual(q["grid"]["poles"],43)
        self.assertEqual(q["status_counts"]["steam_reserve"],1)
        self.assertNotIn("configuration",{x["category"]for x in q["findings"]})

    def test_split_seen_at_same_time(self):
        sample=copy.deepcopy(self.frames["polar"])
        q=projects.plan(kind="diagnose",**sample)
        self.assertEqual(q["grid"]["state"],"connected")
        self.assertGreater(q["coldest_pipe"]["temperature"],500)
        e=next(u for u in sample["observed"]["entities"]if u.get("electric_net")and u["type"]=="electric-pole")
        e["electric_net"]+=1
        q=projects.plan(kind="diagnose",**sample)
        self.assertEqual(q["stage"],"power")
        self.assertEqual(q["grid"]["state"],"separate")
        self.assertTrue(any("separate_grids" in x["reasons"]for x in q["findings"]))

    def test_different_ticks_need_recheck(self):
        d=dict(place=[dict(item="small-electric-pole",x=i+.5,y=.5)for i in (1,2)])
        actual={(i+.5,.5):dict(observed_tick=100*i,electric_net=i)for i in (1,2)}
        self.assertEqual(grid_observation.inspect(d,actual)["state"],"partial")

    def test_dark_panels_and_active_consumer(self):
        sample=copy.deepcopy(self.frames["sunRed"])
        for e in sample["observed"]["entities"]:
            if e["type"]=="solar-panel":e["status"]="no_power"
        q=projects.plan(kind="diagnose",**sample)
        self.assertEqual(q["status_counts"]["solar_idle"],30)
        self.assertTrue(q["grid"]["stored_mj"]>0)
        self.assertNotEqual(q["stage"],"power")
        e=next(u for u in sample["observed"]["entities"]if u["type"]=="assembling-machine")
        e["status"]="no_power"
        self.assertEqual(projects.plan(kind="diagnose",**sample)["stage"],"power")

    def test_equivalent_generator(self):
        for name in ["steam-engine","steam-turbine","storage-tank"]:
            self.assertFalse(grid_observation.direction_mismatch(name,"west",4))
            self.assertTrue(grid_observation.direction_mismatch(name,"south",4))
        for name in ("transport-belt","heat-exchanger","pipe-to-ground","pump"):
            self.assertTrue(grid_observation.direction_mismatch(name,"west",4))
