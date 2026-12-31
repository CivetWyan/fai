import unittest
from collections import Counter

from faiThink.config import prototypes
from faiThink.planners.orbit import decode, materials
from faiThink.skills.cold_flight import STARTUP, authorized, plan
from faiThink.skills.flight import possible
from faiThink.tests.offline.helpers import world


class ColdTrial(unittest.IsolatedAsyncioTestCase):
    async def test_actual_template_split_preserves_material_and_route(self):
        with self.assertRaises(ValueError):
            await plan({"planet-discovery-fulgora"})
        bays,hull=await plan(set(prototypes()["technologies"]))
        self.assertTrue(authorized(hull))
        self.assertEqual(bays["material"],{"cargo-bay":8,"space-platform-foundation":140})
        bp=decode(hull["string"])
        total=materials(bp)+Counter(STARTUP)
        for row in bp["entities"]:
            for spec in row.get("items",[]):
                total[spec["id"]["name"]]+=sum(q.get("count",1) for q in spec["items"]["in_inventory"])
        self.assertEqual(total,Counter(bays["material"])+Counter(hull["material"]))
        self.assertTrue(all(r in hull["rows"] for r in bays["rows"]))
        w=world()
        w.mem["goal"]="cold-flight"
        ship=dict(paused=True,location="nauvis",weight=hull["expected_weight"],
                  drive=dict(total=10,paired=10,fuel=100000,oxidizer=100000))
        p=dict(plan=hull,leg=1,reviewed=w.tick,
               review=dict(leg=1,stage="review",original_sha256=hull["source_hash"]))
        self.assertTrue(possible(w,p,ship))
        w.mem["goal"]="auto"
        self.assertFalse(possible(w,p,ship))
        w.mem["goal"]="cold-flight"
        ship["drive"]["paired"]=9
        self.assertFalse(possible(w,p,ship))
        ship["drive"]["paired"]=10
        p.update(leg=2)
        p["review"]["leg"]=2
        ship["location"]="fulgora"
        self.assertFalse(possible(w,p,ship))
        ship["drive"].update(fuel=200000,oxidizer=200000)
        self.assertTrue(possible(w,p,ship))
        w.me["physical_platform_index"]=1
        self.assertFalse(possible(w,p,ship))
        hull["legs"][1]["end"]="nauvis"
        self.assertFalse(authorized(hull))
