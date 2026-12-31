"""Receipts must be attributable to one real, observed sink."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import projects
import project_web


def aboard():
    samples=[]
    for i,count in enumerate((18,58,80,138,148)):
        tick=i*3600
        stock=[["ice",count],["ice",300*i,"rare"]]
        ship=dict(index=7,name='station',drive=dict(t=tick),hub=dict(unit=91,contents=stock))
        obs=dict(t=tick,platforms=[ship,dict(index=8,name='unrelated')])
        samples.append(dict(tick=tick,world=obs))
    return dict(kind="measure",item="ice",planet="space-platform",platform="station",exclusive=True,batch_size=60,samples=samples)


def landed():
    samples=[]
    for i,n in enumerate((0,500,1200)):
        tick=i*3600
        e=dict(name="cargo-landing-pad",type="cargo-landing-pad",pos=[0,1],unit=52,items=[["ice",n]] if n else {})
        samples.append(dict(tick=tick,view=dict(t=tick,surface="gleba",entities=[e]),removed=i*20))
    return dict(kind="measure",planet="gleba",sinks=[[0,1]],item="ice",samples=samples,exclusive=True,batch_size=500)


class Receipts(unittest.TestCase):
    def test_split(self):
        p=projects.plan(aboard())
        self.assertEqual(p["verified_units"],[91])
        self.assertEqual(p["platform"],7)
        self.assertEqual(p["received"],130)
        self.assertEqual(p["credited_per_min"],31)
        b=p["batches"]
        self.assertEqual((b["complete"],b["remainder"],b["partial_changes"]),(2,10,3))
        self.assertAlmostEqual(b["batches_per_min"],1)
        self.assertAlmostEqual(b["lower_batches_per_min"],.5)
        q=projects.plan(dict(aboard(),platform=7,quality="rare"))
        self.assertEqual(q["received"],1200)
        self.assertEqual(q["batches"]["complete"],20)
        self.assertTrue(q["batches"]["combined_readings"])
        self.assertIsNone(q["batches"]["batches_per_min"])

    def test_hub(self):
        for change in (dict(index=8),dict(hub=dict(unit=92,contents=[])),dict(drive={"t":100}),
                       dict(deletion=True),dict(hub=dict(contents=[],unit=True)),dict(hub=dict(unit=91,contents=[["...",2]]))):
            q=aboard()
            q["samples"][-1]["world"]["platforms"][0].update(change)
            self.assertEqual(projects.call(q)["status"],"blocked")
        for t in (12345,None):
            q=aboard()
            s=q["samples"][0]["world"]
            s["platforms"][0].pop("drive")
            if t:s["t"]=t
            else:s.pop("t")
            self.assertEqual(projects.call(q)["status"],"blocked")
        for args in (dict(planet='nauvis'),dict(platform=None),dict(platform=12),dict(item="water"),dict(sinks=[[2,2]])):
            self.assertEqual(projects.call(dict(aboard(),**args))["status"],"blocked")

    def test_pad(self):
        p=projects.plan(landed())
        self.assertEqual(p["received"],1240)
        self.assertEqual(p["verified_units"],[52])
        self.assertEqual(p["batches"]["complete"],2)
        self.assertEqual(p["batches"]["remainder"],240)
        q=landed()
        q["sinks"].append([2,3])
        for s in q["samples"]:
            rows=s["view"]["entities"]
            rows.append(dict(rows[0],pos=[2,3]))
        self.assertEqual(projects.call(q)["status"],"blocked")

    def test_partial(self):
        q=next(r["request"]for r in project_web.examples() if r["id"]=="batch")
        p=projects.plan(q)
        b=p["batches"]
        self.assertEqual((b["complete"],b["remainder"],b["partial_changes"]),(8,0,1))
        self.assertAlmostEqual(b["batches_per_min"],.300644,5)
        self.assertLess(b["lower_batches_per_min"],.3)
        self.assertIsNone(p["cadence"])


if __name__=="__main__":unittest.main()
