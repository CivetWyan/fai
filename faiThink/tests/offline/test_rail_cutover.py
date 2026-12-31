"""The legacy train cannot be withdrawn on the strength of a timetable alone."""
from copy import deepcopy
from unittest import TestCase

from faiThink.exec.executor import observed
from faiThink.planners.rail_audit import reproduce,projection
from faiThink.planners.rail_freight import terminal_pair
from faiThink.io.faibuild import FaiBuild
from faiThink.skills import retire_train as retire, train_order
from faiThink.social.ownership import check
from faiThink.tests.offline.test_rail_network import board,network,route
from faiThink.tests.offline.test_long_run import build


def setup():
    w=board()
    q=route()
    p=network(w,q)
    p.update({k:q[k] for k in ("origin","heading","length","spacing","sections","stops","signals")})
    p.update(train_id=77,cars=[92,93],previous="copper",status="running",auto_tick=45,
             names=["New load","New drop","New fuel"],product="copper-ore",outlet=[10.5,15.5])
    blocks,spec=terminal_pair(FaiBuild(),[1,1],[1,0],212,1,"copper-ore","old")
    old=build(w,"copper",[d for b in blocks for d in b.rows],kind="belt-mine",district="old",
              regional_mine=[240,20],reserve_ore="copper-ore",freight=True,**spec)
    old.update(names=["Field","Home"],cars=[82,83,84],train_id=4,auto_tick=8)
    tr=dict(id=4,manual=False,speed=0,state="wait_station",station="Home",carriage_units=list(old["cars"]),
            front_movers=1,back_movers=1,schedule=dict(records=[dict(station=n) for n in old["names"]]))
    w.view["trains"]=[tr]
    for car,unit in zip(old["rolling"],old["cars"]):
        w.view["entities"].append(dict(name=car["item"],unit=unit,pos=car["pos"],train_id=4))
    return w,p,old,tr


class Cutover(TestCase):
    def test_keep_supply_until_real_arrival_and_end_to_end_bridge(self):
        w,p,old,tr=setup()
        self.assertIsNone(retire.propose(w,p))
        p["produced_tick"]=60
        order=retire.propose(w,p)
        self.assertEqual(order.name,"set_schedule_stopped")
        self.assertIsNone(check(w,order))
        for change in (dict(speed=1),dict(manual=True),dict(station="Field"),dict(id=5),
                       dict(carriage_units=[82,83,85]),dict(group="shared")):
            w.view["trains"]=[dict(tr,**change)]
            self.assertTrue(check(w,order))
        w.view["trains"]=[tr]
        self.assertFalse(observed(w,order))
        tr["manual"]=True
        self.assertTrue(observed(w,order))
        retire.acknowledge(w,p,order)
        self.assertFalse(old["freight"])
        self.assertEqual(old["replaced_by"],p["id"])
        self.assertTrue(all(not d.get("rail_line") for d in old["parts"]))
        self.assertTrue(w.registry.projects["retired-old"]["parts"])
        wagon=w.find(83)
        wagon.update(items=[["copper-ore",23]])
        self.assertIsNone(retire.propose(w,p))
        wagon["items"]=[]
        for n in (84,83,82):
            e=w.find(n)
            w.me["pos"]=e["pos"]
            step=retire.propose(w,p)
            self.assertEqual(step.args,dict(entity=n))
            self.assertIsNone(check(w,step))
            self.assertFalse(observed(w,step))
            w.view["entities"].remove(e)
            tr["carriage_units"].pop()
            w.frames["inv"]["main"]["slots"].append([n,e["name"],1])
            self.assertTrue(observed(w,step))
            retire.acknowledge(w,p,step)
        self.assertIsNone(retire.propose(w,p))

    def test_static_bridge_cannot_hide_missing_parts_mixed_arms_or_broken_curve(self):
        w,p,*_=setup()
        self.assertEqual(reproduce(p)["traffic"],"right")
        projected=list(projection(p))
        self.assertEqual(sum(1 for r in projected if r.get("coupling")),12)
        for field in ("rails","signals","parts","stops"):
            changed=deepcopy(p)
            changed[field].pop()
            with self.assertRaises(ValueError):
                reproduce(changed)
        next(d for d in p["parts"] if d.get("platform"))["material"]="coal"
        with self.assertRaises(ValueError):
            reproduce(p)

    def test_intermediate_stop_not_seen_does_not_merge_cycles(self):
        from faiThink.skills.rail_traffic import observe
        w,p,*_=setup()
        # Skip a short empty unload, then two complete laps.
        for i,stop in enumerate(("New load",None,"New load",None,"New drop",None,"New load",
                                 None,"New drop",None,"New load"),1):
            w.frames["world"]["t"]=w.status["server_tick"]=i*360
            observe(w,p,dict(station=stop,state="wait_station" if stop else "on_the_path"))
        log=p["traffic_log"]
        self.assertEqual(log["cycles"],[24,24])
        self.assertEqual(log["arrivals"],dict(load=4,drop=2))

    def test_fuel_change_measured_on_one_visit_only(self):
        w,p,*_=setup()
        tr=dict(id=77,manual=False,speed=0,state="wait_station",station="New fuel",carriage_units=[92,93],
                surface=w.surface,front_stock=92,front_movers=1,back_movers=0)
        w.frames["world"]["trains"]=w.view["trains"]=[tr]
        engine=dict(name="locomotive",pos=[7,7],unit=92,train_id=77)
        w.view["entities"]+=[engine,dict(name="cargo-wagon",pos=[14,7],unit=93,train_id=77)]
        for tick,count in ((120,25),(240,107),(360,150)):
            w.frames["world"]["t"]=w.status["server_tick"]=tick
            engine["fuel"]=[["coal",count]]
            train_order.monitor(w,p,passive=True)
        self.assertEqual(p["refuel"]["first"]["stock"],{"coal":25})
        self.assertEqual(p["refuel"]["latest"]["stock"],{"coal":150})
        self.assertEqual(p["traffic_log"]["arrivals"],dict(fuel=1))
        tr.update(state="on_the_path",station=None)
        w.frames["world"]["t"]=w.status["server_tick"]=480
        train_order.monitor(w,p,passive=True)
        tr.update(state="wait_station",station="New fuel")
        w.frames["world"]["t"]=w.status["server_tick"]=600
        engine.update(fuel=[["coal",23]])
        train_order.monitor(w,p,passive=True)
        self.assertEqual(p["refuel"]["first"]["stock"],{"coal":23})
        self.assertEqual(p["traffic_log"]["arrivals"],dict(fuel=2))

    def test_sample_complete_circuits_and_an_uninterrupted_inspection_approach(self):
        from faiThink.skills.rail_traffic import observe,approach
        w,p,old,tr=setup()
        for stamp in range(120,4020,120):
            w.frames["world"]["t"]=w.status["server_tick"]=stamp
            station="New load" if stamp<1920 or stamp>=3720 else "New drop"
            view=dict(station=station,state="wait_station",manual=False)
            observe(w,p,view)
            observe(w,p,view)
        self.assertEqual(p["traffic_log"]["cycle_s"],60)
        self.assertEqual(p["traffic_log"]["arrivals"],dict(load=2,drop=1))
        p.update(outlet=[119.5,10.5],visits={"New load":3720})
        self.assertIsNone(approach(w,p,view))
        w.status["server_tick"]+=960
        self.assertEqual(approach(w,p,view).name,"walk_to")
        w.me.update(pos=[38,10])
        w.status["server_tick"]+=300
        self.assertEqual(approach(w,p,view).name,"walk_to")
        w.status["server_tick"]+=800
        self.assertIsNone(approach(w,p,view))
        w.me.update(pos=p["outlet"])
        self.assertIsNone(approach(w,p,view))

    def test_verify_a_real_wagon_and_its_own_belt_while_passing_home(self):
        w,p,old,tr=setup()
        local=dict(id=77,manual=False,speed=0,state="wait_station",station=p["names"][1],
                   carriage_units=p["cars"],front_stock=92,front_movers=1,back_movers=0,surface=w.surface)
        w.frames["world"]["trains"]=[local]
        train_order.monitor(w,p,passive=True)
        self.assertNotIn("produced_tick",p)
        w.view["trains"].append(local)
        w.view["entities"].append(dict(name="cargo-wagon",pos=[6,3],unit=93,train_id=77,items=[["copper-ore",40]]))
        belt=dict(name="transport-belt",unit=90,pos=p["outlet"],belt={"left":[["copper-ore",2]]})
        w.by_pos[tuple(p["outlet"])]=[belt]
        w.registry.installed(w.surface,belt,p["id"],1)
        train_order.monitor(w,p,passive=True)
        self.assertNotIn("produced_tick",p)
        p["visits"][p["names"][0]]=1
        w.find(93)["items"].append(["coal",1])
        train_order.monitor(w,p,passive=True)
        self.assertNotIn("produced_tick",p)
        w.find(93)["items"].clear()
        train_order.monitor(w,p,passive=True)
        self.assertNotIn("produced_tick",p)
        w.find(93)["items"]=[["copper-ore",40]]
        train_order.monitor(w,p,passive=True)
        self.assertEqual(p["produced_tick"],w.tick)
        self.assertEqual(p["receipt"][0]["contents"],{"copper-ore":40})
