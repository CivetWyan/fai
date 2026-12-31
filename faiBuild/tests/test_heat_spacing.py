"""Exercise fallback heat corridors and their final underground entrances."""
import unittest
from collections import Counter

import ingress, integrity, layout, plan, projects, yard


class Spacing(unittest.TestCase):
    def test_thermal_rows(self):
        for item,rate in (("heat-pipe",30),("heat-exchanger",5),("steam-turbine",3),
                          ("ice-platform",10),("electronic-circuit",90),("pump",5)):
            with self.subTest(item=item):
                q=projects.plan(kind="line",planet="aquilo",item=item,per_min=rate)
                self.assertTrue(q["validation"]["ok"])
                d=q["design"]
                self.assertTrue(d["materials"]["medium-electric-pole"])
                self.assertEqual(d["heating"]["uncovered"],0)
                self.assertTrue(integrity.check(d,d["plan"])["ok"])
                self.assertTrue(d["heating"]["inlets"])

    def test_technology(self):
        p=plan.plan("heat-pipe",30,planet="aquilo")
        p.update(heat_spacing=True,route_heat=True,researched=[])
        with self.assertRaisesRegex(ValueError, "电力机械臂"):
            layout.design(p,build_only=True)
        p.update(researched=["electronics"])
        b,_=layout.design(p,build_only=True)
        self.assertNotIn("medium-electric-pole",[e["name"] for e in b.ents])

    def test_final_entrance(self):
        for flow in ("south","east"):
            with self.subTest(flow=flow):
                x,y=-167,304
                q=projects.plan(kind="line",planet="aquilo",item="advanced-circuit",per_min=15,
                                flow=flow,origin=[x,y])
                d=q["design"]
                self.assertTrue(q["validation"]["ok"])
                self.assertGreater(len(d["connectors"]),0)
                self.assertFalse(any(s.get("needs_heat") for s in d["connectors"]))
                self.assertEqual(d["heating"]["uncovered"],0)
                self.assertEqual(d["heating"]["pipes"],d["materials"]["heat-pipe"])
                placed=Counter((e["item"],e["x"],e["y"])for e in d["place"])
                bp=yard.decode(d["blueprint"])
                saved=Counter((e["name"],e["position"]["x"]+x,e["position"]["y"]+y)for e in bp["entities"])
                self.assertEqual(placed,saved)

    def test_mask_and_approach(self):
        d=dict(heat_status="routed",place=[dict(item="heat-pipe",direction="north",x=.5,y=.5)],
               ports=[dict(belt=[2.5,-.5],feed_from=[2.5,.5])])
        closed=[dict(needs_heat=[[4,0]])]
        cells={(x,0)for x in range(5)}
        self.assertFalse(ingress._thermal_branch(d,closed,cells))
        self.assertTrue(closed[0]["needs_heat"])
        extra=ingress._thermal_branch(d,closed,cells|{(x,3)for x in range(5)}|{(x,-1)for x in range(5)}|
                                      {(x,-2)for x in range(5)}|{(x,1)for x in range(5)}|{(x,2)for x in range(5)})
        self.assertFalse(set(extra)&{(2,y)for y in (0,1,2)})
        self.assertFalse(closed[0]["needs_heat"])
        self.assertTrue(extra)
