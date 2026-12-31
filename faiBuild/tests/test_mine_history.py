"""Sustained mine sizing, lane routing and the next expansion after handover."""
import unittest
from unittest.mock import patch

import project_web
import projects
import reinforce
import resource_site
import terrain
import yard


class MineHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases={s["id"]:s["request"]for s in project_web.examples()}
        cls.later=projects.plan(cls.cases["again-steam"])
        cls.stable=projects.plan(cls.cases["again-circuit"])

    def test_only_replenish_shortage(self):
        q=self.later
        self.assertEqual(q["retained"]["count"],268)
        self.assertEqual(len(q["installed"]),1)
        self.assertEqual(q["installed"][0]["count"],30)
        self.assertGreater(q["previous_load_mw"],0)
        needed={b["item"]for b in q["branches"]if b.get("merge")}
        self.assertEqual(needed,{"iron-ore"})
        design=q["design"]
        self.assertFalse(design["clear"])
        self.assertEqual(q["total_materials"],{"small-electric-pole":1,"transport-belt":14,"electric-mining-drill":2})
        self.assertLess(q["combined_load"]["required_mw"],q["combined_load"]["net_mw"])
        source=projects.plan(self.cases["again-steam"]["target"])
        self.assertAlmostEqual(q["combined_load"]["load_mw"],source["electricity"]["load_mw"]+
                               q["previous_load_mw"]+q["electricity"]["peak_mw"],5)
        before=self.cases["again-steam"]["observed"]
        self.assertEqual(resource_site.recheck(design,before),{})
        area=resource_site.site(before)
        occupied={p for e in design["place"]for p in yard.tiles(e)}
        self.assertTrue(occupied<=terrain.parse(area))
        at_edge=[(x,y)for x,y,n in design["source_sites"][0]["deposits"]if terrain.zone(area,(x,y))=="#"]
        self.assertTrue(at_edge)
        self.assertTrue(occupied.isdisjoint(at_edge))

    def test_existing_branch_suffices(self):
        q=self.stable
        self.assertEqual(q["retained"]["count"],212)
        self.assertTrue(q["satisfied"])
        self.assertTrue(all(b["covered_min"]>=60 for b in q["branches"]))
        self.assertNotIn("design",q)
        self.assertFalse(q["total_materials"])

    def test_unregistered_merge_and_wrong_records(self):
        r=self.cases["again-circuit"]
        base=projects.plan(r["target"])
        with patch.object(projects,"plan",return_value=base):
            args={k:v for k,v in r.items()if k not in ("kind","installed")}
            with self.assertRaisesRegex(ValueError,"未登记"):
                reinforce.design(**args)
            old,=r["installed"]
            with self.assertRaisesRegex(ValueError,"时间顺序"):
                reinforce.design(**args,installed=[dict(old,completed_tick=1)])
            with self.assertRaisesRegex(ValueError,"蓝图"):
                reinforce.design(**args,installed=[dict(old,blueprint_sha256="0"*64)])
            with self.assertRaisesRegex(ValueError,"设备编号"):
                reinforce.design(**args,installed=[dict(old,installed_fp="0"*64)])


class Offset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.req={s["id"]:s["request"]for s in project_web.examples()}
        cls.dual=projects.plan(cls.req["long-water-600-480"])
        cls.single=projects.plan(cls.req["long-water-300-480"])

    def test_second_lane_conservation(self):
        q=self.dual
        self.assertTrue(q["validation"]["ok"])
        s=q["connections"][0]["field"]
        self.assertTrue(s["offset_pair"])
        self.assertEqual(s["drain"],.5)
        self.assertEqual(s["lane_per_min"],[360,360])
        self.assertLessEqual(max(s["lane_per_min"]),s["lane_capacity"])
        self.assertEqual(s["stock"],sum(d["exclusive"] for d in s["drills"]))
        self.assertTrue(all(not d["competing"]for d in s["drills"]))
        self.assertEqual(q["total_materials"]["big-mining-drill"],2)
        self.assertGreater(q["electricity"]["peak_mw"],self.single["electricity"]["peak_mw"])
        self.assertAlmostEqual(q["electricity"]["field_mw"],2*self.single["electricity"]["field_mw"])
        cells=[xy for e in q["design"]["place"] for xy in yard.tiles(e)]
        self.assertEqual(len(set(cells)),len(cells))
        self.assertNotIn("offset_pair",self.single["connections"][0]["field"])

    def test_average_is_explicit(self):
        for q in (self.single,self.dual):
            s=q["connections"][0]["field"]
            self.assertTrue(s["horizon_ok"]and s["expected_only"])
            self.assertFalse(s["conservative_ok"])
            self.assertLess(s["full_speed_min"],480)
            self.assertGreaterEqual(s["expected_min"],480)
            self.assertIn("estimated_reserve",{i["code"]for i in q["validation"]["issues"]})
        r=self.req["long-water-600-480"]
        with self.assertRaisesRegex(ValueError,"reserve_policy"):
            projects.plan(dict(r,reserve_policy="optimistic"))
        with self.assertRaisesRegex(ValueError,"储量|保障|无法"):
            projects.plan({k:v for k,v in r.items()if k!="reserve_policy"})


if __name__=="__main__":unittest.main()
