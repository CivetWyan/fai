"""An item has one total feed budget regardless of the number of entrances."""
import json
import unittest
from collections import Counter
import port_budget
import projects
import supply_test


class BranchBudget(unittest.TestCase):
    def test_rounding(self):
        self.assertEqual(port_budget.apportion(1,[1,1,1]),[.33334,.33333,.33333])
        self.assertEqual(port_budget.apportion(19,[0,2,0,3],0),[0,8,0,11])
        self.assertEqual(port_budget.apportion(1,[0,0]),[.5,.5])
        with self.assertRaises(ValueError):port_budget.apportion(1,[-1,1])
        with self.assertRaises(ValueError):port_budget.apportion(1,[])

    def test_shared(self):
        d=[dict(item="yumako",kind="input",ore_module="copper-ore"),
           dict(item="yumako",kind="input"),dict(item="yumako",kind="input",ore_module="iron-ore"),
           dict(item="yumako",kind="output")]
        q=port_budget.assign(d,{"input_budget":{"yumako":{"net":20,"recommended":23}},
              "ore_lines":{"copper-ore":{"base_inputs":{"yumako":12}},"iron-ore":{"base_inputs":{"yumako":5}}},
              "target":"processing-unit"})
        self.assertEqual([x["feed_per_min"]for x in q],[13.8,3.45,5.75])
        self.assertNotIn("feed_share",d[-1])

    def test_real_demand(self):
        q=projects.plan(kind="line",item="low-density-structure",planet="gleba",per_min=26,flow="west",origin=[-8,35])
        self.assertTrue(q["validation"]["ok"])
        total=Counter()
        perc=Counter()
        by=set()
        for v in q["port_feeds"]:
            total[v["item"]]+=v["feed_per_min"]
            perc[v["item"]]+=v["feed_share"]
            real=q["design"]["ports"][v["index"]]
            self.assertEqual(v["feed_from"],real["feed_from"])
            by.add(v["consumer"])
        self.assertEqual(by,{"iron-ore","copper-ore","low-density-structure"})
        self.assertEqual(set(total),set(q["feed_per_min"]))
        for n,rate in q["feed_per_min"].items():
            self.assertAlmostEqual(total[n],rate,5)
            self.assertAlmostEqual(perc[n],1)

    def test_shares(self):
        r=dict(positions=[[0,1],[0,2],[0,3]],stations=[
            dict(positions=[[0,1]],share=.2,consumer="main"),
            dict(positions=[[0,2],[0,3]],share=.8,consumer="ore")])
        ctx=dict(metered={"yumako":dict(r,fluid=False),"water":dict(r,fluid=True)},
                 pl=dict(supply_limits={"yumako":75,"water":10}))
        d=supply_test.Deliveries(ctx,0)
        counts=Counter()
        def sample(lua):
            data=json.loads(lua.split("[==[")[1].split("]==]")[0])
            reply=[]
            for label,ids,qty,offset,fluid,cap in data:
                if not fluid:self.assertEqual(qty,int(qty))
                counts[label,len(ids)]+=qty
                reply.append([label,qty,offset])
            return json.dumps(reply)
        for t in range(60,3601,60):
            d.step(t,sample)
            for n in ("yumako","water"):
                self.assertLessEqual(d.sent[n],ctx["pl"]["supply_limits"][n]*t/3600+1e-6)
        self.assertEqual(counts["yumako",1],15)
        self.assertEqual(counts["yumako",2],60)
        self.assertAlmostEqual(counts["water",1],2)
        self.assertAlmostEqual(counts["water",2],8)
        self.assertEqual([s["sent"]for s in d.report(60)["yumako"]["stations"]],[15,60])
