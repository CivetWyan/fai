"""A railway is a physical supply route with both terminal and inventory evidence."""
from unittest import TestCase
from copy import deepcopy

from faiThink.core.registry import position,slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.plan import freight as survey
from faiThink.planners.bus_audit import audit
from faiThink.planners.rail_freight import terminal_pair,track_sites,TRACK,SIGNAL,STOP
from faiThink.skills import railway,freight
from faiThink.skills.base import DELTAS,direction,part
from faiThink.skills.district import construct,has_output
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install


def site(heading=(1,0),side=1):
    w=board()
    w.frames["inv"]["main"].update(free=34,slots=[[1,"rail",100]])
    w.me.update(pos=[4.5,.5],build_distance=10,reach=10)
    w.mem["goal"]="auto"
    name="reserve-copper-ore-1"
    blocks,spec=terminal_pair(FaiBuild(),[1,1],heading,56,side,"copper-ore",name)
    p=build(w,"bus-"+name,[r for b in blocks for r in b.rows],kind="belt-mine",district=name,
            resource="copper-ore",reserve_ore="copper-ore",regional_mine=[329.5,.5],
            freight=True,**spec)
    p.pop("installed")
    p.update(status="building")
    return w,p,blocks


def stations(w,p):
    rows=freight.rails(p)
    for i,r in enumerate(rows):
        install(w,p["id"],TRACK,position(r),450+i,dir=direction(r["direction"])%8)
    for i,r in enumerate(p["parts"]):
        if r["item"]==STOP:
            k=p["stops"].index(position(r))
            install(w,p["id"],STOP,position(r),600+i,station=("Home","Field")[k],
                    rail=450+k*(len(rows)-1),dir=direction(r["direction"]))
        if r["item"]==SIGNAL:
            install(w,p["id"],SIGNAL,position(r),600+i,rails=[450+len(rows)//2],dir=direction(r["direction"]))
    p["laid"]=w.tick


class Freight(TestCase):
    def test_cross_the_depot_radius_during_one_bounded_material_pickup(self):
        w,p,_=site()
        b=w.mem["factory_bus"]
        b.update(oil_connected=True,current=p["id"])
        p.update(freight_reviewed=w.tick-8500,collecting="iron-plate")
        w.me["pos"]=[96,1]
        w.mem.update(active_job=dict(name="freight-build",last=w.tick-310,at=w.tick-4200))
        self.assertEqual(survey.assignment(w,b),(p,726))
        w.mem["active_job"]["at"]=w.tick-7400
        self.assertIsNone(survey.assignment(w,b))
        w.mem["active_job"]["at"]=w.tick-4200
        p.pop("collecting")
        self.assertIsNone(survey.assignment(w,b))
        p.update(collecting="iron-plate")
        w.view["enemies"]=[["medium-biter","unit",98,1]]
        self.assertIsNone(survey.assignment(w,b))

    def test_keep_timbers_outside_the_crew_retreat_radius(self):
        from faiThink.skills.gather import safe_route
        w,p,_=site()
        w.mem["factory_bus"]["oil_connected"]=True
        w.view["enemies"]=[["small-biter","unit",61,1]]
        safe=safe_route(w,"wood")
        self.assertFalse(safe([24,1]))
        self.assertTrue(safe([-11,1]))
        w.view["enemies"]=[]
        self.assertFalse(safe_route(w,"wood")([24,1]))

    def test_preorder_rails_and_continue_approaching_during_crafting(self):
        w,p,_=site()
        w.frames["research"]["researched"]=["railway","steel-processing","automation"]
        w.frames["inv"]["main"]["slots"]=[[1,"rail",2],[2,"stone",20],[3,"steel-plate",20],
                                             [4,"iron-stick",20]]
        busy,step=freight.build_rails(w,p)
        self.assertTrue(busy)
        self.assertEqual((step.name,step.args["recipe"],step.args["count"]),("craft","rail",14))
        w.me.update(pos=[-27,5],crafting_queue=[["rail",12]])
        w.frames["inv"]["main"]["slots"]=[]
        self.assertEqual(freight.build_rails(w,p)[1].name,"walk_to")

    def test_geometry_and_drill_reachability_are_independent_of_wagon_orientation(self):
        for v in DELTAS.values():
            for side in (-1,1):
                w,p,blocks=site(v,side)
                self.assertFalse(audit(blocks)["issues"])
                self.assertEqual(p["track"]["count"],29)
                self.assertEqual(p["delivery"]["trains"],1)
                self.assertEqual(len(freight.rails(p)),29)
                signal=next(r for r in p["parts"] if r["item"]==SIGNAL)
                signal["direction"]=next(r["direction"] for r in p["parts"] if r["item"]==SIGNAL and r!=signal)
                self.assertTrue(audit(blocks)["issues"])

    def test_train_identity_controls_construction_clearance_only_in_private_view(self):
        from faiThink.social.ownership import foreign
        w,p,_=site()
        p.update(cars=[101,102,103],names=["Field","Home"],train_id=7,auto_tick=w.tick)
        wagon=dict(name="cargo-wagon",pos=p["rolling"][1]["pos"],unit=102,train_id=7)
        w.view["entities"].append(wagon)
        row=dict(id=7,carriage_units=p["cars"],front_movers=1,back_movers=1,manual=False)
        w.view["trains"]=[row]
        self.assertNotIn(wagon,list(foreign(w)))
        self.assertFalse(w.registry.owns(w.surface,wagon))
        row["manual"]=True
        self.assertIn(wagon,list(foreign(w)))
        row.update(manual=False,carriage_units=[101,102,104])
        self.assertIn(wagon,list(foreign(w)))
        row.update(carriage_units=p["cars"])
        w.mem["shared"]=True
        self.assertIn(wagon,list(foreign(w)))

    def test_avoid_railway_for_short_hauls_and_interrupted_corridors(self):
        ground={(x,y) for x in range(-12,321) for y in range(-6,10)}
        def sites(area,end):
            return track_sites(FaiBuild(),area,[0,0],[end,0],"iron-ore","a")
        self.assertIsNone(next(sites(ground,175),None))
        self.assertIsNotNone(next(sites(ground,300),None))
        self.assertIsNone(next(sites({q for q in ground if q[0]%100!=0},300),None))

    def test_only_the_held_reachable_segment_can_receive_placement_credit(self):
        w,p,_=site()
        step=construct(w,p)
        self.assertEqual(step.name,"hold")
        self.assertIsNone(check(w,step))
        w.me["cursor"]=dict(name="rail",count=100)
        railway.acknowledge(w,step)
        step=construct(w,p)
        self.assertEqual(step.name,"lay_straight_track")
        self.assertIsNone(check(w,step))
        self.assertLess(step.args["count"],p["track"]["count"])
        forged=deepcopy(step)
        forged.args["start"][0]+=2
        self.assertTrue(check(w,forged))
        forged=deepcopy(step)
        forged.args["count"]+=1
        self.assertTrue(check(w,forged))
        w.me["cursor"]["count"]=1
        self.assertTrue(check(w,step))
        w.me["cursor"]["count"]=100
        for i,r in enumerate(freight.rails(p)[:step.args["count"]]):
            self.assertFalse(railway.observed(w,step))
            install(w,p["id"],TRACK,position(r),830+i,dir=4)
            w.registry.owned.pop(slot_key(w.surface,position(r)))
            p["confirmed"].clear()
        self.assertTrue(railway.observed(w,step))
        railway.acknowledge(w,step)
        self.assertEqual(len(p["confirmed"]),step.args["count"])
        self.assertNotIn("laid",p)
        self.assertFalse(freight.permitted(w,p,step))
        self.assertEqual(construct(w,p).name,"stow_hand")
        self.assertNotIn("laid",p)

    def test_station_signal_and_fuel_must_belong_to_the_dedicated_line(self):
        w,p,_=site()
        stations(w,p)
        signal=w.at(p["signals"][0],SIGNAL)
        signal["rails"]=[9999]
        with self.assertRaises(ValueError):
            freight.verify_terminals(w,p)
        signal["rails"]=[464]
        self.assertIsNone(freight.verify_terminals(w,p))
        self.assertEqual(p["names"],["Field","Home"])
        p["cars"]=[800,801,802]
        for car,unit in zip(p["rolling"],p["cars"]):
            install(w,p["id"],car["item"],car["pos"],unit)
        row=dict(id=7,carriage_units=p["cars"],front_movers=1,back_movers=1,manual=True)
        w.view["trains"]=[row]
        self.assertIsNone(freight.commission(w,p))
        w.find(800)["fuel"]=[["coal",4]]
        self.assertIsNone(freight.commission(w,p))
        w.find(802)["fuel"]=[["coal",4]]
        step=freight.commission(w,p)
        self.assertEqual(step.args["station"],"Field")
        self.assertIsNone(check(w,step))
        p["train_id"]=6
        self.assertTrue(check(w,step))

    def test_pack_station_parts_even_when_only_drills_lack_iron(self):
        from faiThink.skills.district import mining_kit
        from faiThink.plan.economy import hand_bill
        w,p,_=site()
        w.frames["research"]["researched"]=["railway","automated-rail-transportation",
                "rail-signals","steel-processing","automation","electronics","logistics","electric-mining-drill"]
        w.frames["inv"]["main"]["slots"]=[[1,"steel-plate",30],[2,"iron-plate",50],
                                             [3,"iron-stick",30],[4,"electronic-circuit",100]]
        p.update(laid=w.tick,field_departure=w.tick)
        rows=[d for d in p["parts"] if d["item"] in (SIGNAL,STOP)]
        self.assertFalse(hand_bill({STOP:2,SIGNAL:2},w.stock,w.done).missing)
        rows.extend(part("electric-mining-drill",.5+i*3,.5) for i in range(24))
        step=mining_kit(w,p,rows)
        self.assertEqual((step.name,step.args["recipe"],step.args["count"]),("craft",STOP,2))

    def test_reserve_both_engines_until_first_hold_and_place_without_reordering(self):
        w,p,_=site()
        stations(w,p)
        w.frames["inv"]["main"]["slots"]=[[1,"locomotive",2],[2,"cargo-wagon",1]]
        first=freight.commission(w,p)
        self.assertEqual(first.name,"hold")
        self.assertIsNone(check(w,first))
        railway.acknowledge(w,first)
        w.frames["inv"]["main"]["slots"].pop(0)
        w.me["cursor"]=dict(name="locomotive",count=2)
        step=freight.commission(w,p)
        self.assertEqual(step.name,"build")
        self.assertIsNone(check(w,step))
        p.pop("held")
        with self.assertRaises(ValueError):
            freight.commission(w,p)

    def test_running_requires_own_automatic_wagon_and_unloaded_ore(self):
        w,p,_=site()
        p.update(cars=[100,101,102],names=["Field","Home"],train_id=7,auto_tick=w.tick)
        install(w,p["id"],"cargo-wagon",p["rolling"][1]["pos"],101)
        row=dict(id=7,carriage_units=p["cars"],front_movers=1,back_movers=1,manual=False,station="Home")
        w.view["trains"]=[row]
        out=install(w,p["id"],"transport-belt",p["outlet"],500,belt={"left":[["stone",1]]})
        self.assertFalse(has_output(w,p))
        out["belt"]["left"]=[["copper-ore",2]]
        self.assertTrue(has_output(w,p))
        row["manual"]=True
        self.assertFalse(has_output(w,p))
        row.update(manual=False,carriage_units=[100,101,103])
        self.assertFalse(has_output(w,p))

    def test_remote_arrival_is_an_inspection_prompt_never_a_receipt(self):
        w,p,_=site()
        p.update(status="installed",cars=[100,101,102],names=["Field","Home"],train_id=7,auto_tick=w.tick)
        b=w.mem["factory_bus"]
        b.update(oil_connected=True)
        w.view["origin"]=[-180,-80]
        w.me["pos"]=[-100,.5]
        train=dict(id=7,surface=w.surface,manual=False,station="Field")
        w.frames["world"]["trains"]=[train]
        self.assertIsNone(survey.arrivals(w,b))
        train["station"]="Home"
        inspect=survey.arrivals(w,b)
        self.assertEqual(inspect().name,"walk_to")
        self.assertIsNone(survey.arrivals(w,b))
        self.assertEqual(p["status"],"installed")
        w.view["origin"]=[-80,-80]
        w.me["pos"]=[.5,.5]
        install(w,p["id"],"cargo-wagon",p["rolling"][1]["pos"],101)
        w.view["trains"]=[dict(train,carriage_units=p["cars"],front_movers=1,back_movers=1)]
        install(w,p["id"],"transport-belt",p["outlet"],500,belt={"left":[["copper-ore",1]]})
        self.assertIsNone(survey.arrivals(w,b))
        self.assertEqual(p["status"],"running")

    def test_existing_drill_or_belt_receipt_forbids_resiting(self):
        w,p,_=site()
        w.frames["research"]["researched"]=["railway","automated-rail-transportation"]
        p.pop("freight")
        p["parts"]=[part("transport-belt",300.5-i,.5,"west",material="copper-ore",block="link")
                    for i in range(301)]
        self.assertEqual(survey.eligible(w,p),[-.5,.5])
        before=deepcopy(w.mem["factory_bus"]["jobs"])
        alternate=survey.without_order(w,p)
        self.assertNotIn(p["id"],alternate.mem["factory_bus"]["jobs"])
        self.assertEqual(before,w.mem["factory_bus"]["jobs"])
        p["confirmed"]={"a":"transport-belt"}
        self.assertIsNone(survey.eligible(w,p))
