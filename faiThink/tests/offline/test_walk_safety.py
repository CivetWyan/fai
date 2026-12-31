"""Observed ground hazards must affect the actual walking path and cancellation."""
import sys
from math import floor
from types import SimpleNamespace
from unittest import TestCase

from faiThink.config import CLIENT
from faiThink.skills.base import Step
from faiThink.skills.rail_safety import crossing_exit,landing,intersects
from faiThink.tests.offline.test_long_run import board


class WalkSafety(TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0,str(CLIENT))
        try:
            import hpd,walk_safety
            cls.safety=walk_safety
            cls.hpd=hpd
            # Prime the rail geometry cache with both curve types.
            for name in walk_safety.GROUND:
                for direction in range(0,16,2):
                    walk_safety.offsets(name,direction)
        finally:
            sys.path.pop(0)

    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.view.update(surface="nauvis",origin=[0,-80])
        self.rows=[dict(item="curved-rail-a",start=[71,-46],end=[72,-41]),
                   dict(item="curved-rail-b",start=[72,-41],end=[75,-37]),
                   dict(item="curved-rail-b",start=[75,-37],end=[79,-34]),
                   dict(item="curved-rail-a",start=[79,-34],end=[84,-33])]
        self.rows.extend(dict(item="straight-rail",start=[x,-33],end=[x+2,-33]) for x in range(84,110,2))
        w.registry.register("dual-line",w.surface,w.tick,"rail-network",
                            [dict(item="rail-signal",x=92.5,y=-34.5)],rails=self.rows,auto_tick=3)
        w.view["entities"]=[dict(name="curved-rail-a",dir=8,pos=[71,-44]),
                            dict(name="curved-rail-b",dir=8,pos=[73,-39]),
                            dict(name="curved-rail-b",dir=14,pos=[77,-35]),
                            dict(name="curved-rail-a",dir=14,pos=[82,-33])]
        w.view["entities"].extend(dict(name="straight-rail",dir=4,pos=[x,-33]) for x in range(85,110,2))

    def test_last_interaction_tile_at_live_double_track(self):
        from math import dist
        from faiThink.skills.base import approach,walk
        from faiThink.skills.rail_safety import unsafe_stop,gap
        w=self.w
        w.view["origin"]=[160,-128]
        w.me.update(pos=[227.62,-51.21],build_distance=10)
        self.rows[:]=[dict(item="straight-rail",start=[x,y],end=[x+2,y])
                      for y in (-59,-53) for x in range(180,262,2)]
        original=Step("walk_to",dict(tol=1),dict(pos=[227.5,-58.5]),"spur")
        self.assertTrue(unsafe_stop(w,original))
        target=[233.5,-64.5]
        step=Step("place",dict(item="small-electric-pole"),dict(pos=target),"spur")
        move=approach(w,step)
        self.assertEqual(move.name,"walk_to")
        self.assertFalse(unsafe_stop(w,move))
        self.assertLessEqual(dist(move.expect["pos"],target),move.expect["radius"])
        self.assertLess(move.expect["pos"][1],-62)
        for pt in ([227.5,-58.5],[228.5,-51.5],[233.5,-56.5]):
            final=walk(w,pt,"停靠工地",.65,"spur")
            self.assertFalse(unsafe_stop(w,final))
            self.assertGreaterEqual(min(gap(final.expect["pos"],r) for r in self.rows),3.3)

    def test_return_loop_does_not_swallow_an_intermediate_workshop_approach(self):
        w=self.w
        w.me["pos"]=[58.31,-38.71]
        dest=[102,17]
        old=[98.31,-38.5]
        self.assertTrue(any(intersects(w.pos,old,r) for r in self.rows))
        pt,tol=landing(w,old,dest,4)
        self.assertLessEqual(tol,1)
        self.assertFalse(any(intersects(w.pos,pt,r) or intersects(pt,dest,r) for r in self.rows))

    def test_do_not_brake_on_the_curve_while_exiting(self):
        w=self.w
        w.me.update(pos=[72.02,-41.46],walking=True,walk_dir=12)
        step=Step("walk_to",{"tol":2},{"pos":[54.91,-44.07]},"bus-processing-unit")
        self.assertTrue(crossing_exit(w,step))
        w.me["walking"]=False
        self.assertFalse(crossing_exit(w,step))
        w.me.update(walking=True,walk_dir=0)
        self.assertFalse(crossing_exit(w,step))

    def test_yield_before_train_and_keep_moving_on_track(self):
        w=self.w
        w.view["trains"]=[dict(speed=90,pos=[88,-59],carriages=2)]
        costs,moving=self.safety.observe(w.view,w.surface)
        self.assertIn((72,-42),costs)
        path=[[54.91,-44.07]]
        self.assertTrue(self.safety.hold([80,-42],path,costs,moving))
        self.assertFalse(self.safety.hold([72,-42],path,costs,moving))
        self.assertFalse(self.safety.hold([80,-42],path,costs,[]))
        self.assertFalse(self.safety.hold([80,-42],path,costs,[([290,-41],28,14)]))

    def test_choose_with_flow_in_two_belt_aisle_and_allow_the_only_lane(self):
        d=self.hpd.Daemon.__new__(self.hpd.Daemon)
        d.memory=SimpleNamespace(blocked=lambda s,x,y:y not in (71,72))
        w=self.w
        w.view["entities"]=[dict(name="transport-belt",dir=direction,pos=[x+.5,y+.5])
                            for x in range(-50,0) for y,direction in ((71,12),(72,4))]
        d.perc=dict(view=w.view)
        costs,_=self.safety.observe(w.view,w.surface)
        self.assertFalse(costs)
        start,end=[-45.5,71.5],[-19.5,71.5]
        path=d.plan(w.surface,start,end)
        self.assertTrue(any(y==72.5 for x,y in path))
        self.assertEqual(d.plan(w.surface,end,start),[tuple(start)])
        d.memory.blocked=lambda s,x,y:y!=71
        self.assertEqual(d.plan(w.surface,start,end),[tuple(end)])
        self.assertFalse(self.safety.hold(start,path,costs,[(start,40,30)]))

    def test_planner_routes_around_fire_while_preserving_access_under_elevated_track(self):
        d=self.hpd.Daemon.__new__(self.hpd.Daemon)
        d.memory=SimpleNamespace(blocked=lambda s,x,y:False)
        w=self.w
        w.view["entities"]=[dict(type="fire",name="fire-flame",pos=[81.09,14.17]),
                            dict(name="elevated-straight-rail",dir=0,pos=[75,14])]
        d.perc=dict(view=w.view)
        costs,moving=self.safety.observe(w.view,w.surface)
        self.assertNotIn((75,14),costs)
        start,end=[73.5,14.5],[95.5,14.5]
        self.assertTrue(self.safety.hold(start,[end],costs,moving))
        path=d.plan(w.surface,start,end)
        self.assertGreater(len(path),1)
        for a,b in zip([start]+path,path):
            for i in range(41):
                self.assertNotIn(tuple(floor(x+(y-x)*i/40) for x,y in zip(a,b)),costs)
        self.assertFalse(self.safety.hold(start,path,costs,moving))
        self.assertFalse(self.safety.hold([81,14],path,costs,moving))
        self.assertEqual(self.safety.observe(w.view,"gleba"),({},[]))
