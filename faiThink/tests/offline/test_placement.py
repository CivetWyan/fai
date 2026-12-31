import unittest

from faiThink.exec.executor import observed
from faiThink.skills.base import part
from faiThink.skills.district import construct
from faiThink.skills.logistics_self import construction_quantity
from faiThink.skills.placement import acknowledge
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board, build


def setup():
    w = board()
    w.frames["inv"]["main"].update(slots=[[1,"inserter",5]], free=30)
    rows = [part("inserter", x, 1.5, d) for x,d in
            [(3.5,"north"), (4.5,"south"), (25.5,"south")]]
    p = build(w, "bus-test", rows, transport="belt", stage="second")
    p["status"] = "building"
    return w, p


class Placement(unittest.TestCase):
    def test_prepare_field_belts_without_using_repair_reserves_or_pending_drills(self):
        from collections import Counter
        from faiThink.skills.district import field_belts
        w,p=setup()
        belt="transport-belt"
        p.update(stage="regional-iron-plate",field_departure=w.tick-90,
                 parts=[part(belt,x+.5,1.5) for x in range(120,390)])
        w.me["pos"]=[156,3]
        stock=[[1,"iron-plate",140],[2,belt,16]]
        w.frames["inv"]["main"]["slots"]=stock
        order=Counter({belt:270})
        step=field_belts(w,p,order)
        self.assertEqual((step.name,step.args["recipe"]),("craft",belt))
        stock[0][2]=30
        self.assertIsNone(field_belts(w,p,order))
        stock[0][2]=140
        order["electric-mining-drill"]=1
        self.assertIsNone(field_belts(w,p,order))
        order.pop("electric-mining-drill")
        w.mem["shared"]=True
        self.assertIsNone(field_belts(w,p,order))

    def test_nearby_drills_precede_a_distant_unpaired_exit(self):
        w,p=setup()
        drill="electric-mining-drill"
        w.frames["inv"]["main"].update(slots=[[1,drill,2],[2,"underground-belt",1]])
        p.update(kind="belt-mine",regional_mine=[4,0],parts=[
            part(drill,4.5,1.5,"north"),part(drill,4.5,-2.5,"south"),
            part("underground-belt",65.5,1.5,"east",type="output",partner=[61.5,1.5])])
        action=construct(w,p)
        self.assertEqual(action.name,"place_series")
        self.assertEqual(action.args["item"],drill)
        self.assertIsNone(check(w,action))
        for x,y,d in action.args["marks"]:
            w.by_pos[x,y]=[dict(pos=[x,y],type="mining-drill",name=drill,unit=int(y+5),dir=d)]
        self.assertTrue(observed(w,action))
        w.by_pos[4.5,1.5][0]["dir"]=8
        self.assertFalse(observed(w,action))

    def test_large_workshop_uses_a_full_observed_steel_bin_before_scouting_again(self):
        from faiThink.skills.district import substitute_poles
        from faiThink.tests.offline.test_long_run import install
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",120],[2,"copper-plate",80],[3,"steel-plate",10]]
        p.update(kind="belt-line",parts=[part("small-electric-pole",x+.5,1.5) for x in range(32)],
                 shopping={"small-electric-pole":32})
        p.pop("installed")
        pos=[3.5,-1.5]
        build(w,"bus-metals",[part("iron-chest",*pos)],transport="belt",bins={"steel-plate":dict(pos=pos,limit=2)})
        i=install(w,"bus-metals","iron-chest",pos,520,items=[["steel-plate",200]],type="container")
        w.registry.refresh(w)
        step=substitute_poles(w,p,p["parts"])
        self.assertEqual((step.name,step.args["item"],step.args["entity"]),("take","steel-plate",520))
        self.assertTrue(all(r["item"]=="small-electric-pole" for r in p["parts"]))
        i["items"]=[["steel-plate",20]]
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        w.frames["inv"]["main"]["slots"][2][2]=110
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        self.assertTrue(all(r["item"]=="medium-electric-pole" for r in p["parts"]))
        self.assertNotIn("shopping",p)

    def test_use_passing_steel_bin_for_single_distant_grid_pole(self):
        from faiThink.skills.district import substitute_poles
        from faiThink.tests.offline.test_long_run import install
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",104],[2,"copper-plate",60]]
        w.view["trees"]=[]
        p.update(kind="district",stage="flying-robot-frame",parts=[part("small-electric-pole",41.5,84.5)],
                 shopping={"small-electric-pole":1})
        p.pop("installed")
        pos=[3.5,-1.5]
        build(w,"bus-metals",[part("iron-chest",*pos)],transport="belt",bins={"steel-plate":dict(pos=pos,limit=2)})
        install(w,"bus-metals","iron-chest",pos,520,items=[["steel-plate",200]],type="container")
        w.registry.refresh(w)
        self.assertFalse(w.visible([41.5,84.5]))
        w.mem["cargo"]={"in_flight":True}
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        w.mem.pop("cargo")
        w.view["origin"]=[16,-112]
        w.me["pos"]=[93,-31]
        order=substitute_poles(w,p,p["parts"])
        self.assertEqual(order.name,"walk_to")
        self.assertEqual(order.expect["pickup_order"]["unit"],520)
        p["steel_survey"]["start"]-=2400
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        w.me["pos"]=[0,0]
        w.view["origin"]=[-80,-80]
        step=substitute_poles(w,p,p["parts"])
        self.assertEqual((step.name,step.args["item"],step.args["entity"]),("take","steel-plate",520))
        w.frames["inv"]["main"]["slots"].append([3,"steel-plate",100])
        self.assertEqual(substitute_poles(w,p,p["parts"]).name,"walk_to")
        self.assertEqual(p["parts"][0]["item"],"small-electric-pole")
        w.view["origin"]=[-32,0]
        w.me["pos"]=[33,55]
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        self.assertEqual(p["parts"][0]["item"],"medium-electric-pole")

    def test_new_workshop_can_recall_a_long_timber_trip_to_replace_fifteen_poles(self):
        from faiThink.skills.district import substitute_poles
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",120],[2,"copper-plate",80],[3,"steel-plate",68]]
        p.update(kind="belt-line",parts=[part("small-electric-pole",x+.5,1.5) for x in range(15)],
                 shopping={"small-electric-pole":15})
        p.pop("installed")
        w.me["pos"]=[200,0]
        w.view["origin"]=[120,-80]
        step=substitute_poles(w,p,p["parts"])
        self.assertEqual(step.name,"walk_to")
        self.assertTrue(all(r["item"]=="small-electric-pole" for r in p["parts"]))
        w.me["pos"]=[2,0]
        w.view["origin"]=[-80,-80]
        substitute_poles(w,p,p["parts"])
        self.assertTrue(all(r["item"]=="medium-electric-pole" for r in p["parts"]))
        self.assertNotIn("shopping",p)

    def test_pipe_grid_can_use_paid_steel_poles_only_at_empty_new_marks(self):
        from faiThink.skills.district import substitute_poles
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"].update(oil_connected=True,enclosures={"main":{}})
        w.frames["research"]["researched"]=["electric-energy-distribution-1"]
        w.frames["inv"]["main"]["slots"]=[[1,"medium-electric-pole",3]]
        p.update(kind="enclosure-feed",transport="pipe",perimeter="main",
                 parts=[part("small-electric-pole",4.5,4.5)])
        substitute_poles(w,p,p["parts"])
        self.assertEqual(p["parts"][0]["item"],"small-electric-pole")
        p.pop("installed")
        substitute_poles(w,p,p["parts"])
        self.assertEqual(p["parts"][0]["item"],"medium-electric-pole")

    def test_short_foundation_grid_uses_paid_metal_without_a_timber_detour(self):
        from faiThink.skills.district import substitute_poles
        w,_=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",20],[2,"copper-plate",20],[3,"steel-plate",104]]
        rows=[part("small-electric-pole",x+.5,13.5) for x in (60,54,48,42,36)]
        p=build(w,"bus-space-platform-foundation-grid",rows,transport="belt",stage="space-platform-foundation")
        p.update(status="building",shopping={"small-electric-pole":4})
        p.pop("installed")
        w.view["origin"]=[-128,-128]
        w.me["pos"]=[-42,-67]
        self.assertEqual(substitute_poles(w,p,rows[:4]).name,"walk_to")
        self.assertTrue(all(r["item"]=="small-electric-pole" for r in rows))
        w.view["origin"]=[-32,-64]
        w.me["pos"]=[47.5,13.5]
        substitute_poles(w,p,rows[:4])
        self.assertEqual([r["item"] for r in rows],["medium-electric-pole"]*4+["small-electric-pole"])
        self.assertNotIn("shopping",p)

    def test_single_grid_mark_on_an_unseen_launch_workshop_returns_for_inspection(self):
        from faiThink.skills.district import substitute_poles
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",44],[2,"copper-plate",74],[3,"steel-plate",70]]
        p.update(kind="district",stage="plastic-bar",parts=[part("small-electric-pole",-84.5,65.5)],
                 shopping={"small-electric-pole":1})
        p.pop("installed")
        w.view["trees"]=[]
        w.view["origin"]=[-32,-96]
        w.me["pos"]=[42,4]
        self.assertEqual(substitute_poles(w,p,p["parts"]).name,"walk_to")
        self.assertEqual(p["parts"][0]["item"],"small-electric-pole")
        w.mem["shared"]=True
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        w.mem["shared"]=False
        w.frames["inv"]["main"]["slots"][2][2]=1
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        # Enough for a paid takeoff even after making the last iron chest.
        w.frames["inv"]["main"]["slots"][2][2]=16
        w.frames["inv"]["main"]["slots"][0][2]=16
        p["stage"]="low-density-structure"
        self.assertEqual(substitute_poles(w,p,p["parts"]).name,"walk_to")
        w.view["origin"]=[-128,-16]
        w.me["pos"]=[-80,56]
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        self.assertEqual(p["parts"][0]["item"],"medium-electric-pole")

    def test_regional_crew_prices_only_unfunded_poles_and_checks_the_site_before_substitution(self):
        from collections import Counter
        from faiThink.skills.district import pack_poles,substitute_poles
        w,p=setup()
        w.mem["goal"]="auto"
        stage="regional-iron-plate"
        w.mem["factory_bus"].update(oil_connected=w.tick,station_departures={stage:w.tick})
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        small,medium="small-electric-pole","medium-electric-pole"
        stock=[[1,"iron-plate",120],[2,"copper-plate",80],[3,"steel-plate",68],[4,"wood",3],[5,small,1]]
        w.frames["inv"]["main"]["slots"]=stock
        p.update(kind="belt-mine",stage=stage,parts=[part(small,x+.5,1.5) for x in range(8)])
        p.pop("installed")
        w.me["pos"]=[200,0]
        w.view.update(origin=[120,-80],trees=[])
        parts=Counter({small:8,medium:2})
        self.assertEqual(pack_poles(w,p,parts),{small:7,medium:3})
        self.assertEqual(parts[small],8)
        stock[2][2]=2
        self.assertEqual(pack_poles(w,p,parts),parts)
        stock.append([6,medium,1])
        self.assertEqual(substitute_poles(w,p,p["parts"]).name,"walk_to")
        self.assertEqual(p["parts"][-1]["item"],small)
        w.me["pos"]=[2,0]
        w.view["origin"]=[-80,-80]
        substitute_poles(w,p,p["parts"])
        self.assertEqual([r["item"] for r in p["parts"]],[small]*7+[medium])

    def test_active_fire_defers_the_damaged_tile_and_keeps_a_cool_workfront(self):
        from faiThink.skills.district import clear_of_fire
        w,p=setup()
        rows=[part("transport-belt",x,1.5,"east") for x in (1.5,23.5)]
        w.view["entities"]=[dict(type="fire",name="fire-flame",pos=[2.5,2.5])]
        self.assertEqual(clear_of_fire(w,rows),rows[1:])
        w.view["enemies"]=[["acid-splash-fire-spitter-small","fire",24,2]]
        p["parts"]=rows
        w.frames["inv"]["main"]["slots"]=[[1,"transport-belt",2]]
        self.assertIsNone(construct(w,p))
        self.assertEqual(p["status"],"building")
        self.assertEqual(p["remaining"],2)
        w.view.update(enemies=[],entities=[])
        self.assertEqual(clear_of_fire(w,rows),rows)
        self.assertIsNotNone(construct(w,p))

    def test_long_launch_workshop_rechecks_the_centre_before_collecting_wood(self):
        from faiThink.skills.district import substitute_poles
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",237],[2,"copper-plate",46],[3,"steel-plate",90]]
        small="small-electric-pole"
        p.update(parts=[part(small,x,100.5) for x in (34.5,60.5,86.5)],shopping={small:3},
                 kind="belt-line")
        p.pop("installed")
        step=substitute_poles(w,p,p["parts"])
        self.assertEqual(step.expect["destination"],[60.5,100.5])
        self.assertTrue(all(r["item"]==small for r in p["parts"]))
        w.me["pos"]=[60,100]
        w.view["origin"]=[-16,16]
        substitute_poles(w,p,p["parts"])
        self.assertTrue(all(r["item"]=="medium-electric-pole" for r in p["parts"]))

    def test_ghost_seen_before_wood_trip_prevents_alternating_return_legs(self):
        from faiThink.skills.district import substitute_poles
        from faiThink.core.registry import slot_key
        w,p=setup()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",43],[2,"copper-plate",46],[3,"steel-plate",90]]
        small="small-electric-pole"
        mark=[-78.5,59.5]
        p.update(parts=[part(small,*mark)],shopping={small:1},status="degraded",
                 confirmed={slot_key(w.surface,mark):small})
        w.by_pos[tuple(mark)]=[dict(name="entity-ghost",ghost=small,pos=mark)]
        w.me["pos"]=[-69,64]
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        self.assertEqual(p["parts"][0]["item"],small)
        w.me["pos"]=[-141,148]
        w.view["origin"]=[-221,68]
        self.assertIsNone(substitute_poles(w,p,p["parts"]))
        w.view["origin"]=[-140,0]
        w.me["pos"]=[-67,66]
        w.by_pos.clear()
        substitute_poles(w,p,p["parts"])
        self.assertEqual(p["parts"][0]["item"],"medium-electric-pole")

    def test_one_piece_of_wood_does_not_require_a_trip_for_the_last_pole(self):
        from faiThink.skills.district import substitute_poles
        w,p=setup()
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                            "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",50],[2,"copper-plate",30],
                                           [3,"steel-plate",10],[4,"wood",1]]
        p["parts"]=[part("small-electric-pole",x,1.5) for x in (2.5,4.5,6.5)]
        w.view["trees"]=[]
        substitute_poles(w,p,p["parts"])
        self.assertEqual([r["item"] for r in p["parts"]],
                         ["small-electric-pole","small-electric-pole","medium-electric-pole"])

    def test_empty_local_marks_can_use_paid_steel_poles_when_trees_are_distant(self):
        w,p=setup()
        w.frames["research"]["researched"]=["electric-energy-distribution-1","electronics",
                                             "automation-science-pack","steel-processing"]
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",50],[2,"copper-plate",30],[3,"steel-plate",10]]
        p["parts"]=[part("small-electric-pole",x,1.5) for x in (3.5,7.5)]
        p["shopping"]={"small-electric-pole":2}
        w.view["trees"]=[[10,2]]
        from faiThink.skills.district import substitute_poles
        substitute_poles(w,p,p["parts"])
        self.assertEqual(p["parts"][0]["item"],"small-electric-pole")
        w.view["trees"]=[]
        step=construct(w,p)
        self.assertEqual(step.name,"craft")
        self.assertEqual(step.args["recipe"],"medium-electric-pole")
        w.frames["inv"]["main"]["slots"]=[[1,"medium-electric-pole",2]]
        action=construct(w,p)
        self.assertEqual(action.name,"place_series")
        self.assertIsNone(check(w,action))

    def test_adjacent_ghosts_need_separate_private_receipts(self):
        from faiThink.core.registry import slot_key,position
        from faiThink.social.ownership import foreign
        w,p=setup()
        for r in p["parts"][:2]:
            pos=position(r)
            row=dict(name="entity-ghost",type="entity-ghost",pos=pos,ghost=r["item"])
            w.by_pos[tuple(pos)]=[row]
            w.view["entities"].append(row)
            w.view["entities_total"]=len(w.view["entities"])
            p.setdefault("confirmed",{})[slot_key(w.surface,pos)]=r["item"]
        step=construct(w,p)
        self.assertEqual(step.name,"place_series")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        self.assertFalse(list(foreign(w)))
        w.mem["shared"]=True
        self.assertIsNotNone(check(w,step))
        w.mem["shared"]=False
        row["force"]="ally"
        self.assertIsNotNone(check(w,step))
        row.pop("force")
        p["confirmed"].pop(slot_key(w.surface,pos))
        self.assertIsNotNone(check(w,step))
        self.assertIn(row,list(foreign(w)))

    def test_one_stack_includes_turn_and_parallel_belts(self):
        w,p=setup()
        item="transport-belt"
        w.frames["inv"]["main"].update(slots=[[1,item,10]])
        p["parts"]=[part(item,x,y,d) for x,y,d in ((3.5,1.5,"east"),(4.5,1.5,"east"),
                    (5.5,1.5,"south"),(5.5,2.5,"south"),(3.5,3.5,"west"))]
        step=construct(w,p)
        self.assertEqual(step.name,"place_series")
        self.assertEqual(len(step.args["marks"]),5)
        self.assertIsNone(check(w,step))
        w.frames["inv"]["main"]["slots"]=[[1,item,2]]
        self.assertEqual(construct(w,p).name,"place_belt_run")

    def test_full_stacks_only_from_surplus_construction_bins(self):
        from faiThink.skills.logistics_self import builder_stack
        w,p=setup()
        item="electronic-circuit"
        w.mem["factory_bus"]["stages"]["blue"]=[]
        src=dict(project="builder-circuits",items=[[item,201]])
        self.assertEqual(builder_stack(w,p["id"],src,item,42),200)
        self.assertEqual(builder_stack(w,"rocket-1",src,item,42),42)
        src["project"]="bus-pickup-electronic-circuit"
        self.assertEqual(builder_stack(w,p["id"],src,item,78),200)
        src["project"]="bus-chemical-science-pack"
        self.assertEqual(builder_stack(w,p["id"],src,item,42),42)
        src["project"]="builder-circuits"
        w.mem["shared"]=True
        self.assertEqual(builder_stack(w,p["id"],src,item,42),42)

    def test_shared_reach_uses_fresh_footprints_at_the_arrival_tile(self):
        w,p=setup()
        w.me.update(build_distance=10)
        item="assembling-machine-2"
        w.frames["inv"]["main"].update(slots=[[1,item,4]])
        p["parts"]=[part(item,18.5,3*i+.5) for i in range(4)]
        step=construct(w,p)
        self.assertEqual(step.name,"walk_to")
        w.me["pos"]=step.expect["pos"]
        action=construct(w,p)
        self.assertEqual(action.name,"place_series")
        self.assertEqual(len(action.args["marks"]),4)

    def test_bends_and_complete_pairs_reuse_a_single_stand_position(self):
        from faiThink.skills.placement import shared_reach,series
        w,p=setup()
        w.me.update(build_distance=10)
        for item in ("transport-belt","underground-belt"):
            w.me.update(pos=[.5,.5])
            w.frames["inv"]["main"]["slots"]=[[1,item,12]]
            if item=="transport-belt":
                rows=[part(item,x,y,d) for x,y,d in ((16.5,4.5,"east"),(17.5,4.5,"south"),
                      (17.5,5.5,"east"),(18.5,5.5,"east"))]
                eligible=rows
            else:
                rows=[]
                for x in (16.5,22.5):
                    rows.extend([part(item,x,.5,"east",type="input",partner=[x+4,.5]),
                                 part(item,x+4,.5,"east",type="output",partner=[x,.5])])
                eligible=rows[::2]
            p["parts"]=rows
            move=shared_reach(w,p,eligible,rows[0])
            self.assertEqual(move.name,"walk_to")
            w.me["pos"]=move.expect["pos"]
            act=series(w,p,eligible,rows[0])
            self.assertEqual(len(act.args["marks"]),4)
            self.assertIsNone(check(w,act))
        rows[1].pop("partner")
        w.me["pos"]=[.5,.5]
        self.assertIsNone(shared_reach(w,p,eligible,rows[0]))

    def test_moving_belt_requires_extra_margin_while_selecting_the_stack(self):
        from faiThink.skills.placement import available
        w,p=setup()
        w.me.update(build_distance=10,pos=[.5,.5])
        r=part("transport-belt",8.5,.5)
        self.assertTrue(available(w,r))
        w.by_pos[(.5,.5)]=[dict(name="transport-belt",type="transport-belt",pos=[.5,.5])]
        self.assertFalse(available(w,r))
        self.assertTrue(available(w,part("transport-belt",5.5,.5)))

    def test_take_pipes_for_both_ends_of_a_new_chemical_line_at_one_stock_bin(self):
        from unittest.mock import patch
        from faiThink.skills.logistics_self import workshop_pickup
        from faiThink.tests.offline.test_long_run import install
        w,p=setup()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        bus=w.mem["factory_bus"]
        w.mem["goal"]="auto"
        bus["oil_connected"]=1
        bus["stages"]["blue"]=[]
        bus["stages"]["battery"]=[p["id"]]
        p.update(stage="battery")
        p.pop("installed")
        w.frames["research"]["researched"]=["automation","logistics"]
        p["parts"]=[part("pipe",x+.5,1.5) for x in range(40)]
        tail=build(w,"return",[part("pipe",x+.5,5.5) for x in range(70)],stage="battery",transport="belt")
        tail["status"]="planned"
        tail.pop("installed")
        bus["stages"]["battery"].append(tail["id"])
        pos=[5.5,9.5]
        build(w,"defense-engines",[part("iron-chest",*pos)],kind="pickup",transport="belt",
              bins={"pipe":dict(pos=pos,limit=2)})
        e=install(w,"defense-engines","iron-chest",pos,200,items=[["pipe",180]],type="container",usable_slots=2)
        action=workshop_pickup(w,p)
        self.assertEqual(action.args,dict(item="pipe",entity=200,count=180))
        w.me.update(pos=[-10,-10])
        self.assertIsNone(workshop_pickup(w,p,in_reach=True))
        w.me.update(pos=[4,7])
        self.assertEqual(workshop_pickup(w,p,in_reach=True).args,action.args)
        e["usable_slots"]=12
        self.assertIsNone(workshop_pickup(w,p))
        e["usable_slots"]=2
        w.mem["cargo"]=dict(order="rocket")
        self.assertIsNone(workshop_pickup(w,p))

    def test_available_stack_and_long_branch_share_one_trip(self):
        from faiThink.skills.logistics_self import on_the_way
        from faiThink.tests.offline.test_long_run import install
        w,p=setup()
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=[p["id"]]
        p["stage"]="blue"
        item="transport-belt"
        p["parts"]=[part(item,x+.5,1.5) for x in range(230)]
        q=[5.5,5.5]
        build(w,"bus-tools",[part("wooden-chest",*q)],kind="mall",
              bins={item:dict(pos=q,limit=3)})
        install(w,"bus-tools","wooden-chest",q,991,items=[[item,280]])
        w.registry.refresh(w)
        action=on_the_way(w,p)
        self.assertEqual(action.args["count"],230)
        w.frames["inv"]["main"]["slots"].append([2,item,200])
        self.assertIsNone(on_the_way(w,p))
        w.frames["inv"]["main"]["slots"].pop()
        w.me.update(pos=[47,47])
        self.assertIsNone(on_the_way(w,p))

    def test_future_lab_components_are_collected_from_the_capped_builder_tap(self):
        from faiThink.skills.logistics_self import on_the_way
        from faiThink.tests.offline.test_long_run import install
        w,p=setup()
        w.frames["research"]["researched"]=["electronics","automation","automation-science-pack"]
        bus=w.mem["factory_bus"]
        bus["stages"]["blue"]=[p["id"]]
        p["stage"]="blue"
        p["parts"]=[part("lab",x*3+.5,8.5) for x in range(12)]
        item="electronic-circuit"
        w.registry.projects["bus-tools"]=dict(status="running",bins={})
        q=[5.5,5.5]
        build(w,"builder-circuits",[part("iron-chest",*q)],kind="pickup",bins={item:dict(pos=q,limit=1)})
        install(w,"builder-circuits","iron-chest",q,992,items=[[item,200]])
        w.registry.refresh(w)
        action=on_the_way(w,p)
        self.assertEqual((action.args["item"],action.args["count"]),(item,200))
        w.frames["inv"]["main"]["slots"].append([2,item,120])
        self.assertIsNone(on_the_way(w,p))

    def test_component_tap_can_reach_over_a_belt_without_altering_it(self):
        from faiThink.skills.stock_taps import taps
        from faiThink.skills.base import part
        from faiThink.tests.offline.test_long_run import board,build
        w=board()
        w.frames["research"]["researched"]=["electronics","automation"]
        build(w,"line",[part("small-electric-pole",1.5,1.5),
                        *[part("transport-belt",x+.5,y+.5) for x,y in ((0,1),(0,-1),(-1,0),(1,0))]])
        key="electronic-circuit"
        with self.assertRaises(ValueError):
            taps(w,{key:{(0,0)}},limits={key:1})
        rows,bins=taps(w,{key:{(0,0)}},limits={key:1},long_arm=True)
        self.assertEqual(rows[1]["item"],"long-handed-inserter")
        self.assertEqual(bins[key]["limit"],1)
        self.assertEqual([rows[1][axis]*2-.5 for axis in ("x","y")],bins[key]["pos"])
        self.assertEqual(len(w.registry.projects["line"]["parts"]),5)

    def test_relay_walks_to_a_shared_build_position_and_rechecks_both_poles(self):
        from faiThink.skills.build import build_list
        w=board()
        item="small-electric-pole"
        w.frames["inv"]["main"].update(slots=[[1,item,3]], free=30)
        p=w.registry.register("well-1-relay-1",w.surface,w.tick,"relay",
            [part(item,15.5,1.5),part(item,22.5,1.5),part(item,29.5,1.5)])
        _,step=build_list(w,p)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual(step.expect["pos"],[19,1.5])
        w.me["pos"]=[19.,1.5]
        _,step=build_list(w,p)
        self.assertEqual(step.name,"place_series")
        self.assertIsNone(check(w,step))
        self.assertEqual(len(step.args["marks"]),2)
        w.mem["shared"]=True
        self.assertEqual(build_list(w,p)[1].name,"place")

    def test_paired_underground_clicks_require_reciprocal_readback(self):
        w,p = setup()
        item = "underground-belt"
        w.frames["inv"]["main"]["slots"] = [[1,item,2]]
        p["parts"] = [part(item,2.5,1.5,"east",type="input",partner=[5.5,1.5]),
                      part(item,5.5,1.5,"east",type="output",partner=[2.5,1.5])]
        action = construct(w,p)
        self.assertIsNone(check(w,action))
        self.assertEqual(action.args["marks"],[[2.5,1.5,4],[5.5,1.5,12]])
        action.args["marks"].reverse()
        action.expect["targets"].reverse()
        self.assertIsNotNone(check(w,action))
        action = construct(w,p)
        for r in p["parts"]:
            w.by_pos[r["x"],1.5] = [dict(pos=[r["x"],1.5], name=item, unit=int(r["x"]), dir=4,
                io=r["type"], pair=dict(pos=r["partner"]))]
        self.assertTrue(observed(w,action))
        w.by_pos[2.5,1.5][0]["pair"] = False
        self.assertFalse(observed(w,action))

    def test_placement_ranks_both_suppliers_and_receivers(self):
        from faiThink.planners.bus_layout import choose
        from faiThink.planners.bus_blocks import Block
        b = Block("mill")
        b.add("transport-belt",0,0,"east")
        b.add("transport-belt",1,0,"east")
        b.port("input","ore",0,0,"east",30)
        b.port("output","plate",1,0,"east",30)
        free = {(x,y) for x in range(-9,10) for y in range(-3,4)}
        cost,result = next(choose(b,free,{"ore":(0,0)},sinks={"plate":(-3,0)}))
        self.assertEqual(cost,0)
        self.assertEqual(result.ports[1]["flow"],"west")

    def test_only_nearby_empty_planned_tiles_in_solo_game(self):
        w, p = setup()
        step = construct(w,p)
        self.assertEqual(step.name, "place_series")
        self.assertEqual(step.args["marks"], [[3.5,1.5,0],[4.5,1.5,8]])
        self.assertIsNone(check(w,step))
        w.mem["shared"] = True
        self.assertTrue(check(w,step))
        self.assertEqual(construct(w,p).name,"place")
        w.mem["shared"] = False
        step.args["marks"][0][0] = 6.5
        self.assertTrue(check(w,step))
        step.expect["targets"][0][0] = 6.5
        self.assertTrue(check(w,step))

    def test_partial_placement_retries_only_missing_tile(self):
        w,p = setup()
        step = construct(w,p)
        w.by_pos[3.5,1.5] = [dict(pos=[3.5,1.5], type="inserter", name="inserter", unit=444, dir=0)]
        self.assertTrue(check(w,step))
        self.assertFalse(observed(w,step))
        acknowledge(w,step,False)
        self.assertEqual(len(p["confirmed"]),1)
        retry = construct(w,p)
        self.assertEqual((retry.name,retry.args["x"]),("place",4.5))

    def test_receipt_needs_exact_directions_and_real_entities(self):
        w,p = setup()
        step = construct(w,p)
        for x,y,d in step.args["marks"]:
            w.by_pos[x,y] = [dict(pos=[x,y], type="inserter", name="inserter", unit=int(x), dir=d)]
        self.assertTrue(observed(w,step))
        w.by_pos[4.5,1.5][0]["dir"] = 4
        self.assertFalse(observed(w,step))
        w.by_pos[4.5,1.5][0].update(dir=8, ghost="inserter")
        self.assertFalse(observed(w,step))

    def test_tools_cover_direct_placements_and_splitter_recipe_once(self):
        w,p = setup()
        p["parts"] = [part("transport-belt",x+.5,1.5) for x in range(6)]
        p["parts"] += [part("splitter",12,1.5),part("splitter",14,1.5)]
        def count():
            return construction_quantity(w,p["id"],dict(project="bus-tools"),"transport-belt",6)
        self.assertEqual(count(),14)
        w.me["crafting_queue"] = [["splitter",2,False]]
        self.assertEqual(count(),6)
        w.me["crafting_queue"] = []
        p["parts"].extend(part("transport-belt",x+.5,4.5) for x in range(110))
        self.assertEqual(count(),100)
        w.frames["inv"]["main"]["free"]=3
        self.assertEqual(count(),6)
