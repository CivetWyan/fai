"""Regression checks against the pinned local Wiki snapshot."""
import unittest
from faiWiki.graph.server import response_for, NODES, EDGES

class GraphReferencesTests(unittest.TestCase):
    def field(self, title, key):
        return next(f for f in NODES[title]['fields'] if f['key']==key)
    def value(self, title, key):
        f=self.field(title,key)
        return set(f.get('display_value',f['value']).split(' + '))
    def test_drills_follow_source_version(self):
        self.assertEqual(self.value('Iron ore','producers'),{'Player','Burner mining drill','Electric mining drill'})
        self.assertEqual(self.value('Iron ore','space-age-producers'),{'Player','Burner mining drill','Electric mining drill','Big mining drill'})
        self.assertEqual(self.value('Uranium ore','producers'),{'Electric mining drill'})
        self.assertEqual(self.value('Uranium ore','space-age-producers'),{'Electric mining drill','Big mining drill'})
    def test_assembler_fluid_limit_and_furnaces(self):
        self.assertEqual(self.value('Electronic circuit','producers'),{'Player','Assembling machine 1','Assembling machine 2','Assembling machine 3'})
        self.assertEqual(self.value('Processing unit','producers'),{'Assembling machine 2','Assembling machine 3'})
        self.assertEqual(self.value('Iron plate','producers'),{'Stone furnace','Steel furnace','Electric furnace'})
        self.assertNotIn('Foundry',self.value('Lithium plate','producers'))
    def test_raw_and_evidence_preserved(self):
        f=self.field('Iron ore','producers')
        self.assertEqual(f['value'],'Manual + Mining drill')
        self.assertTrue(all('oldid=' in e['source'] for e in f['reference_expansions']))
        for n in NODES.values():
            for field in n['fields']:
                if 'display_value' in field:
                    self.assertFalse({'Mining drill','Furnace','Assembling machine'} & set(field['display_value'].split(' + ')))
    def test_recipe_variant_icons(self):
        for variant,product in [('Advanced thruster oxidizer','Thruster oxidizer'),('Advanced thruster fuel','Thruster fuel'),('Casting pipe','Pipe'),('Casting iron','Iron plate')]:
            self.assertNotEqual(NODES[variant]['icon'],NODES[product]['icon'])
            self.assertIn('recipe_table',NODES[variant])
            self.assertTrue(any(f['key']=='recipe' for f in NODES[variant]['fields']))
        self.assertTrue(any(e['source']=='Iron ore' and e['target']=='Advanced thruster oxidizer' for e in EDGES))
        for n in NODES.values():
            self.assertTrue(n['icon'])
            self.assertEqual(response_for(n['icon'])[::2], (200, 'image/svg+xml'))

    def test_graph_edges_match_display(self):
        targets={e['target'] for e in EDGES if e['source']=='Iron ore' and e['type']=='生产设备' and e['variant']=='base-or-unspecified'}
        self.assertEqual(targets,self.value('Iron ore','producers'))
        self.assertFalse(any(e['source']=='Uranium ore' and e['target']=='Burner mining drill' and e['type']=='生产设备' for e in EDGES))

if __name__=='__main__':unittest.main()
