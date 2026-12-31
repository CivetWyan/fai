"""Version compatibility for local platform copies and asymmetric routes."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import commission
import flight
import freight
import project_assets as assets
import projects
import project_web
import yard


def case(name):
    return next(x['request']for x in project_web.examples() if x["id"]==name)


class Voyages(unittest.TestCase):
    def test_compatibility(self):
        full,entry=assets.find("4b8de71c")
        previous=assets.original(full)
        cfg=dict(kind='flight',mission='aquilo',template=full)
        self.assertEqual(projects.plan(cfg)['status'],"blocked")
        analysis=entry['quality_exclusions']
        self.assertEqual(analysis["modules"],160)
        self.assertEqual(sum(analysis["conflicts"].values()),24)
        q=projects.plan(dict(cfg,omit_incompatible=True))
        self.assertEqual(q["migration"]["omitted_quality"],analysis)
        self.assertTrue(q['validation']['ok'])
        self.assertFalse(q["metrics"]["automatic_candidate"])
        self.assertNotIn("quality-module-3",{r["item"]for r in q["manifest"]})
        self.assertEqual(assets.quality_exclusions(yard.decode(q["blueprint"])["entities"])["modules"],0)
        self.assertEqual(previous,assets.original(full))
        self.assertEqual(projects.call(dict(kind="flight",mission="aquilo",omit_incompatible=True))["status"],"blocked")

    def test_arcs(self):
        route=flight.route("nauvis","gleba",round_trip=True)
        fake=dict(legs=[dict(start="nauvis",end="gleba",checked_trials=1,slowest_s=600),
                        dict(start="gleba",end="nauvis",checked_trials=1,slowest_s=160)])
        legs,x,y=freight.timings(route,fake,60,30)
        self.assertEqual((x,y),(280,280))
        self.assertTrue(legs[0]['at_risk'])
        self.assertFalse(legs[1]['at_risk'])
        legs,x,y=freight.timings(route,fake,60,30,"observed_floor")
        self.assertEqual((x,y),(630,280))
        self.assertFalse(legs[0]["at_risk"])
        self.assertEqual(freight.timings(route,None,60,30,"estimate",{"gleba>nauvis":340})[1:],(280,370))
        with self.assertRaises(ValueError):freight.timings(route,None,60,30,"estimate",{"gleba>aquilo":90})

    def test_warmup(self):
        req=case('freight')
        q=projects.plan(dict(req,leg_times={"gleba>nauvis":710},warmup_seconds=1800))
        s=q["service"]
        self.assertEqual(s['one_way_s'],280)
        self.assertEqual(s['return_s'],740)
        self.assertEqual(s['cycle_s'],1350)
        self.assertEqual(s['fleet'],2)
        self.assertEqual(s['first_delivery_s'],2410)
        self.assertEqual(projects.call(dict(req,timing=True))["status"],"blocked")

    def test_partial_leg(self):
        fwd,back=[v for v in flight.route("aquilo","solar-system-edge",turn_km=3000)["legs"]if v["partial"]]
        v=dict(connection="solar-system-edge-shattered-planet",t=3600,distance=.0005)
        self.assertEqual(commission._progress(v,fwd,None)["km"],2000)
        q=commission._progress(v,back,dict(v,t=0,distance=.00075))
        self.assertEqual(q["remaining_km"],2000)
        self.assertEqual(q["km"],1000)
        self.assertEqual(q["delta_km"],1000)
        self.assertEqual(q["estimate_s"],120)
        self.assertEqual(commission._progress(dict(v,distance=.001),back,None)["remaining_km"],4000)

    def test_refill(self):
        req=case("ship-transit")
        old=req["previous"]["world"]["platforms"][0]
        live=req["state"]["world"]["platforms"][0]
        live["distance"]=old["distance"]
        for k in ("fuel","oxidizer"):
            live["drive"][k]=old["drive"][k]+100000
        q=projects.plan(req)
        self.assertEqual(q['stage'],"refill")
        self.assertEqual(q["balance"]["min_change"],100000)

    def test_round_trip(self):
        z=projects.plan(case("ship-roundtrip"))["trial_status"]
        self.assertEqual(len(z["legs"]),4)
        self.assertTrue(z["complete_round_trip_verified"])
        self.assertGreater(z["legs"][2]["slowest_s"],800)
        self.assertGreater(z["legs"][0]["failures"],0)


if __name__=='__main__':unittest.main()
