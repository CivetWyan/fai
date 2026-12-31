import math
from pathlib import Path
import sys
import unittest

from faiThink.config import prototypes
from faiThink.exec.executor import observed
from faiThink.planners.site_select import Site
from faiThink.planners.vulcanus import carbide, first_foundry
from faiThink.skills.base import footprint, part
from faiThink.skills.frontier import reachable, survey
from faiThink.skills.logistics_self import continue_delivery
from faiThink.skills.planet_grid import cluster
from faiThink.social.ownership import check, may_build
from faiThink.tests.offline.helpers import world


class Frontier(unittest.TestCase):
    def test_measured_metallurgy_on_site(self):
        from faiThink.core.registry import contents
        w = world("metallurgy")
        row = w.at([-41.5,115.5])
        self.assertEqual(w.surface,"vulcanus")
        self.assertEqual(row["unit"],1163)
        self.assertEqual(contents(row)["metallurgic-science-pack"],174)
        self.assertEqual(w.at([-41.5,119.5])["recipe"],"metallurgic-science-pack")

    def test_unripe_plants_and_ghosts_are_not_targets(self):
        from faiThink.skills.frontier import samples
        w = world()
        w.view.update(entities=[dict(name="jellystem",pos=[2,3],grown_in=3),
                                dict(name="jellystem",pos=[1,1],ghost=True),
                                dict(name="jellystem",pos=[4,5],force="player"),
                                dict(name="jellystem",pos=[3,7],grown_in=0)],
                      named_trees=[["stingfrond",1,2]])
        self.assertEqual(list(samples(w,["jellystem","stingfrond"])),
                         [("stingfrond",[1,2]),("jellystem",[3,7])])

    def test_moving_through_old_failure_zone_does_not_trigger_retreat(self):
        w = world("vulcanus")
        w.local["base"] = [w.pos[0]+75,w.pos[1]]
        w.local["harvest_blocked"] = [dict(pos=w.pos,tick=w.tick-50,radius=10)]
        done,step = survey(w)
        self.assertFalse(done)
        self.assertNotEqual(step.reason,"绕出受阻的采集区")

    def test_vault_approach_on_uneven_island(self):
        w = world("storm")
        vault = next(r[1:3] for r in w.view["rocks"] if r[0]=="fulgoran-ruin-vault")
        done,step = survey(w)
        self.assertFalse(done)
        self.assertEqual(step.reason,"采集 fulgoran-ruin-vault")
        for _ in range(4):
            if step.name=="mine":
                break
            self.assertEqual(step.name,"walk_to")
            w.me["pos"] = step.expect["pos"]
            done,step = survey(w)
        self.assertEqual(step.name,"mine")
        self.assertEqual(step.args["target"],vault)
        self.assertIsNone(check(w,step))

    def test_all_cliff_boxes_in_real_view_memory(self):
        client = str(Path(__file__).resolve().parents[3] / "faiDo" / "client")
        old = sys.path[:]
        try:
            sys.path.insert(0, client)
            import hpd
            from skills import _split_destination, entity_box
        finally:
            sys.path[:] = old
        memory = hpd.Memory()
        ore = "tungsten-ore"
        inv = dict(size=3,slots=[[1,ore,50],[2,ore,18]])
        self.assertEqual(_split_destination(inv,ore,50),(1,True))
        inv["slots"][1][2]=50
        self.assertEqual(_split_destination(inv,ore,50),(2,False))
        inv["slots"].append([3,"stone",1])
        self.assertEqual(_split_destination(inv,ore,50),(None,False))
        for name in ("vulcanus", "cliffs", "acid"):
            memory.add_view(world(name).view)
        self.assertEqual(memory.n_views,3)
        entries = [k for k,r in prototypes()["entities"].items() if len(r.get("collision_box") or [])==3]
        self.assertIn("cliff-vulcanus",entries)
        for k in entries:
            self.assertTrue(memory.footprint(k,0,3,2))
            self.assertTrue(footprint(part(k,3,2)))
            self.assertEqual(len(entity_box(k,(3,2))),4)

    def test_no_unverified_or_protected_tiles(self):
        w = world("vulcanus")
        free = Site(w)
        x,y = next((x,y) for x in range(20) for y in range(20) if free.free((x,y)))
        self.assertTrue(may_build(w,{(x,y)}))
        w.view["territory"] = [[0,0]]
        self.assertFalse(may_build(w,{(x,y),(-1,0)}))
        self.assertFalse(Site(w).free((x,y)))
        w.view["territory"] = []
        w.view["territory_checked"] = False
        self.assertFalse(may_build(w,{(x,y)}))
        self.assertFalse(Site(w).free((x,y)))

    def test_cliff_pocket_escape(self):
        w = world("cliffs")
        w.local["base"] = [-1,-1]
        self.assertLess(len(reachable(w)),50)
        self.assertGreater(len(reachable(w,transit=True)),1000)
        done,step = survey(w)
        self.assertFalse(done)
        self.assertTrue(w.local["returning"])
        self.assertEqual(step.name,"walk_to")
        self.assertGreater(math.dist(w.pos,step.expect["pos"]),20)
        self.assertEqual(w.tile(step.expect["pos"]),".")
        self.assertIsNone(check(w,step))

    def test_named_natural_trigger_not_a_foreign_facility(self):
        w = world("vulcanus")
        w.me["pos"] = next(r[1:3] for r in w.view["rocks"] if r[0]=="big-volcanic-rock")
        done,step = survey(w)
        self.assertFalse(done)
        self.assertEqual(step.name,"mine")
        self.assertIsNone(check(w,step))
        self.assertFalse(observed(w,step))
        step.args["target"] = [0,0]
        self.assertIsNotNone(check(w,step))

    def test_landed_grid_and_isolated_fluid_cells(self):
        w = world("acid")
        self.assertTrue(survey(w)[0])
        for e in w.view["entities"]:
            if e["name"] in ("small-electric-pole","solar-panel","accumulator"):
                w.registry.installed(w.surface,e,"test",w.tick)
        shop = carbide(w,{"tap":[-3.5,81.5]},[-3.5,96.5])
        maker = first_foundry(w,shop["machine"],[-3.5,96.5])
        self.assertEqual(set(f["item"] for f in shop["inputs"]),{"coal","tungsten-ore"})
        self.assertEqual(len(maker["inputs"]),5)
        cells = [footprint(d) for d in shop["parts"]+maker["parts"]]
        self.assertEqual(sum(map(len,cells)),len(set().union(*cells)))
        self.assertTrue(may_build(w,set().union(*cells)))
        w = world("vulcanus")
        p = cluster(w,[0,0],"sun")
        self.assertEqual(sum(d["item"]=="solar-panel" for d in p["parts"]),4)

    def test_cargo_rechecks_destination_and_stock(self):
        w = world("railway")
        row = next(r for r in w.view["entities"] if r["name"]=="wooden-chest" and not r.get("items"))
        pos = row["pos"]
        item = "fast-inserter"
        pid = "mall-1"
        p = w.registry.register(pid,w.surface,1,"mall",[part(row["name"],*pos)],
                                inputs=[dict(pos=pos,index=0,item=item)])
        p["status"] = "running"
        w.registry.installed(w.surface,row,pid,w.tick)
        cargo = dict(item=item,project=pid,surface=w.surface,tick=w.tick,amount=w.stock[item],
                     minimum=1,destination=pos,keep=2,capacity=40,feed_index=0)
        w.mem["cargo"] = cargo.copy()
        step = continue_delivery(w)
        self.assertEqual(step.name,"insert")
        self.assertEqual(step.expect["mall_feed"],0)
        self.assertEqual(step.args["count"],w.stock[item]-2)
        self.assertIsNone(check(w,step))
        row["unit"] += 1
        self.assertIsNone(continue_delivery(w))
        self.assertNotIn("cargo",w.mem)
