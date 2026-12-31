"""Check right-hand geometry, per-wagon segregation and measured rail construction."""
import sys
from collections import Counter
from copy import deepcopy
from unittest import TestCase

from faiThink.config import CLIENT
from faiThink.core.registry import position
from faiThink.exec.executor import observed
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.rail_network import equipment
from faiThink.skills import rail_network as crew, train_order
from faiThink.skills.base import direction,footprint
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board


def route(heading=(1,0),length=220,trains=None,**opts):
    origin=[0,1] if heading[0] else [1,0]
    return FaiBuild()._call("rail_network","design",origin,heading,length,
            trains if trains is not None else [dict(id="ore",wagons=["copper-ore"])],**opts)


def network(w,q):
    w.me.update(pos=[1,1],build_distance=10,reach=10)
    w.frames["inv"]["main"].update(slots=[[1,"rail",100]],free=32)
    w.view.update(origin=[-320,-320],grid=["."*640]*640)
    return w.registry.register("net",w.surface,w.tick,"rail-network",equipment(q),rails=q["rail"],
            traffic="right",rolling=q["services"][0]["rolling"],service=q["services"][0])


class DualTrack(TestCase):
    def test_east_south_west_north_are_right_hand_rotations(self):
        for h in ((1,0),(0,1),(-1,0),(0,-1)):
            q=route(h)
            self.assertEqual(q["spacing"],6)
            self.assertEqual(len(q["stops"]),3)
            self.assertEqual(q["materials"]["locomotive"],1)
            self.assertEqual(q["materials"]["rail"],304)
            self.assertEqual(q["rail"][-1]["end"],q["origin"])
            self.assertEqual(q["rail"][-1]["after"],q["rail"][0]["heading"])
            self.assertTrue(all((r["direction"]-r["traffic"])%16==8 for r in q["signals"]))
            for r in q["sections"]:
                if r["section"] not in ("inbound","outbound"):
                    continue
                for d in q["rail"][r["first"]:r["first"]+r["count"]]:
                    side=(d["y"]-q["origin"][1])*h[0]-(d["x"]-q["origin"][0])*h[1]
                    self.assertEqual(side,6 if r["section"]=="outbound" else 0)
            rows=equipment(q)
            self.assertEqual(len(set().union(*(footprint(d) for d in rows))),sum(len(footprint(d)) for d in rows))

    def test_every_normal_drag_reaches_the_exact_client_rail_end(self):
        if str(CLIENT) not in sys.path:
            sys.path.insert(0,str(CLIENT))
        import actions_adv as aa
        for heading in ([1,0],[-1,0],[0,1],[0,-1]):
            q=route(heading)
            w=board()
            p=network(w,q)
            i=0
            for _ in range(500):
                step=crew.ground(w,p)
                if not step:
                    break
                self.assertIsNone(check(w,step))
                if step.name=="walk_to":
                    w.me["pos"]=step.expect["pos"]
                    continue
                if step.name=="hold":
                    w.me["cursor"]=dict(name="rail",count=100)
                elif step.name=="stow_hand":
                    w.me.pop("cursor",None)
                else:
                    self.assertEqual(step.name,"lay_ground_track")
                    changed=deepcopy(step)
                    changed.args["steps"][0]="ramp"
                    self.assertTrue(check(w,changed))
                    _,pieces,_=aa.rail_plan(**step.args)
                    self.assertFalse(observed(w,step))
                    for rid,x,y,d,layer in pieces:
                        r=q["rail"][i]
                        self.assertEqual((r["x"],r["y"],r["direction"],0),(x,y,d,layer))
                        e=dict(name=r["item"],pos=position(r),unit=i+2,dir=d)
                        w.by_pos[(x,y)]=[e]
                        w.view["entities"].append(e)
                        i+=1
                    self.assertTrue(observed(w,step))
                crew.acknowledge(w,p,step)
            self.assertEqual(i,len(q["rail"]))
            self.assertEqual(i,len(p["confirmed"]))
            self.assertTrue(p["laid"])

    def test_one_engine_may_haul_three_individually_assigned_cars(self):
        trains=[dict(id="ore",wagons=["copper-ore"]),dict(id="combined",wagons=["water","coal","crude-oil"])]
        q=route(length=500,trains=trains)
        self.assertTrue(q["bypass"])
        self.assertEqual(len(q["stops"]),5)
        self.assertEqual(q["materials"]["locomotive"],2)
        self.assertEqual(q["materials"]["rail-chain-signal"],15)
        for service in q["services"]:
            self.assertEqual(len({r["direction"] for r in service["rolling"]}),1)
            self.assertEqual(service["rolling"][0]["item"],"locomotive")
            self.assertEqual(len(service["schedule"]["interrupts"]),1)
            self.assertEqual(service["schedule"]["interrupts"][0]["targets"][0]["station"],service["fuel"])
        service=q["services"][1]
        self.assertEqual([r["item"] for r in service["rolling"]][1:],["fluid-wagon","cargo-wagon","fluid-wagon"])
        rows=equipment(q)
        occupied={}
        for r in rows:
            for t in footprint(r):
                self.assertNotIn(t,occupied)
                occupied[t]=r
        for r in rows:
            if r["item"]!="pipe":
                continue
            x,y=next(iter(footprint(r)))
            for q0 in ((x+1,y),(x-1,y),(x,y-1),(x,y+1)):
                if occupied.get(q0,{}).get("item")=="pipe":
                    self.assertEqual(occupied[q0]["material"],r["material"])
        cars=service["manifest"]
        actual=[dict(slot=c["slot"],wagon=c["wagon"],contents={c["item"]:900}) for c in cars]
        fb=FaiBuild()
        for sample in (actual,[dict(r,contents={}) for r in actual]):
            self.assertTrue(fb._call("rail_network","check_cargo",cars,sample))
        for sample in (actual[:-1],list(reversed(actual)),[actual[0],dict(actual[1],contents={"coal":50,"stone":1}),actual[2]],
                       [dict(actual[0],contents={"crude-oil":5}),*actual[1:]]):
            with self.assertRaises(ValueError):
                fb._call("rail_network","check_cargo",cars,sample)

    def test_no_ambiguity_in_requests(self):
        for manifest in ([],[[]],[{"water":1,"coal":1}],["unknown-material"],["coal"]*9):
            with self.assertRaises(ValueError):
                route(trains=[dict(id="bad",wagons=manifest)])
        for args in (dict(spacing=7),dict(spacing=4),dict(threshold=0),dict(threshold=True),
                     dict(length=121),dict(length=112,trains=[dict(id="long",wagons=["coal"]*7)])):
            with self.assertRaises(ValueError):
                route(**args)
        self.assertFalse(route(researched=["railway"])["validation"]["ok"])
        self.assertFalse(route(researched=["railway","automated-rail-transportation"],
                                trains=[dict(id="oil",wagons=["crude-oil"])])["validation"]["ok"])

    def test_a_new_oil_train_reuses_every_piece_of_the_copper_trunk(self):
        old=route()
        snapshot=deepcopy(old)
        fb=FaiBuild()
        trains=[dict(id="oil",wagons=["crude-oil","iron-ore"])]
        delta=fb._call("projects","plan",dict(kind="rail_share",existing=old,trains=trains))
        self.assertTrue(delta["validation"]["ok"])
        self.assertEqual(old,snapshot)
        new=delta["network"]
        self.assertEqual(delta["kept_rail"],len(old["rail"]))
        self.assertEqual(old["rail"]+delta["added_rail"],new["rail"])
        self.assertEqual(sum(d["cost"] for d in delta["added_rail"]),delta["materials"]["rail"])
        self.assertEqual(delta["materials"]["train-stop"],2)
        self.assertLess(delta["materials"]["rail"],old["materials"]["rail"])
        service,extra=new["services"]
        self.assertEqual(old["services"][0],service)
        self.assertEqual(service["fuel"],extra["fuel"])
        self.assertNotEqual(service["load"],extra["load"])
        self.assertNotEqual(service["drop"],extra["drop"])
        self.assertTrue(all(e in old["signals"] for e in delta["remove_signals"]))
        self.assertFalse(any(e in new["signals"] for e in delta["remove_signals"]))
        old["signals"][0]["direction"]+=8
        with self.assertRaises(ValueError):
            fb._call("rail_network","extend",old,trains)

    def test_traffic_controls_grade_and_clearance_on_every_rotated_approach(self):
        fb=FaiBuild()
        arms=["north","east","south","west"]
        def propose(ways,rate=1,**opts):
            flows=[{"from":a,"to":b,"vehicles":4,"trains_per_min":rate} for a,b in ways]
            return fb._call("projects","plan",dict(kind="rail_junction",center=[0,0],flows=flows,**opts))
        for i in range(4):
            a,b,c,d=arms[i:]+arms[:i]
            t=[(a,b),(b,c),(c,a)]
            light=propose(t)
            busy=propose(t,3)
            self.assertEqual(light["style"],"flat-t")
            self.assertEqual(busy["style"],"split-t")
            self.assertEqual(len(light["routes"]),6)
            self.assertEqual(len(busy["routes"]),6)
            self.assertEqual(busy["materials"]["rail-signal"],3)
            self.assertGreater(busy["materials"]["rail-chain-signal"],light["materials"]["rail-chain-signal"])
        x=[(a,c),(b,d)]
        self.assertEqual(propose(x)["style"],"crossing")
        self.assertEqual(propose(x,9)["style"],"overpass")
        x.extend([(c,d),(d,a)])
        high=propose(x,6)
        self.assertEqual(high["style"],"elevated-left")
        self.assertEqual(high["materials"]["rail-ramp"],8)
        self.assertEqual(high["materials"]["rail-support"],4)
        self.assertEqual(len(high["routes"]),12)
        self.assertEqual(len({(p["x"],p["y"],p["layer"]) for p in high["signals"]}),len(high["signals"]))
        self.assertGreaterEqual(high["clear_exit"],28)
        self.assertEqual(propose(x,6,researched=["railway","automated-rail-transportation"])["style"],"flat-four")
        self.assertFalse(propose(x,1,exit_space={s:10 for s in arms})["validation"]["ok"])
        self.assertFalse(propose(x,1,available=20)["validation"]["ok"])
        self.assertFalse(propose(x,1,researched=["railway"])["validation"]["ok"])
        for r in high["routes"]:
            pieces=[high["rails"][idx] for idx in r["pieces"]]
            start=high["ports"][r["entry"]]["enter"]
            dest=high["ports"][r["exit"]]["leave"]
            if str(CLIENT) not in sys.path:
                sys.path.insert(0,str(CLIENT))
            import actions_adv as aa
            steps=[{"l":"left","r":"right","s":"straight","^":"ramp"}[c] for c in r["choices"]]
            _,actual,(pos,direction,layer)=aa.rail_plan(start["pos"],start["direction"],steps)
            self.assertEqual((list(pos),direction,layer),(dest["pos"],dest["direction"],0))
            self.assertEqual([(aa.RAIL_NAMES[i],x,y,d)for i,x,y,d,_ in actual],
                             [(r["item"],r["x"],r["y"],r["direction"])for r in pieces])

    def test_fuel_rule_and_explicit_wait_limit_must_match_the_actual_train(self):
        p=network(board(),route())
        p.update(names=["Field","Home","Fuel"],cars=[701,702])
        tr=dict(id=17,manual=True,schedule=dict(records=[]))
        schedule=tr["schedule"]
        for i,(title,kind) in enumerate((("Field","full"),("Home","empty"))):
            self.assertEqual(train_order.next_order(p,tr).name,"add_train_station")
            rec=dict(station=title,wait=[],allows_unloading=True)
            schedule["records"].append(rec)
            if not i:
                self.assertEqual(train_order.next_order(p,tr).name,"set_schedule_record_allow_unloading")
                rec.update(allows_unloading=False)
            for wc in (kind,"time"):
                self.assertEqual(train_order.next_order(p,tr).args["wtype"],wc)
                rec["wait"].append([wc,"and",1800])
            self.assertTrue(train_order.next_order(p,tr).args["compare_or"])
            rec["wait"][-1][1]="or"
        step=train_order.next_order(p,tr)
        self.assertEqual(step.name,"add_train_interrupt")
        name=step.args["name"]
        interrupt=dict(name=name)
        schedule.update(interrupts=[interrupt])
        self.assertEqual(train_order.next_order(p,tr).name,"set_refuel_interrupt")
        test=dict(first=["virtual","signal-fuel-parameter"],cmp="<",constant=30)
        interrupt.update(conditions=[["fuel_item_count_any","and",0,test]],
                         targets=[dict(station="Fuel",wait=[["fuel_full","and"],["time","or",3600]])])
        self.assertEqual(train_order.next_order(p,tr).name,"set_schedule_stopped")
        interrupt.update(conditions=[{"1":"fuel_item_count_any","2":"and","4":test}])
        self.assertEqual(train_order.next_order(p,tr).name,"set_schedule_stopped")
        interrupt["targets"][0]["allows_unloading"]=True
        self.assertFalse(train_order.fuel_ok(interrupt,"Fuel",30))
        interrupt["targets"][0]["allows_unloading"]=False
        test.update(constant=20)
        with self.assertRaises(ValueError):
            train_order.next_order(p,tr)
