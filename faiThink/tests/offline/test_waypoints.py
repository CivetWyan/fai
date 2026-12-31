from math import dist,floor
import unittest
from unittest.mock import patch

from faiThink.plan.security import firing_position
from faiThink.planners.waypoints import record, redirect
from faiThink.reflex.reflex import defend
from faiThink.skills.base import walk
from faiThink.tests.offline.test_raids import front


class Waypoints(unittest.TestCase):
    def test_interleaved_short_lag_keeps_fresh_position_history_only(self):
        from faiThink.planners.waypoints import confined
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.mem["goal"]="auto"
        w.me["pos"]=[22,40]
        step=walk(w,[28,49],"",1,"train")
        trace=[]
        start=w.tick
        for i in range(20):
            tick=start+(i+1)*24
            lag=w.cfg["reflex"]["lag_caution_ticks"]-(i%2)*7
            w.me.update(t=tick,pos=[25,45+i%2])
            w.status.update(server_tick=tick+lag,mirror_tick=tick)
            if i<19:
                self.assertFalse(confined(w,step,trace))
            else:
                self.assertTrue(confined(w,step,trace))

    def test_short_belt_cycle_is_cut_off_while_real_detours_are_allowed(self):
        from faiThink.planners.waypoints import confined
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.mem["goal"]="auto"
        w.me["pos"]=[23,40]
        step=walk(w,[31.19,52.68],"",.9,"bus-chemical-science-pack")
        trace=[]
        def observe(x,y,dt=24):
            w.me.update(t=w.tick+dt,pos=[x,y])
            w.status.update(server_tick=w.me["t"],mirror_tick=w.me["t"])
            return confined(w,step,trace)
        self.assertFalse(any(observe(30.5,55+i%4) for i in range(18)))
        self.assertTrue(observe(30.5,57))
        self.assertFalse(observe(30.5,58,120))
        self.assertEqual(len(trace),1)
        self.assertFalse(any(observe(30.5,64-i*.25) for i in range(25)))
        self.assertFalse(any(observe(30.5+i,60) for i in range(24)))
        step.project="reflex"
        self.assertFalse(any(observe(30.5,56) for i in range(30)))
        self.assertEqual(trace,[])

    def test_two_wide_belt_returns_cut_a_travel_leg_but_not_a_single_turn(self):
        from faiThink.planners.waypoints import confined
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.mem["goal"]="auto"
        step=walk(w,[.5,-100.5],"",.7,"wall-flame-outer-front")
        def loop(path):
            trace=[]
            for y in path:
                w.me.update(t=w.tick+24,pos=[.5,54+y])
                w.status.update(server_tick=w.me["t"],mirror_tick=w.me["t"])
                if confined(w,step,trace):
                    return True
            return False
        self.assertFalse(loop([*range(11),*range(10,-1,-1)]))
        self.assertTrue(loop([0,2,4,6,8,6,4,2]*3))
        self.assertFalse(loop([0,2,4,6,8,6,4,2,0,-2,-4,-6,-9,-11,-13,-15,-17,-19,-20]))

    def test_precise_placement_is_only_required_at_actual_mark(self):
        from faiThink.tests.offline.test_long_run import board
        from faiThink.exec.classify import classify
        w=board()
        w.mem["goal"]="auto"
        w.cfg["executor"]["walk_segment"]=36
        mark=[40.5,.5]
        move=walk(w,mark,"",.65,"bus-rocket-fuel")
        self.assertEqual(move.expect["destination"],mark)
        self.assertEqual(move.args["tol"],2)
        w.me["pos"]=[32.5,.5]
        final=walk(w,mark,"",.65,"bus-rocket-fuel")
        self.assertEqual(final.args["tol"],.65)
        self.assertNotIn("destination",final.expect)
        record(w,final,False,classify("walk imprecise"))
        self.assertEqual(w.local["walk_failures"][-1]["goal"],mark)

    def test_nearby_walk_rejections_use_a_reachable_tile_across_project_names(self):
        w=front()
        with patch.object(w,"tile",return_value="."):
            for x in (52.1,52.4):
                record(w,walk(w,[x,4],"",project="repair"),False,"server_rejected")
            new=walk(w,[52.2,4],"",project="pickup")
            new.expect["pickup_item"]="iron-plate"
            via=redirect(w,new)
            self.assertNotEqual(via.expect["pos"],new.expect["pos"])
            self.assertEqual(via.expect["destination"],new.expect["pos"])
            self.assertEqual(via.expect["pickup_item"],"iron-plate")
            record(w,new,True,None)
            w.status["server_tick"]=w.tick+2400
            self.assertIs(redirect(w,new),new)

    def test_intermediate_miss_shared_across_jobs_without_banning_a_final_stance(self):
        w=front()
        with patch.object(w,"tile",return_value="."):
            missed=walk(w,[52,4],"",project="west")
            missed.expect["destination"]=[-50,4]
            record(w,missed,False,"server_rejected")
            w.local["walk_failures"][0]["tick"]-=3300
            other=walk(w,[52,4],"",project="east")
            self.assertIs(redirect(w,other),other)
            other.expect["destination"]=[120,7]
            via=redirect(w,other)
            self.assertEqual(via.expect["destination"],[120,7])
            self.assertGreater(dist(via.expect["pos"],[52,4]),2)
            w.local["walk_failures"][0]["tick"]-=3900
            self.assertIs(redirect(w,other),other)

    def test_intermediate_workshop_waypoint_avoids_a_moving_belt_but_keeps_the_destination(self):
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.mem["goal"]="auto"
        w.me.update(pos=[11.5,39.5])
        for y in (38.5,39.5):
            for x in range(-32,-18):
                w.by_pos[x+.5,y]=[dict(name="transport-belt",dir=4,pos=[x+.5,y])]
        wall=walk(w,[-81.5,39.5],"",.7,"wall-flame-outer-front")
        self.assertEqual(wall.args["tol"],2)
        self.assertIsNone(w.at(wall.expect["pos"]))
        flank=walk(w,[-81.5,39.5],"",6,"flame-front-north")
        self.assertIsNone(w.at(flank.expect["pos"]))
        self.assertEqual(flank.args["tol"],6)
        self.assertEqual(wall.expect["destination"],[-81.5,39.5])
        self.assertEqual(walk(w,[-26.5,39.5],"",.7,"wall-flame-outer-front").args["tol"],.7)
        via=walk(w,[-81.5,39.5],"",project="bus-advanced-circuit")
        self.assertEqual(via.expect["destination"],[-81.5,39.5])
        self.assertIsNone(w.at(via.expect["pos"]))
        self.assertLessEqual(dist(w.pos,via.expect["pos"]),w.cfg["executor"]["walk_segment"])
        for pid in ("reflex","withdraw","counterattack-123"):
            self.assertEqual(walk(w,[-81.5,39.5],"",project=pid).expect["pos"],[-28.5,39.5])
        self.assertEqual(walk(w,[-26.5,39.5],"",project="bus-test").expect["pos"],[-26.5,39.5])

    def test_failed_approaches_survive_verified_reflex_retreats_and_rounding(self):
        from faiThink.planners.waypoints import interrupted_site
        w=front()
        move=walk(w,[32,15],"接线",project="bus-workshop")
        record(w,move,False,"interrupted")
        self.assertFalse(interrupted_site(w,move))
        record(w,walk(w,[15,10],"撤退",project="reflex"),True,None)
        record(w,walk(w,[31,14],"接线",project="bus-workshop"),False,"interrupted")
        self.assertTrue(interrupted_site(w,move))
        self.assertFalse(interrupted_site(w,walk(w,[32,15],"撤退",project="reflex")))
        self.assertFalse(interrupted_site(w,walk(w,[10,-1],"取料",project="bus-workshop")))
        for attempt in w.local["interrupted_sites"]:
            attempt["at"]-=1200
        self.assertFalse(interrupted_site(w,move))

    def test_interrupted_walk_and_retreat_do_not_get_redirected(self):
        w=front()
        move=walk(w,[38,4],"",project="mine")
        record(w,move,False,"interrupted")
        record(w,move,False,"unreachable")
        self.assertIs(redirect(w,move),move)
        record(w,move,False,"blocked")
        self.assertIsNone(redirect(w,move))
        for pid in ("reflex","withdraw","counterattack-123"):
            action=walk(w,[38,4],"",project=pid)
            self.assertIs(redirect(w,action),action)

    def test_bounded_retreat_for_armor_and_ammunition(self):
        w=front()
        w.frames["inv"]["ammo"]["slots"]=[[1,"piercing-rounds-magazine",45]]
        units=[["medium-biter","unit",52,3,75]]*3
        self.assertEqual(defend(w,1,units).name,"shoot")
        self.assertIsNone(defend(w,.8,units))
        self.assertIsNone(defend(w,1,units+units))
        w.frames["inv"]["ammo"]["slots"][0][1]="firearm-magazine"
        self.assertIsNone(defend(w,1,units))

    def test_firing_tile_must_be_connected_to_the_character(self):
        w=front()
        enemy=[58.5,3.5]
        units=[["medium-biter","unit",*enemy,75]]
        def grid(pos,*_):
            x,y=map(floor,pos)
            return "." if x<=38 or y>7 or (x,y)==(43,3) else "#"
        with patch.object(w,"tile",side_effect=grid):
            step=firing_position(w,enemy,units,True)
            self.assertIsNotNone(step)
            self.assertGreater(step.args["y"],7)
            self.assertLess(dist(step.expect["pos"],enemy),17)
