"""A service may reuse a private line only after a safe, observed cut-in."""
from copy import deepcopy
from math import dist
from unittest import TestCase

from faiThink.core.registry import position,slot_key
from faiThink.exec.executor import observed
from faiThink.planners import rail_dispatch
from faiThink.planners.rail_audit import reproduce
from faiThink.skills import rail_network,rail_connection as conn,train_order
from faiThink.social.ownership import check
from faiThink.tests.offline.test_rail_network import board,network,route


def install(w,p,offset):
    for i,r in enumerate(p["rails"]+p["parts"]):
        pos=position(r)
        e=dict(name=r["item"],pos=pos,unit=i+offset,dir=r["direction"])
        if e["name"]=="train-stop":
            stop=next(s for s in p["stops"] if position(s)==pos)
            e["station"]=p["id"]+"-"+stop["role"]
            e["rail"]=w.at(stop["track"],"straight-rail")["unit"]
        if e["name"].endswith("signal"):
            track=min((d for d in w.view["entities"] if d["name"]=="straight-rail"),
                      key=lambda d:dist(pos,d["pos"]))
            e["rails"]=[track["unit"]]
        w.registry.installed(w.surface,e,p["id"],w.tick)
        w.by_pos.setdefault(tuple(pos),[]).append(e)
        w.view["entities"].append(e)
    p.update(laid=w.tick,installed=w.tick)


def setup(*,single=False):
    w=board()
    q=route()
    a=network(w,q)
    a.update({k:q[k] for k in ("origin","heading","length","spacing","sections","stops","signals")})
    install(w,a,1000)
    train_order.verify(w,a)
    a.update(status="running",auto_tick=3,produced_tick=8,train_id=900,cars=[901,902],
             product="copper-ore",visits={n:w.tick for n in a["names"][:2]})
    ends,spec,_=rail_dispatch.aprons(w,a,"iron-ore","iron",load_siding_only=single)
    b=w.registry.register("spur",w.surface,w.tick,"rail-network",[r for e in ends for r in e.rows],**spec)
    w.frames["inv"]["main"]["slots"]=[[i+1,item,n] for i,(item,n) in enumerate(conn.kit(w,b).items())]
    w.me["pos"]=pos=next(s["engine"] for s in a["stops"] if s["role"]=="drop")
    for i,(unit,d) in enumerate(zip(a["cars"],a["rolling"])):
        w.view["entities"].append(dict(name=d["item"],pos=[pos[0]+7*i,pos[1]],unit=unit,train_id=900))
    test=dict(first=["virtual","signal-fuel-parameter"],cmp="<",constant=30)
    rule=dict(name=a["service"]["schedule"]["interrupts"][0]["name"]+"-901",
              conditions=[["fuel_item_count_any","and",0,test]],targets=[
                  dict(station=a["names"][2],wait=[["fuel_full","and"],["time","or",3600]])])
    records=[dict(station=s,wait=[["empty" if i else "full","and"],["time","or",1800]],allows_unloading=bool(i))
             for i,s in enumerate(a["names"][:2])]
    tr=dict(id=900,carriage_units=[901,902],front_stock=901,front_movers=1,back_movers=0,
            manual=False,speed=0,state="wait_station",station=a["names"][1],surface=w.surface,pos=pos,
            schedule=dict(records=records,interrupts=[rule]))
    w.view["trains"]=w.frames["world"]["trains"]=[tr]
    w.frames["world"]["t"]=w.tick
    return w,a,b,tr


def begin(w,b,tr):
    step=rail_network.construct(w,b)
    assert step.args["stopped"] and not check(w,step) and not observed(w,step)
    tr.update(manual=True,state="manual_control")
    assert observed(w,step)
    conn.acknowledge(w,b,step)


class SharedTrack(TestCase):
    def test_empty_return_still_uses_a_train_path_and_only_local_queues_count(self):
        from faiThink.skills.rail_traffic import observe,observations
        w,p,*_=setup()
        tick=w.tick
        # Three passes over the measuring point, one cycle even if
        # there is no sampled stop during the empty return.
        for i in range(31):
            leg=1 if i<15 or i==30 else -1
            t=w.frames["world"]["t"]=w.status["server_tick"]=tick+i*120
            state=dict(state="on_the_path",pos=[102,7 if leg>0 else 1],speed=72)
            if i in (1,29):
                state.update(state="wait_signal",pos=[30,7] if i==1 else [140,1],speed=0)
            observe(w,p,state)
            observe(w,p,state)
        log=p["traffic_log"]
        self.assertEqual(log["line_cycle_s"],60)
        self.assertNotIn("arrivals",log)
        q=deepcopy(p)
        q["train_id"]=9022
        q["service"]["load"]="another"
        rest=observations(w,[p,q],[110,4])
        self.assertEqual(rest["another"],dict(cycle_s=60,queue=2,speed_kmh=72))
        # The same unit reported twice cannot create a queue of two.
        self.assertEqual(observations(w,[q,q],[110,4])["another"]["queue"],1)
        self.assertNotIn("queue",observations(w,[q],[240,4])["another"])
        w.status["server_tick"]=t+10801
        self.assertFalse(observations(w,[p,q],[110,4]))
        w.frames["world"]["t"]=w.tick
        observe(w,p,dict(state="wait_station",station=p["names"][1],pos=[4,1],speed=0))
        self.assertNotIn("outbound",log)
        self.assertFalse(observations(w,[p],[110,4]))

    def test_requires_receipts_no_forged_switching_or_approaching_locomotive(self):
        w,a,b,tr=setup()
        self.assertEqual(len(reproduce(b)["stops"]),2)
        self.assertEqual(len(b["rolling"]),2)
        self.assertNotEqual(a["product"],b["product"])
        self.assertTrue(b["remove_signals"])
        step=conn.control(w,b)
        self.assertIsNone(check(w,step))
        for changes in (dict(speed=1),dict(manual=True),dict(station=a["names"][0]),dict(group="all"),
                        dict(id=3),dict(carriage_units=[901,903]),dict(schedule={})):
            w.view["trains"]=[dict(tr,**changes)]
            self.assertTrue(check(w,step))
        w.view["trains"]=[tr]
        stock=w.frames["inv"]["main"]["slots"]
        stock.pop()
        self.assertTrue(check(w,step))
        w.registry.owned.pop(slot_key(w.surface,position(a["rails"][1])))
        with self.assertRaises(ValueError):
            rail_dispatch.verified(w,a)

    def test_another_deposit_of_the_same_ore_can_reuse_the_trunk(self):
        w,p,extra,_=setup()
        del w.registry.projects[extra["id"]]
        ends,spec,reserved=rail_dispatch.aprons(w,p,"copper-ore","other-mine")
        free=reserved.union(*(b.cells() for b in ends))
        args=(w,free,spec["outlet"],spec["inlet"],"copper-ore")
        picks=list(rail_dispatch.candidates(*args,"other-mine"))
        self.assertEqual(len(picks),1)
        new=picks[0][1]
        self.assertEqual(new["shared_with"],p["id"])
        self.assertNotEqual(new["service"]["load"],p["service"]["load"])
        self.assertNotEqual(new["service"]["drop"],p["service"]["drop"])
        self.assertEqual(new["service"]["fuel"],p["service"]["fuel"])
        self.assertFalse(list(rail_dispatch.candidates(*args,p["service"]["id"])))
        self.assertFalse(list(rail_dispatch.candidates(w,set(),*args[2:],"other-mine")))

    def test_confirm_release_after_interruption_only_with_our_programmed_service(self):
        from faiThink.skills.rail_safety import leave,dodge,clear
        w,a,b,tr=setup()
        a.pop("auto_tick",None)
        a["primed"]=w.tick-120
        a["built"]=w.tick-121
        tr.update(front_name="locomotive",carriages=2)
        for override in (dict(id=999),dict(manual=True),dict(carriages=3),dict(schedule={}),dict(group="other")):
            w.frames["world"]["trains"]=[dict(tr,**override)]
            self.assertFalse(train_order.reconcile(w,a))
            self.assertNotIn("auto_tick",a)
        w.frames["world"]["trains"]=[tr]
        self.assertTrue(train_order.reconcile(w,a))
        self.assertEqual(a["release_observed"],w.tick)
        self.assertFalse(train_order.reconcile(w,a))
        w.me["pos"]=[tr["pos"][0]+4,tr["pos"][1]-.51]
        self.assertFalse(clear(w,a))
        self.assertIsNone(dodge(w))
        tr["speed"]=42
        self.assertEqual(dodge(w).project,"reflex")
        step=leave(w,a,a["id"])
        self.assertEqual(step.name,"walk_to")
        w.me["pos"]=step.expect["pos"]
        self.assertTrue(clear(w,a))
        self.assertIsNone(dodge(w))
        self.assertIsNone(leave(w,a,a["id"]))

    def test_timeout_restores_service_never_launches_incomplete_train(self):
        w,a,b,tr=setup()
        begin(w,b,tr)
        self.assertTrue(conn.protected(w,b))
        self.assertIsNone(conn.permission_step(w,b))
        b["switch_hold"]["tick"]-=conn.LIMIT
        self.assertFalse(conn.protected(w,b))
        step=rail_network.construct(w,b)
        self.assertEqual(step.name,"walk_to")
        w.me["pos"]=step.expect["pos"]
        step=rail_network.construct(w,b)
        self.assertEqual(step.args["stopped"],False)
        self.assertIsNone(check(w,step))
        tr.update(manual=False)
        self.assertTrue(observed(w,step))
        conn.acknowledge(w,b,step)
        self.assertNotIn("connected",b)
        self.assertNotIn("retired_signals",a)
        self.assertGreater(b["retry"],w.tick)

    def test_buried_belts_cross_only_under_confirmed_straight_rails(self):
        from faiThink.planners.rail_haul import underpasses
        from faiThink.planners.branches import connect
        from faiThink.planners.bus_blocks import Block
        from faiThink.io.faibuild import FaiBuild
        from faiThink.skills.base import footprint,part
        w=board()
        w.mem["factory_bus"]["spares"]=[]
        w.registry.projects["steam-1"]=dict(pole=[.5,-3.5])
        land={(x,y) for x in range(4) for y in range(-7,8) if y not in (-1,0)}
        r=part("straight-rail",1,0,"east")
        spec=dict(rails=[],shared_with="parent")
        w.registry.register("parent",w.surface,w.tick,"rail-network",[part("rail-signal",12.5,1.5)],rails=[r])
        self.assertFalse(list(underpasses(w,spec,land)))
        e=dict(name="straight-rail",pos=[1,0],unit=120,dir=4)
        w.registry.installed(w.surface,e,"parent",w.tick)
        self.assertFalse(list(underpasses(w,spec,land)))
        w.registry.owned[slot_key(w.surface,e["pos"])]["dir"]=4
        self.assertFalse(list(underpasses(w,spec,land-{(0,1)})))
        spans=list(underpasses(w,spec,land))
        self.assertEqual(spans,[r])
        start,end=Block("mine"),Block("station")
        for block,y,kind in ((start,-6,"output"),(end,6,"input")):
            block.add("transport-belt",1,y,"south",material="coal")
            block.port(kind,"coal",1,y,"south",60)
        args=(w,FaiBuild(),["logistics"],land,[start,end],[],[("mine","station","coal")],"test")
        with self.assertRaises(ValueError):
            connect(*args,validate=False)
        blocks,edges=connect(*args,validate=False,underpasses=spans)
        self.assertEqual(edges[0]["underground_pairs"],1)
        self.assertTrue(all(not footprint(row)&footprint(r) for b in blocks for row in b.rows))

    def test_constrained_drop_uses_existing_block_only_at_low_traffic(self):
        from faiThink.planners.rail_audit import projection
        w,a,b,_=setup(single=True)
        self.assertEqual(len(b["rails"]),29)
        self.assertEqual(len(b["signals"]),6)
        self.assertEqual(len(b["remove_signals"]),2)
        self.assertEqual(b["rolling"][0]["pos"],next(e["engine"] for e in b["stops"] if e["role"]=="load"))
        drop=next(e for e in b["stops"] if e["role"]=="drop")
        self.assertIn(drop["track"],[position(r) for r in a["rails"]])
        self.assertNotIn(drop["track"],[position(r) for r in b["rails"]])
        platform=list(projection(b))
        self.assertTrue(any(r.get("platform_rail") and dist(position(r),drop["ports"][0]["center"])<2
                            for r in platform))
        del w.registry.projects[b["id"]]
        ends,spec,land=rail_dispatch.aprons(w,a,"iron-ore","iron",load_siding_only=True)
        free=land.union(*(e.cells() for e in ends))
        def plans():
            return list(rail_dispatch.candidates(w,free,spec["outlet"],spec["inlet"],"iron-ore","iron"))
        self.assertFalse(plans())
        log=a["traffic_log"]=dict(cycles=[52,56,55],cycle_sample=w.tick,track=[])
        self.assertTrue(plans()[0][1]["shared_order"]["load_siding_only"])
        log["track"]=[[w.tick,-1,42,0]]
        self.assertFalse(plans())
        log.update(track=[],cycles=[54,30,51])
        self.assertFalse(plans())
        log.update(cycles=[55,55,55],cycle_sample=w.tick-10800)
        self.assertFalse(plans())

    def test_only_a_fresh_shared_engine_takes_one_starter_charge(self):
        w,a,b,tr=setup(single=True)
        begin(w,b,tr)
        install(w,b,2000)
        train_order.verify(w,b)
        b.pop("switch_hold")
        b.update(connected=w.tick,cars=[3000,3001])
        tr.update(manual=False)
        service=dict(id=301,manual=True,speed=0,front_stock=3000,front_movers=1,back_movers=0,
                     carriage_units=[3000,3001],schedule={})
        w.view["trains"].append(service)
        for uid,part in zip(b["cars"],b["rolling"]):
            w.view["entities"].append(dict(unit=uid,pos=part["pos"],train_id=301,name=part["item"]))
        engine=w.find(3000)
        w.me["pos"]=engine["pos"]
        w.frames["inv"]["main"]["slots"]=[[1,"coal",50],[2,"coal",28]]
        half=train_order.commission(w,b)
        self.assertTrue(half.key.endswith(":locomotive:3000"))
        self.assertEqual(half.args["count"],25)
        self.assertIsNone(check(w,half))
        w.frames["inv"]["main"]["slots"]=[[1,"coal",40]]
        self.assertIsNotNone(check(w,half))
        step=train_order.commission(w,b)
        self.assertEqual(step.args,dict(item="coal",count=20,entity=3000,stationary_train=301))
        self.assertIsNone(check(w,step))
        for change in [dict(count=21),dict(item="iron-ore"),dict(entity=3001),dict(entity=901),dict(stationary_train=900)]:
            fake=deepcopy(step)
            fake.args.update(change)
            self.assertIsNotNone(check(w,fake))
        service.update(manual=False)
        self.assertIsNotNone(check(w,step))
        service["manual"]=True
        w.find(3001)["items"]=[["copper-ore",1]]
        self.assertIsNotNone(check(w,step))
        w.find(3001).pop("items")
        w.frames["inv"]["main"]["slots"][0][2]=20
        self.assertFalse(observed(w,step))
        engine["fuel"]=[["coal",19]]
        self.assertTrue(observed(w,step))
        self.assertIsNone(train_order.charge(w,b))
        self.assertEqual(train_order.commission(w,b).name,"add_train_station")
        engine.pop("fuel")
        self.assertIsNone(train_order.charge(w,b))

    def test_projected_empty_station_rows_are_detected_even_with_a_final_pole(self):
        from faiThink.planners.bus_blocks import Block
        from faiThink.planners.bus_audit import audit
        from faiThink.planners.rail_audit import projection
        _,_,b,_=setup(single=True)
        issues=audit([Block("empty",list(projection(b)))],[0,-24])["issues"]
        self.assertEqual(sum("专用车厢装卸空带或串料" in i for i in issues),36)

    def test_one_siding_cut_in_and_physical_station_receipts(self):
        self.cut_in(single=True)

    def test_release_only_after_connected_replacements_then_reuse_fuel_stop(self):
        self.cut_in(single=False)

    def cut_in(self,*,single):
        w,a,b,tr=setup(single=single)
        begin(w,b,tr)
        install(w,b,2000)
        self.assertIsNone(train_order.commission(w,b))
        self.assertEqual(b["names"][2],a["names"][2])
        self.assertFalse(b.get("cars"))
        self.assertTrue(conn.complete(w,b))
        for row in b["remove_signals"]:
            w.me["pos"]=position(row)
            step=rail_network.construct(w,b)
            self.assertEqual(step.name,"pickup")
            self.assertIsNone(check(w,step))
            self.assertFalse(observed(w,step))
            changed=deepcopy(step)
            changed.args["entity"]+=1
            self.assertTrue(check(w,changed))
            e=w.find(step.args["entity"])
            w.view["entities"].remove(e)
            w.by_pos.pop(tuple(e["pos"]))
            w.frames["inv"]["main"]["slots"].append([e["unit"],e["name"],1])
            self.assertTrue(observed(w,step))
            conn.acknowledge(w,b,step)
        step=conn.control(w,b)
        self.assertEqual(step.name,"walk_to")
        w.me["pos"]=step.expect["pos"]
        step=conn.control(w,b)
        self.assertIsNone(check(w,step))
        self.assertEqual(step.args["stopped"],False)
        tr.update(manual=False)
        conn.acknowledge(w,b,step)
        self.assertTrue(b["connected"])
        self.assertTrue(reproduce(a))
        self.assertTrue(reproduce(b))
        self.assertEqual(a["cars"],[901,902])
        self.assertEqual(a["service"]["manifest"][0]["item"],"copper-ore")
        self.assertNotIn("switch_hold",b)
        with self.assertRaises(ValueError):
            rail_dispatch.corridor(w,a)
        b.update(status="running",auto_tick=9,produced_tick=13,train_id=912,cars=[913,914],
                 visits={n:w.tick for n in b["names"][:2]})
        for site in (a,b):
            net,services=rail_dispatch.corridor(w,site)
            self.assertEqual([s["train_id"] for s in services],[900,912])
            self.assertEqual(net["services"],[a["service"],b["service"]])
            self.assertEqual(len(net["stops"]),5)
            self.assertEqual(len(net["rail"]),len(a["rails"])+len(b["rails"]))
            self.assertEqual(len(net["signals"]),len(a["signals"])+len(b["signals"]))
        b["rail_checks"]["fuel"]=dict(b["rail_checks"]["fuel"],unit=1)
        with self.assertRaises(ValueError):
            rail_dispatch.corridor(w,a)
        b["rail_checks"]["fuel"]=dict(a["rail_checks"]["fuel"])
        b["rail_checks"][str(position(b["signals"][0]))]["rails"]=[-1]
        with self.assertRaises(ValueError):
            rail_dispatch.corridor(w,b)
