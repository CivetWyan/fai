"""End-to-end freight checks with observed platform, silo and landing pad."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fb
import project_web
import projects

PACK='automation-science-pack'


def sample(name='inactive'):
    return next(row['request']for row in project_web.examples()if row["id"]=="dock-"+name)


def ship(q):
    return q["state"]["world"]["platforms"][0]


def sec(q):
    return ship(q)['hub']['requests'][0]


def landing(q):
    return q["pad_view"]["entities"][0]


def received():
    q=sample()
    sec(q)["active"]=True
    s=ship(q)
    s.update(location="gleba",last_location="nauvis")
    tick=q["state"]["world"]["t"]
    a,b=copy.deepcopy(q["pad_view"]),q["pad_view"]
    a["t"]=tick-6000
    b["entities"][0].update(items=[[PACK,1000]],empty_slots=75)
    q.update(receipts={PACK:dict(exclusive=True,samples=[dict(tick=x["t"],view=x)for x in (a,b)])},cycle_tick=tick-6000)
    return q


class FreightCycle(unittest.TestCase):
    def test_flight(self):
        q=fb.call('project',request=sample('delivery'))
        self.assertEqual(q["stage"],'transit')
        self.assertAlmostEqual(q["progress"]["mean_km_s"],22.571)
        self.assertEqual(q['aboard'][PACK],1000)
        self.assertEqual(q['ground'][PACK],0)
        self.assertFalse(q['delivery_verified'])
        self.assertEqual(q['checked_requests'][0]['expected']['import_from'],'nauvis')
        self.assertEqual(q['receiving']['needed_empty_slots'],5)
        self.assertFalse(q["departure_authorized"])
        self.assertFalse(q["execution"]["writes_to_game"])
        self.assertFalse(q["endurance"]["covers_without_production"])
        q=projects.plan(dict(sample("delivery"),minimum_propellant=500000))
        self.assertEqual(q["stage"],"reserve")

    def test_inactive(self):
        req=sample()
        first=projects.plan(req)["findings"][0]
        self.assertEqual(first["stage"],'inactive')
        self.assertEqual(first['suggestion']["args"]["name"],'set_request_section_active')
        self.assertEqual(first['suggestion']["args"]["args"]["entity"],ship(req)['hub']['unit'])
        for change in (dict(group="shared"),dict(manual=False),dict(multiplier=2),dict(filters=sec(req)["filters"]+[dict(name="ice",min=10)])):
            q=copy.deepcopy(req)
            sec(q).update(change)
            self.assertFalse(any(f.get("suggestion")for f in projects.plan(q)["findings"]))
        sec(req)['active']=True
        self.assertEqual(projects.plan(req)["stage"],"load")

    def test_silo(self):
        req=sample()
        row=req["source_view"]["entities"][0]
        row["use_transitional_requests"]=False
        self.assertEqual(projects.plan(req)["stage"],'silo')
        row.update(use_transitional_requests=True,request_platform=9999)
        self.assertEqual(projects.plan(req)["stage"],'occupied')
        row.pop('request_platform')
        sec(req)['active']=True
        for kw,stage in ((dict(silo_units=[11]),'origin_view'),(dict(pad_unit=11),'landing_view')):
            self.assertEqual(projects.plan(dict(req,**kw))["stage"],stage)
        req["source_view"]["t"]-=5000
        self.assertEqual(projects.plan(req)["stage"],'origin_view')

    def test_request(self):
        q=sample('delivery')
        sec(q)["filters"][0].update(import_from="gleba",min_delivery=1,min=900)
        self.assertEqual(set(f["stage"]for f in projects.plan(q)["findings"]),{"minimum","quantity","origin"})
        q=sample('delivery')
        ship(q)["hub"]["requests_truncated"]=True
        self.assertEqual(projects.plan(q)["stage"],"observe")
        q=sample("delivery")
        landing(q).update(requests_enabled=False)
        self.assertEqual(projects.plan(q)["stage"],"disabled")

    def test_receipt(self):
        req=received()
        p=projects.plan(req)
        self.assertTrue(p["delivery_verified"])
        self.assertEqual(p["stage"],'received')
        self.assertEqual(p["receipts"][PACK]['received'],1000)
        p=projects.plan(dict(req,leg=2))
        self.assertEqual(p['navigation'],'review')
        self.assertEqual(p['missing_load'],{})
        self.assertEqual(projects.plan(dict(req,receipts=None))["stage"],'receipt')
        q=copy.deepcopy(req)
        q['receipts'][PACK]["exclusive"]=False
        self.assertEqual(projects.plan(q)["stage"],'shared')
        q=copy.deepcopy(req)
        q["receipts"][PACK]["samples"][0]['view']['entities'][0]['items']=[[PACK,100]]
        self.assertFalse(projects.plan(q)["delivery_verified"])
        q=copy.deepcopy(req)
        q["cycle_tick"]+=1
        self.assertEqual(projects.call(q)["status"],"blocked")

    def test_residuals(self):
        r=sample('growth')
        result=projects.plan(r)
        u=result["storage_change"]
        self.assertEqual(u["net_slots_used"],37)
        self.assertEqual(u["full_load_spare"],22)
        self.assertEqual(u["largest_increases"][0],dict(item="calcite",quality="normal",delta=1528,count=4184,extra_slots=30))
        self.assertIn("accumulation",{q["code"] for q in result["validation"]["issues"]})
        ship(r)["hub"]["unit"]+=1
        self.assertEqual(projects.call(r)["status"],"blocked")

    def test_offload(self):
        import yard
        req=next(k["request"]for k in project_web.examples()if k["id"]=="freight-clear")
        f=projects.plan(req)
        self.assertTrue(f["validation"]["ok"])
        self.assertEqual(f["per_trip"],{PACK:1000})
        self.assertEqual(f["pad_targets"],{PACK:1000,"calcite":3000})
        self.assertEqual(f["drop_slots"],65)
        dst=projects.plan(f["tasks"][-1]["request"])
        self.assertEqual(dst["unload"],["calcite"])
        body=yard.decode(dst["design"]["blueprint"])
        arm=next(e for e in body["entities"]if e["name"]=="bulk-inserter")
        self.assertEqual(arm["filters"][0]["name"],"calcite")
        self.assertTrue(arm["use_filters"])
        self.assertEqual(dst["design"]["ports"][0]["kind"],"output")
        for offload in ({PACK:1},{"water":1},{"cryogenic-science-pack":200},{"iron-plate":-1}):
            self.assertEqual(projects.call(dict(req,offload=offload))["status"],"blocked")
        for unload in (["ice"],["calcite","calcite"],[],["iron-plate"]):
            self.assertEqual(fb.call("landing",requests={"calcite":1},unload=unload)["status"],"blocked")

    def test_stale(self):
        q=sample()
        for change in (dict(platform=None),dict(platform=999),dict(expected_order="old"),dict(leg=7),dict(silo_units=[1,1]),
                       dict(target=sample()),dict(leg=0),dict(source_view=q['pad_view'])):
            self.assertEqual(projects.call(dict(q,**change))["status"],"blocked")
        self.assertEqual(projects.plan(dict(q,now_tick=q["state"]["world"]["t"]+1000))['stage'],'observe')


if __name__=="__main__":unittest.main()
