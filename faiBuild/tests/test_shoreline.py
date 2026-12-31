"""Wet crossings with usable bridges and obstructed dry station approaches."""
import unittest
import copy

import projects
import rail_cases
import rail_sites
import rail
import shuttle
import terrain


class Shoreline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases=rail_cases.shorelines()

    def test_bridge_alone_is_not_enough(self):
        r=self.cases["delta"]
        span=rail.design(r["start"],r["end"],area=r["area"])
        self.assertTrue(span["validation"]["ok"])
        self.assertEqual((span["start"],span["end"]),(r["start"],r["end"]))
        with self.assertRaisesRegex(ValueError,"车站|专列"):
            projects.plan(dict(r,search=0))
        plan=projects.plan(r)
        self.assertEqual(plan["site_search"]["shift"],[[-2,4],[0,4]])
        self.assertEqual(plan["start"],[-1,5])
        self.assertEqual(plan["end"],[83,5])
        self.assertEqual(plan["site_search"]["distance"],10)
        fixed=projects.plan(dict(r,start=plan["start"],end=plan["end"],search=0))
        self.assertEqual(plan["blueprint_sha256"],fixed["blueprint_sha256"])
        self.assertEqual(plan["with_train_blueprint"],fixed["with_train_blueprint"])

    def test_axes_and_reverse(self):
        for name,r in self.cases.items():
            with self.subTest(shore=name):
                q=projects.plan(r)
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["site_search"]["actual"],[q["start"],q["end"]])
                self.assertTrue(all(abs(v)<=r["search"]for row in q["site_search"]["shift"]for v in row))
                for p in q["design"]["place"]:
                    if p.get("block")=="bridge":continue
                    self.assertTrue(all(terrain.zone(r["area"],pt)in terrain.BUILD for pt in shuttle._tiles(p)))

    def test_direct_shuttle_and_limits(self):
        r=self.cases["delta"]
        a,b=r["start"],r["end"]
        self.assertFalse(shuttle.design(a,b,area=r["area"])["validation"]["ok"])
        q=shuttle.design(a,b,area=r["area"],search=6)
        self.assertTrue(q["validation"]["ok"])
        self.assertTrue(q["site_search"]["distance"])
        self.assertFalse(shuttle.design(a,b,area=r["area"],search=1)["validation"]["ok"])
        with self.assertRaises(ValueError):projects.plan(dict(r,search=81))
        with self.assertRaises(ValueError):projects.plan(dict(r,search=1))
        with self.assertRaises(ValueError):projects.plan(dict(r,search=0,dock_layout="invalid"))

    def test_avoid_protected_station_and_bridge_tiles(self):
        a=copy.deepcopy(rail_cases.make()["area"])
        for p in ((-6,1),(1,1),(6,-1)):
            match=next(rail_sites.candidates([1,1],[83,1],a,"fulgora",wagons=1,search=12,
                       researched=None,variants=("standard",),protected=[p]))
            s,e,_,meta=match
            self.assertGreater(meta["distance"],0)
            _,_,ground,_=rail._line(s,e,a,"fulgora",True)
            self.assertNotIn(p,ground)
            self.assertNotIn((p[0]-s[0],p[1]-s[1]),rail_sites.footprint("fulgora",(1,0),True,1,False))


if __name__=="__main__":unittest.main()
