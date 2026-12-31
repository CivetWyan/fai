"""Regressions for the JSON entry point, material provenance and AI-to-planner boundary."""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import bus_attach
import fb
import flight
import foreman
import geo
import industry as I
import landing
import project_assets
import project_evidence
import project_web
import projects
import retrofit
import scrap
import shuttle
import terrain
import yard


def preset(name):
    return next(q["request"]for q in project_web.examples()if q["id"]==name)


def cells(d):
    return Counter(t for e in d["place"] for t in yard.tiles(e))


class Request(unittest.TestCase):
    def test_sources(self):
        q=fb.call("project",request=dict(kind='line',item='water',per_min=600,planet="雷神星"))
        self.assertEqual(q['sorted_per_min'],{"ice":30})
        self.assertEqual(q['native_per_min'],{"scrap":600})
        self.assertNotIn('water',q["feed_per_min"])
        self.assertEqual(q["supply_jobs"][0]["kind"],"scrap")
        self.assertEqual(q['design']['plan']['stages'][-1]['recipe'],'ice-melting')
        self.assertFalse(q["execution"]["writes_to_game"])
        self.assertEqual(projects.plan(kind="line",item="ice",planet="雷星",per_min=3)['status'],'source')

    def test_short_output(self):
        q=projects.plan(preset("boiler"))
        a=projects.plan(dict(preset("boiler"),output="summary"))
        self.assertEqual(q["request_sha256"],a["request_sha256"])
        self.assertIn("blueprint",q["design"])
        self.assertNotIn("blueprint",a["design"])
        self.assertNotIn("place",a["design"])
        self.assertEqual(q["evidence"]["records"][0]["scope"],"load")
        self.assertIsNone(project_evidence.lookup(dict(q,planet="gleba")))
        self.assertIsNone(project_evidence.lookup(dict(q,blueprint_sha256="x")))

    def test_error_is_data(self):
        for req in [None,[],{},{"kind":"unknown"},dict(kind="power",mw=float("nan")),
                    dict(kind="power",mw=True),dict(kind="line",item="iron-plate",area="@secret.json"),
                    dict(kind="line",item="iron-plate",researched="@secret.json"),
                    dict(kind="line",item="iron-plate",view={}),dict(kind="power",unused=True),
                    dict(kind="flight",mission="promethium"),dict(kind="cargo",items={"nope":1})]:
            with self.subTest(req=req):
                q=projects.call(req)
                self.assertEqual(q['status'],'blocked')
                self.assertFalse(q["validation"]["ok"])
                self.assertNotIn("blueprint",q)
                self.assertFalse(q["execution"]["writes_to_game"])

    def test_inventory_and_copies(self):
        q=projects.plan(kind="rocket",planet="nauvis",launches_per_min=1,inventory={"rocket-silo":1})
        self.assertGreater(q["copies"],1)
        self.assertIn("replicate",q["requires"])
        self.assertEqual(next(x['count']for x in q['missing_materials']if x['item']=='rocket-silo'),q["copies"]-1)

    def test_project_integrity(self):
        for name in ("chemistry","fission","fruit","cold","scrap","boiler","bridge","ship-mining","science"):
            with self.subTest(name=name):
                req=preset(name)
                before=copy.deepcopy(req)
                q=projects.plan(req)
                self.assertTrue(q["validation"]["ok"],q["validation"])
                self.assertEqual(req,before)
                json.dumps(q,allow_nan=False)
                bp=q.get("blueprint")or q['design']['blueprint']
                self.assertEqual(hashlib.sha256(bp.encode()).hexdigest(),q["blueprint_sha256"])


class Existing(unittest.TestCase):
    def test_bus_directions_and_protected(self):
        for flow in ("north","east","south","west"):
            axis='x' if flow in ('north','south')else'y'
            b={"lanes":[{"item":"iron-plate","flow":flow,axis:1,"from":-20,"to":20}]}
            d=bus_attach.design("iron-gear-wheel",60,bus=b)
            self.assertEqual(d["tap_per_min"],{'iron-plate':120})
            self.assertEqual(d['changes'][0]['flow'],flow)
            self.assertEqual(d["changes"][0]["tile"][0 if axis=='x'else 1],1)
        q=preset('bus')
        result=projects.plan(q)
        self.assertTrue(result['validation']['ok'])
        self.assertEqual(terrain.zone(q['area'],result['changes'][0]['tile']),'M')
        q["area"]["rows"]=[s.replace('M','R')for s in q["area"]["rows"]]
        q["origin"]=result["origin"]
        self.assertEqual(projects.call(q)['status'],'blocked')

    def test_anchors_preserve_wires(self):
        old=dict(place=[dict(x=.5,y=t+.5,direction=8,item="fast-transport-belt")for t in range(26)])
        old["place"][9]['wired']=True
        result,_,_=bus_attach.observe(old,{"iron-plate":[0,11]})
        self.assertEqual(result["lanes"][0]["from"],10)
        with self.assertRaises(ValueError):bus_attach.observe(old,{"iron-plate":[0,9]})

    def test_partial_upgrade_fixed_selection(self):
        req=preset('patch')
        prior=copy.deepcopy(req)
        q=projects.plan(req)
        self.assertEqual(q['total_materials'],{'assembling-machine-3':2})
        self.assertEqual(q['unchanged'],3)
        self.assertEqual(req,prior)
        other=projects.plan(dict(req,expect_sha256='stale'))
        self.assertEqual(other['changes'],[])
        self.assertEqual(other['status'],'blocked')
        self.assertNotEqual(q['before_sha256'],q['expected_sha256'])

    def test_loop_and_bad_underground(self):
        req=preset("ring")
        q=projects.plan(req)
        self.assertEqual(q["length"],18)
        self.assertEqual(len(q['changes']),18)
        req["existing"]["place"][2]["direction"]="west"
        self.assertEqual(projects.call(req)['status'],'blocked')
        old={"place":[dict(item='underground-belt',type=k,direction=4,x=x+.5,y=.5)for k,x in (("input",0),("output",4))]}
        q=retrofit.patch(old,[0,0,3,1],{"underground-belt":"fast-underground-belt"})
        self.assertFalse(q['validation']['ok'])
        self.assertEqual(q["changes"],[])

    def test_real_extensions(self):
        for name,item,n in [('extend1','fast-inserter',15),('extend_gleba','lubricant',60)]:
            z=json.loads((ROOT/"tests"/(name+".json")).read_text(encoding='utf8'))
            world="gleba"if name.endswith("gleba")else"nauvis"
            self.assertEqual(z.setdefault('planet',world),world)
            q=retrofit.design(**z,item=item,per_min=n)
            self.assertTrue(q['validation']['ok'],q['validation'])
            self.assertTrue(q['design']['place'])
            self.assertIn('before_sha256',q)
            self.assertTrue(all('belt_tile' not in p for p in q['design']['ports']))


class Sites(unittest.TestCase):
    def test_island(self):
        cfg=preset("island")
        q=projects.plan(cfg)
        d=q["design"]
        self.assertTrue(q['validation']['ok'])
        self.assertEqual(q['connections'][0]['item'],'ice')
        self.assertNotIn("ice",[p["item"]for p in d["ports"]])
        self.assertEqual(q['grids'],1)
        self.assertEqual([v["item"]for v in d['ports']if v['kind']=='input'],['scrap'])
        self.assertTrue(set(cells(d))<=terrain.parse(cfg["area"]))
        self.assertEqual(max(cells(d).values()),1)
        bp=yard.decode(d['blueprint'])
        self.assertEqual(len(bp['entities']),len(d["place"]))
        self.assertEqual(len({e["entity_number"]for e in bp["entities"]}),len(d['place']))
        self.assertTrue(all(0<a<=len(d['place'])and 0<c<=len(d['place'])for a,b,c,f in bp["wires"]))
        cfg['area']={'rows':['..']*2}
        self.assertEqual(projects.plan(cfg)["status"],"blocked")

    def test_compact(self):
        q=scrap.design(900,area={'rows':['.'*24]*15})
        self.assertTrue(q["compact"])
        self.assertLessEqual(q["design"]["size"][0],24)
        self.assertEqual(len([p for p in q['design']['ports']if p['kind']=='output']),12)

    def test_rail_station(self):
        q=projects.plan(preset('shuttle'))
        self.assertEqual(q["delivery"]["belt_limit_per_min"],450)
        self.assertEqual(q["total_materials"]["locomotive"],2)
        self.assertEqual(q['total_materials']['cargo-wagon'],1)
        bp=yard.decode(q["with_train_blueprint"])
        self.assertEqual(len(bp["schedules"][0]["locomotives"]),2)
        self.assertEqual(len(bp["wires"]),2)
        self.assertNotIn('schedules',yard.decode(q['design']['blueprint']))
        v=projects.plan(dict(preset("shuttle"),per_min=600))
        self.assertEqual(v["status"],"blocked")
        self.assertFalse(v['with_train_blueprint'])
        self.assertNotIn('with_train_blueprint',projects.plan(dict(preset('shuttle'),output="summary")))
        a=copy.deepcopy(preset('shuttle')['area'])
        a["rows"]=[s[:24]+'#'+s[25:] for s in a["rows"]]
        self.assertFalse(shuttle.design([5,7],[87,7],area=a)['validation']['ok'])


class Orbit(unittest.TestCase):
    def test_legacy_rename_only_in_copy(self):
        q=flight.design("mining")
        bp=yard.decode(q['blueprint'])
        self.assertTrue(any(e.get('recipe')=='iron-ore-melting'for e in bp["entities"]))
        self.assertFalse(any(e.get('recipe')=='molten-iron'for e in bp["entities"]))
        self.assertTrue(any(e.get('recipe')=='molten-iron'for e in project_assets.original(q["template"])["entities"]))
        self.assertNotIn("schedules",bp)
        self.assertFalse(q['departure_authorized'])
        self.assertEqual(q["route"]["total_km"],30000)
        self.assertEqual(flight.design("calcite")['migration']['added_foundation'],4)

    def test_ship_solar_and_mass(self):
        normal=flight.design("supply",ferry_from="nauvis",drop={"calcite":3000})
        high=flight.design("supply",ferry_from="nauvis",quality="legendary",solar_quality="legendary")
        self.assertEqual(normal['starter']['weight_kg'],743600)
        self.assertEqual(high['starter']['weight_kg'],516800)
        self.assertAlmostEqual(high['metrics']['solar_mw'],14.94)
        self.assertEqual(normal['supply_jobs'][0]['kind'],'landing')
        self.assertFalse(flight.design("supply",template="23620871")["validation"]["ok"])
        self.assertFalse(flight.design("supply",solar_columns=0)["validation"]["ok"])
        self.assertFalse(flight.design("supply",solar_quality="legendary")['validation']['ok'])

    def test_route_and_delivery(self):
        self.assertEqual(flight.route("vulcanus","fulgora")["total_km"],30000)
        self.assertEqual(flight.route("nauvis","aquilo")["total_km"],45000)
        self.assertEqual(flight.route("aquilo","solar-system-edge",turn_km=3200)["total_km"],106400)
        q=flight.design("cargo",payload={"iron-plate":100},drop={"steel-plate":900})
        self.assertFalse(q['validation']['ok'])
        p=landing.design({"calcite":3000})
        self.assertEqual(p['total_materials']["lightning-rod"],1)
        bp=yard.decode(p["design"]['blueprint'])
        pad=next(e for e in bp["entities"]if e["name"]=="cargo-landing-pad")
        self.assertEqual(pad["request_filters"]["sections"][0]["filters"][0]["count"],3000)
        reuse=landing.design({"calcite":5000},existing_slots=80)
        self.assertTrue(reuse["uses_existing"])
        self.assertNotIn("cargo-landing-pad",reuse["total_materials"])


class Alternatives(unittest.TestCase):
    def test_constrained_machine(self):
        req=preset('upgrade')
        q=projects.plan(req)
        self.assertEqual(q['feed_per_min'],{'iron-ore':80,'copper-ore':80,'coal':5.76})
        self.assertEqual(q["imported_machines"]["electromagnetic-plant"]['count'],3)
        for v in (dict(max_mw=2),dict(equipment={'electromagnetic-plant':2}),dict(objective="power")):
            chosen=projects.plan(dict(req,**v))
            self.assertNotIn("electromagnetic-plant",chosen["total_materials"])
        self.assertEqual(projects.plan(dict(req,max_mw=.01))["status"],"blocked")
        self.assertNotIn("electromagnetic-plant",fb.design("electronic-circuit",120)['materials'])

    def test_molten_and_compatibility(self):
        q=projects.plan(preset('casting'))
        self.assertAlmostEqual(q["imports_per_min"]["calcite"],1.06667)
        self.assertEqual(q["total_materials"]["foundry"],2)
        v=projects.plan(dict(preset("casting"),calcite_per_min=.2))
        self.assertNotIn('foundry',v["total_materials"])
        with self.assertRaises(ValueError):
            fb.design('iron-plate',30,machine_override={'iron-plate':'electromagnetic-plant'})
        with self.assertRaises(ValueError):
            fb.design('electronic-circuit',30,researched=[],machine_override={'electronic-circuit':'electromagnetic-plant'})


class Foreman(unittest.TestCase):
    def setUp(self):
        self.req=dict(kind='line',item='iron-gear-wheel',per_min=60,base='iron-plate')
        self.state=dict(view=dict(surface='nauvis',origin=[0,0],grid=['.'*36]*30,entities=[]),
            inv={'main':{'slots':[]}},research={'researched':['automation','automation-2','logistics','electric-energy-distribution-1']},
            self={'surface':'nauvis'})

    def test_session(self):
        def step(checkpoint=None):
            return fb.call('next',request=self.req,state=self.state,checkpoint=checkpoint)
        self.assertEqual(fb.call("next",request=self.req)["stage"],"observe")
        result=step()
        self.assertEqual(result['stage'],"supply")
        cp=result["checkpoint"]
        self.state["inv"]["main"]["slots"]=[[j,v["item"],v["count"]]for j,v in enumerate(result["shortage"],1)]
        result=step(cp)
        self.assertEqual(result["stage"],"import")
        blueprint=yard.decode(result["command"]["args"]["args"]["string"])
        self.state["inv"]["cursor_bp"]=dict(label=blueprint["label"],entity_count=len(blueprint['entities']),
            entities=Counter(e["name"]for e in blueprint['entities']),tiles=0)
        self.assertEqual(step(cp)['stage'],'cursor')
        cp=result["checkpoint"]
        self.state['inv']['cursor_bp']['list']=[['transport-belt',0,0]]
        self.assertEqual(step(cp)['stage'],'cursor')
        self.state['inv']['cursor_bp'].pop('list')
        answer=step(cp)
        self.assertEqual(answer['stage'],"place")
        self.assertEqual(answer["command"]["args"]["args"]["mode"],"normal")
        self.assertEqual(step(answer["checkpoint"])["stage"],"cursor")
        d=projects.plan(cp["request"])["design"]
        one=d["place"][0]
        self.state["view"]["entities"]=[dict(name='entity-ghost',type='entity-ghost',ghost=one['item'],pos=[one['x'],one['y']])]
        self.assertEqual(step(cp)['stage'],'partial')
        self.state["view"]["entities"]=[dict(name=e["item"],pos=[e['x'],e['y']],recipe=e.get('recipe'))for e in d["place"]]
        self.assertEqual(step(cp)['stage'],"measure")
        self.state["view"]["entities"][0]["status"]="no_power"
        self.assertEqual(step(cp)['stage'],'diagnose')
        self.req["per_min"]=61
        self.assertEqual(step(cp)['stage'],"replan")


if __name__=="__main__":unittest.main()
