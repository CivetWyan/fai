"""A four-lane transfer is never proven by the first full wagon alone."""
from unittest import TestCase
from faiThink.skills.train_order import drops
from faiThink.tests.offline.test_long_run import board,install,build
from faiThink.skills.base import part


class Handover(TestCase):
    def test_drop_receipt_per_wagon_and_lane_on_same_visit(self):
        w=board()
        points=[[i*7+.5,2.5] for i in range(4)]
        rows=[part("transport-belt",*q) for q in points]
        stops=["load","drop","fuel"]
        p=build(w,"right",rows,kind="rail-network",outlets=points,cars=[50,51,52,53,54],
                 names=stops,visits={"load":w.tick-130},traffic_log=dict(arrived=w.tick-60,last_stop="drop"),
                 auto_tick=w.tick-180,
                 service=dict(manifest=[dict(slot=i+1,item="iron-ore",wagon="cargo-wagon") for i in range(4)]))
        tr=dict(state="wait_station",speed=0,station="drop",id=10)
        belts=[install(w,"right",r["item"],q,200+i,**dict(belt={"left":[["iron-ore",2]]}))
               for i,(q,r) in enumerate(zip(points,rows))]
        def update(amounts,delta=1):
            w.status["server_tick"]=w.tick+delta
            w.view["t"]=w.tick
            w.frames["world"]["t"]=w.tick
            manifest=[dict(slot=i+1,wagon="cargo-wagon",contents={"iron-ore":n} if n else {})
                      for i,n in enumerate(amounts)]
            drops(w,p,tr,manifest)
        update([12,12,12,12])
        update([12,12,12,12])
        self.assertFalse(p["unloaded"])
        belts[2].update(belt={"left":[["copper-ore",2]]})
        update([10,12,10,12])
        self.assertEqual(set(p["unloaded"]),{"1"})
        self.assertNotIn("produced_tick",p)
        belts[2].update(belt={"left":[["iron-ore",1]]})
        update([0,0,0,12])
        self.assertNotIn("produced_tick",p)
        p["traffic_log"]["arrived"]=w.tick+1
        update([0,0,0,9])
        self.assertNotIn("produced_tick",p)
        update([0,0,0,4])
        self.assertEqual(len(p["unloaded"]),4)
        self.assertEqual(p["unloaded"]["4"]["quantity"],5)
        self.assertEqual(p["produced_tick"],w.tick)

    def bypass(self,*,draft=False):
        from faiThink.skills.base import direction
        from faiThink.skills import rail_transfer as transfer
        w=board()
        w.me.update(health=250,max_health=250)
        w.frames["inv"]["main"].update(free=10)
        w.frames["world"].update(trains=[dict(id=7,surface=w.surface,manual=False,state="on_the_path")])
        rows=[part("transport-belt",x+.5,.5,"east",material="iron-ore") for x in range(9)]
        link=build(w,"lane",rows,transport="belt")
        if draft:
            link.pop("installed")
        else:
            for i in range(9):
                install(w,"lane","transport-belt",[i+.5,.5],400+i,dir=direction("east"))
        car=dict(mine="mine",link="lane",car=1,load=dict(pos=[1.5,.5],along="east"),
                 drop=dict(pos=[6.5,.5],along="east"))
        service=dict(manifest=[dict(slot=1,item="iron-ore",wagon="cargo-wagon")])
        depot=[1.5,7.5]
        rail=build(w,"rail",[part("transport-belt",*depot)],kind="rail-network",traffic="right",conversion=True,
                   train_id=7,cars=[501,502],outlets=[depot],splices=[car],service=service,
                   verified_train=[w.tick-90,7,501,502],auto_tick=w.tick-90,produced_tick=w.tick-5,
                   unloaded={"1":dict(item="iron-ore",quantity=4,unit=4030,wagon=502,tick=w.tick-5)})
        install(w,"rail","transport-belt",depot,4030)
        w.registry.refresh(w)
        return w,w.mem["factory_bus"],link,rail,transfer

    def test_empty_draft_is_shortened_but_no_live_span_is_touched(self):
        for draft,total in ((True,5),(False,9)):
            w,b,link,p,transfer=self.bypass(draft=draft)
            transfer.detach(w,b,p,transfer.plans(w,p),draft=True)
            self.assertEqual(len(link["parts"]),total)
            self.assertFalse(p.get("salvage"))
            self.assertFalse(p.get("switched"))

    def test_track_and_material_identity_required_before_first_removal(self):
        from faiThink.social.ownership import check
        w,b,link,p,transfer=self.bypass()
        p["unloaded"]["1"]["quantity"]=0
        self.assertFalse(transfer.take_back(w,b,p))
        p["unloaded"]["1"]["quantity"]=7
        w.frames["world"]["trains"][0]["manual"]=True
        self.assertFalse(transfer.take_back(w,b,p))
        self.assertEqual(len(link["parts"]),9)
        w.frames["world"]["trains"][0]["manual"]=False
        step=transfer.take_back(w,b,p)
        self.assertEqual(step.args,{"entity":402})
        self.assertEqual([d["x"] for d in link["parts"]],[.5,1.5,6.5,7.5,8.5])
        self.assertIsNone(check(w,step))
        self.assertEqual(len(p["salvage"]),4)
        step.args.update(entity=401)
        self.assertTrue(check(w,step))
        step.args.update(entity=402)
        p["cars"][1]=999
        self.assertTrue(check(w,step))
        self.assertFalse(transfer.take_back(w,b,p))

    def test_no_detach_across_a_repurposed_tile(self):
        w,b,link,p,transfer=self.bypass()
        link["parts"][4]["material"]="copper-ore"
        with self.assertRaises(ValueError):
            transfer.take_back(w,b,p)
        self.assertEqual(len(link["parts"]),9)
        self.assertNotIn("switched",p)
