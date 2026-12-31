from collections import Counter
import unittest

from faiThink.core.registry import contents
from faiThink.exec.executor import observed
from faiThink.planners.vulcanus import metallurgy_pair, steam_from_acid
from faiThink.planners.metal import hard_site, science_plant
from faiThink.skills.metal import switch_to_plates, plate_quota, DRILL, PLATE
from faiThink.skills.base import approach, footprint, part, place
from faiThink.skills.electric import nearest_pole
from faiThink.skills.passenger import board, inspect, luggage, reclaim, stored
from faiThink.skills.vulcanus import quota
from faiThink.social.ownership import check, may_build
from faiThink.tests.offline.helpers import world


class Passenger(unittest.TestCase):
    def setUp(self):
        w = self.w = world("luggage")
        ship = w.frames["world"]["platforms"][0]
        silo = w.find(40)
        box = self.box = w.find(4065)
        ground = w.registry.register("silo",w.surface,1,"silo",[part("rocket-silo",*silo["pos"])],
                                     silo=silo["pos"],platform={"index":ship["index"],"name":ship["name"]})
        ground["status"] = "running"
        self.q = w.registry.register("orbit",ship["surface"],1,"orbital",[part("space-platform-hub",0,0)],
                                     hub=ship["hub"]["unit"],index=ship["index"],silo_id=ground["id"])
        self.p = w.registry.register("trip",w.surface,1,"traveller",[part("steel-chest",*box["pos"])],
                                     name=ship["name"],vessel="orbit",deck=ship["surface"],index=ship["index"],
                                     hub=ship["hub"]["unit"],destination="nauvis")
        self.p["inventory"] = {}
        w.registry.installed(w.surface,silo,ground["id"],w.tick)
        w.registry.installed(w.surface,box,self.p["id"],w.tick)

    def test_manifest_must_include_additional_inventory(self):
        w,p = self.w,self.p
        step = luggage(w,p)
        self.assertEqual(step.name,"move_items")
        self.assertEqual(luggage(w,p),step)
        self.assertEqual(sum(p["inventory"].values()),2)
        self.assertFalse(observed(w,step))
        w.frames["inv"]["ammo"]["slots"] = []
        w.frames["inv"]["main"]["slots"] = [[1,step.expect["item"],2]]
        self.assertTrue(observed(w,step))
        self.assertEqual(luggage(w,p).name,"insert")
        self.box["items"] = []
        self.assertEqual(reclaim(w,p).name,"move_items")
        w.frames["inv"]["ammo"]["slots"] = w.frames["inv"]["main"]["slots"]
        w.frames["inv"]["main"]["slots"] = []
        self.assertIsNone(reclaim(w,p))
        self.assertEqual(p["reclaimed"],w.tick)

    def test_box_count_and_passenger_physical_identity(self):
        w,p,box = self.w,self.p,self.box
        self.assertEqual(inspect(w,p).name,"open_gui")
        self.assertFalse(stored(w,p))
        inv = w.frames["inv"]
        summary = contents(box)
        extra = summary.pop("...")
        summary.update({"item-"+str(i):1 for i in range(extra)})
        p["inventory"] = dict(summary)
        slots = [[i,k,n] for i,(k,n) in enumerate(summary.items(),1)]
        inv["opened"] = {"unit":box["unit"],"inventories":[{"index":1,"slots":slots}]}
        self.assertEqual(inspect(w,p).name,"close_gui")
        self.assertTrue(stored(w,p))
        inv["ammo"]["slots"] = []
        inv["opened"] = {"unit":40,"silo":{"rocket_ready":True,"auto":False}}
        step = board(w,self.q,p)
        self.assertEqual(step.name,"ride_rocket_to_platform")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        inv["ammo"]["slots"] = [[1,"test",1]]
        self.assertIsNotNone(check(w,step))
        inv["ammo"]["slots"] = []
        box["unit"] += 1
        self.assertIsNotNone(check(w,step))
        w.me.update(physical_kind="platform",physical_surface=p["deck"],physical_platform_index=p["index"],
                    remote_view=True)
        self.assertFalse(observed(w,step))
        w.me.update(in_hub=[p["name"],p["hub"]],cargo_pod={"state":"ascending"})
        self.assertFalse(observed(w,step))
        w.me.pop("cargo_pod")
        self.assertTrue(observed(w,step))


class Vulcanus(unittest.TestCase):
    def test_steam_and_casting_fit_existing_factory(self):
        w = world("vulcanus_shop")
        pipes = []
        for r in w.view["entities"]:
            if r["type"] in ("electric-pole","assembling-machine","pipe","pipe-to-ground","mining-drill",
                             "solar-panel","accumulator","container","inserter","lab"):
                w.registry.installed(w.surface,r,"prior",w.tick)
            if r["type"]=="pipe" and contents(r,"fluid")["sulfuric-acid"]:
                pipes.append(part("pipe",*r["pos"],fluid="sulfuric-acid"))
        w.registry.register("prior",w.surface,w.tick,"batch",pipes)["status"] = "running"
        w.registry.refresh(w)
        tap = [-3.5,81.5]
        src = nearest_pole(w,tap)
        plant = steam_from_acid(w,{"tap":tap},src)
        pair = metallurgy_pair(w,[1.5,74.5],src)
        rows = plant["parts"]+pair["parts"]
        cells = [footprint(d) for d in rows]
        self.assertEqual(sum(map(len,cells)),len(set().union(*cells)))
        self.assertTrue(may_build(w,set().union(*cells)))
        self.assertEqual(Counter(d["item"] for d in rows)["foundry"],2)
        self.assertEqual(len(plant["turbines"]),2)
        self.assertEqual({d.get("fluid") for d in rows if d.get("fluid")},
                         {"steam","molten-iron","sulfuric-acid"})
        self.assertEqual(len(pair["inputs"]),6)
        quota(pair,{"calcite":9})
        quota(pair,{"calcite":6})
        self.assertEqual(next(f["batch"] for f in pair["inputs"] if f["item"]=="calcite"),9)
        science = science_plant(w,[-5.5,97.5],src)
        self.assertEqual(sum(d["item"]=="offshore-pump" for d in science["parts"]),1)
        self.assertIn("lava",{d.get("fluid") for d in science["parts"]})
        cells += [footprint(d) for d in science["parts"]]
        self.assertEqual(sum(map(len,cells)),len(set().union(*cells)))
        self.assertTrue(may_build(w,set().union(*cells)))

    def test_caster_reuses_input_not_output_item_name(self):
        w = world("caster")
        feeds = []
        for kind,x,y in [("electric-mining-drill",-2.5,56.5),("tungsten-carbide",-2.5,58.5),
                         ("advanced-circuit",5.5,58.5),("electric-engine-unit",5.5,56.5)]:
            row = w.at([x,y])
            w.registry.installed(w.surface,row,"casting",w.tick)
            feeds.append(dict(item=kind,pos=[x,y]))
        p = dict(id="casting",inputs=feeds,recipe=DRILL,machine=[1.5,57.5],
                 parts=[part("foundry",1.5,63.5),part("foundry",1.5,57.5)],
                 qualified=5,withdrawn=1,delivered={"tungsten-carbide":20})
        self.assertTrue(switch_to_plates(w,p)[0])
        self.assertTrue(switch_to_plates(w,p)[0])
        self.assertEqual(p["recipe"],PLATE)
        self.assertEqual(p["drill_receipt"]["withdrawn"],1)
        self.assertEqual(p["withdrawn"],0)
        self.assertEqual(p["inputs"][0]["pos"],[-2.5,56.5])

    def test_drill_only_outside_visible_territory(self):
        w = world("tungsten")
        self.assertIsNone(hard_site(w,[216,32]))
        w.view["territory"] = []
        parts = hard_site(w,[216,32])
        self.assertEqual(parts[0]["item"],DRILL)
        self.assertEqual(parts[1]["item"],"steel-chest")
        self.assertTrue(may_build(w,footprint(parts[0])|footprint(parts[1])))

    def test_iron_resupply_does_not_repay_first_drill(self):
        p = dict(recipe=PLATE,drill_receipt=dict(delivered={"iron-ore":150,"calcite":3}),
                 inputs=[dict(item="tungsten-ore",batch=12)],parts=[part("steel-chest",i+.5,1.5) for i in range(8)])
        plate_quota(p,256)
        plate_quota(p,256)
        self.assertEqual(len(p["inputs"]),3)
        self.assertEqual({q["item"]:q["batch"] for q in p["inputs"]},
                         {"tungsten-ore":684,"iron-ore":50,"calcite":1})
        plate_quota(p,512)
        self.assertEqual(p["inputs"][1]["batch"],250)
        self.assertEqual(p["inputs"][2]["batch"],5)

    def test_cliff_pocket_build_across_wall(self):
        w = world("lava_walk")
        action = place(part("offshore-pump",-66.5,154.5,"south"),"shore","pump")
        exit_move = approach(w,action)
        self.assertEqual(exit_move.name,"walk_to")
        self.assertLess(exit_move.args["x"],-100)
        w.me["pos"] = [-64.5,139.5]
        outside = approach(w,action)
        self.assertEqual(outside.name,"walk_to")
        w.me["pos"] = outside.expect["pos"]
        self.assertTrue(approach(w,action).args["from_here"])
