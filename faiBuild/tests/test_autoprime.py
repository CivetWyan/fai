"""Charge and steady-state consumption must never be combined."""
import unittest
from unittest.mock import patch

import district
import plan
import project_evidence
import projects


def cycle(**kwargs):
    req=dict(kind='chemistry',planet='vulcanus',item='plastic-bar',per_min=60,mode='cycle')
    return projects.plan(dict(req,**kwargs))


class AutoPrimer(unittest.TestCase):
    def test_common_supply(self):
        p=cycle(auto_prime=True)
        d=p['design']
        self.assertTrue(p['validation']['ok'])
        self.assertIn('starter',p['requires'])
        self.assertFalse(district.blocked_ports(d))
        self.assertEqual(p['startup_shortfall'],0)
        self.assertEqual(p['startup']['ingredients'],{'coal':80,'sulfuric-acid':200,'calcite':16})
        self.assertEqual(p['feed_per_min'],cycle()['feed_per_min'])
        self.assertEqual([v['kind'] for v in d['ports']].count('prime'),0)
        self.assertEqual({x['item'] for x in p['port_feeds']}, {'coal','sulfuric-acid','calcite'})
        self.assertEqual(d['plan']['startup_fluids'],{})
        self.assertAlmostEqual(plan.line_surplus(d["plan"]["stages"],'heavy-oil'),0)
        self.assertEqual(d['materials']['oil-refinery'],2)
        self.assertEqual(p['total_materials']['oil-refinery'],2)
        self.assertEqual(p['options'][1]['seed'],{})
        self.assertIn('simple-coal-liquefaction',p['options'][1]['recipes'])

    def test_tank_in_rotated_plan(self):
        p=cycle(auto_prime=True,flow="west",origin=[-48,39])
        units=p['design']['place']
        tank=next(e for e in units if e['item']=='storage-tank')
        for recipe,cmp,value in (('simple-coal-liquefaction','<',120),('heavy-oil-cracking','>',200)):
            c=next(e['circuit']for e in units if e.get('recipe')==recipe)
            self.assertEqual(c['wire'],'green')
            self.assertEqual(c['read_at'][-1],[tank['x'],tank['y']])
            self.assertEqual(c['enable_if'],['heavy-oil',cmp,value])

    def test_constraints(self):
        with self.assertRaises(ValueError):cycle(auto_prime=True,seed_stock=200)
        with self.assertRaises(ValueError):cycle(auto_prime=True,mode='simple')
        with self.assertRaises(ValueError):cycle(auto_prime=1)
        self.assertFalse(cycle(auto_prime=True,area={'origin':[0,0],'rows':['.'*12]*12})['validation']['ok'])
        q=cycle(auto_prime=True,item="rocket-fuel",per_min=18)
        self.assertIn('petroleum-gas',q['surplus_per_min'])
        self.assertIn('byproducts',[z['code']for z in q['validation']['issues']])
        self.assertEqual(cycle(auto_prime=True,item='rocket-fuel',per_min=18,
                             sinks=q['surplus_per_min'])['surplus_per_min'],q['surplus_per_min'])

    def test_condensation_stops_independently(self):
        p=cycle(item="rocket-fuel",per_min=18,auto_prime=True,outlet_tanks=True,water_limit=180,flow="east")
        self.assertTrue(p["validation"]["ok"])
        self.assertEqual(p["startup"]["water_limit"],180)
        roles={e["recipe"]:e["circuit"]for e in p["design"]["place"]if e.get("recipe") and e.get("circuit")}
        full=roles["steam-condensation"]
        self.assertEqual(full["enable_if"],["water","<",180])
        self.assertEqual(full["read_kind"],["storage-tank"])
        self.assertEqual(full["wire"],"red")
        self.assertNotEqual(full["read_at"][-1],roles["simple-coal-liquefaction"]["read_at"][-1])
        self.assertEqual(roles["simple-coal-liquefaction"]["wire"],"green")
        self.assertEqual(p["feed_per_min"],cycle(auto_prime=True,item="rocket-fuel",per_min=18)["feed_per_min"])
        with self.assertRaises(ValueError):cycle(water_limit=180)
        with self.assertRaises(ValueError):cycle(auto_prime=True,water_limit=25000)

    def test_meter_evidence(self):
        q=cycle(auto_prime=True)
        r=dict(kind=q['kind'],world='vulcanus',case='sample',sha256=q['blueprint_sha256'],
               scope='port_metered',auto_prime=True,starter=dict(q['startup']['ingredients']),
               metered_per_min=q['feed_per_min'],requested=q['per_min'],item=q['item'],
               branches=[dict(item=x['item'],consumer=x['consumer'],per_min=x['feed_per_min'])for x in q['port_feeds']])
        with patch.object(project_evidence,'library',lambda:{'records':[r],'version':'fixture'}):
            self.assertTrue(project_evidence.lookup(q))
            r['starter']['coal']-=1
            self.assertIsNone(project_evidence.lookup(q))
            r['starter']['coal']+=1
            r['branches'][0]['per_min']+=1
            self.assertIsNone(project_evidence.lookup(q))
