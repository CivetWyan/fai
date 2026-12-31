"""Observed decline, exact old connections and non-destructive additions."""
import copy
import gzip
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import diagnose
import foreman
import mine_watch
import outpost
import project_web
import projects
import reinforce
import resource_site as S
import tech
import terrain
import yard


def load(name):
    return json.loads(gzip.decompress((Path(projects.__file__).with_name("data")/(name+".json.gz")).read_bytes()))


class Reinforce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history=load("field_change")
        cls.cases={e["id"]:e["request"]for e in project_web.examples()}
        cls.original=cls.cases["reserve-water"]
        cls.single=projects.plan(cls.original)
        cls.dual=load("parallel_mines")
        cls.combined={k:projects.plan(cls.cases["dual-"+k])for k in cls.dual}

    def test_depleted(self):
        q=self.single
        self.assertEqual(q["previous"]["status"],"depleted")
        self.assertEqual(q["previous"]["stock"],0)
        self.assertEqual(q["retained"]["count"],112)
        self.assertEqual(q["extraction"]["stock"],8881)
        self.assertGreater(q["extraction"]["full_speed_min"],120)
        self.assertEqual(q["merge"]["power"]["extra_peak_mw"],.09)
        self.assertEqual(q["placement"]["mode"],"normal")
        self.assertEqual(len(yard.decode(q["design"]["blueprint"])["entities"]),13)
        a=S.site(self.history["before"])
        d=q["design"]
        self.assertTrue(outpost.footprint(d["place"])<=terrain.parse(a))
        self.assertTrue(any(terrain.zone(a,(x,y))=="R"for x,y,n in d["source_site"]["deposits"]))
        self.assertFalse(S.recheck(d,self.history["before"]))
        self.assertFalse(d["clear"])
        self.assertEqual(q["total_materials"]["transport-belt"],9)
        preview=project_web.visual(self.original,q)
        self.assertEqual(sum(e[-1]=="tap"for e in preview["entities"]),1)

    def test_verify_both_sides(self):
        d=self.single["design"]
        for key,expected in (("before","reserved"),("after","connected")):
            observation=self.history[key]
            site=foreman.inspect_site(d,observation)
            self.assertEqual(site["interface_counts"],{expected:1})
            self.assertFalse(site["mismatches"]or site["conflicts"])
            self.assertEqual(site["built"],13 if key=="after"else 0)
            self.assertEqual(reinforce.verify(self.single,observation),key=="after")
        v=copy.deepcopy(self.history["after"])
        pole=next(e for e in v["entities"]if e["pos"]==self.single["merge"]["power"]["new"])
        pole["electric_net"]=-1
        self.assertFalse(reinforce.verify(self.single,v))

    def test_replaced_or_turned_belt(self):
        v=copy.deepcopy(self.history["before"])
        e=next(e for e in v["entities"]if e.get("unit")==self.single["merge"]["unit"])
        for values in (dict(dir=4),dict(unit=5),dict(ghost="transport-belt"),dict(upgrade_to="fast-transport-belt")):
            with patch.dict(e,values):
                with self.assertRaises(ValueError):reinforce.verify(self.single,v)
                self.assertGreater(foreman.inspect_site(self.single["design"],v)["conflicts"],0)
        with patch.dict(e,dict(belt_in=[])):
            self.assertGreater(foreman.inspect_site(self.single["design"],v)["conflicts"],0)

    def test_joined(self):
        for k,q in self.combined.items():
            with self.subTest(k=k):
                inputs={"coal","iron-ore"}if k=="steam" else {"iron-ore","copper-ore"}
                d=q["design"]
                self.assertEqual(len(d["ports"]),2)
                self.assertEqual({m["item"] for m in q["branches"]},inputs)
                self.assertEqual(q["retained"]["count"],238 if k=="steam"else 185)
                self.assertEqual(len(d["place"]),30 if k=="steam"else 27)
                self.assertEqual(len(yard.decode(d["blueprint"])["entities"]),len(d["place"]))
                self.assertEqual(len(outpost.footprint(d["place"])),sum(len(yard.tiles(e))for e in d["place"]))
                if k=="steam":
                    self.assertLess(q["combined_load"]["required_mw"],q["combined_load"]["net_mw"])
                v=self.dual[k]["connected"]
                self.assertTrue(reinforce.verify(q,v))
                check=foreman.inspect_site(d,v)
                self.assertEqual(check["interface_counts"],{"connected":2})
                self.assertEqual(check["built"],len(d["place"]))
                self.assertFalse(check["conflicts"]or check["rescan"]or check["mismatches"])
                minerals,missing=mine_watch.inspect(q,v)
                self.assertFalse(missing)
                self.assertEqual({r["item"]for r in minerals},inputs)
                self.assertTrue(all(r["status"]=="ok"for r in minerals))
                self.assertFalse(diagnose.analyze(q,[v])["findings"])

    def test_no_work_and_preflight(self):
        source=self.cases["reserve-steam"]
        base=projects.plan(source["target"])
        with patch.object(projects,"plan",return_value=base):
            options={k:v for k,v in source.items()if k!="kind"}
            q=reinforce.design(**dict(options,item="coal"))
            self.assertTrue(q["satisfied"])
            self.assertNotIn("design",q)
            for delta in (dict(expected_blueprint="bad"),dict(shift=[0,2]),dict(productivity_pct=59),
                          dict(item="water"),dict(item="copper-ore"),dict(planet="fulgora")):
                with self.assertRaises(ValueError):reinforce.design(**dict(options,**delta))
            with patch.dict(base["electricity"],net_mw=.75):
                with self.assertRaisesRegex(ValueError,"电站"):reinforce.design(**options)

    def test_one_click_recommendation(self):
        request=self.cases["watch-circuit"]
        q=projects.plan(request)
        self.assertEqual(q["stage"],"resources")
        follow=q["reinforcement_request"]
        self.assertEqual(follow["target"],request["target"])
        self.assertEqual(follow["expected_blueprint"],q["original_sha256"])
        self.assertNotIn("observed",follow)
        self.assertEqual(follow["kind"],"reinforce")
        self.assertEqual(follow["horizon_min"],60)
        self.assertFalse(q["execution"]["writes_to_game"])

    def test_foreman(self):
        q=self.single
        req={k:v for k,v in self.original.items()if k!="observed"}
        def state(v):
            return dict(view=v,self=dict(surface="fulgora"),inv={},
                        research=dict(researched=sorted(tech.T),mining_productivity_pct=20))
        with patch.object(projects,"plan",return_value=q):
            check=foreman.advance(req,state(self.history["before"]),observe_only=True)
            self.assertEqual(check["stage"],"review")
            self.assertFalse(check["command"])
            end=foreman.advance(req,state(self.history["after"]),check["checkpoint"],observe_only=True)
            self.assertEqual(end["stage"],"measure")
            recorded=end["installation_receipt"]
            self.assertEqual(recorded["blueprint_sha256"],q["blueprint_sha256"])
            self.assertEqual(recorded["completed_tick"],self.history["after"]["t"])
