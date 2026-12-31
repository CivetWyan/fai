from unittest import TestCase
from unittest.mock import patch as substitute

from faiThink.core.registry import position,slot_key
from faiThink.plan.local_repair import patch
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build


class Opportunistic(TestCase):
    def test_match_the_original_footprint_and_never_walk_to_another_site(self):
        w=board()
        self.enterContext(substitute.object(w,"fresh",return_value=True))
        w.mem["factory_bus"].update(oil_connected=True)
        w.mem.update(goal="auto")
        w.me.update(build_distance=10)
        items="transport-belt"
        w.frames["inv"]["main"]["slots"]=[[1,items,90]]
        rows=[part(items,x+.5,4.5,"west") for x in range(1,40)]
        p=build(w,"bus-cut",rows,kind="district",transport="belt")
        p["status"]="degraded"
        p["confirmed"]={slot_key(w.surface,position(r)):items for r in rows[1:]}
        action=patch(w)
        self.assertEqual(action.name,"place_series")
        self.assertEqual(action.project,p["id"])
        self.assertTrue(all(2<=x<10 and d==12 for x,y,d in action.args["marks"]))
        w.view["enemies"]=[["biter","unit",1,3]]
        self.assertIsNone(patch(w))
        w.view["enemies"]=[]
        p["installed"]=None
        self.assertIsNone(patch(w))
        p["installed"]=w.tick
        w.me["pos"]=[75,64]
        self.assertIsNone(patch(w))
        w.me["pos"]=[1,1]
        w.mem["shared"]=True
        self.assertIsNone(patch(w))
