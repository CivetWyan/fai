"""Check tanks and service access after changing orientation and packing."""
import math
import unittest

import district
import projects
import project_evidence


class OutletTanks(unittest.TestCase):
    def test_water_in_eight_frames(self):
        for flow,sides in (('north',('east','west')),('south',('east','west')),
                           ('east',('north','south')),('west',('north','south'))):
            for side in sides:
                with self.subTest(flow=flow,side=side):
                    q=projects.plan(kind="line",item="water",planet="fulgora",per_min=300,
                                    flow=flow,side=side,origin=[45,-21],outlet_tanks=True)
                    self.assertTrue(q['validation']['ok'])
                    self.assertEqual(q['feed_per_min'],{'ice':15})
                    self.assertNotIn('water',q['native_per_min'])
                    d=q['design']
                    self.assertFalse(district.blocked_ports(d))
                    c,=q["outlet_tanks"]
                    self.assertEqual(c['empty_fill_seconds'],5000)
                    e,=[p for p in d['place']if p.get('duty')=='outlet:water']
                    self.assertEqual([e['x'],e['y']],c['tank'])
                    dx,dy=(x-y for x,y in zip(c["pipe"],c["tank"]))
                    self.assertEqual(sorted([abs(dx),abs(dy)]),[1,2])
                    self.assertEqual(dx*dy,2 if e['direction'] in ('north','south') else -2)
                    self.assertEqual(math.dist(c['feed_from'],c['pipe']),1)
                    self.assertTrue(any(p['item']=='pipe'and [p['x'],p['y']]==c['pipe'] for p in d['place']))

    def test_three_streams(self):
        req=dict(kind="chemistry",planet="vulcanus",item="lubricant",per_min=90,mode="cycle",
                 auto_prime=True,flow='west',outlet_tanks=True)
        q=projects.plan(req)
        self.assertTrue(q['validation']['ok'])
        self.assertEqual(q['total_materials']['storage-tank'],4)
        self.assertEqual([c['item']for c in q['outlet_tanks']],['light-oil','lubricant','petroleum-gas'])
        self.assertIn('byproducts',[p['code'] for p in q['validation']['issues']])
        d=q["design"]
        self.assertFalse(district.blocked_ports(d))
        self.assertTrue(all(c['capacity']==25000 for c in d['outlet_tanks']))
        primer=next(e for e in d["place"]if e.get("duty")=="oil_primer")
        self.assertNotIn(primer['circuit']['read_at'][0],[p['tank']for p in q['outlet_tanks']])
        self.assertNotEqual(q['blueprint_sha256'],projects.plan(dict(req,outlet_tanks=False))['blueprint_sha256'])
        self.assertFalse(projects.plan(dict(req,item="plastic-bar",per_min=30))['validation']['ok'])

    def test_bounds(self):
        req=dict(kind="line",planet="fulgora",item="water",per_min=300,outlet_tanks=True)
        with self.assertRaises(ValueError):projects.plan(dict(req,outlet_tanks=1))
        area=dict(origin=[1,2],rows=["."*60]*50,surface="fulgora")
        q=projects.plan(dict(req,area=area))
        self.assertTrue(q["validation"]["ok"])
        with self.assertRaises(ValueError):projects.plan(dict(req,area=dict(area,auto_ports=True)))
        self.assertFalse(projects.plan(dict(req,area=dict(area,rows=['.'*4]*4)))['validation']['ok'])
        row=dict(scope="oil_restart",case="short",per_min=590,requested=600)
        def check(**rec):
            return project_evidence.assess(dict(kind='chemistry',item='petroleum-gas',
                                                evidence=dict(records=[dict(row,**rec)])))
        self.assertIsNone(check(collection_limited=True))
        self.assertEqual(check()["unit"],"fluid_per_min")

    def test_long_span(self):
        start,end=(.5,.5),(224.5,.5)
        free={(i,j)for i in range(1,224)for j in range(-10,11)}
        for swath in (set(),{(i,j) for i in range(108,116)for j in range(-5,6)}):
            path=district.relay_path(start,end,free-swath)
            self.assertTrue(path)
            self.assertTrue(all(math.dist(a,b)<=7.5 for a,b in zip([start]+path,path+[end])))
            self.assertTrue(all((math.floor(x),math.floor(y))in free-swath for x,y in path))
        self.assertIsNone(district.relay_path(start,end,{p for p in free if abs(p[0]-112)>5}))
