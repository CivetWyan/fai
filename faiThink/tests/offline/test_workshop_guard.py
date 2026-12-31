import unittest
from unittest.mock import patch

from faiThink.plan.workshop_guard import protect
from faiThink.core.registry import position,slot_key
from faiThink.skills.base import part
from faiThink.skills.military import TOWER
from faiThink.tests.offline.test_long_run import board,build,install


class WorkshopGuard(unittest.TestCase):
    def setUp(self):
        w=self.w=board()
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.mem.update(goal="auto",shared=False)
        w.mem["factory_bus"].update(oil_connected=w.tick,stages={"blue":[],"plastic-bar":["bus-plastic-bar"]})
        w.frames["research"]["researched"]=["gun-turret","military","automation"]
        w.frames["inv"]["main"].update(free=24,slots=[[1,TOWER,1],[2,"piercing-rounds-magazine",40]])
        w.local["base"]=[-55,-45]
        w.me["pos"]=[25,22]
        rows=[part("chemical-plant",32.5,24.5)]
        p=self.line=build(w,"bus-plastic-bar",rows,kind="belt-line",transport="belt")
        p.pop("installed")
        p.update(status="building",confirmed={slot_key(w.surface,position(rows[0])):"chemical-plant"})

    def test_defend_exposed_machines_before_the_first_batch(self):
        w=self.w
        step=protect(w)
        self.assertEqual(step.name,"place")
        p=w.registry.projects[step.project]
        self.assertEqual(p["protects"],self.line["id"])
        self.assertEqual(len(p["parts"]),1)
        self.assertEqual(protect(w).project,step.project)
        self.assertEqual(len(p["parts"]),1)
        install(w,step.project,TOWER,position(p["parts"][0]),533,ammo=[])
        w.registry.refresh(w)
        self.assertIsNone(protect(w))
        # Loading the first post belongs to the existing prime-post job.
        install(w,"guard-post-2",TOWER,[34,25],536,ammo=[["firearm-magazine",15]])
        w.registry.refresh(w)
        self.assertIsNone(protect(w))

    def test_single_machine_loss_restores_the_post_even_after_production_resumes(self):
        w,p=self.w,self.line
        p.update(installed=w.tick-4000,produced_tick=w.tick-2500,status="degraded")
        step=protect(w)
        self.assertEqual(step.name,"place")
        post=w.registry.projects[step.project]
        key=slot_key(w.surface,step.expect["pos"])
        post["confirmed"]={key:TOWER}
        post["status"]="degraded"
        p["status"]="running"
        install(w,p["id"],"chemical-plant",position(p["parts"][0]),811)
        self.assertEqual(protect(w).project,post["id"])
        post["confirmed"].clear()
        self.assertIsNone(protect(w))

    def test_branch_needs_observed_losses_two_armed_posts_and_a_clear_flank(self):
        from faiThink.plan.workshop_flame import candidates
        w,p=self.w,self.line
        p.update(installed=w.tick-4000,robot_done=w.tick-4000,status="degraded")
        w.local["nests"]={"east":dict(name="biter-spawner",pos=[96,28])}
        install(w,"left",TOWER,[37,19],103,ammo=[["piercing-rounds-magazine",16]])
        w.registry.refresh(w)
        w.local["attacks"]=[dict(pos=[30+i,25],tick=w.tick-600) for i in range(5)]
        self.assertFalse(list(candidates(w)))
        install(w,"right",TOWER,[38,28],104,ammo=[["piercing-rounds-magazine",16]])
        w.registry.refresh(w)
        self.assertEqual(next(candidates(w))[2:4],(1,0))
        w.local["attacks"]=[]
        self.assertFalse(list(candidates(w)))
        for i in range(8):
            pt=[30.5+i,27.5]
            p["parts"].append(part("transport-belt",*pt))
            p["confirmed"][slot_key(w.surface,pt)]="transport-belt"
        self.assertEqual(next(candidates(w))[2:4],(1,0))
        w.local["nests"]["east"]["pos"]=[70,30]
        self.assertFalse(list(candidates(w)))

    def test_do_not_chase_enemies_or_build_into_another_players_site(self):
        w=self.w
        w.view["enemies"]=[["medium-biter","unit",48,18]]
        self.assertIsNone(protect(w))
        w.view["enemies"]=[]
        w.mem["shared"]=True
        self.assertIsNone(protect(w))
        w.mem["shared"]=False
        w.local["base"]=[22,16]
        self.assertIsNone(protect(w))
        w.local["base"]=[-55,-45]
        self.line["confirmed"]={}
        self.assertIsNone(protect(w))

    def test_do_not_spend_rebuild_material_or_force_a_depot_run(self):
        w=self.w
        w.frames["inv"]["main"].update(slots=[[1,"firearm-magazine",60],[2,"iron-plate",16]])
        self.assertIsNone(protect(w))
        self.assertNotIn("guard-workshop-bus-plastic-bar",w.registry.projects)
