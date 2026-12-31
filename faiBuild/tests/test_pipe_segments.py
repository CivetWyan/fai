"""Physical inter-block pipe runs and Fulgora closed production chains."""
import unittest
from collections import Counter

import district
import district_links
import layout
import pipe_segments
import projects
import tech
import yard


def line(cell,kind="pipe",d="north"):
    return dict(item=kind,x=cell[0]+.5,y=cell[1]+.5,direction=d)


class Segments(unittest.TestCase):
    def test_belt_beside_water_elbow(self):
        # As on the refined-concrete line, the steel feed occupies
        # the tile beyond the water branch, never the branch itself.
        ports=[dict(block="steel",kind="output",item="steel-plate",
                    belt=[2.5,-2.5],feed_from=[2.5,-1.5]),
               dict(block="mix",kind="input",item="steel-plate",
                    belt=[2.5,1.5],feed_from=[2.5,.5],feed_per_min=2),
               dict(block="mix",kind="input",fluid=True,item="water",
                    pipe=[.5,.5],feed_from=[1.5,.5])]
        rows=[line((2,y),"transport-belt","south")for y in (-3,1)]+[line((0,0))]
        mask={(x,y)for x in range(4)for y in range(-3,3)}
        def route():
            issues=[]
            links,left,parts=district_links.connect(rows,ports,mask,district._connected(mask),
                [("steel","mix","steel-plate")],issues,[],{})
            return issues,parts
        issues,parts=route()
        self.assertFalse(issues)
        self.assertIn((2.5,.5),[(e["x"],e["y"])for e in parts])
        self.assertNotIn((1.5,.5),[(e["x"],e["y"])for e in parts])
        ports[-1].update(pipe=[1.5,.5],feed_from=[2.5,.5])
        rows[-1]=line((1,0))
        self.assertTrue(route()[0])

    def test_reciprocal_buried_pair(self):
        b=layout.Build()
        a=b.add("pipe",0,0)
        b.add("pipe-to-ground",1,0,12)
        b.add("pipe-to-ground",11,0,4)
        b.add("pipe",12,0)
        t=b.add("storage-tank",13,0)
        b.add("pipe",16,2)
        b.add("pipe-to-ground",6,1,8)
        b.add("pipe-to-ground",6,-1,0)
        self.assertEqual(pipe_segments.component(b,a),set(range(6)))
        self.assertEqual(pipe_segments.component(b,t),set(range(6)))
        self.assertEqual(pipe_segments.component(b,6),{6,7})
        b.add("pipe-to-ground",3,0,4)
        self.assertEqual(pipe_segments.component(b,a),{0,1,8})
        self.assertEqual(pipe_segments.component(b,t),{2,3,4,5})

    def test_crossing_and_clearance(self):
        ground={(x,y)for x in range(13)for y in (-1,0,1)}
        rows=[line((0,0)),line((12,0))]+[line((6,y))for y in (-1,0,1)]
        def connect(free,known=None):
            r=district_links.SiteRouter(rows,free,known)
            info,err=pipe_segments.route(r,((0,0),(1,0)),((12,0),(11,0)),set(),set(),tech.Tech(known))
            return r,info,err
        obj,info,err=connect(ground)
        self.assertIsNone(err)
        self.assertEqual(info['underground_pairs'],1)
        self.assertEqual(pipe_segments.component(obj.b,2),{2,3,4})
        self.assertIn(1,pipe_segments.component(obj.b,0))
        self.assertIsNone(connect({p for p in ground if p[0]!=6})[1])
        self.assertIsNone(connect(ground,[])[1])

    def test_extent(self):
        rows=[line((0,0)),line((320,0))]
        grid={(x,0)for x in range(321)}
        r=district_links.SiteRouter(rows,grid,None)
        info,err=pipe_segments.route(r,((0,0),(1,0)),((320,0),(319,0)),set(),set(),tech.Tech(None))
        self.assertIsNone(info)
        self.assertIn("320",err)
        self.assertEqual(len(r.b.ents),2)

    def test_flow_capacity(self):
        req=dict(kind="district",planet="fulgora",area=dict(origin=[0,0],rows=["."*72]*64),
            jobs=[dict(id="water",kind="line",item="water",per_min=300,outlet_tanks=True),
                  dict(id="crack",kind="line",item="light-oil",per_min=600,base="water",outlet_tanks=True)],
            links=[["water","crack","water"]])
        q=projects.plan(req)
        self.assertFalse(q["validation"]["ok"])
        self.assertTrue(any(c["code"]=="flow_rate"for c in q["validation"]["issues"]))
        req["jobs"][0]["per_min"]=600
        q=projects.plan(req)
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["connections"][0]["supply_per_min"],600)
        self.assertFalse(any(c["item"]=="water"for c in q["design"]["ports"]))
        with self.assertRaises(ValueError):projects.plan(dict(req,prepared={}))


class Reclaim(unittest.TestCase):
    def test_routing(self):
        q=projects.plan(kind='reclaim',item='light-oil',per_min=600)
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["feed_per_min"],{"scrap":720,"heavy-oil":800})
        self.assertEqual(q["water_per_min"],600)
        self.assertEqual(q["grids"],1)
        self.assertFalse(district.blocked_ports(q["design"]))
        self.assertEqual({p["item"]for p in q["connections"]},{"ice","water"})
        ice=next(i for i in q["streams"]if i["item"]=="ice")
        self.assertEqual(ice["use_per_min"],30)
        self.assertEqual(ice["surplus_per_min"],6)
        self.assertIn("site",q["requires"])
        self.assertEqual(sum(i["kind"]=="surplus"and i["item"]=="ice"for i in q["design"]["ports"]),1)
        d=q['design']
        cells=[t for e in d['place']for t in yard.tiles(e)]
        self.assertEqual(len(cells),len(set(cells)))
        self.assertEqual(Counter(e["item"]for e in d['place']),q["total_materials"])
        self.assertEqual(Counter(e["name"]for e in yard.decode(d["blueprint"])["entities"]),q["total_materials"])

    def test_iron_and_branches(self):
        q=projects.plan(kind='reclaim',item="holmium-plate",per_min=36)
        self.assertTrue(q['validation']['ok'])
        self.assertEqual(q["copies"],2)
        self.assertEqual(set(q["feed_per_min"]),{"scrap"})
        self.assertEqual(len(q["port_feeds"]),2)
        self.assertEqual(sum(x["feed_share"]for x in q["port_feeds"]),1)
        self.assertEqual(len([c for c in q["connections"]if c.get("fluid")]),2)
        self.assertTrue(all(a["source"][-1]==a["target"][-1] for a in q["connections"]))

    def test_constraints(self):
        for args in (dict(planet="nauvis"),dict(supply={"water":600}),dict(researched=[]),
                     dict(supply={"scrap":400}),dict(area={"origin":[0,0],"rows":["."*11]*8})):
            q=projects.call(dict(kind="reclaim",item="light-oil",per_min=600,**args))
            self.assertEqual(q["status"],"blocked")
            self.assertFalse((q.get("design")or{}).get("blueprint"))
        q=projects.plan(kind='reclaim',item='light-oil',per_min=6400)
        self.assertEqual(q["status"],"blocked")
        self.assertGreater(q["minimum_groups"],4)
