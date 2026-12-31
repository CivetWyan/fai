"""Existing work, reserved areas and wire anchors must survive partial construction."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import geo
import industry as I
import project_web
import projects
import yard


def row(spec,j):
    return dict(name=spec["item"],pos=[spec["x"],spec["y"]],type=geo.etype(spec["item"]),recipe=spec.get("recipe"),
                dir=I.DIR.get(spec.get("direction"),spec.get("direction",0)),unit=j+1)


def fixture(flow="south",side="east"):
    src=dict(kind="line",item="water",planet="fulgora",per_min=300,origin=[16,12],flow=flow,side=side)
    q=projects.plan(src)
    v=dict(origin=[-12,-12],surface="fulgora",grid=["."*55]*55,
           entities=[row(e,i) for i,e in enumerate(q['design']["place"])])
    return dict(kind='reconcile',target=src,observed=v,expected_blueprint=q['blueprint_sha256'])


class Reconcile(unittest.TestCase):
    def test_demo(self):
        p=next(e["request"]for e in project_web.examples()if e['id']=='resume')
        x=project_web.run(p)
        q=x['result']
        self.assertEqual(q['report'],dict(checked=20,retained=1,ghosts=1,missing=18,conflicts=0,boundary=0,outside=0))
        self.assertNotIn("chemical-plant",q["total_materials"])
        self.assertEqual(len(x['view']['entities']),20)
        self.assertEqual(q['placement']['entities'],18)
        self.assertIn("verify_existing",q["requires"])
        self.assertTrue(q["assumptions"]["measured_site"])

    def test_intact(self):
        for f,s in (('north','west'),('west','north'),('south','east'),('east','south')):
            req=fixture(f,s)
            res=projects.plan(req)
            self.assertEqual(res["status"],"satisfied")
            self.assertNotIn("design",res)
            want=req['observed']['entities'].pop(0)
            part=projects.plan(req)
            self.assertTrue(part['validation']['ok'])
            self.assertEqual(len(part['design']['place']),1)
            e=part['design']['place'][0]
            self.assertEqual([e['x'],e['y']],want['pos'])
            self.assertEqual([int(x)for x in want['pos']],part["placement"]["click"])

    def test_wrong_surface_stale_or_truncated(self):
        for err in (dict(surface='nauvis'),dict(entities_total=100)):
            req=fixture()
            req['observed'].update(err)
            self.assertEqual(projects.call(req)['status'],'blocked')
        req=fixture()
        self.assertEqual(projects.call(dict(req,expected_blueprint="stale"))['status'],'blocked')
        q=projects.plan(req)
        req["observed"]["entities"][0]["unit"]+=400
        self.assertEqual(projects.call(dict(req,expect_sha256=q["before_sha256"]))["status"],"blocked")

    def test_cross_links(self):
        req=fixture()
        v=req['observed']
        pole=next(e for e in v['entities']if e["name"]=="small-electric-pole")
        v['entities'].remove(pole)
        q=projects.plan(req)
        self.assertEqual(len(q['link_back']),1)
        self.assertIn("reconnect",q["requires"])
        self.assertEqual(q["link_back"][0]["new"]["position"],pole["pos"])
        bp=yard.decode(q['design']['blueprint'])
        self.assertFalse(bp.get("wires"))
        self.assertEqual(bp['entities'][0]["entity_number"],1)

    def test_subset_wire(self):
        req=fixture()
        req["observed"]["entities"]=[e for e in req["observed"]["entities"]if e["name"]!="small-electric-pole"]
        q=projects.plan(req)
        self.assertEqual(q["link_back"],[])
        bp=yard.decode(q['design']['blueprint'])
        self.assertEqual(len(bp["wires"]),1)
        self.assertEqual(set(bp["wires"][0][::2]),{1,2})

    def test_scoped(self):
        req=fixture()
        v=req['observed']
        base=projects.plan(req)
        v["entities"]=[]
        # Select a region that cuts a 3x3 chemical plant in half.
        q=projects.plan(dict(req,bounds=[12,8,19,19]))
        self.assertTrue(q['report']['boundary'])
        self.assertGreater(q["report"]["outside"],0)
        self.assertNotIn("chemical-plant",q["total_materials"])
        self.assertLess(q["report"]["checked"],base["report"]["checked"])

    def test_conflict(self):
        for fault in (dict(recipe='sulfur'),dict(quality='epic'),dict(deconstruct=True),dict(upgrade_to='cryogenic-plant')):
            req=fixture()
            plant=next(e for e in req["observed"]["entities"]if e["name"]=="chemical-plant")
            plant.update(fault)
            req["observed"]["entities"]=[plant]
            q=projects.plan(req)
            self.assertEqual(q['status'],"blocked")
            self.assertNotIn("design",q)
        req=fixture()
        req['observed']['enemies']=[["obstruction","unit",18,15]]
        q=projects.plan(req)
        self.assertEqual(q['status'],"blocked")
        self.assertGreater(q['report']['conflicts'],0)

    def test_changed_cells_do_not_hide_removal(self):
        req=fixture()
        removed=req['observed']['entities'].pop(0)
        x,y=[int(c)for c in removed['pos']]
        req['hazards']=[dict(tiles=[[x,y]])]
        q=projects.plan(req)
        self.assertEqual(q['status'],"blocked")
        self.assertNotIn("blueprint_sha256",q)


if __name__=="__main__":unittest.main()
