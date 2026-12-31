"""Physical inspection across adjacent faiDo views and partial, dense or obsolete snapshots."""
from pathlib import Path
import copy
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fb
import foreman
import project_web
import projects
import survey
import throughput
import yard


def view(x,width,*records,t=300,y=0,h=4):
    return dict(origin=[x,y],grid=["."*width]*h,surface="nauvis",entities=list(records),t=t)


def split(v):
    edges=[(-5,2),(0,9)]
    return dict(views=[dict(v,origin=[a,-3],grid=['.'*(b-a)]*15,entities=[
        e for e in v["entities"] if any(a<=x<b for x,y in survey.footprint(e))])for a,b in edges])


class Capture(unittest.TestCase):
    def test_dense(self):
        rows=[dict(name="transport-belt",pos=[i%50+.5,i//50+.5],dir=4,unit=i+1)for i in range(1900)]
        v=dict(view(0,50,*rows[:1500],h=38),entities_extra=rows[1500:],entities_total=1900)
        for source in (v,dict(views=[v])):
            area,obs=survey.capture(source)
            self.assertFalse(area.get("truncated"))
            self.assertEqual(area["rows"],["R"*50]*38)
            self.assertEqual(len(obs["entities"]),1900)
            self.assertEqual(sum(bool(e.get("summary"))for e in obs["entities"]),400)
        self.assertEqual(len(v["entities"]),1500)
        for change in (dict(entities_total=2000),dict(truncated=True),dict(entities_total=100)):
            self.assertTrue(survey.capture(dict(v,**change))[0]['truncated'])
            area,obs=survey.capture(dict(views=[dict(v,**change)]))
            self.assertEqual(area["observations"]["pending"],1900)
            self.assertFalse(obs['entities'])

    def test_conflicting_footprint(self):
        e=dict(name="assembling-machine-1",unit=8,pos=[1.5,1.5],recipe="iron-gear-wheel")
        old=view(0,3,e)
        for other in (view(0,3,dict(e,recipe="copper-cable")),view(0,1),view(0,1,t=302)):
            for order in ([old,other],[other,old]):
                area,obs=survey.capture(dict(views=order))
                self.assertFalse(obs["entities"])
                self.assertEqual(area["rows"],["???"]*3+["..."])
        for other in (view(0,1,e,t=302),view(0,3,e),dict(view(0,3,t=302),grid=['???']*4)):
            area,obs=survey.capture(dict(views=[old,other]))
            self.assertEqual(area["rows"],["RRR"]*3+["..."])
            self.assertEqual(len(obs["entities"]),1)
        area,obs=survey.capture(dict(views=[old,view(0,3,t=302)]))
        self.assertEqual(area["rows"],["..."]*4)
        self.assertFalse(obs["entities"])

    def test_duplicate_location_and_stale(self):
        e=dict(name="pipe",unit=45,pos=[.5,1.5])
        frames=[view(0,1,e),view(1,1,dict(e,pos=[1.5,1.5]),t=310)]
        area,ob=survey.capture(dict(views=frames))
        self.assertEqual(area["observations"]["disputed"],2)
        self.assertFalse(ob["entities"])
        area,ob=survey.capture(dict(views=frames,max_age=5))
        self.assertEqual(area["observations"]["expired"],1)
        self.assertEqual(ob["entities"][0]["observed_tick"],310)
        with self.assertRaises(ValueError):survey.capture(dict(views=frames,surface="fulgora"))
        with self.assertRaises(ValueError):survey.capture(dict(views=[*frames,dict(frames[0],surface="gleba")]))

    def test_count_receipt(self):
        def sample(t):
            e=dict(type="container",name="steel-chest",unit=90,pos=[1.5,.5],items=[["iron-plate",t//60]])
            return dict(tick=t,view=dict(views=[view(0,2,e,t=t),view(1,2,e,t=t)]))
        data=[sample(i*3600)for i in range(4)]
        def measure():
            return throughput.design("iron-plate",planet="nauvis",sinks=[[1.5,.5]],per_min=60,samples=data,exclusive=True)
        self.assertEqual(measure()["observed_per_min"],60)
        data[-1]["view"]["at_tick"]=data[-1]["tick"]=11000
        with self.assertRaises(ValueError):measure()
        for one in data[-1]["view"]["views"]:
            one["t"]=11000
            one["entities_extra"]=one.pop("entities")
        with self.assertRaises(ValueError):measure()


class Physical(unittest.TestCase):
    def setUp(self):
        req=next(p["request"]for p in project_web.examples()if p["id"]=="diagnose")
        self.raw=copy.deepcopy(req["observed"])
        self.req=dict(req,observed=split(self.raw),history=[split(req["history"][0])])

    def test_composite(self):
        got=project_web.run(self.req)
        r=got["result"]
        self.assertEqual(r["observations"]["frames"],2)
        self.assertEqual(r["present"],20)
        self.assertEqual(len(got["view"]["entities"]),20)
        self.assertEqual(r["findings"][0]["persistent"],1)
        self.assertEqual(r["short_items"],["ice"])
        self.assertEqual(r["findings"][0]["examples"][0]["span_seconds"],45)
        q=fb.call("diagnose",target=self.req["target"],state=dict(views=self.req["observed"]["views"]))
        self.assertEqual(q["stage"],"feed")

    def test_recycled_snapshot(self):
        self.req["observed"]=dict(self.req["history"][0],max_age=3000,at_tick=self.raw["t"])
        r=projects.plan(self.req)
        self.assertEqual(r["findings"][0]["persistent"],0)
        self.assertEqual(r["findings"][0]["examples"][0]["span_seconds"],0)

    def test_summary_and_blind(self):
        for f in self.req["observed"]["views"]:
            f["entities_extra"]=f.pop("entities")
        q=projects.plan(self.req)
        self.assertEqual(q["stage"],"feed")
        self.assertFalse(q["short_items"])
        self.assertTrue(all(p["quantity"]is None for p in q["ports"]))
        for f in self.req["observed"]["views"]:f["entities_total"]=4800
        q=projects.plan(self.req)
        self.assertEqual(q["stage"],"site")
        self.assertTrue(q["rescan"])
        self.assertNotIn("missing",q["findings"][0]["reasons"])

    def test_preserve_and_resume(self):
        req=dict(kind="reconcile",target=self.req["target"],observed=self.req["observed"])
        first=projects.plan(req)
        self.assertEqual(first["report"]["retained"],20)
        self.assertTrue(first["satisfied"])
        self.raw["entities"].pop(0)
        req["observed"]=split(self.raw)
        updated=projects.plan(req)
        self.assertEqual(updated["report"]["retained"],19)
        self.assertEqual(updated["report"]["missing"],1)
        self.assertEqual(len(yard.decode(updated["design"]["blueprint"])["entities"]),1)
        req["observed"]["views"][-1]["entities_total"]=999
        changed=projects.plan(req)
        self.assertFalse(changed["validation"]["ok"])
        self.assertTrue(changed["rescan"])
        self.assertNotIn("blueprint",changed.get("design",{}))

    def test_next(self):
        req=dict(kind="line",item="iron-gear-wheel",per_min=60,base="iron-plate")
        state=dict(views=[view(0,22,h=30),view(16,20,h=30)],inv={"main":{"slots":[]}},
                   research={"researched":["automation","automation-2","logistics","electric-energy-distribution-1"]},
                   self={"surface":"nauvis"})
        step=foreman.advance(req,state)
        self.assertEqual(step["stage"],"supply")
        cp=step["checkpoint"]
        d=projects.plan(cp["request"])["design"]
        for f in state["views"]:f.update(t=420,entities_total=15000)
        step=foreman.advance(req,state,cp)
        self.assertEqual(step["stage"],"observe")
        self.assertTrue(step["site"]["rescan"])
        self.assertFalse(step["site"]["missing"])
        self.assertEqual(step['command']["cmd"],"state")
        e=d["place"][0]
        unit=dict(name=e["item"],pos=[e["x"],e["y"]],recipe=e.get("recipe"))
        state["views"]=[view(0,36,unit,h=30,t=510)]
        step=foreman.advance(req,state,cp)
        self.assertEqual(step["stage"],"partial")
        self.assertFalse(step["command"])
        self.assertEqual(projects.plan(step["recovery_request"])["report"]["retained"],1)


if __name__=="__main__":unittest.main()
