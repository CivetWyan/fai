import unittest
from faiWiki.graph.server import response_for, NODES,EDGES,query
from faiWiki.graph.locations import LOCATIONS
class LocationTests(unittest.TestCase):
 def edge(self,a,b,k):return [e for e in EDGES if (e['source'],e['target'],e['type'])==(a,b,k)]
 def test_locations_search_and_media(self):
  for name in LOCATIONS:
   n=NODES[name];self.assertEqual(query(n['label'])['seed'],name)
   self.assertEqual(response_for(n['icon'])[::2], (200, 'image/svg+xml'))
 def test_routes(self):
  self.assertEqual(self.edge('Nauvis','Vulcanus','航线连接')[0]['amount'],'15,000 km')
  self.assertFalse(self.edge('Nauvis','Aquilo','航线连接'))
  self.assertTrue(self.edge('Solar system edge','Shattered planet','航线连接'))
 def test_constraints_and_natural_sources(self):
  self.assertTrue(self.edge('Biolab','Nauvis','可建造于'))
  self.assertFalse(self.edge('Biolab','Gleba','可建造于'))
  self.assertTrue(self.edge('Foundry','Vulcanus','限定制造于'))
  self.assertTrue(self.edge('Quantum processor','Aquilo','限定制造于'))
  self.assertTrue(self.edge('Quantum processor','Space platform','限定制造于'))
  self.assertTrue(self.edge('Nauvis','Uranium ore','天然资源'))
  self.assertFalse(self.edge('Aquilo','Iron ore','天然资源'))
  self.assertFalse(self.edge('Fulgora','Holmium ore','天然资源'))
 def test_surface_not_orbit(self):
  values={f['key']:f['value'] for f in NODES['Nauvis']['fields']}
  self.assertEqual(values['surface-solar-power'],'100%')
if __name__=='__main__':unittest.main()
