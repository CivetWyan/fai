import unittest

from faiThink.core.registry import position
from faiThink.planners.agriculture import EGG, FOOD, PACK, cell, mixer
from faiThink.planners.fluids import tile
from faiThink.planners.orchard import best_grove, site
from faiThink.skills.agriculture import fresh, fruit
from faiThink.skills.base import footprint, part
from faiThink.skills.planet_grid import cluster
from faiThink.tests.offline.helpers import world


class Agriculture(unittest.TestCase):
    def test_seen_groves_real_tower_and_expiring_goods(self):
        w=world("two_farms")
        self.assertEqual(fresh(w,"yumako",500),50)
        self.assertEqual(fresh(w,"yumako",3600),0)
        self.assertTrue(best_grove(w,"jellynut"))
        r=next(e for e in w.view["entities"] if e["type"]=="agricultural-tower")
        pid="farm-jellynut"
        w.registry.register(pid,w.surface,w.tick,"agriculture",[part(r["name"],*r["pos"])],machine=r["pos"])
        with self.assertRaises(ValueError):
            fruit(w,"jellynut",pid)
        w.registry.installed(w.surface,r,pid,w.tick)
        action=fruit(w,"jellynut",pid)
        self.assertEqual((action.name,action.args["count"]),("take",50))

    def test_visible_trees_power_and_water(self):
        w=world("berries")
        near=best_grove(w,"yumako")
        self.assertTrue(near)
        p=cluster(w,near,"solar-farm")
        orchard=site(w,"yumako",p["pole"])
        self.assertGreater(orchard["initial_trees"],0)
        w=world("two_farms")
        near=[-261.5,-121.5]
        source=None
        for i in range(7):
            p=cluster(w,near,"solar-"+str(i),source)
            source=source or p["pole"]
        m=mixer(w,source)
        self.assertEqual([f["item"] for f in m["inputs"]],["yumako","yumako","jellynut"])
        q=cell(w,EGG,source)
        x,y=tile(q["machine"])
        self.assertIn((x-1,y-2),[tile(position(d)) for d in q["parts"] if d["item"]=="pipe"])
        self.assertTrue(any(d["item"]=="offshore-pump" for d in q["parts"]))
        cell(w,FOOD,source)
        cell(w,PACK,source)
        used=set()
        for p in w.registry.projects.values():
            for d in p["parts"]:
                self.assertFalse(used & footprint(d),d)
                used.update(footprint(d))
