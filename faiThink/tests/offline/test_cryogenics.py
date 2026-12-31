from collections import Counter
import unittest

from faiThink.planners.cryogenics import at_vent
from faiThink.skills.base import DELTAS, footprint


class Cryogenics(unittest.TestCase):
    def test_partial_view_then_fitting_a_vent(self):
        from faiThink.skills.frontier import reachable
        from faiThink.skills.ice_survey import discover, passage, clear_site
        from faiThink.planners.cryogenics import VENT
        from faiThink.tests.offline.helpers import world
        w=world("ice_survey")
        p,step=discover(w)
        self.assertIsNone(p)
        self.assertEqual(step.name,"walk_to")
        dist=reachable(w)
        route=passage(w,(-42.5,71.5),dist)
        self.assertTrue(route)
        self.assertTrue(all(w.tile(c)=="w" for c in route))
        self.assertTrue(any((route[0][0]+u,route[0][1]+v) in dist for u,v in DELTAS.values()))
        # Synthetic substitution on a copy of the observed terrain.
        w.view["resources"][0]["name"]=VENT
        p,step=discover(w)
        self.assertIsNone(step)
        self.assertGreater(p["platforms"],0)
        self.assertIn(p["well"],[[x+.5,y+.5] for x,y,n in w.view["resources"][0]["tiles"]])
        self.assertIn(clear_site(w,p).name,("walk_to","mine","place_tile"))

    def test_rotations_have_heat_power_and_disjoint_fluid_routes(self):
        for rot in range(4):
            for length in (2,3,12,16):
                plan=at_vent((8.5,-9.5),rot,length)
                used=Counter(t for d in plan for t in footprint(d))
                self.assertEqual(max(used.values()),1)
                cells={t for d in plan if d["item"]=="heat-pipe" for t in footprint(d)}
                tower=next(d for d in plan if d["item"]=="heating-tower")
                connected=footprint(tower)
                while True:
                    left=len(cells)
                    for x,y in list(cells):
                        if any((x+dx,y+dy) in connected for dx,dy in DELTAS.values()):
                            cells.remove((x,y))
                            connected.add((x,y))
                    if left==len(cells):
                        break
                self.assertFalse(cells)
                poles=[d for d in plan if d["item"]=="substation"]
                self.assertEqual(len(poles),2)
                self.assertLessEqual(sum((poles[0][k]-poles[1][k])**2 for k in ("x","y")),18**2)
                for d in plan:
                    if d["item"] not in {"pipe","pumpjack","chemical-plant","cryogenic-plant","fast-inserter"}:
                        continue
                    self.assertTrue(any((x+dx,y+dy) in connected for x,y in footprint(d)
                                        for dx,dy in DELTAS.values()),d)
                    if d["item"]!="pipe":
                        self.assertTrue(any(max(abs(x+.5-q["x"]),abs(y+.5-q["y"]))<=9
                            for x,y in footprint(d) for q in poles),d)
                roles={d["role"]:d for d in plan if "role" in d}
                def touches(a,b):
                    return sum((x+dx,y+dy) in footprint(roles[b]) for x,y in footprint(roles[a])
                               for dx,dy in DELTAS.values())
                self.assertEqual(touches("synthesis","cooling"),5)
                self.assertEqual(touches("cooling","machine"),5)
                self.assertTrue(touches("well","synthesis"))
                self.assertTrue(touches("split","synthesis"))
