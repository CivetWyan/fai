"""Test actual recorded robot work orders, safe belt tie-ins and interrupted upgrades."""
from pathlib import Path
import copy
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fb
import foreman
import project_web
import projects
import retrofit


class UpdateJobs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=json.loads(Path(__file__).resolve().parents[1].joinpath('data/renovation_samples.json').read_text(encoding='utf8'))
        cls.bus=next(z["request"]for z in project_web.examples()if z["id"]=="bus-live")

    def setUp(self):
        self.ring,self.patch=[dict(goal,view=copy.deepcopy(self.data["view"]))for goal in self.data["goals"]]
        self.v=copy.deepcopy(self.data["view"])

    def audit(self,**opts):
        return projects.plan(dict(kind="upgrade_check",target=self.ring,observed=self.v,**opts))

    def test_in_game(self):
        for req,n in ((self.ring,24),(self.patch,2)):
            p=projects.plan(req)
            self.assertEqual(len(p["changes"]),n)
            v=fb.call("upgrade_check",target=req,observed=self.data["after"],expect_sha256=p["before_sha256"])
            self.assertTrue(v["satisfied"])
            self.assertEqual(v["counts"],{"complete":n})
            self.assertFalse(v["execution"]["writes_to_game"])
            self.assertFalse(v["remaining"])
        self.assertEqual(len(projects.plan(self.patch)["upgrade_orders"]["batches"][0]["selections"]),2)

    def test_site(self):
        self.assertEqual(self.audit()["stage"],"upgrade")
        records=self.v["entities"]
        first=next(e for e in records if e["pos"]==[.5,.5])
        first.update(upgrade_to="express-transport-belt")
        self.assertEqual(self.audit()["stage"],"construct")
        self.assertEqual(self.audit()["remaining"],[])
        first.update(upgrade_to="fast-transport-belt")
        self.assertEqual(self.audit()["stage"],"conflict")
        first["name"]="express-transport-belt"
        first.pop("upgrade_to")
        result=self.audit()
        self.assertEqual(result["counts"],dict(complete=1,ready=23))
        for g in result["remaining"]:
            self.assertFalse(any(sel["x1"]<.5<sel["x2"]and sel["y1"]<.5<sel["y2"]for sel in g["selections"]))
        first["dir"]=0
        self.assertEqual(self.audit()["stage"],"conflict")
        records.remove(first)
        self.assertEqual(self.audit()["stage"],"observe")
        self.v["entities_total"]=len(records)
        self.assertEqual(self.audit()["stage"],"conflict")
        self.v["truncated"]=True
        self.assertEqual(self.audit()["stage"],"observe")
        self.assertTrue(self.audit()["rescan"])

    def test_protected(self):
        for change in (dict(summary=True),dict(force="other"),dict(quality="uncommon"),dict(deconstruct=True),
                       dict(upgrade_to="something"),dict(ghost="transport-belt")):
            goal=copy.deepcopy(self.ring)
            next(e for e in goal["view"]["entities"]if e["pos"]==[.5,.5]).update(**change)
            p=projects.call(goal)
            self.assertEqual(p["status"],"blocked",change)
            self.assertFalse(p.get("changes"))
        with self.assertRaises(ValueError):self.audit(expect_sha256="different")
        self.assertEqual(projects.call(dict(self.ring,expect_sha256="different"))["status"],"blocked")
        self.assertEqual(projects.call(dict(self.ring,planet="gleba"))["status"],"blocked")

    def test_underground_boundaries(self):
        r=projects.plan(self.ring)
        self.assertEqual(r["underground_pairs"],1)
        batches=r["upgrade_orders"]["batches"]
        self.assertEqual(batches[0]["mapping"]["old"],"underground-belt")
        self.assertEqual(len(batches[0]["selections"]),2)
        self.assertEqual(batches[1]["count"],22)
        next(e for e in self.ring["view"]["entities"]if e.get("io")=="input")["pair"]=False
        self.assertEqual(projects.call(self.ring)["status"],"blocked")

    def test_inventory_and_circuit(self):
        v=self.v
        machine=next(e for e in v["entities"]if e.get("recipe")=="iron-gear-wheel")
        def stamp():return retrofit.fingerprint(retrofit.normalize(v))
        sha=stamp()
        machine.update(items=[["iron-gear-wheel",1]])
        self.assertEqual(stamp(),sha)
        machine.update(circuit_wires=dict(red=dict(net=355)))
        self.assertNotEqual(stamp(),sha)
        v["grid"][8]="?"*16
        self.assertEqual(projects.call(dict(self.patch,view=v))["status"],"blocked")

    def test_bus(self):
        goal=copy.deepcopy(self.bus)
        plan=projects.plan(goal)
        self.assertTrue(plan["validation"]["ok"])
        self.assertEqual(len(plan["changes"]),1)
        self.assertGreater(plan["changes"][0]["tile"][1],-4)
        goal["anchors"]["iron-plate"]=[0,-4]
        self.assertEqual(projects.call(goal)["status"],"blocked")
        goal=copy.deepcopy(self.bus)
        for r in goal["view"]["entities"]:r.update(summary=True)
        self.assertEqual(projects.call(goal)["status"],"blocked")

    def test_state(self):
        state=dict(view=self.v,research=dict(researched=["logistics-3"]),inv={"main":{"slots":[]}},self={"surface":"nauvis"})
        request=self.data["goals"][0]
        first=foreman.advance(request,state)
        self.assertEqual(first["stage"],"upgrade")
        self.assertEqual(first["batch"]["mapping"]["old"],"underground-belt")
        self.assertIsNone(first["command"])
        frozen=json.loads(json.dumps(first["checkpoint"]))
        state["view"]=self.data["after"]
        after=foreman.advance(request,state,checkpoint=frozen)
        self.assertEqual(after["stage"],"measure")
        self.assertFalse(after["command"])


if __name__=="__main__":unittest.main()
