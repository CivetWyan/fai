import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from faiThink.bus_preview import preview_world, export
from faiThink.config import ROOT
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_blocks import GREEN, RED, COPPER, IRON, laboratory
from faiThink.planners.bus_layout import EXTEND, LINKS, ground, plan, space


class Bus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w,cls.forecast=preview_world(ROOT/"tests/fixtures/red.json.gz")
        cls.blocks,cls.edges=plan(cls.w)
        cls.main={b.key:b for b in cls.blocks}
        cls.report=audit(cls.blocks)

    def test_materials_come_from_drills_and_reach_both_sides_of_labs(self):
        self.assertEqual(self.report["issues"],[])
        self.assertEqual(self.report["labs"],16)
        self.assertEqual({(e["source"],e["target"],e["item"]) for e in self.edges},set(LINKS))
        self.assertEqual(len(self.edges),8)
        self.assertEqual({l["item"] for l in self.main["smelting"].lanes},{"iron-ore","copper-ore","coal"})
        self.assertEqual({l["item"] for l in self.main["production"].lanes},{IRON,COPPER})
        for item in (RED,GREEN):
            self.assertEqual({t["item"] for t in self.main["production"].taps if t["to"]==item},{IRON,COPPER})
        for b in self.blocks:
            self.assertFalse(any("chest" in r["item"] for r in b.rows))
        land,_,_=ground(self.w)
        used=set()
        for b in self.blocks:
            cells=b.cells(False)
            self.assertTrue(cells<=land)
            self.assertFalse(used & cells)
            used |= cells
        p=self.main["production"]
        extension=space(p,EXTEND)-space(p)
        self.assertTrue(extension<=land)
        self.assertTrue(extension.isdisjoint(used))
        self.assertGreaterEqual(len(extension),EXTEND*2)

    def test_removing_one_infeed_invalidates_entire_chain(self):
        broken=copy.deepcopy(self.blocks)
        link=next(b for b in broken if b.key=="link-smelting-iron-plate")
        link.rows.pop(0)
        result=audit(broken)
        self.assertEqual(result["labs"],0)
        self.assertTrue(result["issues"])

    def test_split_tunnels_must_have_matching_exit(self):
        broken=copy.deepcopy(self.blocks)
        e=next(r for b in broken for r in b.rows if r.get("type")=="output" and r["item"]=="underground-belt")
        e["type"]="input"
        self.assertTrue(any("地下带" in s for s in audit(broken)["issues"]))

    def test_rotations_keep_topology(self):
        for turns in (1,2,3):
            moved=[b.move(turns,-10,7) for b in self.blocks]
            self.assertEqual(audit(moved)["issues"],[])
            self.assertEqual(len(laboratory().move(turns,1,2).cells()),len(laboratory().cells()))

    def test_plan_is_read_only_and_tech_forecast_is_explicit(self):
        w,unknown=preview_world(ROOT/"tests/fixtures/red.json.gz",False)
        self.assertEqual(unknown,[])
        self.assertNotIn("logistics",w.done)
        self.assertIn("logistics",self.forecast)
        self.assertEqual(self.w.registry.projects,{})
        with TemporaryDirectory() as folder:
            out=Path(folder)/"bus.html"
            data=export(self.w,self.blocks,self.edges,out,self.forecast)
            self.assertTrue(data["forecast"])
            self.assertNotIn("<!--BUS_DATA-->",out.read_text(encoding="utf-8"))
            self.assertNotIn("fetch(",out.read_text(encoding="utf-8"))
