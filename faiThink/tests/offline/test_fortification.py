"""Construction in new worlds must be driven by geometry and receipts."""
from math import dist
from unittest import TestCase

from faibuild import perimeter as fb
from faiThink.core.registry import position,slot_key
from faiThink.plan import fortification as crew,perimeter as policy
from faiThink.planners import perimeter as zones
from faiThink.plan.scheduler import Job
from faiThink.skills.base import part,direction
from faiThink.tests.offline.test_long_run import board,build,install


class Enclosures(TestCase):
    def setUp(self):
        self.w=w=board()
        w.mem.update(goal="auto",deaths=[])
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",50]]
        self.bus=b=w.mem["factory_bus"]
        b["oil_connected"]=True
        w.frames["research"]["researched"]=[*w.done,"stone-wall"]

    def test_distinct_fields_with_full_works_enclosed(self):
        w=self.w
        a=[14,-11]
        w.local["base"]=a
        build(w,"off-centre",[part("assembling-machine-2",132.5,119.5)])
        for key,resource,pos in [("iron","iron-ore",[-330.5,87.5]),("oil","crude-oil",[70.5,300.5]),
                                  ("copper","copper-ore",[331.5,-100.5])]:
            thing="pumpjack" if resource=="crude-oil" else "electric-mining-drill"
            build(w,key,[part(thing,*pos)],resource=resource)
        jobs=[Job(key,710,lambda:None) for key in policy.LOCAL]
        policy.assign(w,self.bus,jobs)
        names={j.name for j in jobs}
        self.assertFalse(names & policy.LOCAL)
        self.assertTrue({"build-ring","field-ring"}<=names)
        plans=self.bus["enclosures"]
        self.assertEqual(len(plans),4)
        for key,area in zones.districts(w).items():
            self.assertFalse(plans[key].get("blocked"))
            self.assertTrue(all(fb.contains(plans[key]["bounds"],q,11) for q in area["assets"]))
            self.assertEqual(set(plans[key]["gaps"]),set(fb.FACES))

    def test_only_matching_closed_wall_and_gates_count(self):
        w,b=self.w,self.bus
        area=crew.observe(w,b)["main"]
        rows=[r for r in zones.layout(area)["parts"] if r["layer"]=="wall"]
        key="wall-fence-main"
        w.registry.register(key,w.surface,w.tick,"wall",rows,perimeter="main")
        for unit,r in enumerate(rows):
            w.registry.installed(w.surface,dict(name=r["item"],pos=position(r),unit=unit),key,w.tick)
            w.registry.owned[slot_key(w.surface,position(r))]["dir"]=direction(r["direction"])
        crew.survey(w,b,force=True)
        self.assertTrue(area["sealed"])
        self.assertEqual(b["wall_ratio"],100)
        gate=next(r for r in rows if r["item"]=="gate")
        entry=w.registry.owned[slot_key(w.surface,position(gate))]
        entry["dir"]=(entry["dir"]+4)%16
        crew.survey(w,b,force=True)
        self.assertFalse(area["sealed"])
        self.assertEqual(sum(area["gaps"].values()),1)
        self.assertLess(b["wall_ratio"],100)

    def test_consecutive_marks_are_the_planned_wall(self):
        w,b=self.w,self.bus
        area=crew.observe(w,b)["main"]
        crew.survey(w,b)
        move=crew.build(w,b,"main")
        self.assertEqual(move.name,"walk_to")
        w.me["pos"]=move.expect["destination"]
        w.view["origin"]=[round(q)-80 for q in w.pos]
        step=crew.build(w,b,"main")
        self.assertEqual(step.name,"place_series")
        marks=step.args["marks"]
        self.assertGreater(len(marks),5)
        on_wall={tuple(position(r)) for r in zones.layout(area)["parts"] if r["layer"]=="wall" and r["item"]==fb.WALL}
        self.assertTrue(all(tuple(row[:2]) in on_wall for row in marks))
        self.assertTrue(all(dist(w.pos,row[:2])<=10 for row in marks))
        self.assertEqual(crew.observe(w,b)["main"]["bounds"],area["bounds"])
