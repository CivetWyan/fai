import unittest

from faiThink.plan.expeditions import advance, deliver, isolated
from faiThink.planners.expedition import shuttle
from faiThink.skills.base import part
from faiThink.skills.orbit import stage_project, vessel
from faiThink.skills.voyage import activate, aboard_ready, cargo, return_manifest
from faiThink.tests.offline.helpers import world


class Convoy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        w=self.w=world("two_ships")
        self.projects=[]
        self.ships=w.frames["world"]["platforms"]
        plan=await shuttle(w.done,"fulgora")
        for s,pid in zip(self.ships,("silo-1","silo-freight"),strict=True):
            silo=w.registry.register(pid,"nauvis",1,"silo",[part("rocket-silo",17.5,10.5)],
                platform=dict(index=s["index"],name=s["name"]),departures=[dict(first=True)])
            q=stage_project(w,silo,s,plan)
            q.update(started=100,status="running",leg=2,completed=400,visits=[
                dict(location=n,from_tick=t-100,tick=t,stage="arrived",weight=319600)
                for n,t in [("fulgora",200),("nauvis",400)]])
            self.projects.append(q)

    async def test_no_crew_until_delivery_then_recheck_both_hubs(self):
        w=self.w
        a,b=self.projects
        s,r=self.ships
        self.assertEqual(vessel(w,b),r)
        activate(w,b,"fulgora","return_silo")
        m=b["mission"]
        m["order"]["provisioned"]=w.tick
        self.assertFalse(aboard_ready(w,b,r))
        r["hub"]["contents"]=[list(entry) for entry in return_manifest("fulgora").items()]
        self.assertTrue(aboard_ready(w,b,r))
        r.update(location="fulgora",paused=True,speed=0)
        b.update(leg=2,visits=[dict(location="fulgora",stage="arrived",weight=319600,tick=w.tick,from_tick=w.tick-8000)])
        r["hub"]["contents_truncated"]=True
        with self.assertRaises(ValueError):
            await deliver(w,b)
        self.assertNotIn("waiting",m)
        r["hub"]["contents_truncated"]=False
        await deliver(w,b)
        self.assertEqual(m["waiting"],w.tick)
        state=w.mem["expedition"]=dict(planet="fulgora",crew=a["id"],freight=b["id"],stage="freight")
        self.assertFalse(isolated(w))
        r["hub"]["contents"].pop()
        s["hub"]["contents"]=[list(entry) for entry in cargo("fulgora").items()]
        with self.assertRaises(ValueError):
            await advance(w,None,"fulgora")
        self.assertEqual(state["stage"],"freight")
        self.assertNotIn("boarded",a["mission"])

    async def test_verified_hull_has_a_separate_discovery_requirement_per_planet(self):
        from faiThink.plan.research_planner import order_for
        from faiThink.planners.expedition import INNER, cleared, flight_research
        for planet in INNER:
            tech=set(order_for(flight_research(planet),set()))
            plan=await shuttle(tech,planet)
            self.assertTrue(cleared(tech,plan,planet))
            self.assertFalse(cleared(tech-{"planet-discovery-"+planet},plan,planet))
            self.assertFalse(cleared(tech,plan,"aquilo"))

    async def test_recovery_releases_both_hulls_and_selects_next_unvisited_planet(self):
        from unittest.mock import Mock
        from faiThink.plan.expeditions import pending,plan_next,prepare
        from faiThink.plan.route import selected
        w=self.w
        a,b=self.projects
        w.mem["destination"]="fulgora"
        w.mem["expedition"]=dict(planet="fulgora",crew=a["id"],freight=b["id"],stage="recover")
        a["mission"]=dict(id="crew",planet="fulgora",kind="colony",returned=w.tick,complete=w.tick)
        b["mission"]=dict(id="freight",planet="fulgora",kind="return_silo",received=w.tick)
        self.ships[1].update(location="fulgora")
        with self.assertRaises(ValueError):
            await advance(w,Mock())
        self.assertNotIn("returned",b["mission"])
        self.ships[1].update(location="nauvis")
        await advance(w,Mock())
        self.assertNotIn("expedition",w.mem)
        self.assertEqual(b["mission"]["returned"],w.tick)
        self.assertEqual(selected(w),"vulcanus")
        self.assertEqual(pending(w),["vulcanus","gleba"])
        self.assertEqual(plan_next(w),"vulcanus")
        from unittest.mock import patch
        with patch("faiThink.plan.expeditions.flight",return_value=None) as start:
            await prepare(w,"vulcanus","silo-freight")
            start.assert_awaited_once()
        self.assertEqual(b["roundtrips"][-1]["mission"]["planet"],"fulgora")
        self.assertNotIn("completed",b)
        self.assertNotIn("visits",b)
        self.assertEqual(b["plan"]["legs"][0]["end"],"vulcanus")

    async def test_one_platform_cannot_stand_for_both(self):
        a=self.projects[0]
        self.w.mem["expedition"]=dict(planet="fulgora",stage="freight",crew=a["id"],freight=a["id"])
        with self.assertRaises(ValueError):
            await advance(self.w,None,"fulgora")
        self.w.mem["expedition"]["stage"]="passenger"
        self.assertTrue(isolated(self.w))
        with self.assertRaises(ValueError):
            await advance(self.w,None,"gleba")
