"""Remote ore routes can use the far side of an old replacement belt."""
from unittest import TestCase

from faiThink.io.faibuild import FaiBuild
from faiThink.plan.feed_repair import links
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build


class Inlet(TestCase):
    def test_reversal_keeps_underground_endpoints_and_their_orientation(self):
        FaiBuild()
        import district_links,tech
        for sign in (-1,1):
            rows=[part("transport-belt",i*sign+.5,.5) for i in (0,12)]
            rows.extend(part("pipe",i*sign+.5,.5) for i in (3,4,5,8,9))
            allowed={(i*sign,0) for i in range(13)}
            site=district_links.SiteRouter(rows,allowed,None)
            route=site.connect(((0,0),(sign,0)),((12*sign,0),(11*sign,0)),
                               set(),"transport-belt",tech.Tech(),longer=True,from_inlet=True)
            self.assertTrue(route)
            self.assertTrue(all(r["direction"]==("east" if sign==1 else "west") for r in route))
            self.assertEqual([r["type"] for r in route if r.get("type")],["input","output"]*2)
            self.assertEqual([r["x"] for r in route if r.get("type")],[sign*i+.5 for i in (2,6,7,10)])
            self.assertEqual(route[0]["x"],sign+.5)
            self.assertEqual(route[-1]["x"],11*sign+.5)

    def test_quarry_joins_only_commissioned_dedicated_delivery_belts(self):
        w=board()
        rows=[part("transport-belt",i+.5,.5,block="link",material="stone") for i in range(4)]
        rows[1]["material"]="coal"
        rows[2]["ore_outlet"]="reserve-stone-1#ore-2"
        rows[3].pop("block")
        q=build(w,"bus-reserve-stone-1",rows,kind="belt-mine",reserve_ore="stone",exhausted=0)
        self.assertEqual(links(w,"stone",0),[rows[0]])
        self.assertFalse(links(w,"stone",1))
        q["rail_project"]="dual"
        self.assertFalse(links(w,"stone",0))
        q.pop("rail_project")
        q["status"]="building"
        self.assertFalse(links(w,"stone",0))
