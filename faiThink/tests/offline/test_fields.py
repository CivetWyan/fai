"""An idle outlet on a packed deposit must not count towards the wrong belt."""
import unittest

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.plan.feed_repair import deposits
from faiThink.planners.bus_audit import audit
from faiThink.planners.fields import (connect_receipt,field_options,in_patch,ledger,
                                      outlets,register_fields,save_outlets)
from faiThink.tests.offline.test_long_run import board,build
from faiThink.tests.offline.test_science_stall import install


class FullField(unittest.TestCase):
    def setUp(self):
        self.ore="iron-ore"
        self.area=dict(origin=[-32,-32],rows=["."*64 for _ in range(64)],
                       unknown_resources=[],working_drills=[],
                       resources=[dict(name=self.ore,tiles=[[x,y,7000] for x in range(-10,11)
                                  for y in range(-8,9)]+[[29,27,2000]])])
        self.land={(x,y)for y in range(-32,32)for x in range(-32,32)}

    def design(self):
        return next(field_options(FaiBuild(),self.area,self.land,["electric-mining-drill","automation",
                       "logistics"],self.ore,[0,0],[30,20],90,"mine-iron-ore"))

    def test_opening_reserves_real_rows_for_second_furnaces_and_power(self):
        from unittest.mock import Mock
        from faiThink.bus_preview import preview_world
        from faiThink.config import ROOT
        from faiThink.plan.district import register
        from faiThink.plan.extensions import register as extend
        from faiThink.planners.bus_layout import plan
        from faiThink.planners import branches
        w,_=preview_world(ROOT/"tests/fixtures/red.json.gz")
        blocks,edges=plan(w)
        register(w,Mock(),blocks,edges)
        bus=w.mem["factory_bus"]
        spare={q["block"] for q in bus["spares"]}
        w.frames["research"]["researched"]+=["steel-processing","automation-2","logistics-2",
                                            "advanced-material-processing"]
        taken=[]
        for stage,solver in (("kiln",branches.metallurgy),("second",branches.supplement),
                             ("station",branches.station)):
            for pid,p in w.registry.projects.items():
                if p["status"]=="running":
                    continue
                p["status"]="running"
                for r in p["parts"]:
                    row=dict(name=r["item"],unit=len(w.registry.owned)+500,pos=position(r))
                    w.registry.installed(w.surface,row,pid,w.tick)
            blocks,edges=solver(w)
            extend(w,Mock(),stage,blocks,edges)
            for key in bus["stages"][stage]:
                p=w.registry.projects[key]
                if not p.get("ore_source"):
                    continue
                self.assertIn(p["ore_source"],spare)
                self.assertNotIn(p["ore_source"],taken)
                self.assertEqual([r["item"] for r in p["parts"]],["transport-belt"])
                self.assertNotIn(p["ore_source"],[q["block"] for q in bus["spares"]])
                taken.append(p["ore_source"])
        self.assertEqual(len(taken),4)
        for ore in ("iron-ore","coal","copper-ore"):
            first,second=deposits(w,ore)
            self.assertGreater(len(second),1)
            self.assertTrue({tuple(r["pos"])for r in first}.isdisjoint(tuple(e["pos"])for e in second))

    def test_smelter_opens_only_the_surveyed_spare_without_another_drill(self):
        from unittest.mock import patch
        from faiThink.planners.nauvis_metals import mine_inputs
        w=board()
        bank=self.design()
        bus=w.mem["factory_bus"]
        p=build(w,"bus-"+bank.key,bank.rows,kind="belt-mine",resource=self.ore)
        for i,row in enumerate(bank.rows):
            install(w,p["id"],row["item"],position(row),100+i)
        save_outlets(bus,[bank],[dict(source=bank.key,item=self.ore)])
        port=bank.ports[1]
        with patch("faiThink.planners.nauvis_metals.corridor_area",return_value=(self.area,self.land)) as place:
            plan,land=next(mine_inputs(w,FaiBuild(),[],self.area,self.land,[],[0,0],[0,14],
                                       self.ore,"regional-iron-plate"))
        self.assertEqual(place.call_args.kwargs["sources"],[port])
        self.assertEqual(plan.ports[0]["feed_per_min"],450)
        self.assertEqual([r["item"] for r in plan.rows],["transport-belt"])
        self.assertEqual(plan.rows[0]["source_projects"],[p["id"]])
        self.assertEqual(plan.rows[0]["ore_source"],port["block"])
        self.assertEqual(position(plan.rows[0]),port["feed_from"])
        self.assertEqual(bus["spares"],[port])
        self.assertFalse(list(outlets(w,self.ore,300,target=[201,0])))

    def test_only_one_connected_patch_and_real_separate_belts(self):
        patch=in_patch(self.area,self.ore,[0,0])
        self.assertEqual(len(patch["resources"][0]["tiles"]),357)
        self.assertEqual(patch["unknown_resources"],[[29,27]])
        block=self.design()
        self.assertFalse(audit([block],None)["issues"])
        self.assertGreater(len(block.ports),1)
        self.assertEqual(len({q["block"] for q in block.ports}),len(block.ports))
        self.assertGreater(sum(q["feed_per_min"] for q in block.ports),900)
        self.assertTrue(all(q["feed_per_min"]<=900 for q in block.ports))
        self.assertTrue(all(r["x"]<20 for r in block.rows))

    def test_nameplate_stays_fixed_and_only_connected_drills_feed_the_inlet(self):
        w=board()
        b=self.design()
        bus=w.mem["factory_bus"]
        p=build(w,"bus-"+b.key,b.rows,kind="belt-mine",resource=self.ore)
        for i,row in enumerate(b.rows):
            install(w,p["id"],row["item"],position(row),100+i)
        save_outlets(bus,[b],[dict(source=b.key,item=self.ore)])
        register_fields(w)
        cap=dict(p["capacity"])
        self.assertEqual(cap["nominal_per_min"],sum(q["feed_per_min"] for q in b.ports))
        self.assertEqual(len(list(deposits(w,self.ore))[0])*30,b.ports[0]["feed_per_min"])
        self.assertEqual(len(bus["spares"]),len(b.ports)-1)
        port,owners=next(outlets(w,self.ore))
        self.assertEqual(port,b.ports[1])
        link=build(w,"bus-reserve-iron-ore-1",[dict(item="transport-belt",x=28.5,y=8.5)],
                   kind="belt-mine",reserve_ore=self.ore,exhausted=0,resource=self.ore)
        edges=[dict(source=port["block"],item=self.ore,source_projects=owners)]
        connect_receipt(link,edges)
        save_outlets(bus,[],edges)
        self.assertNotIn(port,bus["spares"])
        self.assertEqual(len(list(deposits(w,self.ore))[0])*30,sum(q["feed_per_min"] for q in b.ports[:2]))
        p["status"]="degraded"
        p["parts"].pop()
        register_fields(w)
        self.assertEqual(p["capacity"],cap)
        self.assertEqual(ledger(w.mem)[0]["nominal_per_min"],cap["nominal_per_min"])
        self.assertNotIn("capacity",link)
