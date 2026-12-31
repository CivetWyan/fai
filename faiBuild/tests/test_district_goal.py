"""Complete local terminal plans must have physical inputs, routed belts and separate overflow."""
from collections import Counter
import unittest
import math

import industry as I
import project_web
import projects
import district
import district_links
import survey
import yard
import tech
import terrain


def example(key):
    return next(q["request"]for q in project_web.examples()if q["id"]==key)


class Ground(unittest.TestCase):
    def test_optional_long_underground_span_keeps_ordinary_surface_belts(self):
        mask={(i,0) for i in range(15)}
        rails=[dict(item="small-electric-pole",x=i+.5,y=.5,direction="north") for i in range(4,9)]
        rails.extend(dict(item="transport-belt",x=x+.5,y=.5,direction="east") for x in (0,14))
        ports=[dict(item="utility-science-pack",block=b,kind=k,belt=[x+.5,.5],
                    flow="east",feed_from=[f+.5,.5],feed_per_min=16)
               for b,k,x,f in (("packs","output",0,1),("lab","input",14,13))]
        def plan(known,longer):
            issues=[]
            edges,_,pieces=district_links.connect(rails,ports,mask,district._connected(mask),
                [("packs","lab","utility-science-pack")],issues,known,{},longer=longer)
            return edges,pieces
        techs=["logistics","logistics-2"]
        self.assertEqual(plan(techs,False)[0],[])
        self.assertEqual(plan(["logistics"],True)[0],[])
        edges,rows=plan(techs,True)
        self.assertEqual(len(edges),1)
        self.assertEqual({r["item"] for r in rows},{"transport-belt","fast-underground-belt"})
        self.assertEqual([r["type"] for r in rows if r.get("type")],["input","output"])

    def assert_consistent(self,q):
        self.assertTrue(q["validation"]["ok"],str(q["validation"]["issues"])[:320])
        d=q["design"]
        self.assertEqual(q["grids"],1)
        self.assertFalse(district.blocked_ports(d))
        blocks=d["place"]
        coords=[t for e in blocks for t in yard.tiles(e)]
        self.assertEqual(len(set(coords)),len(coords))
        expected=Counter((e["item"],e["x"],e["y"],e.get("type")) for e in blocks)
        bp=yard.decode(d["blueprint"])
        self.assertEqual(Counter((e["name"],e["position"]["x"],e["position"]["y"],e.get("type"))for e in bp["entities"]),expected)
        self.assertEqual(Counter(e["item"]for e in blocks), q["total_materials"])
        all_poles={v["entity_number"]:v["position"]for v in bp["entities"]if I.geo.etype(v["name"])=="electric-pole"}
        parent={n:n for n in all_poles}
        def root(k):
            while k!=parent[k]:k=parent[k]
            return k
        for a,b,c,d in bp["wires"]:
            if b!=5:continue
            self.assertEqual(d,5)
            self.assertLessEqual(math.dist(list(all_poles[a].values()),list(all_poles[c].values())),7.5)
            parent[root(a)]=root(c)
        self.assertEqual(len({root(k)for k in all_poles}),1)

    def test_nauvis(self):
        v=projects.plan(example("zone-nauvis"))
        self.assert_consistent(v)
        self.assertFalse(v["assumptions"]["measured_site"])
        self.assertIn("site",v["requires"])
        self.assertIn("payload",v["requires"])
        self.assertTrue(set(p["item"]for p in v["design"]["ports"]if p["kind"]=="input")==
                        {"crude-oil","water","iron-ore","copper-ore","coal"})
        self.assertEqual({c['item']for c in v['connections']},{"low-density-structure","rocket-fuel","processing-unit"})
        self.assertLess(sum(c["tiles"]for c in v["connections"]),80)

    def test_nauvis_single_entrance(self):
        v=projects.plan(kind="line",planet="nauvis",item="low-density-structure",per_min=15)
        self.assertTrue(v["validation"]["ok"])
        self.assertFalse(district.blocked_ports(v["design"]))

    def test_fulgora(self):
        v=projects.plan(example("zone-fulgora"))
        self.assert_consistent(v)
        self.assertGreater(sum(e['underground_pairs']for e in v['connections']),0)
        ports=v["design"]["ports"]
        self.assertEqual({p['item']for p in ports if p["kind"]=="input"},{"scrap","heavy-oil"})
        self.assertEqual({p['item']for p in ports if p["kind"]=="surplus"},
                         {"ice","solid-fuel","low-density-structure","processing-unit"})
        self.assertEqual(len({p['item']for p in ports if p["kind"]!="input"}),12)

    def test_crossing(self):
        land={(x,y)for x in range(12)for y in range(6)}
        rows=[dict(item="transport-belt",x=4.5,y=n+.5,direction="south",block="a")for n in range(6)]
        src=((0,3),(1,3))
        dst=((11,3),(10,3))
        def route(mask,science=None):
            r=district_links.SiteRouter(rows,mask,science)
            return r.connect(src,dst,set(),"transport-belt",tech.Tech(science))
        path=route(land)
        self.assertEqual([p["type"]for p in path if p.get("type")],["input","output"])
        self.assertIsNone(route(land,[]))
        self.assertIsNone(route(land-{(5,y)for y in range(6)}))

    def test_cleared_and_unknown(self):
        self.assertEqual(survey.normalize(dict(cleared=[-3,0,3,4]))["rows"],["......"]*4)
        for cfg in (dict(grid=["??"]),dict(views=[]),dict(rows=["...."]),dict(entities=[]),dict(tiles=[[1,2]])):
            with self.assertRaises(ValueError):survey.normalize(dict(cleared=[-3,0,3,4],**cfg))
        with self.assertRaises(ValueError):survey.normalize(dict(cleared=[1,2,0,5]))
        v=survey.normalize(dict(cleared=[-3,0,3,4],hazards=[dict(tiles=[[0,0],[1,2]])]))
        self.assertEqual(len(terrain.parse(v)),22)

    def test_relay(self):
        cells={(x,0)for x in range(1,35)}
        path=district.relay_path((.5,.5),(35.5,.5),cells)
        self.assertEqual(len(path),4)
        self.assertIsNone(district.relay_path((.5,.5),(35.5,.5),cells-{(i,0)for i in range(12,19)}))

    def test_scoped_inputs(self):
        for kv in (dict(item="water"),dict(links=[]),dict(jobs=[]),dict(per_min=5)):
            self.assertEqual(projects.call(dict(example("zone-fulgora"),**kv))["status"],"blocked")
        for wrong in (["scrap"],["ice","ice"],{"ice":2}):
            self.assertEqual(projects.call(dict(kind="scrap",overflow=wrong))["status"],"blocked")
