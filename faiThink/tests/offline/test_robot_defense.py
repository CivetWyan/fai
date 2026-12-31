"""Exercise a real wall blueprint, robot coverage and targeted ghost deliveries."""
from unittest import IsolatedAsyncioTestCase

from faiThink.core.registry import position,slot_key
from faiThink.plan import robot_defense as rd
from faiThink.planners import firewall
from faiThink.skills.base import part
from faiThink.social.ownership import check
from faiThink.tests.offline.test_firewall import front
from faiThink.tests.offline.test_long_run import install


def station():
    w,line=front()
    line.update(workshop_spur="workshop",oil_span="delivery")
    w.mem["power"]=dict(network=5)
    hub=[-33,26]
    box=[-35.5,26.5]
    port=w.registry.register(rd.HUB,w.surface,w.tick,"logistics",
                [part("roboport",*hub),part("passive-provider-chest",*box)],
                hub=hub,provider=box,network=2)
    port.update(status="running")
    r=install(w,rd.HUB,"roboport",hub,900,construction_radius=55,electric_net=5,logistic_net=2,
              robots_in=[["construction-robot",10]],repair_in=[])
    install(w,rd.HUB,"passive-provider-chest",box,901,type="logistic-container",items=[])
    w.me.update(pos=hub)
    return w,line,r


class RobotDefense(IsolatedAsyncioTestCase):
    def test_robot_builds_only_missing_gun_in_funded_pair(self):
        from faiThink.skills.base import direction
        w,line,hub=station()
        name="flamethrower-turret"
        line.update(status="building",transport="pipe")
        tower=next(r for r in reversed(line["parts"]) if r["item"]==name)
        q=position(tower)
        k=slot_key(w.surface,q)
        w.registry.owned.pop(k)
        w.by_pos.pop(tuple(q))
        w.view["entities"]=[e for e in w.view["entities"] if e["pos"]!=q]
        for e in w.registry.local(w.surface,name):
            e["fluid"]=[["crude-oil",200]]
        w.frames["inv"]["main"]["slots"].append([2,name,1])
        stream={"name":"flamethrower-fire-stream","type":"stream","pos":[q[0]+6,q[1]]}
        w.view["entities"].append(stream)
        w.mem["shared"]=True
        self.assertIsNone(rd.gun(w))
        w.mem.pop("shared")
        stream["pos"]=q
        self.assertIsNone(rd.gun(w))
        stream["pos"]=[q[0]+6,q[1]]
        action=rd.gun(w)
        self.assertEqual(action.name,"import_blueprint")
        self.assertEqual(action.expect["size"],1)
        self.assertIsNone(check(w,action))
        w.frames["inv"]["cursor_bp"]=dict(label=action.expect["label"])
        paste=rd.gun(w)
        self.assertEqual(paste.expect["targets"],[[q,name]])
        self.assertIsNone(check(w,paste))
        original=tower["direction"]
        tower["direction"]="south"
        self.assertIsNotNone(check(w,paste))
        tower["direction"]=original
        line["pasted"]=dict(at=w.tick,targets=paste.expect["targets"])
        self.assertEqual(rd.gun(w).name,"stow_hand")
        w.frames["inv"].pop("cursor_bp")
        w.by_pos[tuple(q)]=[dict(pos=q,ghost=name,name="entity-ghost")]
        step=rd.gun(w)
        self.assertEqual((step.name,step.args["item"],step.args["count"]),("insert",name,1))
        self.assertIsNone(check(w,step))
        line["robot_delivery"]={name:1}
        self.assertIsNone(rd.gun(w))
        w.by_pos[tuple(q)]=[dict(pos=q,name=name,unit=999,dir=direction(original))]
        self.assertIsNone(rd.gun(w))
        self.assertEqual(w.registry.owned[k]["project"],line["id"])
        self.assertEqual(line["status"],"building")

    async def test_wall_stays_in_radius_and_beyond_worm_range(self):
        w,line,hub=station()
        x,y=firewall.axis(line)[0]
        w.local["nests"]={"worm":dict(name="small-worm-turret",pos=[x+37.7,y+7])}
        self.assertIsNone(firewall.plan(w,line))
        self.assertIsNone(await rd.walls(w))
        p=w.registry.projects["wall-"+line["id"]]
        self.assertEqual((p["depth"],p["width"],len(p["parts"])),(7,16,48))
        self.assertTrue(rd.robots.in_radius(hub,p["parts"]))
        action=await rd.walls(w)
        self.assertEqual(action.name,"import_blueprint")
        self.assertIsNone(check(w,action))
        w.frames["inv"]["cursor_bp"]=dict(label=action.expect["label"])
        paste=await rd.walls(w)
        self.assertEqual(paste.name,"place_blueprint")
        self.assertIsNone(check(w,paste))
        p["pasted"]=dict(targets=paste.expect["targets"],at=w.tick)
        self.assertEqual((await rd.walls(w)).name,"stow_hand")
        del w.frames["inv"]["cursor_bp"]
        for i,r in enumerate(p["parts"]):
            install(w,p["id"],rd.WALL,position(r),920+i)
        self.assertIsNone(await rd.walls(w))
        self.assertEqual((p["status"],p["robot_count"]),("running",48))

    async def test_robot_wall_can_be_budgeted_during_fire_but_not_pasted(self):
        from faiThink.planners.site_select import Site
        w,line,hub=station()
        spec=firewall.plan(w,line,hub=hub)
        pos=position(spec["parts"][0])
        fire=dict(type="fire",name="fire-flame",pos=pos)
        w.view["entities"].append(fire)
        from math import floor
        self.assertFalse(Site(w).free(tuple(map(floor,pos))))
        self.assertIsNone(await rd.walls(w))
        p=w.registry.projects["wall-"+line["id"]]
        self.assertEqual(spec["parts"],p["parts"])
        self.assertIsNone(await rd.walls(w))
        self.assertNotIn("pasted",p)
        w.view["entities"].remove(fire)
        self.assertEqual((await rd.walls(w)).name,"import_blueprint")

    def test_never_order_a_wall_outside_the_same_port(self):
        w,line,hub=station()
        hub["construction_radius"]=42
        self.assertIsNone(firewall.plan(w,line,hub=hub))
        hub["construction_radius"]=55
        hub["unit"]+=1
        self.assertIsNone(firewall.plan(w,line,hub=hub))

    def test_only_resupply_the_same_ghost_and_avoid_duplicate_transfers(self):
        w,line,hub=station()
        item="assembling-machine-2"
        pos=[1.5,16.5]
        row=part(item,*pos)
        pid=line["workshop_spur"]
        k=slot_key(w.surface,pos)
        p=w.registry.register(pid,w.surface,w.tick,"belt-line",[row],transport="belt",
                use_robots=rd.HUB,robot_done=w.tick-3000,pasted=dict(at=w.tick-5000),
                missing_units={k:200},confirmed={k:item})
        w.frames["inv"]["main"]["slots"]=[[1,item,4]]
        self.assertIsNone(rd.restore(w))
        w.by_pos[tuple(pos)]=[dict(name="entity-ghost",pos=pos,ghost=item)]
        action=rd.restore(w)
        self.assertEqual((action.name,action.args["entity"],action.args["count"]),("insert",901,1))
        self.assertTrue(action.expect["robot_topoff"])
        self.assertIsNone(check(w,action))
        p["resupplied"]={item:w.tick}
        self.assertIsNone(rd.restore(w))
        p["resupplied"].clear()
        hub["logistic_net"]=3
        self.assertIsNone(rd.restore(w))
