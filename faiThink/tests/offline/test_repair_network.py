"""Real-state permissions for a repair network that can cover multiple factory plans."""
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import position,slot_key
from faiThink.plan import repair_network as crews
from faiThink.planners import repair_port as sites
from faiThink.skills.base import part
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import build,install
from faiThink.tests.offline.test_robot_defense import station


def affected(w,where,item="transport-belt"):
    p=build(w,"bus-damaged-"+str(len(w.registry.projects)),[part(item,*pos) for pos in where],transport="belt")
    p.update(status="degraded",missing_units={},confirmed={})
    for i,pos in enumerate(where):
        key=slot_key(w.surface,pos)
        p["confirmed"][key]=item
        p["missing_units"][key]=4000+i
        w.by_pos[tuple(pos)]=[dict(pos=pos,name="entity-ghost",ghost=item)]
    return p


class RobotRelief(TestCase):
    def test_reconnect_disconnected_crew_only_on_confirmed_power_failure(self):
        w,_,hub=station()
        bus=w.mem["factory_bus"]
        w.me["health"]=250
        affected(w,[[x+.5,16.5] for x in range(-30,-18)])
        hub.update(status="no_power",electric_net=498,logistic_net=False)
        saved=w.registry.owned[slot_key(w.surface,hub["pos"])]
        saved.update(hub,last=w.view["t"])
        w.frames["inv"]["main"]["slots"]=[[1,"small-electric-pole",2]]
        w.mem["power"]["networks"]=[dict(id=498,generation_kw=0)]
        pole="small-electric-pole"
        poles=[[-33.5,29.5],[-33.5,41.5]]
        build(w,"branch",[part(pole,*pos) for pos in poles])
        for i,pos in enumerate(poles):
            install(w,"branch",pole,pos,990+i)
            w.registry.owned[slot_key(w.surface,pos)].update(electric_net=(498,5)[i],last=w.view["t"])
        self.assertEqual(crews.outage(w,bus),(sites.PRIMARY,0,12))
        w.mem["power"]["networks"][0]["generation_kw"]=2
        self.assertIsNone(crews.restore(w,bus,sites.PRIMARY))
        w.mem["power"]["networks"][0]["generation_kw"]=0
        w.mem["shared"]=True
        self.assertIsNone(crews.outage(w,bus))
        w.mem.pop("shared")
        self.assertNotIn("bridging",bus)
        step=crews.restore(w,bus,sites.PRIMARY)
        self.assertIsNotNone(step)
        self.assertEqual(step.project,bus["bridging"])
        self.assertEqual(w.registry.projects[step.project]["to_grid"],poles[1])
        hub.update(status="working",electric_net=5,logistic_net=42)
        self.assertIsNone(crews.outage(w,bus))
        job=w.registry.projects[sites.PRIMARY]
        self.assertIsNone(crews.port_ready(w,job))
        job["recover_network"][1]=902
        self.assertIsNone(crews.reconnected(w,job))
        job["recover_network"][1]=901
        self.assertTrue(crews.reconnected(w,job))
        self.assertEqual(job["network"],42)
        self.assertNotIn("recover_network",job)

    def test_ghost_delivery_checks_each_original_assignment_and_the_receiving_port(self):
        w,_,hub=station()
        item="transport-belt"
        affected(w,[[-8.5,12.5],[-10.5,5.5]])
        p=affected(w,[[9.5,14.5],[52.5,47.5]])
        w.frames["inv"]["main"]["slots"]=[[1,item,80]]
        step=crews.replenish(w)
        self.assertEqual(step.args,dict(entity=901,item=item,count=3))
        self.assertIsNone(check(w,step))
        step.args["count"]=4
        self.assertTrue(check(w,step))
        step.args["count"]=3
        w.registry.projects[sites.PRIMARY]["resupplied"]={item:w.tick}
        self.assertTrue(check(w,step))
        self.assertIsNone(crews.replenish(w))
        w.registry.projects[sites.PRIMARY]["resupplied"].clear()
        p["confirmed"].clear()
        self.assertTrue(check(w,step))
        step=crews.replenish(w)
        self.assertEqual(step.args["count"],2)
        hub["logistic_net"]=42
        self.assertTrue(check(w,step))
        self.assertIsNone(crews.replenish(w))
        hub["logistic_net"]=2
        w.mem["shared"]=True
        self.assertTrue(check(w,step))
        self.assertIsNone(crews.replenish(w))

    def test_real_losses_trigger_separate_port_near_main_grid(self):
        w,_,hub=station()
        self.assertIsNone(sites.demand(w))
        pts=[[x+.5,y+.5] for x in range(34,51) for y in range(-18,-12)]
        p=affected(w,pts)
        q=sites.demand(w)
        self.assertIsNotNone(q)
        target=q[0]
        self.assertGreaterEqual(sites.distance(target,hub["pos"]),61)
        self.assertIsNone(sites.layout(w,q))
        polepos=[target[0]+1.5,target[1]-3.5]
        pole=build(w,"bus-connection",[part("small-electric-pole",*polepos)])
        install(w,pole["id"],"small-electric-pole",polepos,490,electric_net=5)
        w.registry.owned[slot_key(w.surface,polepos)]["electric_net"]=5
        parts,count=sites.layout(w,q)
        self.assertGreaterEqual(count,80)
        self.assertEqual([r["item"] for r in parts[:3]],[sites.PORT,sites.BOX,"storage-chest"])
        self.assertGreaterEqual(sites.distance(position(parts[0]),hub["pos"]),56)
        p["owner"]="other"
        self.assertIsNone(sites.demand(w))

    def test_stock_in_the_provider_avoids_duplicate_sends_and_excludes_the_silo(self):
        w,_,hub=station()
        affected(w,[[3.5,5.5]])
        affected(w,[[3.5,6.5]],"processing-unit")
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",10],[2,"processing-unit",20]]
        box=w.at([-35.5,26.5])
        box.update(items=[["transport-belt",1]])
        self.assertIsNone(crews.replenish(w))
        self.assertEqual(crews.ghosts(w,hub),{"transport-belt":1})
        box.update(items=[])
        with patch("faiThink.plan.district.power_damage",return_value={"id":"cold"}):
            self.assertIsNone(crews.replenish(w))
        self.assertEqual(crews.replenish(w).args["count"],1)
        w.by_pos[(3.5,5.5)][0]["deconstruct"]=True
        self.assertIsNone(crews.replenish(w))

    def test_out_of_range_damage_only_authorises_inspection_of_the_chosen_port(self):
        w,_,hub=station()
        w.me.update(health=250,max_health=250,pos=[49.5,15.5])
        w.registry.refresh(w)
        affected(w,[[x+.5,16.5] for x in range(-30,-18)])
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",30]]
        self.assertEqual(crews.sectors(w),[(sites.PRIMARY,hub["pos"],12,12)])
        w.repair_target="other"
        self.assertFalse(crews.replenish(w))
        w.repair_target=sites.PRIMARY
        self.assertEqual(crews.replenish(w).name,"walk_to")
        w.me["pos"]=hub["pos"]
        self.assertEqual(crews.replenish(w).args["count"],12)
        hub["logistic_net"]=999
        self.assertFalse(crews.replenish(w))

    def test_does_not_offer_paused_port_or_spend_the_iron_trunk_reserve(self):
        w,_,hub=station()
        w.me.update(health=250,max_health=250,pos=hub["pos"])
        w.registry.refresh(w)
        affected(w,[[x+.5,16.5] for x in range(-30,-18)])
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",4]]
        with patch("faiThink.plan.field_repair.iron_outage",return_value=True):
            self.assertEqual(crews.disposable(w,"transport-belt"),0)
            self.assertFalse(crews.sectors(w))
            with patch.object(crews,"pickup",return_value=True) as pick:
                self.assertIsNotNone(crews.replenish(w))
                pick.assert_called_once()
        w.mem["factory_bus"]["port_service_pause"]=w.tick+600
        self.assertFalse(crews.sectors(w))
