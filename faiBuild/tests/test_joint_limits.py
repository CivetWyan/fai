import unittest

import district
import integrity
import measured_capacity
import projects
import storm_grid
import yard


class JointLimits(unittest.TestCase):
    def test_no_unconnected_recycling_output(self):
        d=projects.plan(kind="line",planet="fulgora",item="superconductor",per_min=20,layout="bus",base="water")["design"]
        self.assertTrue(d["validation"]["ok"])
        port=next(p for p in d["ports"]if p["item"]=="copper-plate")
        self.assertTrue(port["overflow"])
        d["ports"].remove(port)
        fail=integrity.check(d,d["plan"])
        self.assertFalse(fail["ok"])
        self.assertIn("recycle_dead_end",{z["code"]for z in fail["issues"]})

    def test_covered_controlled_reclaim(self):
        q=projects.plan(kind="reclaim",item="electromagnetic-science-pack",per_min=6)
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["lightning_cover"]["uncovered"],0)
        self.assertEqual(q["lightning_cover"]["off_grid_added"],0)
        self.assertEqual(q["light_oil_limit"],80)
        self.assertEqual(q["belt_buffers"]["holmium-plate"],12)
        rows=q["design"]["place"]
        cells={(e["x"],e["y"]):e["item"]for e in rows}
        for e in rows:
            if not e.get("duty","").startswith("buffer:"):continue
            item=e["duty"].split(":",1)[1]
            self.assertEqual(e["circuit"]["enable_if"],[item,"<",q["belt_buffers"][item]])
            self.assertEqual(e["circuit"]["wire"],"green")
            self.assertIn("belt",cells[tuple(e["circuit"]["read_at"][-1])])
        access=set().union(*(district._access(p)for p in q["design"]["ports"]))
        self.assertEqual(storm_grid.inspect(rows,access)["uncovered"],0)
        self.assertEqual(len(rows),len(yard.decode(q["design"]["blueprint"])["entities"]))
        self.assertEqual(set(q["feed_per_min"]),{"scrap","heavy-oil"})
        self.assertTrue(all(p["count_as_delivery"] for p in q["design"]["ports"] if p["item"]==q["item"]))

    def test_sorted_supply_retains_measured_tank_control(self):
        import web
        for rate,scrap,oil in [(20,2370.371,320.988),(45,5333.334,722.223)]:
            with self.subTest(rate=rate):
                request=dict(item="electromagnetic-science-pack",planet="fulgora",per_min=rate,
                             supply={"scrap":scrap,"heavy-oil":oil})
                q=web.preview(request)
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["light_oil_limit"],80)
                self.assertNotIn("water",q["base_inputs"])
                self.assertEqual(q["tested"]["limits"]["scrap"],scrap)
                self.assertEqual(q["tested"]["limits"]["heavy-oil"],oil)
                self.assertGreater(q["tested"]["salvage"]["average"],rate*.99)
                self.assertEqual(q["tested"]["salvage"]["target"],rate)
                # The old result must never be offered for an untested feed.
                changed=web.preview(dict(request,supply={"scrap":scrap+1,"heavy-oil":oil}))
                self.assertIsNone(changed["tested"])

    def test_combined_limit(self):
        options,_=measured_capacity.candidates("processing-unit","gleba",40,4,None,
                                               {"electromagnetic-plant":10},adaptive=True)
        old=next(r for r in options if r["case"]=="balance-redHalf")
        self.assertTrue(old['derated'])
        self.assertLess(old["credited_per_min"],old["single_credit"])
        self.assertEqual(old["copies"],3)
        self.assertTrue(any(p["reason"]=="equipment" for p in old["reasons"]))
        self.assertEqual(old["parallel_trial"]["case"],"combined-revUpgrade")
        options,_=measured_capacity.candidates("processing-unit","gleba",40,4,None,
                                              {"electromagnetic-plant":10},sample_case="balance-redHalf")
        self.assertEqual(len(options),1)
        self.assertEqual(options[0]["copies"],2)
        self.assertFalse(options[0]["reasons"])
        with self.assertRaises(ValueError):
            projects.plan(kind="steady",item="processing-unit",per_min=40,adaptive="false")
