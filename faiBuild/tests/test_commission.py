"""The world export, including partially observed cargo, is advisory only."""
from pathlib import Path
import unittest
import sys
import copy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import projects
import project_web
import fb


def demo(which):
    return next(v["request"]for v in project_web.examples()if v["id"]=="ship-"+which)


def get(req):
    return req["state"]["world"]["platforms"][0]


class CommissionTests(unittest.TestCase):
    def test_split(self):
        req=demo("drive")
        source=copy.deepcopy(req)
        q=fb.call("project",request=req)
        self.assertEqual(source,req)
        self.assertEqual(q["stage"],"distribution")
        self.assertEqual(q["propulsion"]["paired"],0)
        self.assertGreater(q["propulsion"]["fuel"],9000)
        self.assertGreater(q["propulsion"]["oxidizer"],9000)
        self.assertEqual(len(q["propulsion"]["unpaired"]),10)
        self.assertFalse(q["departure_authorized"])
        self.assertFalse(q["execution"]["writes_to_game"])

    def test_transit(self):
        req=demo("transit")
        q=projects.plan(req)
        self.assertEqual(q["stage"],"transit")
        self.assertTrue(q["trial_only"])
        self.assertIn("trial",[x["code"] for x in q["validation"]["issues"]])
        self.assertFalse(q["arrived"])
        self.assertEqual(q["propulsion"]["paired"],10)
        p=q["progress"]
        self.assertGreater(p["mean_km_s"],100)
        self.assertEqual(p["km"]+p["remaining_km"],15000)
        self.assertGreater(p["estimate_s"],0)
        self.assertNotIn("blueprint",q)

    def test_bad(self):
        for option in [dict(leg=9),dict(platform=-1),dict(expected_blueprint='x'),dict(platform=True),
                       dict(previous=demo("transit")["state"]),dict(target={"kind":"commission"})]:
            self.assertEqual(projects.call(dict(demo("transit"),**option))["status"],"blocked")
        for field,value in (("paired",0),("fuel",0),("oxidizer",0),("total",200),("pairs",[])):
            r=demo("transit")
            get(r)["drive"][field]=value
            self.assertEqual(projects.call(r)["status"],"blocked")

    def test_monitor(self):
        r=demo("transit")
        s=get(r)
        s.update(location="fulgora",connection=None,state="paused",distance=None,speed=0)
        q=projects.plan(r)
        self.assertEqual(q["stage"],"arrived")
        self.assertTrue(q["arrived"])
        q=projects.plan(dict(r,leg=2))
        self.assertEqual(q["stage"],"review")
        self.assertFalse(q["arrived"])
        s["damaged_tiles"]=1
        self.assertEqual(projects.plan(r)["stage"],"repair")
        s["deletion"]=920
        self.assertEqual(projects.plan(r)["stage"],"deletion")
        self.assertEqual(projects.plan(dict(r,now_tick=s["drive"]["t"]+1000))["stage"],"observe")
        s.update(deletion=0,damaged_tiles=0)
        s.pop("drive")
        self.assertEqual(projects.plan(r)["stage"],"observe")

    def test_backwards(self):
        r=demo("transit")
        q=get(r)
        q["distance"]=.1
        self.assertEqual(projects.plan(r)["stage"],"drift")
        q["connection"]="nauvis-gleba"
        self.assertEqual(projects.plan(r)["stage"],"route")

    def test_supply(self):
        r=demo("transit")
        self.assertEqual(projects.plan(dict(r,reserve={"ice":320}))["stage"],"supplies")
        self.assertEqual(projects.plan(dict(r,reserve={"iron-plate":8700}))["stage"],"capacity")
        r1=dict(r,reserve=[dict(item="ice",count=4,quality="legendary")])
        self.assertEqual(projects.plan(r1)["missing"][0]["quality"],"legendary")
        get(r)["hub"]["contents"].append(["...",5])
        self.assertEqual(projects.plan(dict(r,reserve={"ice":320}))["stage"],"observe")


if __name__=="__main__":unittest.main()
