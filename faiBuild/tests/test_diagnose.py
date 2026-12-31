"""Operation checks use a bounded set of equipment, never surface production totals."""
from pathlib import Path
import copy
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fb
import project_web
import projects


class Diagnosis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example=next(r['request']for r in project_web.examples()if r["id"]=="diagnose")

    def setUp(self):
        self.req=copy.deepcopy(self.example)
        self.req["observed"]=copy.deepcopy(self.req["observed"])
        self.machine=next(v for v in self.req["observed"]["entities"] if v.get("recipe"))

    def test_demo(self):
        result=project_web.run(self.req)
        q=result["result"]
        self.assertEqual(q["stage"],"feed")
        self.assertEqual(q["short_items"],["ice"])
        self.assertEqual(q["findings"][0]["persistent"],1)
        self.assertEqual(q["present"],20)
        self.assertEqual(q["duration_seconds"],45)
        self.assertEqual(sum(v[-1]=="fault" for v in result["view"]["entities"]),1)
        self.assertFalse(q["execution"]["writes_to_game"])

    def test_unit_changed(self):
        self.machine['unit']+=999
        v=projects.plan(self.req)
        self.assertEqual(v["findings"][0]["persistent"],0)

    def test_foreign_and_clipped(self):
        self.machine.update(force="other")
        self.assertEqual(projects.plan(self.req)['stage'],'site')
        self.req["observed"]["entities_total"]=3555
        self.assertIn("truncated",projects.plan(self.req)['findings'][0]["reasons"])

    def test_status(self):
        for s,k in (("no_power","power"),("fluid_output_full","outlet"),("frozen","heat"),("no_fuel","fuel")):
            self.machine["status"]=s
            q=projects.plan(self.req)
            self.assertEqual(q["stage"],k)
        self.machine.update(health=120)
        self.assertEqual(projects.plan(self.req)['stage'],'damage')
        self.req['observed']['entities'].remove(self.machine)
        self.assertEqual(projects.plan(self.req)['stage'],'construction')

    def test_state(self):
        v=self.req.pop("observed")
        v["entities"].append(dict(name="assembling-machine-2",type='assembling-machine',pos=[-100,-100],status="no_power"))
        q=fb.call("diagnose",target=self.req["target"],state=dict(view=v))
        self.assertEqual(q['stage'],'feed')
        self.assertNotIn("no_power",q["status_counts"])

    def test_receipt(self):
        self.machine["status"]="working"
        s0=self.req["history"][0]
        s1=self.req["observed"]
        s1["t"]=7260
        self.req["receipt"]=dict(samples=[dict(tick=60,received=0),dict(tick=3660,received=300),dict(tick=7260,received=610)],exclusive=True)
        q=projects.plan(self.req)
        self.assertEqual(q['stage'],'accept')
        self.req["receipt"]["exclusive"]=False
        self.assertEqual(projects.plan(self.req)['stage'],'observe')
        self.req["receipt"]["exclusive"]=True
        self.req["receipt"]["samples"][2]["received"]=301
        self.assertEqual(projects.plan(self.req)['stage'],'delivery')
        s0["t"]=1000
        self.assertEqual(projects.call(self.req)["status"],"blocked")

    def test_incorrect(self):
        for mods in (dict(expected_blueprint="bad"),dict(history=[self.req["observed"]]),
                     dict(observed=dict(self.req["observed"],surface="gleba"))):
            self.assertEqual(projects.call(dict(self.req,**mods))['status'],'blocked')

    def test_axis(self):
        for f in ("south","north","west","east"):
            q=projects.plan(dict(self.req['target'],flow=f))
            self.assertEqual(q["design"]["frame"]["bus_flow"],f)
        self.assertEqual(projects.call(dict(self.req['target'],flow="east",side="west"))['status'],"blocked")


if __name__=="__main__":unittest.main()
