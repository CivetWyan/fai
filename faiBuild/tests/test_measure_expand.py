"""Goods received through selected sinks only. Reuse capacity conservatively."""
import copy
import sys
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

import projects
import project_web
import fb
import yard


def preset(key):
    return next(row["request"]for row in project_web.examples()if row["id"]==key)


def views():
    pos=[2.5,-4.5]
    other=[-0.5,7.5]
    samples=[]
    for i,n in enumerate((0,25,64)):
        entries=[
            dict(type="logistic-container",name="passive-provider-chest",unit=50,
                 pos=pos,items=[["iron-plate",n],["iron-plate",i*100,"rare"]]),
            dict(type="container",name="iron-chest",unit=51,pos=other,items=[["iron-plate",4*i]]),
            dict(type="container",name="iron-chest",unit=59,pos=[5.5,-4.5],items=[["iron-plate",1000*i]])]
        samples.append(dict(tick=i*3600,view=dict(surface="nauvis",entities=entries,entities_total=3)))
    return dict(kind="measure",item="iron-plate",samples=samples,sinks=[pos,other],exclusive=True,per_min=30)


class Measure(unittest.TestCase):
    def test_collected(self):
        q=fb.call("project",request=preset("measure"))
        self.assertEqual(q["excluded"],1)
        self.assertEqual(q["windows"],[120,122.5])
        self.assertEqual(q["received"],485)
        self.assertEqual(q["credited_per_min"],120)
        self.assertTrue(q["target_met"])
        self.assertFalse(q["assumptions"]["all_tech"])

    def test_own_points(self):
        q=projects.plan(views())
        self.assertEqual(q["windows"],[29,43])
        self.assertEqual(q["credited_per_min"],29)
        self.assertEqual(q["verified_units"],[50,51])
        self.assertFalse(q["target_met"])
        self.assertIn("unstable",{x["code"]for x in q["validation"]["issues"]})
        rare=projects.plan(dict(views(),quality="rare"))
        self.assertEqual(rare["observed_per_min"],100)
        wrong=views()
        wrong["samples"][1]["view"]["entities"][0]["unit"]=52
        self.assertEqual(projects.call(wrong)["status"],"blocked")

    def test_invalid_samples(self):
        for change in (dict(entities_total=4),dict(surface="fulgora"),dict(entities_truncated=True)):
            job=views()
            job['samples'][-1]['view'].update(change)
            self.assertEqual(projects.call(job)["status"],"blocked")
        for change in (dict(items=[["...",4]]),dict(ghost="iron-chest"),dict(deconstruct=True),
                       dict(force="other"),dict(unit=None),dict(upgrade_to="steel-chest")):
            job=views()
            job['samples'][-1]['view']['entities'][0].update(change)
            self.assertEqual(projects.call(job)["status"],"blocked")

    def test_credit(self):
        samples=[dict(tick=0,stock=0),dict(tick=3600,stock=30,added=10),dict(tick=7200,stock=10,added=10,removed=45)]
        self.assertEqual(fb.call("measure",item="iron-ore",samples=samples,exclusive=True)["credited_per_min"],20)
        self.assertEqual(fb.call("measure",item="iron-ore",samples=samples)["credited_per_min"],0)
        self.assertEqual(fb.call("measure",item="iron-ore",samples=samples[:2],exclusive=True)["credited_per_min"],0)
        samples[-1]["removed"]=19
        self.assertEqual(fb.call("measure",item="iron-ore",samples=samples,exclusive=True)["status"],"blocked")

    def test_unequal_intervals(self):
        q=fb.call('measure',item='water',exclusive=True,samples=[
            dict(tick=t,received=n)for t,n in ((0,0),(60,4),(3600,150),(10800,450))])
        self.assertEqual(q["credited_per_min"],150)
        self.assertEqual(q["minutes"],3)
        self.assertEqual(q["intervals"][0]["per_min"],240)


class Expansion(unittest.TestCase):
    def test_protected(self):
        req=preset('expand')
        original=copy.deepcopy(req)
        q=projects.plan(req)
        self.assertEqual(req,original)
        self.assertEqual((q["existing_per_min"],q["added_per_min"],q["per_min"]),(120,180,300))
        self.assertEqual(q["copies"],3)
        self.assertTrue(q["combined"])
        self.assertEqual(len(q['placements']),3)
        self.assertIn('verify_existing',q['requires'])
        self.assertNotIn('replicate',q['requires'])
        self.assertEqual(len(q['design']['place']),len(yard.decode(q['design']['blueprint'])["entities"]))
        used={pt for e in q['design']['place'] for pt in yard.tiles(e)}
        old={pt for e in req['existing']['place'] for pt in yard.tiles(e)}
        self.assertTrue(used.isdisjoint(old))
        self.assertFalse(any(32<=x<36 for x,y in used))
        self.assertEqual(q["changes"],[])
        req.update(expect_sha256=q['before_sha256'])
        req["existing"]["place"][0]["x"]+=1
        self.assertEqual(projects.call(req)["status"],"blocked")

    def test_satisfied_and_limits(self):
        req=preset("expand")
        q=projects.plan(dict(req,per_min=120))
        self.assertEqual(q['status'],"satisfied")
        self.assertNotIn("blueprint_sha256",q)
        self.assertEqual(q["total_materials"],{})
        for params in (dict(max_mw=.01),dict(history=dict(req["history"],exclusive=False)),dict(area={"rows":[".."]}),
                       dict(history=dict(req["history"],planet="gleba")),dict(history=dict(req["history"],quality="rare"))):
            self.assertEqual(projects.call(dict(req,**params))["status"],"blocked")

    def test_bounded(self):
        req=preset("mass")
        q=projects.plan(dict(req,kind="line"))
        self.assertEqual(q['kind'],"expand")
        self.assertGreater(q['copies'],100)
        self.assertIn('replicate',q['requires'])
        self.assertEqual(q['per_min'],1e6)
        self.assertLess(len(q["design"]["place"]),1500)
        self.assertEqual(q['total_materials'],{k:v*q['copies']for k,v in q['per_block_materials'].items()})
        self.assertAlmostEqual(q['per_min'],q['per_block_per_min']*q['copies'],places=3)
        self.assertFalse(q["combined"])
        self.assertNotIn("blueprint",projects.plan(dict(req,output="summary"))['design'])

    def test_surface(self):
        q=fb.call("expand",item="cryogenic-science-pack",per_min=20,planet="aquilo")
        self.assertEqual(q['copies'],2)
        self.assertIn('bootstrap_heat',q["requires"])
        self.assertEqual(q["design"]["heating"]["uncovered"],0)
        self.assertEqual(q["total_materials"]["solid-fuel"],2*q['startup_per_block']['solid_fuel'])
        q=fb.call('expand',planet='fulgora',item='water',per_min=600,block_per_min=300)
        self.assertAlmostEqual(q['sorted_per_min']['ice'],30,places=3)
        self.assertEqual(q["supply_jobs"][0]['demand'],q['sorted_per_min'])
        self.assertNotIn('water',q["native_per_min"])
        self.assertEqual(fb.call('expand',planet='nauvis',item='water',per_min=60)['status'],"blocked")


if __name__=='__main__':unittest.main()
