import unittest

from faiThink.skills.egress import leave
from faiThink.skills.base import part
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world


class Egress(unittest.TestCase):
    def station(self,*,open_side=False):
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.frames["inv"]["main"].update(free=12,slots=[])
        w.me.update(build_distance=10)
        # Two steam engines, water feed and the post closing the southern end.
        rows=[".....#....#..wwwww","....##########wwww","....###..###.#wwww",
              "....###..###...www","....###..###....ww","...####.####....#.",
              "....###..###....#.","...#########....#.","....########....#."]
        for i,row in enumerate(rows):
            if open_side and 3<=i<=7:
                row=row[:4]+"..."+row[7:9]+"..."+row[12:]
            w.view["grid"][77+i]="."*72+row+"."*70
        return w

    def test_a_clear_tile_inside_a_separate_pocket_is_not_a_staging_site(self):
        from faiThink.skills.egress import staging_access
        w=self.station()
        self.assertTrue(staging_access(w,[.5,.5]))
        w.me["pos"]=[5.5,-4.5]
        self.assertFalse(staging_access(w,[.5,.5]))
        self.assertTrue(staging_access(w,[1.5,-4.5]))

    def test_move_before_a_pair_of_engines_closes_the_worksite(self):
        from faiThink.skills.base import Step
        from faiThink.skills.egress import outside_before_build,component
        w=self.station(open_side=True)
        step=Step("place_series",dict(item="steam-engine",marks=[[2.5,2.5,8],[-2.5,2.5,8]]),{},"bus-station")
        move=outside_before_build(w,step)
        self.assertEqual(move.name,"walk_to")
        w.me["pos"]=move.expect["pos"]
        self.assertIsNone(outside_before_build(w,step))
        closed=self.station()
        self.assertLess(len(component(closed,(0,0))),12)
        self.assertGreater(len(component(closed,tuple(int(v//1) for v in w.pos))),45)
        w.me["pos"]=[.5,.5]
        step.args["item"]="transport-belt"
        self.assertIsNone(outside_before_build(w,step))

    def test_alternate_failed_waypoints_can_open_and_restore_owned_water_pipe(self):
        from faiThink.reflex.escape import passage
        from faiThink.tests.offline.test_science_stall import install
        w=self.station()
        d=part("pipe",.5,-1.5,"south")
        p=w.registry.register("bus-station",w.surface,w.tick,"belt-power",[d])
        p["status"]="running"
        other=install(w,p["id"],"boiler",[2.5,-1],351)
        link=dict(name="boiler",unit=351,pos=other["pos"])
        pipe=install(w,p["id"],"pipe",[.5,-1.5],352,links=dict(E=link),fluid=[["water",100]])
        errors=w.mem["failures"]
        errors["goal1"]=dict(tick=w.tick-400,count=1,failure="unreachable")
        self.assertIsNone(passage(w))
        errors["goal2"]=dict(tick=w.tick-10,count=1,failure="unreachable")
        pipe["fluid"]=[["crude-oil",50]]
        self.assertIsNone(passage(w))
        pipe["fluid"]=[["water",99.5]]
        link["unit"]=353
        self.assertIsNone(passage(w))
        link["unit"]=351
        w.mem["shared"]=True
        self.assertIsNone(passage(w))
        w.mem["shared"]=False
        pick=passage(w)
        self.assertEqual(pick.args,dict(entity=352))
        self.assertIsNone(check(w,pick))
        w.mem.update(pick.effects)
        w.by_pos.pop(tuple(pipe["pos"]))
        w.view["entities"].remove(pipe)
        w.frames["inv"]["main"]["slots"]=[[1,"pipe",1]]
        other_side=passage(w)
        self.assertEqual(other_side.name,"walk_to")
        w.me["pos"]=other_side.expect["pos"]
        restore=passage(w)
        self.assertEqual(restore.expect["pos"],pipe["pos"])
        self.assertEqual(restore.args["direction"],"south")
        install(w,p["id"],"pipe",pipe["pos"],354,links=dict(E=link),fluid=[["water",100]])
        p["status"]="degraded"
        self.assertIsNone(passage(w))
        self.assertEqual(p["status"],"running")
        self.assertFalse(errors)
        self.assertNotIn("egress",w.mem)

    def test_large_oil_enclosure_opens_only_a_verified_new_branch(self):
        from faiThink.reflex.escape import passage
        from faiThink.skills.egress import outside_before_build,component
        from faiThink.skills.base import place
        from faiThink.tests.offline.test_science_stall import install
        from faiThink.tests.offline.test_long_run import board
        w=board()
        w.frames["inv"]["main"].update(free=12,slots=[[1,"pipe",10]])
        w.me.update(build_distance=10)
        for y in range(-1,7):
            wall="#"*12 if y in (-1,6) else "#"+"."*10+"#"
            w.view["grid"][80+y]="."*75+wall+"."*73
        self.assertEqual(len(component(w,(0,0),180)),60)
        d=part("pipe",.5,-.5)
        p=w.registry.register("well-test",w.surface,w.tick,"well",[d],resource="crude-oil",transport="pipe")
        other=install(w,p["id"],"pipe",[1.5,-.5],351,fluid=[["crude-oil",100]])
        link=dict(name="pipe",unit=351,pos=other["pos"])
        pipe=install(w,p["id"],"pipe",[.5,-.5],352,links=dict(E=link),fluid=[["crude-oil",100]])
        w.mem["failures"]["west"]=dict(tick=w.tick-5,count=2,failure="unreachable")
        p["status"]="running"
        self.assertIsNone(passage(w))
        p["status"]="building"
        p["tap"]=pipe["pos"]
        self.assertIsNone(passage(w))
        p.pop("tap")
        link["unit"]=350
        self.assertIsNone(passage(w))
        link["unit"]=351
        pick=passage(w)
        self.assertEqual(pick.args,dict(entity=352))
        self.assertIsNone(check(w,pick))
        w.by_pos.pop(tuple(pipe["pos"]))
        w.view["entities"].remove(pipe)
        w.view["grid"][79]="."*75+"#####.######"+"."*73
        prevent=outside_before_build(w,place(d,p["id"],"close"))
        self.assertLess(prevent.expect["pos"][1],-1)
        w.mem.update(pick.effects)
        move=passage(w)
        w.me["pos"]=move.expect["pos"]
        self.assertEqual(passage(w).expect["pos"],pipe["pos"])

    def test_temporary_exit_from_real_worksite(self):
        w=world("pocket")
        self.assertIsNone(leave(w))
        pipes=[e for e in w.view["entities"] if e["name"]=="pipe" and
               -20<e["pos"][0]<-16 and e["pos"][1]==-7.5]
        p=w.registry.register("test",w.surface,w.tick,"test",[part("pipe",*e["pos"]) for e in pipes])
        for e in pipes:
            w.registry.installed(w.surface,e,"test",w.tick)
        w.mem["shared"]=True
        self.assertIsNone(leave(w))
        w.mem["shared"]=False
        p["status"]="running"
        self.assertIsNone(leave(w))
        p["status"]="building"
        for e in pipes:
            e["fluid"]=[["water",10]]
        self.assertIsNone(leave(w))
        for e in pipes:
            e.pop("fluid")
        step=leave(w)
        self.assertEqual(step.name,"pickup")
        self.assertIsNone(check(w,step))
        self.assertEqual(len(p["parts"]),len(pipes))
        w.mem.update(step.effects)
        move=leave(w)
        self.assertEqual(move.name,"walk_to")
        self.assertIsNone(check(w,move))
        self.assertEqual(w.tile(move.expect["pos"]),".")
