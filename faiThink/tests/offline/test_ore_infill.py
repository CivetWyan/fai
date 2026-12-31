from unittest import TestCase
from math import floor

from faiThink.io.faibuild import FaiBuild
from faiThink.skills.base import part,footprint,DELTAS
from faiThink.planners.ore_infill import complete_seam
from faiThink.tests.offline.test_workshop_shift import workshop

BELT="transport-belt"
DRILL="electric-mining-drill"


def bank():
    return [part(item,x+.5,y+.5,d,section="stone",ore_outlet="reserve-stone")
            for item,d,xs,y in [(DRILL,"north",range(1,8,3),2),(BELT,"west",range(-1,8),0)]
            for x in xs]


def tile(r):
    return floor(r["x"]),floor(r["y"])


class OreInfill(TestCase):
    def setUp(self):
        self.fb=FaiBuild()
        self.free={(i,j)for i in range(-3,10)for j in range(-10,5)}
        self.ore={(i,j)for i in range(9)for j in range(-7,1)}
        self.rows=bank()

    def proposal(self,**opts):
        return self.fb._call("ore_infill","extend",self.rows,"stone",self.ore,self.free,**opts)

    def test_one_trunk_all_drills_side_load_without_overlap(self):
        add=self.proposal()
        self.assertEqual(sum(r["item"]==DRILL for r in add),6)
        rows=self.rows+add
        used=set()
        by_pos={tile(r):r for r in rows}
        for r in rows:
            self.assertFalse(used&footprint(r))
            used.update(footprint(r))
            if r["item"]==DRILL:
                x,y=tile(r)
                self.ore-={(x+i,y+j)for i in range(-2,3)for j in range(-2,3)}
            seen=set()
            q=tile(r)
            while q!=(-1,0):
                self.assertNotIn(q,seen)
                seen.add(q)
                step=by_pos[q]
                n=2 if step["item"]==DRILL else 1
                q=tuple(x+d*n for x,d in zip(q,DELTAS[step["direction"]]))
                self.assertEqual(by_pos[q]["item"],BELT)
        self.assertFalse(self.ore)

    def test_cross_contamination_and_unavailable_join(self):
        self.free.remove((-1,-2))
        add=self.proposal(excluded={(1,-3)})
        self.assertTrue(add)
        self.assertTrue(all(r["item"]==DRILL and r["x"]>3 for r in add))
        self.rows[-1]["ore_outlet"]="other"
        self.assertEqual(self.proposal(),[])

    def test_installed_capacity_never_repriced(self):
        w,b,p=workshop()
        p.update(installed=w.tick,kind="belt-mine",parts=self.rows,regional_mine=w.pos,
                 capacity=dict(machines=3,nominal_per_min=90),resource="stone")
        complete_seam(w,p)
        self.assertEqual(p["capacity"]["machines"],3)
        self.assertNotIn("field_checked",p)

    def test_keep_launch_feeder_covered_at_edge_and_yield_to_attack(self):
        from faiThink.plan import progress
        w,b,p=workshop()
        p.update(kind="district",stage="rocket-silo")
        b["stages"]["rocket-silo"]=b["stages"].pop("electronic-circuit")
        p["parts"]=[part(BELT,-82.5,140.5)]
        b["current"]=p["id"]
        w.me["pos"]=[-78,132]
        self.assertTrue(progress.workshop_shift(w,b))
        self.assertEqual(progress.construction_priority(w),726)
        w.local["attacks"]=[dict(tick=w.tick,pos=[-75,133],lost=True)]
        self.assertFalse(progress.workshop_shift(w,b))
