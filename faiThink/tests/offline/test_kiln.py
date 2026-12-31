"""Extension regressions for a developed starter bus and a saved failed survey."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

from faiThink.plan import district, extensions
from faiThink.planners.bus_blocks import extraction
from faiThink.planners.bus_layout import ground
from faiThink.skills.base import part
from faiThink.tests.offline.helpers import world


class Kiln(unittest.IsolatedAsyncioTestCase):
    def test_capacity_is_the_real_connected_rate(self):
        fb=Mock()
        q=dict(per_min=90,validation=dict(ok=True),design=dict(
            place=[part("transport-belt",2.5,3.5)],
            ports=[dict(kind="output",belt=[2.5,3.5],flow="south")]))
        fb._call.return_value=q
        with self.assertRaises(ValueError):
            extraction(fb,{},[],"coal",120)
        def staged():
            return extraction(fb,{},[],"coal",120,minimum=67.8)
        self.assertEqual(staged().ports[0]["feed_per_min"],90)
        q["per_min"]=60
        with self.assertRaises(ValueError):
            staged()
        q.update(per_min=90,validation=dict(ok=False))
        with self.assertRaises(ValueError):
            staged()

    async def test_old_cursor_retries_from_observed_chunk_first(self):
        w=world()
        bus=w.mem["factory_bus"]=dict(center=[-16.62,11.04],survey=dict(kiln=35),surface=w.surface)
        with patch("faiThink.planners.survey_worker.propose",new=AsyncMock(return_value=([],[]))) as worker, \
                patch.object(extensions,"register") as register:
            self.assertIsNone(await extensions.survey(w,Mock(),"kiln"))
            worker.assert_awaited_once()
            register.assert_called_once()
            self.assertEqual(bus["survey"]["kiln"],35)

    async def test_inaccessible_chunk_advances_and_missing_map_is_recoverable(self):
        w=world()
        bus=w.mem["factory_bus"]=dict(center=[-16.62,11.04],survey=dict(kiln=35),
                                     survey_origin=dict(kiln=[16,16]),surface=w.surface)
        with patch.object(w,"tile",return_value="#"):
            self.assertIsNone(await extensions.survey(w,Mock(),"kiln"))
            self.assertEqual(bus["survey"]["kiln"],36)
        w.view.pop("resource_grid",None)
        w.view["resources"]=[dict(name="coal",count=1,tiles=[[-3,4,500]])]
        self.assertEqual(ground(w)[2],{(-3,4)})
        w.view["resources"][0]["count"]=2
        with self.assertRaisesRegex(ValueError,"矿物"):
            ground(w)

    def test_drill_checks_extraction_radius_including_outer_tiles(self):
        import sys
        from faiThink.config import CLIENT
        with patch.object(sys,"path",[str(CLIENT),*sys.path]):
            import skills
        name="electric-mining-drill"
        pos=(-35.5,-35.5)
        cells=skills.footprint(name,*pos)
        self.assertNotIn((-38,-36),cells)
        def covers(**frame):
            return skills.drill_has_resource(frame,name,*pos,cells)
        self.assertTrue(covers(resources=[dict(tiles=[[-38,-36,3]])]))
        self.assertTrue(covers(origin=[-38,-36],resource_grid=["R...."]))
        self.assertFalse(covers(origin=[-38,-36],resource_grid=["?????"]))
        self.assertFalse(covers(resources=[dict(tiles=[[-39,-36,50]])]))

    def test_failed_destination_changes_but_stays_in_chunk(self):
        w=world()
        with patch.object(w,"tile",return_value="."):
            first=extensions.survey_target(w,[48,16],"钢材")
            w.mem["failures"][first.key]=dict(tick=w.tick,count=1,failure="unreachable")
            other=extensions.survey_target(w,[48,16],"钢材")
        self.assertNotEqual(first.key,other.key)
        self.assertEqual([int(x//32) for x in other.expect["pos"]],[1,0])

    def test_steel_milestone_needs_production_evidence(self):
        w=world()
        w.mem["finished"]=["M1.7","M2.1","M2.2"]
        w.mem["factory_bus"]=dict(jobs=["bus-steel-plate"],stages=dict(kiln=["bus-steel-plate"]))
        p=w.registry.register("bus-steel-plate",w.surface,w.tick,"belt-smelt",
                              [part("stone-furnace",1,1)],product="steel-plate")
        p.update(status="installed",installed=w.tick)
        district.update(w,Mock())
        self.assertEqual(w.mem["milestone"],"M3.1")
        self.assertNotIn("M3.1",w.mem["finished"])
        row=dict(name="stone-furnace",pos=[1,1],unit=41,status="full_output")
        w.registry.installed(w.surface,row,p["id"],w.tick)
        w.registry.local(w.surface,"stone-furnace")[0].update(products_finished=1,output=[["steel-plate",1]])
        district.update(w,Mock())
        self.assertIn("M3.1",w.mem["finished"])
        self.assertNotIn("M2.3",w.mem["finished"])
        self.assertEqual(w.mem["milestone"],"M3.2")
