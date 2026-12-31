from collections import Counter
from math import dist
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import position,slot_key
from faiThink.plan.firewall import propose
from faiThink.planners import flame,firewall
from faiThink.planners.site_select import Site
from faiThink.skills.base import direction,part
from faiThink.tests.offline.test_long_run import board,install


def front(u=1,v=0):
    w=board()
    w.mem.update(goal="auto",under_attack=w.tick-3600)
    w.frames["inv"]["main"].update(free=44,slots=[[1,"stone-wall",48]])
    w.frames["research"]["researched"]=["flamethrower","stone-wall"]
    w.mem["factory_bus"].update(oil_connected=True)
    w.me.update(pos=[.5,.5],build_distance=10,health=250,max_health=250)
    guns,pipes,_=flame.battery([7*u,7*v],u,v,-2,2,"crude-oil")
    p=w.registry.register("flame-front",w.surface,w.tick,"flame",guns+pipes,front=True,oil="crude-oil")
    p["status"]="running"
    for i,r in enumerate(p["parts"]):
        install(w,p["id"],r["item"],position(r),500+i,dir=direction(r["direction"]),fluid=[["crude-oil",200]])
    return w,p


class FireWall(TestCase):
    def test_repaired_fuel_and_every_original_pipe_required_to_prioritize_breached_wall(self):
        from faiThink.plan import firewall as crew
        w,p=front(0,-1)
        wall=firewall.plan(w,p)
        self.assertTrue(wall)
        site=w.registry.register("wall-"+p["id"],w.surface,w.tick,"wall",**wall)
        site["confirmed"]={slot_key(w.surface,position(site["parts"][0])):"stone-wall"}
        site["status"]="degraded"
        p.update(status="building",installed=w.tick-900)
        w.local["breaches"]=[dict(pos=[2,-15],tick=w.tick-2400,waves=4,lost=24)]
        with patch.object(w,"fresh",return_value=True):
            first=w.at(position(p["parts"][0]))
            first["fluid"]=[]
            crew.verify_repaired(w,[p])
            self.assertEqual(p["status"],"building")
            first["fluid"]=[["crude-oil",92]]
            pipe=next(d for d in p["parts"] if d["item"]=="pipe")
            key=slot_key(w.surface,position(pipe))
            prior=w.registry.owned.pop(key)
            crew.verify_repaired(w,[p])
            self.assertEqual(p["status"],"building")
            w.registry.owned[key]=prior
            crew.verify_repaired(w,[p])
            self.assertEqual(p["status"],"running")
            self.assertEqual(crew.priority(w,[p]),729)
            self.assertEqual(crew.next_front(w),p)
            w.mem["factory_bus"]["wall_pause"]=w.tick+100
            self.assertEqual(crew.priority(w,[p]),724)

    def test_remote_line_uses_existing_walls_before_leaving_the_mine(self):
        from faiThink.plan.firewall import at_outpost,next_front
        w,p=front(0,1)
        p.update(oil_span="delivery")
        w.local["base"]=[0,-245]
        self.assertTrue(at_outpost(w,p))
        self.assertEqual(next_front(w),p)
        self.assertIsNotNone(propose(w))
        w.frames["inv"]["main"]["slots"]=[]
        self.assertIsNone(propose(w))
        self.assertNotIn("wall_turn",w.mem["factory_bus"])
        self.assertIsNone(next_front(w))

    def test_flank_losses_after_firing_extend_only_the_open_end(self):
        from faiThink.planners import flame_wing as wing
        for u,v in ((1,0),(-1,0),(0,1),(0,-1)):
            for sign in (-1,1):
                w,p=front(u,v)
                p.update(installed=w.tick-12000)
                w.frames["inv"]["main"]["slots"]=[[1,flame.TURRET,1],[2,"pipe",4]]
                hits=[dict(pos=[-14*u+sign*v*i,-14*v+sign*u*i],lost=True,tick=w.tick-2400)
                      for i in range(12,18)]
                w.local["attacks"]=hits[:1]*15
                self.assertFalse(list(wing.losses(w,[p])))
                w.local["attacks"]=hits
                (_,_,end,side),=list(wing.losses(w,[p]))
                self.assertEqual(side,(v*sign,u*sign))
                rows=wing.design(w,p,end,side)
                self.assertEqual([r["item"] for r in rows],["pipe","pipe",flame.TURRET])
                self.assertEqual(rows[-1]["direction"],end["direction"])
                self.assertEqual(dist(position(rows[-1]),position(end)),4)
                w.frames["inv"]["main"]["slots"][0][2]=2
                both=wing.design(w,p,end,side)
                self.assertEqual([r["item"] for r in both],[flame.TURRET]*2)
                self.assertEqual(dist(position(both[0]),position(end)),2)
                hinge=both[0]
                w.registry.register("existing","nauvis",w.tick,"wall",
                    [part("stone-wall",hinge["x"]+u,hinge["y"]+v)])
                self.assertIsNone(wing.design(w,p,end,side))
                p.update(installed=w.tick)
                self.assertFalse(list(wing.losses(w,[p])))

    def test_wing_can_cross_its_own_belt_but_not_a_reserved_pipe_pair(self):
        from faiThink.planners import flame_wing as wing
        from faiThink.planners.flame_infill import gaps
        for u,v in ((0,-1),(0,1),(1,0),(-1,0)):
            for a,b in ((v,u),(-v,-u)):
                w,p=front(u,v)
                end=max((r for r in p["parts"] if r["item"]==flame.TURRET),
                        key=lambda r:a*r["x"]+b*r["y"])
                x,y=position(end)
                def rear(n):
                    return [x-u+n*a,y-v+n*b]
                w.frames["research"]["researched"].append("fluid-handling")
                w.registry.register("belt",w.surface,w.tick,"district",
                                    [part("transport-belt",*rear(3.5))])
                self.assertIsNone(wing.design(w,p,end,(a,b)))
                install(w,"belt","transport-belt",rear(3.5),1020)
                rows=wing.design(w,p,end,(a,b))
                self.assertEqual([r["item"] for r in rows],["pipe-to-ground"]*2+[flame.TURRET])
                self.assertEqual(rows[-1]["direction"],end["direction"])
                self.assertEqual(dist(position(rows[-1]),position(end)),6)
                self.assertTrue(flame.connected(rows,p["parts"]))
                self.assertEqual(list(gaps(p)),list(gaps(dict(p,parts=p["parts"]+rows))))
                w.registry.register("pipe",w.surface,w.tick,"district",
                                    [part("pipe-to-ground",*rear(2.5))])
                self.assertIsNone(wing.design(w,p,end,(a,b)))

    def test_encased_near_taps_do_not_hide_an_open_oil_branch(self):
        w=board()
        oil="crude-oil"
        sources=[([x+.5,3.5],oil)for x in range(12)]
        pipes=[part("pipe",*pos) for pos,_ in sources]
        caps=[part("stone-wall",x+.5,y) for x in range(9) for y in (2.5,4.5)]
        w.registry.register("existing","nauvis",w.tick,"flame",pipes+caps)
        choices=list(flame.accessible_taps(w,sources[1:]))
        self.assertEqual(choices,sources[9:])

    def test_fill_one_gun_gap_after_measuring_both_towers_and_both_pipes(self):
        from faiThink.planners import flame_infill as refill
        from faiThink.social.ownership import check
        for u,v in ((1,0),(-1,0),(0,1),(0,-1)):
            w,p=front(u,v)
            w.me["pos"]=[-4*u,-4*v]
            w.frames["inv"]["main"]["slots"]=[[1,flame.TURRET,1]]
            a,b,c,d=[w.at(position(r))for r in p["parts"]]
            def ref(row):
                return {k:row[k] for k in ("pos","unit","name")}
            c["links"]=dict(L=ref(a),R=ref(d))
            d["links"]=dict(L=ref(c),R=ref(b))
            self.assertEqual(len(list(refill.gaps(p))),1)
            w.mem["shared"]=True
            self.assertIsNone(refill.propose(w))
            w.mem["shared"]=False
            a["fluid"]=[]
            self.assertIsNone(refill.propose(w))
            a["fluid"]=[["crude-oil",200]]
            d["links"]["R"]["unit"]+=1
            self.assertIsNone(refill.propose(w))
            d["links"]["R"]=ref(b)
            # The old approach could end on a moving belt. Both pipes
            # were picked up before the belt pushed the worker out of range.
            belt=tuple(k+.5 for k in w.pos)
            w.by_pos[belt]=[dict(name="transport-belt",pos=list(belt),unit=1018,dir=8)]
            move=refill.propose(w)
            self.assertEqual(move.name,"walk_to")
            self.assertLess(move.args["tol"],.5)
            self.assertIsNone(w.at(move.expect["pos"],ghosts=True))
            self.assertNotIn(refill.KEY,w.mem)
            del w.by_pos[belt]
            for joint in (c,d):
                step=refill.propose(w)
                self.assertEqual(step.name,"pickup")
                self.assertEqual(step.args["entity"],joint["unit"])
                self.assertIsNone(check(w,step))
                w.mem.update(step.effects)
                w.view["entities"].remove(joint)
                w.by_pos.pop(tuple(joint["pos"]))
                w.registry.owned.pop(slot_key(w.surface,joint["pos"]))
            self.assertEqual(len(p["parts"]),4)
            install_gun=refill.propose(w)
            self.assertEqual(install_gun.name,"place")
            self.assertIsNone(check(w,install_gun))
            install(w,p["id"],flame.TURRET,install_gun.expect["pos"],902,
                    dir=a["dir"],fluid=[["crude-oil",200]])
            refill.acknowledge(w,install_gun)
            self.assertTrue(firewall.armed(w,p))
            self.assertEqual(len(p["parts"]),3)
            self.assertEqual(len(p["confirmed"]),3)
            self.assertFalse(list(refill.gaps(p)))

    def test_firing_arc_main_wall_comb_and_access_in_all_directions(self):
        for face in [(0,-1),(-1,0),(1,0),(0,1)]:
            w,line=front(*face)
            design=firewall.plan(w,line)
            self.assertEqual(design["face"],list(face))
            self.assertEqual(Counter(r["rank"] for r in design["parts"]),{0:16,1:8,2:8,3:8,4:8})
            u,v=face
            x,y=design["center"]
            rows=[set() for _ in range(5)]
            for r in design["parts"]:
                a,b=r["x"]-x,r["y"]-y
                d=a*u+b*v
                self.assertEqual(d,9 if not r["rank"] else 10+r["rank"])
                rows[r["rank"]].add(a*v+b*u)
                self.assertTrue(all(6<dist(position(g),position(r))<30 for g in line["parts"]
                                    if g["item"]==flame.TURRET))
            self.assertEqual(rows[1],rows[3])
            self.assertEqual(rows[2],rows[4])
            self.assertTrue(rows[1].isdisjoint(rows[2]))
            self.assertEqual(rows[1]|rows[2],rows[0])
            p=w.registry.register("wall-test",w.surface,w.tick,"wall",**design)
            site=Site(w)
            self.assertTrue(all(not site.free(tuple(q)) for q in p["reserved_cells"]))

    def test_dry_foreign_or_reversed_cannot_sponsor_wall(self):
        for change in (dict(fluid=[]),dict(dir=12),dict(unit=700)):
            w,line=front()
            w.at(position(line["parts"][0])).update(change)
            self.assertIsNone(firewall.plan(w,line))

    def test_planned_supply_belt_or_mineral_patch_is_never_sealed(self):
        w,line=front()
        w.registry.register("bus-future",w.surface,w.tick,"district",
                            [part("transport-belt",x+.5,.5) for x in range(5,21)])
        self.assertIsNone(firewall.plan(w,line))
        w.registry.projects["bus-future"]["status"]="abandoned"
        w.view["resources"]=[dict(name="iron-ore",tiles=[[x,0,1000] for x in range(5,21)])]
        self.assertIsNone(firewall.plan(w,line))

    def test_wall_first_and_ordered_teeth_until_verified(self):
        w,line=front()
        with patch.object(w,"fresh",return_value=True):
            w.me["pos"]=[7.5,.5]
            for _ in range(60):
                step=propose(w)
                p=w.registry.projects["wall-flame-front"]
                if p["status"]=="running":
                    break
                self.assertIsNotNone(step)
                if step.name=="walk_to":
                    self.assertEqual(step.args["x"],7.5)
                    w.me["pos"]=step.expect["pos"]
                    continue
                rows={tuple(position(r)):r["rank"] for r in p["parts"]
                      if slot_key(w.surface,position(r)) not in w.registry.owned}
                targets=step.args.get("marks") or [step.expect["pos"]]
                for x,y,*_ in targets:
                    self.assertEqual(rows[x,y],min(rows.values()))
                    install(w,p["id"],"stone-wall",[x,y],600+len(w.registry.owned))
            self.assertEqual(p["status"],"running")
            self.assertEqual(len(p["confirmed"]),48)
            self.assertIsNone(propose(w))

    def test_material_limit_and_service_window_do_not_block_factory(self):
        w,line=front()
        with patch.object(w,"fresh",return_value=True):
            w.mem["shared"]=True
            self.assertIsNone(propose(w))
            w.mem["shared"]=False
            w.frames["inv"]["main"]["slots"]=[[1,"stone-brick",70]]
            self.assertEqual(propose(w).args["count"],14)
            w.mem["factory_bus"]["wall_turn"]["start"]-=6301
            self.assertIsNone(propose(w))
            self.assertNotIn("wall_turn",w.mem["factory_bus"])
