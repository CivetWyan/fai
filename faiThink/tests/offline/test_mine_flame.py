import unittest
from faiThink.planners import mine_flame as branch, flame, oil_route
from faiThink.core.registry import position
from faiThink.skills.base import part
from faiThink.tests.offline.test_raids import front


def west():
    w=front()
    bus=w.mem["factory_bus"]
    segments=bus["oil_segments"]=[]
    def line(key,x,y,end=False):
        rows=[part("pipe",x+.5,y+.5)]
        if end:
            rows.insert(0,part("pump",x+.5,y+2,"north"))
        p=w.registry.register(key,w.surface,w.tick,"district",rows,booster=end,end=position(rows[-1]))
        p.update(status="installed",installed=w.tick)
        segments.append(key)
    line("well-line",-240,21)
    line("booster-one",-240,18,True)
    line("connection",-240,17)
    line("booster-two",-240,14,True)
    line("delivery",-240,13)
    w.registry.register("well-1",w.surface,w.tick,"oil",[part("pumpjack",-244.5,21.5)])
    return w


class MineFlame(unittest.TestCase):
    def test_cover_the_outermost_exposed_mine_without_spending_the_new_locomotive(self):
        w=west()
        line=w.registry.register("north",w.surface,w.tick,"flame",
            [part(flame.TURRET,-236,12.5,"north"),part(flame.TURRET,-232,12.5,"north")],
            front=True,oil_span="booster-one")
        line.update(status="running")
        for pid,q in (("near",[-230,64]),("far",[-234,80])):
            m=w.registry.register(pid,w.surface,w.tick,"belt-mine",[part("electric-mining-drill",*q)],
                                  installed=w.tick-8000,capacity=dict(center=q))
            m.update(status="running")
            w.mem["factory_bus"]["jobs"].append(pid)
        hit=dict(lost=30,pos=[-245,78],waves=1,tick=w.tick-4200)
        w.local["breaches"]=[hit]
        self.assertFalse(list(branch.rear_sites(w)))
        hit["waves"]=4
        self.assertEqual(list(branch.rear_sites(w)),[("far",[-234,80],line,0,1)])
        train=w.registry.register("branch",w.surface,w.tick,"rail-network",[part("rail-signal",92.5,21.5)],shared_with="main",connected=w.tick)
        self.assertTrue(branch.reserve_train(w))
        train["cars"]=[1234]
        self.assertFalse(branch.reserve_train(w))
        w.registry.register("south",w.surface,w.tick,"flame",[part(flame.TURRET,-235,95.5,"south")])
        self.assertFalse(list(branch.rear_sites(w)))

    def test_destroyed_sortie_posts_do_not_block_a_new_guard_line(self):
        w=west()
        battery=[part(flame.TURRET,-240,9.5,"north")]
        mark=[-241,-12]
        p=w.registry.register("counterattack-94",w.surface,w.tick,"defense",[part("gun-turret",*mark)])
        p.update(status="degraded")
        self.assertTrue(branch.clear_arc(w,battery,0,-1))
        w.registry.installed(w.surface,dict(name="gun-turret",pos=mark,unit=1600),p["id"],w.tick)
        self.assertFalse(branch.clear_arc(w,battery,0,-1))

    def test_a_proven_breach_needs_cover_and_a_known_attack_direction(self):
        from faiThink.planners import flame_spur
        from faiThink.core.registry import slot_key
        w=west()
        pos=[83,220]
        mine="power-coal"
        p=w.registry.register(mine,w.surface,w.tick,"belt-mine",[part("electric-mining-drill",*pos)],
                            installed=w.tick-8000,capacity=dict(center=pos))
        w.mem["factory_bus"]["jobs"].append(p["id"])
        w.local["breaches"]=[dict(pos=pos,lost=18,waves=1,tick=w.tick-4200)]
        w.local["nests"]={"s":dict(pos=[67,311],name="spitter-spawner")}
        self.assertFalse(list(flame_spur.candidates(w)))
        w.registry.installed(w.surface,dict(name="gun-turret",pos=[82,233],unit=1601),"guard",w.tick)
        w.registry.owned[slot_key(w.surface,[82,233])]["ammo"]=[["piercing-rounds-magazine",20]]
        self.assertEqual(list(flame_spur.candidates(w)),[(mine,pos,0,1)])
        w.local["nests"]["s"]["pos"]=[70,247]
        self.assertFalse(list(flame_spur.candidates(w)))

    def test_idle_spitter_near_station_does_not_cancel_final_turret_in_cover(self):
        from faiThink.planners.flame_spur import guarded_finish
        from faiThink.core.registry import slot_key
        w=west()
        w.me.update(pos=[76.5,237.5],health=250,max_health=250)
        p=w.registry.register("mine-line",w.surface,w.tick,"flame",
              [part("pipe",78.5,242.5),part(flame.TURRET,80,243.5,"south")],
              mine_spur=[82.5,220.5],source=[31.5,127.5])
        w.view["enemies"]=[["small-spitter","unit",63.5,274,20]]
        guard=[82,233]
        w.registry.installed(w.surface,dict(name="gun-turret",pos=guard,unit=414),"defense",w.tick)
        e=w.registry.owned[slot_key(w.surface,guard)]
        e.update(ammo=[["piercing-rounds-magazine",20]])
        self.assertFalse(guarded_finish(w))
        w.registry.installed(w.surface,dict(name="pipe",pos=[78.5,242.5],unit=416),p["id"],w.tick)
        self.assertTrue(guarded_finish(w))
        e.update(ammo=[])
        self.assertFalse(guarded_finish(w))
        e.update(ammo=[["piercing-rounds-magazine",20]])
        w.view["enemies"][0][2:4]=[80,258]
        self.assertFalse(guarded_finish(w))

    def test_booster_delivery_and_middle_pipes_are_disjoint(self):
        w=west()
        [(key,rows)]=branch.spans(w)
        self.assertEqual(key,"booster-one")
        self.assertEqual([r["y"] for r in rows],[18.5,17.5])
        self.assertTrue(oil_route.audit(rows,position(rows[0]),position(rows[-1])))
        arm=[part("pipe",-238.5,17.5)]
        self.assertTrue(flame.connected(arm,rows))
        w.registry.register("field",w.surface,w.tick,"flame",arm,oil_span=key,on_trunk=False)
        self.assertEqual([r["y"] for r in flame.trunk(w)],[14.5,13.5])
        self.assertEqual(len(next(branch.spans(w))[1]),3)
        w.registry.projects["connection"]["status"]="degraded"
        self.assertFalse(list(branch.spans(w)))

    def test_forward_cone_includes_utility_lines(self):
        w=west()
        battery=[part(flame.TURRET,-240,9.5,"north")]
        self.assertTrue(branch.clear_arc(w,battery,0,-1))
        w.registry.register("relay",w.surface,w.tick,"relay",[part("small-electric-pole",-237.5,-9.5)])
        self.assertFalse(branch.clear_arc(w,battery,0,-1))

    def test_only_repeatedly_hit_installed_mine_qualifies(self):
        w=west()
        mid="remote-mine"
        w.mem["factory_bus"]["jobs"].append(mid)
        centre=[-240.5,69.5]
        p=w.registry.register(mid,w.surface,w.tick,"belt-mine",[part("electric-mining-drill",*centre)],
                              regional_mine=centre,installed=w.tick-600)
        w.local["nests"]["b"]=dict(name="biter-spawner",pos=[-256.5,-69.5],tick=w.tick)
        self.assertFalse(list(branch.candidates(w)))
        w.local["breaches"].append(dict(pos=centre,lost=20,waves=3,tick=w.tick))
        [(mine,_,span,_,taps,u,v)]=branch.candidates(w)
        self.assertEqual((mine,span,taps[0],u,v),(mid,"booster-one",[-239.5,17.5],0,-1))
        p.update(status="abandoned")
        self.assertFalse(list(branch.candidates(w)))
