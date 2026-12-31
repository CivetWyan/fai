import unittest

from faiThink.plan.scheduler import Job, focus
from faiThink.skills.gather import scout
from faiThink.reflex.reflex import recovery
from faiThink.tests.offline.helpers import world


class CampaignFocus(unittest.TestCase):
    def test_stage_gets_time_to_build_without_displacing_urgent_work(self):
        w=world()
        w.mem.update(goal="auto",milestone="M3.1")
        def priority():
            jobs=[Job("cell-steel-plate",530,None),Job("fuel",680,None),Job("refining",470,None)]
            focus(w,jobs)
            return [j.priority for j in jobs]
        self.assertEqual(priority(),[668,680,470])
        w.mem["focus"]["since"]-=5400
        self.assertEqual(priority(),[530,680,470])
        w.mem.update(milestone="M2.3")
        jobs=[Job("red-main",490,None),Job("green-inputs",660,None),Job("delivery",720,None)]
        focus(w,jobs)
        self.assertEqual([j.priority for j in jobs],[668,660,720])
        w.mem.update(goal="gear",milestone="M3.2")
        self.assertEqual(priority(),[530,680,470])

    def test_oil_avoids_known_nests_between_waypoints(self):
        w=world()
        x,y=w.pos
        w.local["resources"]["crude-oil"]={"near":dict(pos=[x+140,y]),"next":dict(pos=[x,y+150])}
        w.local["nests"]={"a":{"pos":[x+65,y]}}
        step=scout(w,"crude-oil","well")
        self.assertGreater(step.args["y"],y+20)
        w.mem["corpse"]=dict(surface=w.surface,tick=w.tick,pos=[x+100,y])
        self.assertIsNone(recovery(w))
        w.local["nests"]={}
        self.assertIsNotNone(recovery(w))
        w.local["dangers"]=[dict(pos=[x+90,y],tick=w.tick-300)]
        self.assertIsNone(recovery(w))
