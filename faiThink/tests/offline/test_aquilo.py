import unittest

from faiThink.exec.executor import observed
from faiThink.planners.aquilo import heat, workshop
from faiThink.skills.aquilo import opening, preheated
from faiThink.skills.base import footprint
from faiThink.skills.paving import brush, coverage, pave
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


class Aquilo(unittest.TestCase):
    def test_paving_only_in_assigned_ground_and_positive_receipt(self):
        w=world("ice_survey")
        p=heat(w)
        self.assertTrue(p)
        ready,step=pave(w,p)
        self.assertFalse(ready)
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        a=step.args
        x=a["x"]
        a["x"]+=20
        self.assertTrue(check(w,step))
        a["x"]=x
        w.mem["shared"]=True
        self.assertTrue(check(w,step))
        w.mem["shared"]=False
        self.assertIsNone(check(w,step))
        i,j=w.view["origin"]
        cells=brush(x,a["y"],a["size"])
        self.assertTrue(cells<=coverage(p))
        w.view["ground_legend"]["C"]="concrete"
        rows=w.view["ground"]
        for u,v in cells:
            r=rows[v-j]
            rows[v-j]=r[:u-i]+"C"+r[u-i+1:]
        self.assertTrue(observed(w,step))
        self.assertTrue(check(w,step))
        self.assertNotEqual(pave(w,p)[1].args,a)

    def test_ice_start_and_real_clearance(self):
        w=world("ice_survey")
        self.assertIn("lithium-processing",w.done)
        step=opening(w,True)
        self.assertEqual(step.name,"place_tile")
        self.assertIsNone(check(w,step))
        p=w.registry.projects["aquilo-core"]
        self.assertFalse(preheated(w,p))
        maker=workshop(w,p)
        hp=[r for r in p["parts"] if r["item"]=="heat-pipe"]
        adjacent=set()
        for r in hp:
            for i,j in footprint(r):
                adjacent.update(((i-1,j),(i+1,j),(i,j-1),(i,j+1)))
        self.assertTrue(adjacent & coverage(maker))
        cells=set()
        for q in w.registry.projects.values():
            for d in q["parts"]:
                self.assertFalse(footprint(d)&cells)
                cells.update(footprint(d))
        self.assertTrue(all(w.tile(c)=="." for c in cells))
        self.assertNotIn("qualified",p)
