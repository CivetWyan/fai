"""Mass conservation, control wiring and physical grid tests."""
from collections import Counter,deque
import copy
import json
import unittest
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import cold
import cold_balance as C
import cold_pipes
import geo
import industry as I
import plan
import projects
import project_web
import site_grid
import terrain
import yard


def example(name):
    return next(x['request'] for x in project_web.examples() if x['id']==name)


class Thermal(unittest.TestCase):
    def test_conservation(self):
        for item,n in cold.LIMITS.items():
            for advanced in (False,True):
                for load in (.3,12,40):
                    with self.subTest(item=item,advanced=advanced,load=load):
                        v=C.compute(item,n,load,advanced=advanced)
                        self.assertTrue(set(v["native_per_min"])<=set(I.resources.LOCAL["aquilo"]))
                        self.assertFalse(set(v["imports_per_min"])&set(I.resources.LOCAL['aquilo']))
                        flow=Counter(v['feed_per_min'])
                        for s in v['stages']:
                            info=plan.R[s['recipe']]
                            prod=plan.BASE_PROD.get(s["machine"],0)
                            runs=s['crafts_per_min']
                            self.assertLessEqual(runs,s["machines"]*s["machine_crafts_per_min"]+1e-7)
                            for f in info['ingredients']:flow[f['name']]-=runs*f["amount"]
                            for f in info['results']:flow[f['name']]+=runs*plan.gross_out(f,prod)
                        flow[item]-=n
                        flow['solid-fuel']-=v['burn_per_min']
                        flow['ice']-=v["excess_ice_per_min"]
                        self.assertLess(max(map(abs,flow.values())),1e-4,(item,flow))
                        self.assertGreaterEqual(v['burn_mw']+1e-8,load)
                        self.assertLessEqual(v['burn_mw'],40)

    def test_science(self):
        v=C.compute('cryogenic-science-pack',10,1)
        self.assertEqual(v['hot_return_per_min'],30)
        self.assertEqual(v['native_per_min']['fluorine'],30)
        self.assertEqual(v["imports_per_min"],{"holmium-plate":2.12})
        self.assertAlmostEqual(v["native_per_min"]["lithium-brine"],106)
        self.assertEqual(v["native_per_min"]["ammoniacal-solution"],300)
        self.assertAlmostEqual(v["excess_ice_per_min"],0)
        self.assertGreater(v['burn_mw'],v["heat_mw"])
        self.assertEqual(C.compute("quantum-processor",3,5)["hot_return_per_min"],10)

    def test_fluids(self):
        self.assertEqual(list(cold_pipes.ports("fluoroketone","cryogenic-plant",0,0,0)),
                         [("fluorine",(0,5)),("ammonia",(4,5)),("fluoroketone-hot",(0,-1))])

    def test_exports(self):
        for name,n in cold.LIMITS.items():
            with self.subTest(name=name):
                q=projects.plan(dict(kind='cold',item=name,per_min=n))
                self.assertTrue(q["validation"]["ok"],q["validation"])
                d=q['design']
                bp=yard.decode(d['blueprint'])
                self.assertEqual(d['heating']["uncovered"],0)
                self.assertEqual(len(bp['entities']),len(d["place"]))
                self.assertEqual(len(bp['tiles']),q["total_materials"]["concrete"])
                occ=Counter(t for e in d['place']for t in yard.tiles(e))
                self.assertEqual(max(occ.values()),1)
                self.assertEqual(len(occ),len(bp['tiles']))
                self.assertEqual(set(d["logistic_inputs"]),set(q['imports_per_min']))
                self.assertEqual({v['item']for v in d['ports'] if v['kind']=='input'},set(q['native_per_min']))
                self.assertTrue(all(e.get('request_filters') for e in bp['entities'] if e['name']=='requester-chest'))
                self.assertTrue(any(e.get("control_behavior",{}).get('read_temperature') for e in bp['entities']))
                self.assertEqual(q['copies'],1)
                self.assertEqual(q["total_materials"]['heating-tower'],1)
                self.assertIn("bootstrap_heat",q["requires"])

    def test_repeated(self):
        q=projects.plan(dict(kind="cold",item="cryogenic-science-pack",per_min=36))
        self.assertEqual(q["copies"],3)
        self.assertEqual(q["total_materials"]["heating-tower"],3)
        self.assertEqual(q["native_per_min"]['fluorine'],108)
        self.assertIn("replicate",q["requires"])
        self.assertTrue(q["validation"]["ok"])

    def test_blocks(self):
        for extra in (dict(max_mw=.01),dict(supply={"holmium-plate":0}),dict(researched=[]),
                      dict(planet="fulgora"),dict(area=dict(rows=["...."]*4))):
            q=projects.call(dict(kind="cold",item="cryogenic-science-pack",per_min=10,**extra))
            self.assertEqual(q["status"],"blocked")
            self.assertFalse(q.get("design",{}).get("blueprint"))


class Placement(unittest.TestCase):
    def test_grid(self):
        legal={(x,y)for x in range(-15,20)for y in range(-13,23)}
        grid=site_grid.Grid(legal)
        for n in (1,2):
            block={(i,j)for i in range(8)for j in range(12)}
            fast=grid.best(block,block,step=n)
            numpy=grid.np
            grid.np=None
            self.assertEqual(fast,grid.best(block,block,step=n))
            grid.np=numpy
            self.assertTrue(all((a%n)==0 for a in fast[1]))

    def test_receivers(self):
        for n in (100,4200,7000):
            for w in ("gleba","aquilo","fulgora"):
                q=projects.plan(dict(kind="landing",requests={"calcite":n},planet=w,
                                     area=dict(rows=["."*42]*31,origin=[-17,-15])))
                self.assertTrue(q["validation"]["ok"])
                for e in q['design']['place']:
                    if e['item'] in ("cargo-bay","cargo-landing-pad"):
                        self.assertEqual([e['x']%2,e['y']%2],[0,0])
        self.assertEqual(projects.plan(dict(kind="landing",planet="gleba",requests={"calcite":1},
            area=dict(rows=["."*8]*8,origin=[1,1])))["status"],"blocked")

    def test_meter(self):
        req=example("bus")
        q=projects.plan(req)
        self.assertEqual(q["branch_meters"]["iron-plate"]["per_min"],120)
        self.assertIn("verify_downstream",q["requires"])
        self.assertEqual(q["total_materials"]["arithmetic-combinator"],3)
        self.assertEqual(q['changes'][0]["tile"],[1,-1])
        bp=yard.decode(q["design"]["blueprint"])
        self.assertEqual(len([w for w in bp["wires"]if w[1]!=5]),5)
        self.assertEqual(next(e["output_priority"]for e in bp['entities'] if e['name']=='splitter'),"left")
        q=projects.plan(dict(req,metered=False))
        self.assertEqual(q['branch_meters'],{})
        self.assertIn("shared_split",[v["code"]for v in q["validation"]["issues"]])
        line=req['bus']['lanes'][0]
        for flow,side in (('south','east'),('south','west'),('north','east'),('north','west'),
                          ('east','north'),('east','south'),('west','north'),('west','south')):
            lane=copy.deepcopy(line)
            lane["flow"]=flow
            if flow in ('east','west'):lane["y"]=lane.pop("x")
            q=projects.plan(dict(req,area=None,side=side,bus=dict(lanes=[lane])))
            bp=yard.decode(q['design']['blueprint'])
            tap=next(e for e in bp['entities']if e['name']=='splitter')
            self.assertEqual(tap["output_priority"],'left'if (I.DIR[side]-I.DIR[flow])%16==12 else 'right')


if __name__=='__main__':unittest.main()
