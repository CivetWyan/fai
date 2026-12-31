"""Regression checks for graph completeness: research aliases, resource yields, and grouping."""
import unittest
from faiWiki.graph.server import NODES, EDGES, NAMES

class GraphCompletenessTests(unittest.TestCase):
    def edges(self, source, target, kind):
        return [e for e in EDGES if e['source']==source and e['target']==target and e['type']==kind]
    def test_technology_prerequisites_resolve_to_research_pages(self):
        # Infobox prerequisites name the technology without the "(research)" page suffix.
        self.assertEqual(NAMES['military 3'],'Military 3 (research)')
        self.assertTrue(self.edges('Military 3 (research)','Chemical science pack (research)','前置科技'))
        # "Speed module" also names an item; the prerequisite must point to the technology.
        self.assertTrue(self.edges('Power armor MK2 (research)','Speed module (research)','前置科技'))
        self.assertFalse(self.edges('Power armor MK2 (research)','Speed module','前置科技'))
    def test_resource_yields_become_output_edges(self):
        self.assertTrue(self.edges('Tree','Wood','产出'))
        self.assertTrue(self.edges('Stingfrond','Spoilage','产出'))
    def test_recipe_outputs_connect_to_products(self):
        # Yumako processing turns Yumako into Yumako mash; the product must be linked, not only the input.
        self.assertTrue(self.edges('Yumako processing','Yumako mash','产出'))
        self.assertTrue(self.edges('Yumako processing','Yumako','需要原料'))
    def test_spoilage_and_one_sided_relations_are_linked(self):
        # Copper bacteria rots into copper ore; fuel, ammunition and equipment are written on one side only.
        self.assertTrue(self.edges('Copper bacteria','Copper ore','变质为'))
        self.assertTrue(self.edges('Wood','Burner inserter','作为燃料') or self.edges('Wood','Boiler','作为燃料'))
        self.assertTrue(self.edges('Shotgun shells','Combat shotgun','作为弹药'))
    def test_ranged_yields_and_fluid_consumption_and_bonuses(self):
        self.assertTrue(self.edges('Rock','Coal','产出'))          # {{Icon|Coal|24-50}} has a range amount
        self.assertTrue(self.edges('Heat exchanger','Water','需要原料'))  # fluid named after {{Quality}}
        self.assertTrue(self.edges('Toolbelt (research)','Player','加成'))  # {{L|Toolbelt (research)}} bonus
    def test_spoilage_to_modules_created_later_is_linked(self):
        # Enemy nodes are created after the one-sided relation pass; their spoil results must still link.
        self.assertTrue(self.edges('Captive biter spawner','Behemoth biter','变质为'))
    def test_spawner_shows_unit_pollution_costs_and_absorption_rule(self):
        spawns=next(f for f in NODES['Biter spawner']['fields'] if f['key']=='spawns-enemies')
        self.assertIn('Small biter, 4',spawns['display_value'])
        self.assertTrue(any(f['key']=='pollution-absorption' for f in NODES['Biter spawner']['fields']))
        self.assertFalse(any(f['key']=='pollution-absorption' for f in NODES['Egg raft']['fields']))
    def test_resource_variants_exist_and_link_to_parent(self):
        for variant,parent in [('Extinct chimney vent','Chimney vent'),('Short chimney','Chimney vent'),('Big lithium ice formation','Lithium ice formation'),('Huge rock','Rock'),('Big volcanic rock','Rock')]:
            self.assertIn(variant,NODES)
            self.assertTrue(any(e['source']==variant and e['target']==parent and e['type']=='变体' for e in EDGES),variant)
        self.assertTrue(any(e['source']=='Huge lithium ice formation' and e['target']=='Ice platform' and e['type']=='产出' for e in EDGES))
    def test_barrel_fill_and_empty_recipes_have_ingredients_and_products(self):
        self.assertTrue(any(e['source']=='Fill fluoroketone (hot) barrel' and e['target']=='Fluoroketone (hot)' and e['type']=='需要原料' for e in EDGES))
        self.assertTrue(any(e['source']=='Empty fluoroketone (hot) barrel' and e['target']=='Fluoroketone (hot)' and e['type']=='产出' for e in EDGES))
        self.assertFalse(any(e['target']=='Time' for e in EDGES))
        self.assertNotIn('Time',NODES)
    def test_article_only_referenced_items_become_nodes(self):
        self.assertIn('Barrel',NODES)
    def test_no_entity_shows_default_technology_type_without_prototype(self):
        self.assertEqual(NODES['Tree']['type'],'resource')
    def test_every_node_has_a_group_and_icon(self):
        self.assertTrue(all(n.get('group') for n in NODES.values()))
        self.assertTrue(all(n.get('icon') for n in NODES.values()))
    def test_tree_and_stone_group_as_resources(self):
        self.assertEqual(NODES['Tree']['group'],'资源')
        self.assertEqual(NODES['Iron ore']['group'],'资源')
    def test_fallback_groups_for_entities_without_category(self):
        self.assertEqual(NODES['Crusher']['group'],'生产设备与工具')
        self.assertEqual(NODES['Space platform hub']['group'],'太空设施')
        self.assertEqual(NODES['Tesla ammo']['group'],'战斗与防御')

if __name__=='__main__':
    unittest.main()
