import unittest
from unittest.mock import patch

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.oil_field import field
from faiThink.planners.site_select import Site
from faiThink.skills.oil import well
from faiThink.skills.placement import supported
from faiThink.tests.offline.helpers import world


def cluster():
    w=world("oil")
    w.view["enemies"]=[]
    w.local["nests"]={}
    patch=next(p for p in w.view["resources"] if p["name"]=="crude-oil")
    patch["tiles"].extend([[54,-18,200000],[50,-26,300000]])
    patch.update(count=3,amount=1500000)
    ox,oy=w.view["origin"]
    for x,y,_ in patch["tiles"]:
        i,j=x-ox,y-oy
        row=w.view["resource_grid"][j]
        w.view["resource_grid"][j]=row[:i]+"R"+row[i+1:]
    return w


class FieldTests(unittest.TestCase):
    def test_relay_goes_around_a_shoreline_and_avoids_a_dead_end(self):
        from math import dist
        from faiThink.planners.power_poles import relay_span,NoRelayPath
        from types import SimpleNamespace
        # A clear spot on the far bank is separated by more than a pole's reach.
        site=SimpleNamespace(free=lambda t: -2<=t[0]<=45 and -10<t[1]<35 and
                             (t[0]<=6 or t[0]>=27 or t[1]>=18))
        start=(0,0)
        path=relay_span(site,start,(112.5,.5),7.5)
        q=start
        for r in path:
            pt=position(r)
            self.assertLessEqual(dist(q,pt),7.5)
            self.assertTrue(all(a%1==.5 for a in pt))
            self.assertTrue(site.free(tuple(int(a-.5) for a in pt)))
            q=pt
        self.assertGreater(q[0],27)
        self.assertTrue(any(r["y"]>=18 for r in path))
        site.free=lambda t: t[0] in range(5) and 0<t[1]<38
        path=relay_span(site,start,(112.5,.5),7.5)
        self.assertGreater(path[-1]["y"],10)
        with self.assertRaises(NoRelayPath):
            relay_span(site,start,(112.5,.5),7.5,[[3.5,18.5],[3.5,36.5]])

    def test_disconnected_oil_target_does_not_recur_immediately(self):
        from faiThink.skills.oil import cooldown,deposit
        w=cluster()
        target=deposit(w,safe=True)
        w.local["targets"]={"well-1":target}
        cooldown(w,"well-1","crude-oil",target)
        self.assertNotIn("well-1",w.local["targets"])
        self.assertIsNone(deposit(w,safe=True))
        w.local["scouting"]["well-1:crude-oil"]["blocked"].clear()
        self.assertEqual(deposit(w,safe=True),target)

    def test_water_or_unknown_cells_cannot_create_a_well(self):
        w=cluster()
        ox,oy=w.view["origin"]
        for x,y in [(54,-18),(50,-26)]:
            row=w.view["grid"][y-oy]
            i=x-ox
            w.view["grid"][y-oy]=row[:i]+"?"+row[i+1:]
        self.assertIsNone(field(w,FaiBuild(),[37.5,-19.5],[47.5,-20.5]))

    def test_unsafe_edge_of_a_field_is_left_unused(self):
        w=cluster()
        w.local["nests"]={"east":dict(pos=[103.5,-18.5])}
        rows,info=field(w,FaiBuild(),[37.5,-19.5],[47.5,-20.5])
        self.assertEqual(len(info["wells"]),2)
        self.assertNotIn([54.5,-17.5],info["wells"])

    def test_joint_pipes_power_and_rate_forecast(self):
        w=cluster()
        rows,info=field(w,FaiBuild(),[37.5,-19.5],[47.5,-20.5])
        self.assertTrue(Site(w).fits(rows))
        self.assertEqual(info["forecast"]["machine_count"],3)
        self.assertFalse(info["forecast"]["capacity_ok"])
        self.assertLess(info["forecast"]["horizon_per_min"],info["forecast"]["peak_per_min"])
        self.assertIn(info["tap"],[position(r) for r in rows if r.get("fluid")=="crude-oil"])
        self.assertEqual(len(info["wells"]),3)
        self.assertTrue(all("copper_to" not in r for r in rows))

    def test_low_initial_demand_does_not_stop_at_one_well_or_change_the_rating(self):
        from faiThink.planners.fields import register_fields,ledger
        w=cluster()
        w.mem["factory_bus"]=dict(jobs=[])
        rows,info=field(w,FaiBuild(),[37.5,-19.5],[47.5,-20.5],demand=30)
        self.assertEqual(info["forecast"]["machine_count"],3)
        self.assertTrue(info["forecast"]["capacity_ok"])
        p=w.registry.register("well-1",w.surface,w.tick,"well",rows,resource="crude-oil",**info)
        register_fields(w)
        before=dict(p["capacity"])
        p["status"]="degraded"
        p["forecast"]["peak_per_min"]=0
        register_fields(w)
        self.assertEqual(p["capacity"],before)
        self.assertGreater(before["nominal_per_min"],30)
        self.assertEqual(ledger(w.mem),w.mem["factory_bus"]["fields"])

    def test_joint_station_does_not_claim_completion_on_registration(self):
        w=cluster()
        w.mem["factory_bus"]={"surface":"nauvis"}
        with patch("faiThink.skills.oil.nearest_pole",return_value=[37.5,-19.5]):
            ready,step=well(w)
        project=w.registry.projects["well-1"]
        self.assertFalse(ready)
        self.assertNotEqual(project["status"],"running")
        self.assertEqual(len(project["wells"]),3)
        self.assertTrue(supported(project,"pipe"))
        self.assertFalse(supported(project,"inserter"))
        self.assertFalse(supported(dict(project,kind="other"),"pipe"))
