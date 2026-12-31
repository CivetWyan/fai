"""Gas recovery must share the existing belt without connecting oil headers."""
from unittest import TestCase

from faiThink.io.faibuild import FaiBuild
from faiThink.planners import industry_bus
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import Block
from faiThink.planners.expedition import FULGORA_TECH
from faiThink.tests.offline.test_long_run import board
from faiThink.plan.rail_reserve import prepare_track


class Recovery(TestCase):
    def test_all_refinery_rates_recycle_gas_on_site(self):
        fb=FaiBuild()
        for rate in (6,9,12,18):
            line=industry_bus.drawing(fb,sorted(FULGORA_TECH),"rocket-fuel",rate)
            self.assertEqual(sum(r.get("recipe")=="solid-fuel-from-petroleum-gas" for r in line.rows),1)
            self.assertFalse(audit([line],None)["issues"])
            self.assertIsNone(fb._call("fuel_balance","branch",line.rows))
            self.assertTrue(any(q["item"]=="petroleum-gas" for q in line.ports))

    def test_space_for_a_guard_turret_and_an_extra_plant(self):
        fb=FaiBuild()
        line=industry_bus.drawing(fb,sorted(FULGORA_TECH),"rocket-fuel",18)
        # Existing installation without the seven-part extension.
        base=Block("original",line.rows[:-7])
        for turns in range(4):
            original=base.move(turns,-48,95)
            extra=fb._call("fuel_balance","branch",original.rows,offset=5)
            spare=Block("spare",extra["parts"])
            self.assertFalse(original.cells() & spare.cells())
            self.assertEqual(extra["gas_per_min"],20*extra["solid_per_min"])
            self.assertFalse(audit([original,spare],None)["issues"])
            pipes=[r for r in spare.rows if r["item"]=="pipe-to-ground"]
            self.assertEqual(len(pipes),4)
            self.assertEqual({r["fluid"] for r in pipes},{"petroleum-gas"})
            for r in original.rows:
                if r.get("interface")=="output":
                    r["fluid"]="light-oil"
            self.assertIsNone(fb._call("fuel_balance","branch",original.rows,offset=5))

    def test_siding_only_removes_isolated_natural_obstacle(self):
        w=board()
        w.view["rocks"]=[["big-sand-rock",8.75,2.69],["big-rock",1.25,.5]]
        parent=dict(id="trunk",status="running",rails=[dict(x=8,y=-5)])
        w.registry.projects["trunk"]=parent
        w.siding_cells={(8,2)}
        w.siding_key=("reserve-1","trunk",None,False)
        crew=dict(shared=dict(parent="trunk",ore="copper-ore"),pid="bus-reserve-1",
                  route=[[200,100],[5,5],[0,0]])
        self.assertEqual(prepare_track(w,crew).args["target"],[8.75,2.69])
        parent["rails"][0]["y"]=0
        self.assertIsNone(prepare_track(w,crew))
        parent["rails"][0]["y"]=-5
        w.view["enemies"]=[["medium-biter","unit",15,12]]
        self.assertIsNone(prepare_track(w,crew))
        w.view.update(enemies=[],rocks=[["big-rock",1.25,.5]])
        self.assertIsNone(prepare_track(w,crew))
