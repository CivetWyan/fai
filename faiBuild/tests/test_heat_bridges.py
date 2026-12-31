"""Prevent apparent thermal improvements that break the material paths."""
import unittest
import fb
import heat_bridges
import heating
import integrity
import layout
import plan
import projects
import geo


class Underpasses(unittest.TestCase):
    def test_cold_fuel_and_coolant(self):
        for name,rate in (("rocket-fuel",12),("fluoroketone-cold",120),("fluoroketone-hot",120)):
            with self.subTest(name=name):
                q=projects.plan(kind="line",planet="aquilo",item=name,per_min=rate)
                d=q["design"]
                self.assertTrue(q["validation"]["ok"])
                self.assertTrue(integrity.check(d,d["plan"])["ok"])
                self.assertEqual(d["heating"]["uncovered"],0)
                self.assertEqual(d["heating"]["status"],"routed")
                self.assertTrue(any("供热管穿越" in s for s in d["notes"]))
                if name=="rocket-fuel":
                    self.assertEqual(q["feed_per_min"],{"ammoniacal-solution":7800,"crude-oil":720})
                self.assertEqual(d["heating"]["by_item"]["pipe-to-ground"],150*d["materials"]["pipe-to-ground"])

    def test_no_branch_hijack(self):
        def make():
            b=layout.Build()
            for x in range(5):b.add("pipe",x,1)
            return b
        b=make()
        edits=heat_bridges.candidates(b,{})
        self.assertEqual(list(edits),[(2,1)])
        heat_bridges.apply(b,(2,1),edits[2,1])
        self.assertEqual([e["name"]for e in b.ents],["pipe","pipe-to-ground","heat-pipe","pipe-to-ground","pipe"])
        self.assertEqual([b.ents[i]["d"]for i in (1,3)],[12,4])
        for x in (1,2,3):
            b=make()
            b.add("pipe",x,0)
            self.assertFalse(heat_bridges.candidates(b,{}))
            b=make()
            b.ports.append(dict(belt_tile=[x,1]))
            self.assertFalse(heat_bridges.candidates(b,{}))

    def test_underground_and_circuits(self):
        def make():
            b=layout.Build()
            for x in range(5):b.add("transport-belt",x,0,4)
            return b
        self.assertFalse(heat_bridges.candidates(make(),dict(researched=[])))
        self.assertTrue(heat_bridges.candidates(make(),{}))
        b=make()
        b.add("inserter",2,1,0)
        self.assertFalse(heat_bridges.candidates(b,{}))
        b=make()
        b.ents[0]["circuit"]=dict(read=[2,0])
        self.assertFalse(heat_bridges.candidates(b,{}))
        b=make()
        b.add("transport-belt",2,-1,8)
        self.assertFalse(heat_bridges.candidates(b,{}))
        b=make()
        b.add("pipe-to-ground",-1,0,12)
        self.assertTrue(heat_bridges.candidates(b,{}))

    def test_chain_arm(self):
        p=plan.plan("processing-unit",18,planet="nauvis")
        part,groups=layout.design(p,belt=p["belt"],build_only=True)
        feeds=[e for e in part.ents if e.get("recipe")=="copper-cable"]
        self.assertEqual(len(feeds),8)
        for machine in feeds:
            pos=machine["tx"],machine["ty"]-1
            self.assertEqual(part.ents[part.occ[pos]]["name"],"fast-inserter")
        self.assertTrue(any(row["stages"]==["copper-plate","copper-cable"]for row in groups))
