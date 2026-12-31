"""Physical stock paths, independent budgets and unambiguous producer contracts."""
from pathlib import Path
import sys
import unittest
import copy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fb
import projects
import project_web
import island
import industry as I
import yard
import geo


def demo(name):
    return next(z['request']for z in project_web.examples()if z['id']==name)


class Island(unittest.TestCase):
    def test_examples_unique(self):
        ids=[z["id"]for z in project_web.examples()]
        self.assertEqual(len(ids),len(set(ids)))

    def test_transfer_rotation(self):
        for d in I.DIR:
            s=projects.plan(kind="salvage",per_min=600,flow=d,origin=[-421,87])
            p=s["design"]["place"]
            index={xy:e for e in p for xy in yard.tiles(e)}
            for t in s['streams']:
                if not t["buffered"]:continue
                self.assertEqual(len(t["intermediate"]),2)
                for cx,cy in t["recyclers"]:
                    facing=I.DIR[index[cx,cy]["direction"]]
                    dx,dy=geo.VEC[facing]
                    # The drop tile is on the left half looking in the facing direction.
                    dest=(int(cx)+2*dx+min(dx,0)+min(dy,0),int(cy)+2*dy+min(dy,0)+min(-dx,0))
                    self.assertEqual(index[dest]["item"],"steel-chest")
            edges=[]
            for e in p:
                if e["item"]=="long-handed-inserter":
                    a,b=geo.inserter_ends(dict(n=e["item"],x=e["x"],y=e["y"],d=I.DIR[e["direction"]]))
                    self.assertEqual(index[a]["item"],"steel-chest")
                    self.assertEqual(index[b]["item"],"recycler")
                    edges.append(a)
            self.assertEqual(len(set(edges)),10)

    def test_supply(self):
        q=projects.plan(demo("island-launch"))
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["recyclers_per_block"],4)
        self.assertEqual(q["native_per_min"],{"scrap":600,"heavy-oil":1066.666667})
        self.assertEqual(q["components_per_min"],dict.fromkeys(("low-density-structure","processing-unit","rocket-fuel"),4))
        self.assertEqual(q["production_per_block"]["ice"],2.5)
        self.assertEqual(q["production_per_block"]["water"],50)
        self.assertEqual(q["production_per_block"]["solid_fuel"],50)
        self.assertEqual(q["total_materials"]["rocket-silo"],1)
        self.assertEqual(q["total_materials"]["logistic-robot"],24)
        self.assertAlmostEqual(q["expected_ceiling"],.1)
        self.assertEqual(set(q["sorted_per_min"]),set(I.resources.SCRAP))
        self.assertEqual(q['supply_jobs'],[])
        self.assertFalse(q["execution"]["writes_to_game"])

    def test_boxes_and_machines(self):
        for d in I.DIR:
            q=projects.plan(dict(demo("island-launch"),flow=d,origin=[7,193]))
            self.assertTrue(q['validation']['ok'])
            v=q['design']
            self.assertEqual({p['item'] for p in v['ports']},{'scrap','heavy-oil'})
            entities=yard.decode(v["blueprint"])["entities"]
            want=[e for e in entities if e.get("request_filters")]
            self.assertEqual(len(want),5)
            self.assertEqual({f["name"]for e in want for s in e["request_filters"]["sections"]for f in s["filters"]},
                             {"ice","solid-fuel","low-density-structure","processing-unit","rocket-fuel"})
            self.assertEqual(len(q["storage_positions"]),12)
            self.assertEqual(len([e for e in entities if e.get("control_behavior",{}).get("connect_to_logistic_network")]),2)
            self.assertEqual({e["recipe"]for e in entities if e.get("recipe")},
                {"ice-melting","heavy-oil-cracking","solid-fuel-from-heavy-oil","rocket-fuel"})
            self.assertEqual(len(entities),len(v["place"]))
            for point in q["storage_positions"].values():
                self.assertLess(max(abs(a-b)for a,b in zip(point,q["assets"]["roboport"])),25)

    def test_block(self):
        for r in (dict(supply={"water":1}),dict(supply={"heavy-oil":1066}),dict(supply={"scrap":560}),
                  dict(stock={"ice":0}),dict(stock={"stone":100000}),dict(area={"rows":["....."]*4}),
                  dict(robots=0),dict(planet="gleba"),dict(researched=[]),dict(buffer_min=-1)):
            v=fb.call("island",**r)
            self.assertEqual(v["status"],"blocked")
            self.assertFalse(v.get("design",{}).get("blueprint"))

    def test_parallel(self):
        q=projects.plan(kind="island",launches_per_min=.30)
        n=q["copies"]
        self.assertEqual(n,4)
        self.assertEqual(q["total_materials"]["rocket-silo"],n)
        self.assertEqual(q["total_materials"]["logistic-robot"],24*n)
        self.assertGreaterEqual(q["expected_ceiling"],q["design_rate"])
        self.assertEqual(q["native_per_min"]["scrap"],1800)
        self.assertIn("replicate",q["requires"])
        self.assertIn("isolated_logistics",q["requires"])
        self.assertTrue(fb.call("island",launches_per_min=.06,productivity_pct=30)["validation"]["ok"])


class Headroom(unittest.TestCase):
    def test_sized(self):
        req=dict(kind='chain',orders={'iron-plate':120},line_options={'nauvis.iron-plate':{'headroom_pct':25}})
        original=copy.deepcopy(req)
        p=projects.plan(req)
        self.assertEqual(req,original)
        t=p['tasks'][0]
        self.assertEqual([t['per_min'],t['design_per_min'],t['headroom_per_min']],[120,150,30])
        self.assertEqual(t['request']['per_min'],150)
        self.assertEqual(p["orders_by_planet"],{"nauvis":{"iron-plate":120}})
        self.assertEqual(p["design_by_planet"],{"nauvis":{"iron-plate":150}})
        self.assertEqual(p['resources_by_planet']['nauvis']['iron-ore'],150)
        self.assertEqual(projects.call(dict(req,available={"nauvis":{"iron-ore":130}}))['status'],'blocked')
        self.assertEqual(projects.plan(t["request"])['blueprint_sha256'],t['blueprint_sha256'])

    def test_invalid(self):
        req=dict(kind="chain",orders={"iron-plate":120})
        for opts in ({'headroom_pct':-1},{'design_per_min':99},{'headroom_pct':9,'design_per_min':160},
                     {'kind':'flight'},{'per_min':150},{'base':'iron-plate'},{'planet':'fulgora'},
                     {'area':{}},{'researched':[]},[]):
            self.assertEqual(projects.call(dict(req,line_options={'nauvis.iron-plate':opts}))['status'],'blocked')
        for opts in ([],{'wrong':{}},{'nauvis.iron-ore':{}}):
            self.assertEqual(projects.call(dict(req,line_options=opts))['status'],'blocked')

    def test_shared(self):
        q=projects.plan(kind='chain',planet='fulgora',orders={'water':300,'rocket-fuel':4},
            line_options={'fulgora.rocket-fuel':dict(design_per_min=6)})
        self.assertEqual(q["sorted_per_min"]["ice"],18)
        self.assertEqual(q["sorted_per_min"]["solid-fuel"],60)
        self.assertEqual(q["orders_by_planet"]["fulgora"]["rocket-fuel"],4)
        self.assertAlmostEqual(q["resources_by_planet"]["fulgora"]["scrap"],60/.07*1.1,5)

    def test_imports(self):
        q=projects.plan(kind='chain',orders={"processing-unit":4},
            line_options={"nauvis.processing-unit":dict(machine_override={"processing-unit":"electromagnetic-plant"})})
        e=q["tasks"][0]["imported_machines"]["electromagnetic-plant"]
        self.assertEqual(e["planet"],"fulgora")
        self.assertGreaterEqual(e["count"],1)
        self.assertEqual(e["count"],q["imported_machines_by_planet"]["nauvis"]["electromagnetic-plant"])
        self.assertIn("equipment",q["requires"])


if __name__=="__main__":unittest.main()
