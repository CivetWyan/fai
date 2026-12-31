"""Replay robot construction and check partial placement against real observations."""
from collections import Counter
from pathlib import Path
import json
import unittest

import fb
import projects
import tech
import yard


def trial(name):
    data=Path(__file__).resolve().parents[1]/"data"/"construction_samples.json"
    return json.loads(data.read_text(encoding="utf8"))[name]["request"]


class Batches(unittest.TestCase):
    def test_replay(self):
        for case,n in (("red",7),("cu",8)):
            req=trial(case)
            frame=req["observed"]
            all_rows={tuple(e['pos']):e for e in frame['entities']}
            frame.update(entities=[],entities_total=0)
            done=set()
            for _ in range(n):
                p=projects.plan(req)
                batch=p["batch"]
                self.assertFalse(p.get("satisfied"))
                self.assertLessEqual(batch["selected"],req["batch_limit"])
                self.assertEqual(batch["selected"],sum(p["total_materials"].values()))
                self.assertEqual(batch["selected"],p["placement"]["entities"])
                self.assertEqual(len(done),p["report"]["retained"])
                here={(e["x"],e["y"])for e in p["design"]["place"]}
                self.assertTrue(here.isdisjoint(done))
                orig=yard.decode(p["design"]["blueprint"])
                self.assertEqual(len(orig["entities"]),len(here))
                for link in p['link_back']:self.assertIn(tuple(link['existing']['position']),done)
                for link in p['deferred_links']:self.assertNotIn(tuple(link['later']['position']),done)
                for pt in here:
                    e=all_rows[pt]
                    if e.get("pair"):self.assertIn(tuple(e["pair"]["pos"]),here)
                    for z in (e.get("circuit_wires")or {}).values():
                        for wire in z.get("wires")or []:self.assertIn(tuple(wire["pos"]),here)
                done.update(here)
                frame['entities'].extend(all_rows[pt]for pt in sorted(here))
                frame['entities_total']=len(done)
            result=projects.plan(req)
            self.assertTrue(result["satisfied"])
            self.assertEqual(len(all_rows),len(done))
            self.assertFalse(result["connections"]["missing"])

    def test_actual_power(self):
        q=projects.plan(trial("red"))
        c=q["connections"]
        self.assertEqual(c["by_kind"]["power"],{"confirmed":46,"routed":1})
        self.assertEqual(c["by_kind"]["tunnel"]["confirmed"],1)
        self.assertEqual(len(c['alternate_paths'][0]),4)
        exact=projects.plan(dict(trial('red'),exact_links=True))
        self.assertFalse(exact['satisfied'])
        req=trial("red")
        entities=req['observed']['entities']
        pole=next(e for e in entities if e["pos"]==c['alternate_paths'][0][0])
        for other in entities:
            if other.get("wires"):other["wires"]=[w for w in other["wires"]if w['unit']!=pole["unit"]]
        pole["wires"]=[]
        lost=projects.plan(req)
        self.assertFalse(lost["satisfied"])
        self.assertGreater(lost["connections"]["missing"],0)
        self.assertIn("reconnect",lost["requires"])

    def test_control_and_coverage(self):
        req=trial("cu")
        before=projects.plan(req)
        self.assertEqual(before['connections']['by_kind']['circuit'],dict(confirmed=24))
        for e in req["observed"]["entities"]:
            if e.get("circuit_wires"):e["summary"]=True
        unknown=projects.plan(req)
        self.assertFalse(unknown["satisfied"])
        self.assertEqual(unknown["connections"]["unknown"],24)
        self.assertTrue(unknown['rescan'])
        req=trial("cu")
        for e in req["observed"]["entities"]:e.pop("circuit_wires",None)
        gone=projects.plan(req)
        self.assertFalse(gone["satisfied"])
        self.assertEqual(gone["connections"]["missing"],24)
        self.assertEqual(gone["connections"]["routed"],0)
        self.assertFalse(gone.get("design"))

    def test_caps(self):
        req=trial("red")
        entries=req['observed']['entities']
        req['observed'].update(entities=[e for e in entries if e["type"]!="underground-belt"],entities_total=len(entries)-2)
        for v in (1,-1,0,True,2.5):
            self.assertEqual(projects.call(dict(req,batch_limit=v))['status'],'blocked')
        q=projects.plan(dict(req,batch_limit=2))
        self.assertEqual(q['total_materials'],{'underground-belt':2})
        z=next(e for e in entries if e["type"]=="underground-belt")
        x,y=(int(k)for k in z["pos"])
        clipped=projects.plan(dict(req,bounds=[x,y,x+1,y+1]))
        self.assertEqual(clipped['status'],'blocked')
        self.assertTrue(clipped['batch']['rescan'])

    def test_next(self):
        req=trial("cu")
        v=req.pop("observed")
        v.update(entities=[],entities_total=0)
        state=dict(self={"surface":"gleba"},view=v,inv={"main":{"slots":[]}},research={"researched":list(tech.T)})
        def next_step(cp=None):
            return fb.call("next",request=req,state=state,checkpoint=cp)
        step=next_step()
        self.assertEqual(step['stage'],'supply')
        self.assertEqual(sum(v["count"]for v in step["shortage"]),29)
        state["inv"]["main"]["slots"]=[[j,z["item"],z["count"]]for j,z in enumerate(step["shortage"],1)]
        ready=next_step(step["checkpoint"])
        self.assertEqual(ready["stage"],"import")
        bp=yard.decode(ready['command']['args']['args']['string'])
        state["inv"]["cursor_bp"]=dict(label=bp["label"],entity_count=29,
            entities=Counter(e["name"]for e in bp['entities']),tiles=0)
        self.assertEqual(next_step()["stage"],"cursor")
        cp=ready["checkpoint"]
        placed=next_step(cp)
        self.assertEqual(placed["stage"],"place")
        self.assertEqual(placed["command"]["args"]["args"]["mode"],"normal")
        e=trial("cu")["observed"]["entities"][0]
        v.update(entities=[e],entities_total=1)
        self.assertEqual(next_step(cp)["stage"],"replan")
        v.update(entities=[dict(e,name="entity-ghost",ghost=e["name"])])
        self.assertEqual(next_step(cp)["stage"],"construct")
